"""Write one plain UTF-8 ``.txt`` file per notice.

The text file contains only the original extracted text, in reading order:

1. the notice HTML text (when present),
2. for each attachment, each PDF page's embedded text and/or Tesseract OCR
   text.

Nothing is translated, summarized, corrected, or generated. A separate
``text_manifest.json`` per source records how the concatenated text maps back
to the notice URL, attachment, page number, extraction method, and retrieval
timestamp.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

TEXT_SEGMENT_SEPARATOR = "\n\n"


def _clean_optional(value: Any) -> Any:
    return value if value is not None else None


def collect_notice_text_segments(notice: dict[str, Any]) -> list[dict[str, Any]]:
    """Return provenance-tagged text segments for one notice in reading order."""

    segments: list[dict[str, Any]] = []

    notice_text = notice.get("text") or ""
    if notice_text:
        segments.append(
            {
                "kind": "notice_html",
                "source_url": notice.get("final_url") or notice.get("notice_url") or "",
                "requested_url": notice.get("notice_url") or "",
                "file_path": None,
                "file_hash": None,
                "file_type": "text/html",
                "page_number": None,
                "extraction_method": "html_text",
                "ocr_engine": None,
                "ocr_language": None,
                "ocr_error": None,
                "text": str(notice_text),
            }
        )

    for attachment in notice.get("attachments") or []:
        attachment_url = attachment.get("source_url") or ""
        file_path = attachment.get("file_path")
        file_hash = attachment.get("file_hash")
        file_type = attachment.get("file_type")
        for page in attachment.get("pages") or []:
            page_number = page.get("page_number")

            embedded_text = page.get("text") or ""
            if embedded_text:
                segments.append(
                    {
                        "kind": "attachment_page",
                        "source_url": attachment_url,
                        "requested_url": attachment_url,
                        "file_path": file_path,
                        "file_hash": file_hash,
                        "file_type": file_type,
                        "page_number": page_number,
                        "extraction_method": "pdf_embedded_text",
                        "ocr_engine": None,
                        "ocr_language": None,
                        "ocr_error": None,
                        "text": str(embedded_text),
                    }
                )

            ocr_text = page.get("ocr_text") or ""
            if ocr_text:
                segments.append(
                    {
                        "kind": "attachment_page",
                        "source_url": attachment_url,
                        "requested_url": attachment_url,
                        "file_path": file_path,
                        "file_hash": file_hash,
                        "file_type": file_type,
                        "page_number": page_number,
                        "extraction_method": "tesseract_ocr",
                        "ocr_engine": page.get("ocr_engine") or "tesseract",
                        "ocr_language": page.get("ocr_language"),
                        "ocr_error": page.get("ocr_error"),
                        "text": str(ocr_text),
                    }
                )

    return segments


def build_notice_text(
    notice: dict[str, Any],
) -> tuple[str, list[dict[str, Any]]]:
    """Build combined plain text and provenance spans for one notice.

    ``segments`` excludes the raw text itself but includes exact
    ``start_char``/``end_char`` offsets into the returned combined string.
    """

    segments = collect_notice_text_segments(notice)
    parts: list[str] = []
    spans: list[dict[str, Any]] = []
    cursor = 0

    for index, segment in enumerate(segments):
        if parts:
            parts.append(TEXT_SEGMENT_SEPARATOR)
            cursor += len(TEXT_SEGMENT_SEPARATOR)
        text = segment["text"]
        start = cursor
        parts.append(text)
        cursor += len(text)
        span = {key: value for key, value in segment.items() if key != "text"}
        span["segment_index"] = index
        span["start_char"] = start
        span["end_char"] = cursor
        span["char_count"] = len(text)
        spans.append(span)

    return "".join(parts), spans


def notice_text_filename(notice: dict[str, Any]) -> str:
    """Return a stable, filesystem-safe filename for a notice's text file."""

    url = str(notice.get("notice_url") or "")
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    return f"notice_{digest}.txt"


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


def _tsv_value(value: Any) -> str:
    if value is None:
        return ""
    return (
        str(value)
        .replace("\t", " ")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def write_text_manifest_txt(
    path: Path,
    *,
    source_key: str,
    source_name: str,
    entries: list[dict[str, Any]],
    generated_at: str,
) -> None:
    """Write a plain-text TSV provenance manifest (no JSON)."""

    columns = [
        "file",
        "notice_url",
        "final_url",
        "title",
        "published_date",
        "retrieval_timestamp",
        "status",
        "segment_index",
        "kind",
        "source_url",
        "file_hash",
        "page_number",
        "extraction_method",
        "ocr_engine",
        "ocr_language",
        "ocr_error",
        "start_char",
        "end_char",
    ]
    lines = [
        f"source_key\t{_tsv_value(source_key)}",
        f"source_name\t{_tsv_value(source_name)}",
        f"generated_at\t{_tsv_value(generated_at)}",
        "",
        "\t".join(columns),
    ]
    for entry in entries:
        base = [
            entry.get("file"),
            entry.get("notice_url"),
            entry.get("final_url"),
            entry.get("title"),
            entry.get("published_date"),
            entry.get("retrieval_timestamp"),
            entry.get("status"),
        ]
        segments = entry.get("segments") or []
        if not segments:
            row = base + [""] * (len(columns) - len(base))
            lines.append("\t".join(_tsv_value(value) for value in row))
            continue
        for segment in segments:
            row = base + [
                segment.get("segment_index"),
                segment.get("kind"),
                segment.get("source_url"),
                segment.get("file_hash"),
                segment.get("page_number"),
                segment.get("extraction_method"),
                segment.get("ocr_engine"),
                segment.get("ocr_language"),
                segment.get("ocr_error"),
                segment.get("start_char"),
                segment.get("end_char"),
            ]
            lines.append("\t".join(_tsv_value(value) for value in row))
    _write_text_atomic(Path(path), "\n".join(lines) + "\n")


def write_notice_text(
    notice: dict[str, Any],
    output_dir: Path,
    source_key: str,
) -> dict[str, Any]:
    """Write ``<output_dir>/<source_key>/text/notice_<hash>.txt``.

    Returns the manifest entry for the notice, including the relative text file
    path and exact segment offsets/provenance.
    """

    output_dir = Path(output_dir)
    combined_text, spans = build_notice_text(notice)
    filename = notice_text_filename(notice)
    text_path = output_dir / source_key / "text" / filename
    _write_text_atomic(text_path, combined_text)

    return {
        "file": text_path.relative_to(output_dir).as_posix(),
        "source_name": _clean_optional(notice.get("source_name")),
        "title": _clean_optional(notice.get("title")),
        "published_date": _clean_optional(notice.get("published_date")),
        "notice_url": notice.get("notice_url"),
        "final_url": notice.get("final_url"),
        "retrieval_timestamp": notice.get("retrieval_timestamp"),
        "status": notice.get("status"),
        "char_count": len(combined_text),
        "has_text": bool(combined_text),
        "segments": spans,
    }
