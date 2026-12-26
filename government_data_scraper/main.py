"""Command-line entry point for the Nepal government notice scraper.

Run from the project root::

    python government_data_scraper/main.py
    python government_data_scraper/main.py --source kmc --max-notices 5

Or from inside the ``government_data_scraper`` directory::

    python main.py --source lmc --max-notices 5

The scraper only collects source text and files. It never translates,
summarizes, autocorrects or fabricates notice content.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import unquote

# Allow both ``python government_data_scraper/main.py`` and ``python main.py``
# by making the package directory importable for config/core/adapters.
_PACKAGE_DIR = Path(__file__).resolve().parent
if str(_PACKAGE_DIR) not in sys.path:
    sys.path.insert(0, str(_PACKAGE_DIR))

from adapters import create_adapter  # noqa: E402
from capture_notice import CaptureResult, capture_notice, utc_now_iso  # noqa: E402
from config.sources import SOURCES, SourceConfig, get_source, list_sources  # noqa: E402
from core.extraction_engine import (  # noqa: E402
    DEFAULT_MAX_ATTACHMENT_BYTES,
    DEFAULT_MIN_READABLE_WORD_SHARE,
    DEFAULT_MIN_READABLE_WORDS,
    DEFAULT_OCR_LANGUAGE,
    DEFAULT_OCR_TIMEOUT_SECONDS,
    DEFAULT_RENDER_DPI,
    AttachmentOutcome,
    ExtractionEngine,
    TextQualityThresholds,
)
from core.http_client import HTTPClient  # noqa: E402
from core.text_export import (  # noqa: E402
    write_notice_text,
    write_text_manifest_txt,
)
from core.scraped_document_export import (  # noqa: E402
    build_scraped_document,
    write_scraped_document,
    write_scraped_documents_manifest,
)

LOGGER = logging.getLogger("government_data_scraper")

STAT_COUNT_FIELDS: tuple[str, ...] = (
    "listing_pages_fetched",
    "listing_pages_failed",
    "notices_discovered",
    "notices_selected",
    "notices_skipped_duplicate",
    "notices_skipped_limit",
    "notices_processed",
    "notices_succeeded",
    "notices_failed",
    "attachments_referenced",
    "attachments_skipped_limit",
    "attachments_downloaded",
    "attachments_fetch_failed",
    "attachments_cache_hits",
    "attachments_reused_identical_file",
    "attachments_processed",
    "attachments_extraction_failed",
    "attachment_pages_total",
    "attachment_pages_embedded_text",
    "attachment_pages_ocr",
    "attachment_pages_ocr_failed",
)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected an integer, got {value!r}") from exc
    if number < 0:
        raise argparse.ArgumentTypeError("value must be >= 0")
    return number


def _positive_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected a number, got {value!r}") from exc
    if number < 0:
        raise argparse.ArgumentTypeError("value must be >= 0")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="government-data-scraper",
        description=(
            "Collect public notice metadata, text, PDFs and images from Nepalese "
            "municipality websites into page-level UTF-8 JSON."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--source",
        action="append",
        choices=sorted(SOURCES),
        help="Source key to scrape; repeat for multiple sources (default: all).",
    )
    parser.add_argument(
        "--category",
        action="append",
        choices=sorted({source.category for source in list_sources()}),
        help=(
            "Restrict sources to a catalog category (municipality, ministry, "
            "scholarship); repeatable. Default: all categories."
        ),
    )
    parser.add_argument(
        "--country",
        action="append",
        choices=sorted(
            {source.country for source in list_sources() if source.country}
        ),
        help="Restrict sources to a country; repeatable. Default: all countries.",
    )
    parser.add_argument(
        "--list-sources",
        action="store_true",
        help=(
            "List configured sources (key, name, category, country, listing URL) "
            "and exit."
        ),
    )
    parser.add_argument(
        "--output-dir",
        default="output",
        help="Directory for JSON pages, run_summary.json and downloaded attachments.",
    )
    parser.add_argument(
        "--max-pages",
        type=_positive_int,
        default=1,
        help="Maximum listing pages per source; 0 means no limit.",
    )
    parser.add_argument(
        "--max-notices",
        type=_positive_int,
        default=20,
        help="Maximum notices per source; 0 means no limit.",
    )
    parser.add_argument(
        "--max-attachments",
        type=_positive_int,
        default=0,
        help="Maximum attachments per notice; 0 means no limit.",
    )
    parser.add_argument(
        "--no-attachments",
        action="store_true",
        help="Collect notice pages only; skip attachment downloads and OCR.",
    )
    parser.add_argument(
        "--no-text-files",
        action="store_true",
        help=(
            "Do not write per-notice .txt files (only useful with --write-json)."
        ),
    )
    parser.add_argument(
        "--write-json",
        action="store_true",
        help=(
            "Also write page JSON, run_summary.json and text_manifest.json and "
            "keep downloaded attachments. Default: only .txt files + a plain "
            "text_manifest.txt per source."
        ),
    )
    parser.add_argument(
        "--scraped-doc",
        action="store_true",
        help=(
            "Also write one ``scraped-document-v1`` JSON per notice under "
            "<output-dir>/<source>/scraped_documents/, matching the aashraya "
            "scraper pipeline handoff schema, plus a manifest per source."
        ),
    )
    parser.add_argument(
        "--timeout",
        type=_positive_float,
        default=45.0,
        help="HTTP read timeout in seconds (connect timeout is capped at 10s).",
    )
    parser.add_argument(
        "--retries",
        type=_positive_int,
        default=3,
        help="HTTP retries after the first attempt.",
    )
    parser.add_argument(
        "--backoff",
        type=_positive_float,
        default=0.75,
        help="Base exponential retry backoff in seconds.",
    )
    parser.add_argument(
        "--strict-ssl",
        action="store_true",
        help=(
            "Require valid TLS certificates. By default a public site with an "
            "invalid certificate is retried without verification for that host "
            "only, with a warning."
        ),
    )
    parser.add_argument(
        "--delay",
        type=_positive_float,
        default=0.25,
        help="Minimum delay in seconds between HTTP requests.",
    )
    parser.add_argument(
        "--max-download-mb",
        type=_positive_float,
        default=DEFAULT_MAX_ATTACHMENT_BYTES / (1024 * 1024),
        help="Maximum size in MiB for one attachment download.",
    )
    parser.add_argument(
        "--ocr-lang",
        default=DEFAULT_OCR_LANGUAGE,
        help="Tesseract language expression.",
    )
    parser.add_argument(
        "--tesseract-cmd",
        default=None,
        help="Path to tesseract executable (also read from TESSERACT_CMD).",
    )
    parser.add_argument(
        "--ocr-timeout",
        type=_positive_int,
        default=DEFAULT_OCR_TIMEOUT_SECONDS,
        help="Timeout in seconds for one page/image OCR call.",
    )
    parser.add_argument(
        "--render-dpi",
        type=_positive_int,
        default=DEFAULT_RENDER_DPI,
        help="Render DPI for OCR of PDF pages.",
    )
    parser.add_argument(
        "--min-readable-words",
        type=_positive_int,
        default=DEFAULT_MIN_READABLE_WORDS,
        help="Embedded PDF text needs at least this many readable words to skip OCR.",
    )
    parser.add_argument(
        "--min-readable-word-share",
        type=_positive_float,
        default=DEFAULT_MIN_READABLE_WORD_SHARE,
        help="Minimum share of readable whitespace tokens for embedded PDF text.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    return parser


def _configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _write_json(path: Path, data: Any) -> None:
    """Atomically write UTF-8 JSON (non-ASCII preserved, not escaped)."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with temp_path.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp_path, path)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _new_stats() -> dict[str, int]:
    return {field: 0 for field in STAT_COUNT_FIELDS}


