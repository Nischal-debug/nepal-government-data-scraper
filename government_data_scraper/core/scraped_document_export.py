"""Write one ``scraped-document-v1`` JSON per notice.

The output schema matches the ``aashraya`` scraper pipeline handoff
(``backend/scraper/handoff.py``, ``get_ready_document``) so the first
repository's web-scraping pipeline produces documents the second repository's
backend can ingest:

* ``schema_version``: ``scraped-document-v1``
* ``source``: authority/website/page metadata with hashes and timestamps
* ``document_text``: raw extracted text (HTML + PDF embedded + Tesseract OCR)
* ``assets``: per-attachment provenance (URL, SHA-256, page count)

Nothing is translated, summarized, corrected, or AI-rewritten. Tesseract
``ne+eng`` OCR is used for scanned attachments; never PaddleOCR.
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from pathlib import Path
from typing import Any

EXTRACTOR_VERSION = "gov-scraper-1.0"
SCHEMA_VERSION = "scraped-document-v1"
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097f]")


def _stable_uuid(value: str) -> str:
    """Return a deterministic UUID5 for a string value."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, value))


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _detect_language(text: str) -> str:
    """Return ``ne+en`` when Devanagari is present, else ``unknown``."""
    return "ne+en" if _DEVANAGARI_RE.search(text or "") else "unknown"


def _quality_flags(notice: dict[str, Any], attachments: list[dict[str, Any]]) -> list[str]:
    flags: list[str] = []
    text = notice.get("text") or ""
    combined = text
    for att in attachments or []:
        for page in att.get("pages") or []:
            if page.get("text"):
                combined += "\n\n" + page["text"]
            if page.get("ocr_text"):
                combined += "\n\n" + page["ocr_text"]
    if not combined.strip():
        flags.append("INSUFFICIENT_SUBSTANTIVE_TEXT")
    for att in attachments or []:
        if not att.get("success"):
            flags.append("MISSING_ASSET")
        for page in att.get("pages") or []:
            if page.get("ocr_error"):
                flags.append("OCR_ERROR")
    return sorted(set(flags))


def _combined_document_text(notice: dict[str, Any]) -> str:
    """Combine notice HTML text with all attachment page text in reading order."""
    parts: list[str] = []
    notice_text = notice.get("text") or ""
    if notice_text:
        parts.append(notice_text)
    for att in notice.get("attachments") or []:
        for page in att.get("pages") or []:
            if page.get("text"):
                parts.append(page["text"])
            if page.get("ocr_text"):
                parts.append(page["ocr_text"])
    return "\n\n".join(parts)


def build_scraped_document(
    notice: dict[str, Any],
    source_key: str,
    source_name: str,
    attachment_outcomes: list[Any] | None = None,
) -> dict[str, Any]:
    """Build a ``scraped-document-v1`` dictionary for one notice.

    ``attachment_outcomes`` are :class:`core.extraction_engine.AttachmentOutcome`
    objects; when omitted, assets are derived from the notice's attachment
    dicts alone.
    """

    notice_url = notice.get("notice_url") or ""
    final_url = notice.get("final_url") or None
    document_text = _combined_document_text(notice)
    status = notice.get("status", "failed")
    if status == "success" and document_text.strip():
        extraction_status = "ready"
    elif status == "success":
        extraction_status = "partial"
    else:
        extraction_status = "failed"

    source_block = {
        "authority_id": None,
        "source_website_id": _stable_uuid(source_key),
        "document_title": notice.get("title") or "",
        "source_page_url": notice_url,
        "direct_document_url": final_url,
        "publication_date_raw": notice.get("published_date"),
        "official_reference": None,
        "file_type": "mixed",
        "content_sha256": _sha256_text(document_text),
        "fetched_at": notice.get("retrieval_timestamp"),
        "archive_storage_key": None,
    }

    assets: list[dict[str, Any]] = []
    outcomes = attachment_outcomes or []
    outcome_by_url = {
        o.attachment.get("source_url"): o for o in outcomes if o.attachment
    }
    for att in notice.get("attachments") or []:
        url = att.get("source_url") or ""
        outcome = outcome_by_url.get(url)
        page_count = None
        pages = att.get("pages") or []
        if pages:
            page_count = max((p.get("page_number") or 0) for p in pages)
        asset = {
            "asset_id": _stable_uuid(url) if url else _stable_uuid(notice_url + str(len(assets))),
            "source_url": url,
            "sha256": att.get("file_hash"),
            "page_count": page_count,
        }
        # Record fetch/extraction problems as quality flags at asset level too.
        if outcome and outcome.download_failed:
            asset["status"] = "missing"
        elif not att.get("success"):
            asset["status"] = "missing"
        else:
            asset["status"] = "fetched"
        assets.append(asset)

    return {
        "schema_version": SCHEMA_VERSION,
        "document_id": _stable_uuid(notice_url),
        "document_version_id": _stable_uuid(notice_url + "|v1"),
        "source": source_block,
        "document_text": document_text,
        "text_sha256": _sha256_text(document_text),
        "extraction_status": extraction_status,
        "extractor_version": EXTRACTOR_VERSION,
        "language_detected": _detect_language(document_text),
        "quality_flags": _quality_flags(notice, notice.get("attachments") or []),
        "assets": assets,
    }


def _write_text_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with temp_path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(temp_path, path)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass


def scraped_document_filename(notice: dict[str, Any]) -> str:
    """Return a stable filesystem-safe filename for a scraped document JSON."""
    url = str(notice.get("notice_url") or "")
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    return f"doc_{digest}.json"


def write_scraped_document(
    notice: dict[str, Any],
    output_dir: Path,
    source_key: str,
    source_name: str,
    attachment_outcomes: list[Any] | None = None,
) -> dict[str, Any]:
    """Write ``<output_dir>/<source_key>/scraped_documents/doc_<hash16>.json``.

    Returns the manifest entry for the document.
    """

    output_dir = Path(output_dir)
    doc = build_scraped_document(notice, source_key, source_name, attachment_outcomes)
    filename = scraped_document_filename(notice)
    doc_path = output_dir / source_key / "scraped_documents" / filename
    _write_text_atomic(doc_path, __import__("json").dumps(doc, ensure_ascii=False, indent=2))

    return {
        "file": doc_path.relative_to(output_dir).as_posix(),
        "document_id": doc["document_id"],
        "document_version_id": doc["document_version_id"],
        "source_key": source_key,
        "source_name": source_name,
        "title": notice.get("title"),
        "source_page_url": notice.get("notice_url"),
        "final_url": notice.get("final_url"),
        "retrieval_timestamp": notice.get("retrieval_timestamp"),
        "status": notice.get("status"),
        "extraction_status": doc["extraction_status"],
        "language_detected": doc["language_detected"],
        "text_sha256": doc["text_sha256"],
        "quality_flags": doc["quality_flags"],
        "asset_count": len(doc["assets"]),
    }


def write_scraped_documents_manifest(
    path: Path,
    *,
    source_key: str,
    source_name: str,
    entries: list[dict[str, Any]],
    generated_at: str,
) -> None:
    """Write a JSON manifest listing all scraped documents for a source."""
    payload = {
        "source_key": source_key,
        "source_name": source_name,
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "documents": entries,
    }
    _write_text_atomic(
        Path(path),
        __import__("json").dumps(payload, ensure_ascii=False, indent=2),
    )
