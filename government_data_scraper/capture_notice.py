"""Capture one notice: detail page fields followed by its attachments.

This module is intentionally independent of any website's HTML structure. An
adapter supplies :class:`NoticeDetail` fields and attachment URLs; the shared
extraction engine handles downloads/PDFs/images/OCR.

Failures are represented in the returned JSON-compatible dictionaries rather
than raised, so one broken notice or attachment never stops the run.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from adapters import NoticeAdapter, NoticeDetail, NoticeStub
from core import html_extractor as hx
from core.extraction_engine import AttachmentOutcome, ExtractionEngine
from core.http_client import HTTPClient

LOGGER = logging.getLogger(__name__)


def utc_now_iso() -> str:
    """Return an ISO 8601 UTC timestamp with a trailing ``Z``."""

    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass
class CaptureResult:
    """A completed notice capture."""

    notice: dict[str, Any]
    detail_fetched: bool = False
    detail_error: str | None = None
    attachment_outcomes: list[AttachmentOutcome] = field(default_factory=list)
    attachment_urls_total: int = 0
    attachments_skipped_limit: int = 0


def _clean_optional(value: Any) -> str | None:
    if value is None:
        return None
    text = hx.clean_text(value)
    return text or None


def _fallback_failed_attachment(url: str, error: str) -> dict[str, Any]:
    """Build the exact attachment schema when the engine itself is bypassed."""

    return {
        "source_url": url,
        "file_type": None,
        "file_path": None,
        "file_hash": None,
        "success": False,
        "extraction_method": None,
        "requires_ocr": None,
        "error": " ".join(str(error).split()),
        "pages": [],
    }


def capture_notice(
    adapter: NoticeAdapter,
    stub: NoticeStub,
    http_client: HTTPClient,
    engine: ExtractionEngine,
    *,
    process_attachments: bool = True,
    max_attachments: int | None = None,
    clock: Callable[[], str] = utc_now_iso,
) -> CaptureResult:
    """Fetch one detail page and all selected attachments.

    ``max_attachments`` limits attachments per notice (``None`` or ``0`` means
    no limit). Detail-fetch failures still allow listing-level attachments to
    be processed, which is important for LMC notices whose direct file/image
    URLs are present in the archive table.
    """

    retrieval_timestamp = clock()
    detail_fetched = False
    detail_error: str | None = None
    final_url = stub.notice_url

    detail = NoticeDetail(
        title=stub.title,
        published_date=stub.published_date,
        publisher=stub.publisher,
        author=None,
        text="",
        attachment_urls=list(stub.attachment_urls),
    )

    if not isinstance(stub.notice_url, str) or not stub.notice_url.strip():
        detail_error = "Notice has no URL"
    else:
        try:
            response = http_client.get(stub.notice_url)
            final_url = response.final_url
            parsed = adapter.parse_notice(response.text, response.final_url, stub)
            detail = parsed
            detail_fetched = True
        except Exception as exc:  # noqa: BLE001 - recorded per notice
            detail_error = " ".join(f"{type(exc).__name__}: {exc}".split())
            LOGGER.warning("Detail fetch failed for %s: %s", stub.notice_url, detail_error)

    # Adapters normally merge listing attachments themselves; merge again here
    # so a detail failure still keeps every attachment URL found on the listing.
    attachment_urls = hx.dedupe_preserve_order(
        [*(detail.attachment_urls or []), *(stub.attachment_urls or [])]
    )
    if not process_attachments:
        selected_attachments: list[str] = []
        skipped_limit = 0
    elif max_attachments is not None and max_attachments > 0:
        selected_attachments = attachment_urls[:max_attachments]
        skipped_limit = max(0, len(attachment_urls) - len(selected_attachments))
    else:
        selected_attachments = attachment_urls
        skipped_limit = 0

    outcomes: list[AttachmentOutcome] = []
    attachment_dicts: list[dict[str, Any]] = []
    for attachment_url in selected_attachments:
        try:
            outcome = engine.process_attachment(attachment_url)
        except Exception as exc:  # noqa: BLE001 - defensive engine guard
            error = f"Extraction engine error: {type(exc).__name__}: {exc}"
            outcome = AttachmentOutcome(
                attachment=_fallback_failed_attachment(attachment_url, error),
                download_failed=True,
            )
        outcomes.append(outcome)
        attachment_dicts.append(outcome.attachment)

    detail_title = _clean_optional(detail.title) or _clean_optional(stub.title) or ""
    detail_date = _clean_optional(detail.published_date) or _clean_optional(
        stub.published_date
    )
    detail_publisher = _clean_optional(detail.publisher) or _clean_optional(
        stub.publisher
    )
    detail_author = _clean_optional(detail.author)

    notice = {
        "source_name": adapter.source.name,
        "title": detail_title,
        "published_date": detail_date,
        "publisher": detail_publisher,
        "author": detail_author,
        "notice_url": stub.notice_url,
        "final_url": final_url,
        "retrieval_timestamp": retrieval_timestamp,
        "status": "failed" if detail_error else "success",
        "text": detail.text or "",
        "error": detail_error,
        "attachments": attachment_dicts,
    }
    return CaptureResult(
        notice=notice,
        detail_fetched=detail_fetched,
        detail_error=detail_error,
        attachment_outcomes=outcomes,
        attachment_urls_total=len(attachment_urls),
        attachments_skipped_limit=skipped_limit,
    )