def _error_message(exc: BaseException) -> str:
    return " ".join(f"{type(exc).__name__}: {exc}".split())


def _accumulate_attachment_stats(
    stats: dict[str, int], outcome: AttachmentOutcome
) -> None:
    """Update unique-work counters from one attachment outcome."""

    if outcome.cache_hit:
        stats["attachments_cache_hits"] += 1
        return

    if outcome.downloaded:
        stats["attachments_downloaded"] += 1
    if outcome.download_failed:
        stats["attachments_fetch_failed"] += 1

    if outcome.downloaded and not outcome.download_failed:
        if outcome.processed:
            stats["attachments_processed"] += 1
            if outcome.extraction_failed:
                stats["attachments_extraction_failed"] += 1
        else:
            # The URL was new, but its SHA-256 matched an already processed file.
            stats["attachments_reused_identical_file"] += 1

    if outcome.processed:
        for page in outcome.attachment.get("pages") or []:
            stats["attachment_pages_total"] += 1
            if page.get("requires_ocr"):
                stats["attachment_pages_ocr"] += 1
                if page.get("ocr_error"):
                    stats["attachment_pages_ocr_failed"] += 1
            else:
                stats["attachment_pages_embedded_text"] += 1


def _accumulate_capture(stats: dict[str, int], capture: CaptureResult) -> None:
    notice = capture.notice
    stats["notices_processed"] += 1
    if notice.get("status") == "success":
        stats["notices_succeeded"] += 1
    else:
        stats["notices_failed"] += 1

    stats["attachments_referenced"] += len(notice.get("attachments") or [])
    stats["attachments_skipped_limit"] += capture.attachments_skipped_limit
    for outcome in capture.attachment_outcomes:
        _accumulate_attachment_stats(stats, outcome)


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------
def _collect_source(
    source: SourceConfig,
    *,
    http_client: HTTPClient,
    engine: ExtractionEngine,
    output_dir: Path,
    max_pages: int | None,
    max_notices: int | None,
    max_attachments: int | None,
    process_attachments: bool,
    write_text_files: bool = True,
    write_json_files: bool = True,
    write_scraped_docs: bool = False,
) -> dict[str, Any]:
    adapter = create_adapter(source, http_client)
    stats = _new_stats()
    page_files: list[str] = []
    text_files: list[str] = []
    text_manifest_entries: list[dict[str, Any]] = []
    scraped_doc_files: list[str] = []
    scraped_doc_entries: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_notice_urls: set[str] = set()

    remaining_notices = max_notices

    page_number = 1
    while max_pages is None or page_number <= max_pages:
        if remaining_notices is not None and remaining_notices <= 0:
            break

        try:
            listing = adapter.discover_notices(page_number)
        except Exception as exc:  # noqa: BLE001 - one source must not stop others
            stats["listing_pages_failed"] += 1
            message = f"Listing page {page_number}: {_error_message(exc)}"
            errors.append(message)
            LOGGER.error("[%s] %s", source.key, message)
            break

        stats["listing_pages_fetched"] += 1
        stats["notices_discovered"] += len(listing.notices)
        if not listing.notices:
            LOGGER.warning(
                "[%s] listing page %d contained no notices; stopping pagination",
                source.key,
                page_number,
            )
            break

        selected = []
        for stub in listing.notices:
            if stub.notice_url in seen_notice_urls:
                stats["notices_skipped_duplicate"] += 1
                continue
            if remaining_notices is not None and len(selected) >= remaining_notices:
                stats["notices_skipped_limit"] += 1
                continue
            selected.append(stub)
            seen_notice_urls.add(stub.notice_url)

        LOGGER.info(
            "[%s] listing page %d: %d discovered, %d selected",
            source.key,
            page_number,
            len(listing.notices),
            len(selected),
        )

        if selected:
            notices: list[dict[str, Any]] = []
            if remaining_notices is not None:
                remaining_notices -= len(selected)
            stats["notices_selected"] += len(selected)

            for index, stub in enumerate(selected, start=1):
                label = (stub.title or unquote(stub.notice_url)).strip()
                if len(label) > 100:
                    label = label[:97] + "..."
                LOGGER.info(
                    "[%s] page %d notice %d/%d: %s",
                    source.key,
                    page_number,
                    index,
                    len(selected),
                    label,
                )
                LOGGER.debug("Notice URL: %s", stub.notice_url)
                capture = capture_notice(
                    adapter,
                    stub,
                    http_client,
                    engine,
                    process_attachments=process_attachments,
                    max_attachments=max_attachments,
                )
                notices.append(capture.notice)
                _accumulate_capture(stats, capture)
                if capture.detail_error:
                    errors.append(f"Notice {stub.notice_url}: {capture.detail_error}")
                if write_text_files:
                    try:
                        entry = write_notice_text(
                            capture.notice, output_dir, source.key
                        )
                    except Exception as exc:  # noqa: BLE001 - keep run alive
                        message = (
                            f"Text export for {stub.notice_url}: "
                            f"{_error_message(exc)}"
                        )
                        errors.append(message)
                        LOGGER.error("[%s] %s", source.key, message)
                    else:
                        text_files.append(entry["file"])
                        text_manifest_entries.append(entry)
                if write_scraped_docs:
                    try:
                        doc_entry = write_scraped_document(
                            capture.notice,
                            output_dir,
                            source.key,
                            source.name,
                            attachment_outcomes=capture.attachment_outcomes,
                        )
                    except Exception as exc:  # noqa: BLE001 - keep run alive
                        message = (
                            f"Scraped document for {stub.notice_url}: "
                            f"{_error_message(exc)}"
                        )
                        errors.append(message)
                        LOGGER.error("[%s] %s", source.key, message)
                    else:
                        scraped_doc_files.append(doc_entry["file"])
                        scraped_doc_entries.append(doc_entry)

            if write_json_files:
                page_path = output_dir / source.key / f"page_{page_number:03d}.json"
                _write_json(page_path, notices)
                page_files.append(page_path.relative_to(output_dir).as_posix())
                LOGGER.info(
                    "[%s] page %d written: %d notices, %d attachment references",
                    source.key,
                    page_number,
                    len(notices),
                    sum(len(notice["attachments"]) for notice in notices),
                )
            else:
                LOGGER.info(
                    "[%s] page %d processed: %d notices, %d text file(s)",
                    source.key,
                    page_number,
                    len(notices),
                    len(text_files),
                )

        if not listing.has_more:
            break
        # Guard against an adapter that reports has_more=True forever.
        if listing.total_pages is not None and page_number >= listing.total_pages:
            break
        page_number += 1

    text_manifest_path: str | None = None
    if write_text_files:
        if write_json_files:
            manifest_file = output_dir / source.key / "text_manifest.json"
            _write_json(
                manifest_file,
                {
                    "source_key": source.key,
                    "source_name": source.name,
                    "generated_at": _utc_now(),
                    "notices": text_manifest_entries,
                },
            )
        else:
            manifest_file = output_dir / source.key / "text_manifest.txt"
            write_text_manifest_txt(
                manifest_file,
                source_key=source.key,
                source_name=source.name,
                entries=text_manifest_entries,
                generated_at=_utc_now(),
            )
        text_manifest_path = manifest_file.relative_to(output_dir).as_posix()

    scraped_doc_manifest_path: str | None = None
    if write_scraped_docs:
        manifest_file = output_dir / source.key / "scraped_documents_manifest.json"
        write_scraped_documents_manifest(
            manifest_file,
            source_key=source.key,
            source_name=source.name,
            entries=scraped_doc_entries,
            generated_at=_utc_now(),
        )
        scraped_doc_manifest_path = manifest_file.relative_to(output_dir).as_posix()

    result: dict[str, Any] = {
        "source_key": source.key,
        "source_name": source.name,
        "category": source.category,
        "country": source.country,
        "listing_url": source.listing_url,
        **stats,
        "files": page_files,
        "text_files": text_files,
        "text_manifest": text_manifest_path,
        "scraped_doc_files": scraped_doc_files,
        "scraped_doc_manifest": scraped_doc_manifest_path,
        "errors": errors,
    }
    return result


def _selected_sources(args: argparse.Namespace) -> list[SourceConfig]:
    """Apply ``--source``, ``--category`` and ``--country`` filters in order."""

    all_sources = list_sources()
    requested_keys = set(getattr(args, "source", None) or [])
    if requested_keys:
        selected = [source for source in all_sources if source.key in requested_keys]
    else:
        selected = list(all_sources)

    categories = set(getattr(args, "category", None) or [])
    if categories:
        selected = [source for source in selected if source.category in categories]

    countries = set(getattr(args, "country", None) or [])
    if countries:
        selected = [source for source in selected if source.country in countries]

    return selected


def run_collection(args: argparse.Namespace) -> dict[str, Any]:
    """Run the requested sources and write page JSON plus run_summary.json."""

    started_wall = _utc_now()
    started_monotonic = time.monotonic()
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    sources = _selected_sources(args)
    selected_keys = [source.key for source in sources]

    max_pages = None if args.max_pages == 0 else int(args.max_pages)
    max_notices = None if args.max_notices == 0 else int(args.max_notices)
    max_attachments = None if args.max_attachments == 0 else int(args.max_attachments)
    write_text_files = not bool(getattr(args, "no_text_files", False))
    write_json_files = bool(getattr(args, "write_json", False))
    write_scraped_docs = bool(getattr(args, "scraped_doc", False))
    timeout = (min(10.0, max(1.0, float(args.timeout))), max(1.0, float(args.timeout)))
    max_attachment_bytes = max(1, int(float(args.max_download_mb) * 1024 * 1024))

    thresholds = TextQualityThresholds(
        min_readable_words=int(args.min_readable_words),
        min_readable_word_share=float(args.min_readable_word_share),
    )

    LOGGER.info(
        "Starting collection: sources=%s output=%s max_pages=%s max_notices=%s",
        ",".join(selected_keys),
        output_dir,
        "unlimited" if max_pages is None else max_pages,
        "unlimited" if max_notices is None else max_notices,
    )

    errors: list[str] = []
    source_results: list[dict[str, Any]] = []
    ocr_verification_dict: dict[str, Any] = {}

    # In the default text-only mode, downloaded PDFs/images are processed in a
    # temporary directory and removed afterwards; only .txt outputs remain.
    temp_storage: tempfile.TemporaryDirectory[str] | None = None
    work_output_dir = output_dir
    if not write_json_files:
        temp_storage = tempfile.TemporaryDirectory(prefix="gov_scraper_")
        work_output_dir = Path(temp_storage.name)

    try:
        with HTTPClient(
            timeout=timeout,
            max_retries=int(args.retries),
            backoff_factor=float(args.backoff),
            delay_seconds=float(args.delay),
            allow_insecure_tls_fallback=not bool(getattr(args, "strict_ssl", False)),
        ) as http_client:
            engine = ExtractionEngine(
                http_client,
                work_output_dir,
                ocr_language=args.ocr_lang,
                render_dpi=int(args.render_dpi),
                ocr_timeout_seconds=int(args.ocr_timeout),
                thresholds=thresholds,
                max_attachment_bytes=max_attachment_bytes,
                tesseract_cmd=args.tesseract_cmd,
            )
            ocr_verification_dict = engine.ocr_verification.to_dict()
            if engine.ocr_verification.available:
                LOGGER.info(
                    "OCR ready: %s (%s); languages required=%s",
                    engine.ocr_verification.version,
                    engine.ocr_verification.executable,
                    ",".join(engine.ocr_verification.required_languages),
                )
            else:
                LOGGER.warning("%s", engine.ocr_verification.error_summary)
                errors.append(engine.ocr_verification.error_summary)

            for source in sources:
                LOGGER.info("Processing source %s (%s)", source.key, source.name)
                try:
                    result = _collect_source(
                        source,
                        http_client=http_client,
                        engine=engine,
                        output_dir=output_dir,
                        max_pages=max_pages,
                        max_notices=max_notices,
                        max_attachments=max_attachments,
                        process_attachments=not args.no_attachments,
                        write_text_files=write_text_files,
                        write_json_files=write_json_files,
                        write_scraped_docs=write_scraped_docs,
                    )
                except Exception as exc:  # noqa: BLE001 - unexpected source-level bug
                    message = f"Source {source.key} failed: {_error_message(exc)}"
                    LOGGER.exception(message)
                    result = {
                        "source_key": source.key,
                        "source_name": source.name,
                        "category": source.category,
                        "country": source.country,
                        "listing_url": source.listing_url,
                        **_new_stats(),
                        "files": [],
                        "text_files": [],
                        "text_manifest": None,
                        "scraped_doc_files": [],
                        "scraped_doc_manifest": None,
                        "errors": [message],
                    }
                source_results.append(result)
    finally:
        if temp_storage is not None:
            temp_storage.cleanup()

    totals = _new_stats()
    for result in source_results:
        for field in STAT_COUNT_FIELDS:
            totals[field] += int(result.get(field, 0))
        for source_error in result.get("errors", []):
            errors.append(f"[{result.get('source_key', '?')}] {source_error}")

    finished_wall = _utc_now()
    summary: dict[str, Any] = {
        "run_started_at": started_wall,
        "run_finished_at": finished_wall,
        "duration_seconds": round(max(0.0, time.monotonic() - started_monotonic), 3),
        "output_dir": str(output_dir),
        "settings": {
            "max_pages": "unlimited" if max_pages is None else max_pages,
            "max_notices": "unlimited" if max_notices is None else max_notices,
            "max_attachments": (
                "unlimited" if max_attachments is None else max_attachments
            ),
            "attachments_enabled": not args.no_attachments,
            "text_files_enabled": write_text_files,
            "json_files_enabled": write_json_files,
            "scraped_docs_enabled": write_scraped_docs,
            "raw_attachments_saved": write_json_files,
            "ocr_language": args.ocr_lang,
            "render_dpi": int(args.render_dpi),
            "min_readable_words": int(args.min_readable_words),
            "min_readable_word_share": float(args.min_readable_word_share),
            "max_download_bytes": max_attachment_bytes,
        },
        "ocr_verification": ocr_verification_dict,
        "sources": source_results,
        "totals": totals,
        "errors": errors,
    }
    if write_json_files:
        _write_json(output_dir / "run_summary.json", summary)
        LOGGER.info(
            "Finished: %d notice(s) succeeded, %d failed; %d attachment(s) downloaded, "
            "%d fetch failure(s), %d extraction failure(s); summary=%s",
            totals["notices_succeeded"],
            totals["notices_failed"],
            totals["attachments_downloaded"],
            totals["attachments_fetch_failed"],
            totals["attachments_extraction_failed"],
            output_dir / "run_summary.json",
        )
    else:
        LOGGER.info(
            "Finished: %d notice(s) succeeded, %d failed; %d attachment(s) "
            "processed; output=%s",
            totals["notices_succeeded"],
            totals["notices_failed"],
            totals["attachments_processed"],
            output_dir,
        )
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    # Windows consoles sometimes default to a legacy codepage; logs may contain
    # Nepali titles/URLs, so request UTF-8 where Python supports reconfiguring.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_sources:
        for source in _selected_sources(args):
            print(
                f"{source.key}\t{source.name}\t{source.category}\t"
                f"{source.country or ''}\t{source.listing_url}"
            )
        return 0

    if float(args.timeout) <= 0:
        parser.error("--timeout must be greater than 0")
    if float(args.max_download_mb) <= 0:
        parser.error("--max-download-mb must be greater than 0")
    if args.no_text_files and not args.write_json:
        parser.error("--no-text-files requires --write-json")

    _configure_logging(bool(args.verbose))
    try:
        run_collection(args)
    except KeyboardInterrupt:
        LOGGER.error("Interrupted by user")
        return 130
    except Exception as exc:  # noqa: BLE001 - top-level CLI failure
        LOGGER.error("Fatal error: %s", _error_message(exc))
        if args.verbose:
            LOGGER.exception("Details")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
