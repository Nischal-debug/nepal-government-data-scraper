from __future__ import annotations

import json

from core.scraped_document_export import (
    build_scraped_document,
    scraped_document_filename,
    write_scraped_document,
    write_scraped_documents_manifest,
)


def make_notice() -> dict:
    return {
        "source_name": "Test Municipality",
        "title": "परीक्षण सूचना",
        "published_date": "७ पुष, २०८३",
        "publisher": None,
        "author": None,
        "notice_url": "https://gov.test/notices/first",
        "final_url": "https://gov.test/notices/first",
        "retrieval_timestamp": "2026-12-25T10:00:00Z",
        "status": "success",
        "text": "मुख्य सूचना पाठ।",
        "error": None,
        "attachments": [
            {
                "source_url": "https://gov.test/files/a.pdf",
                "file_type": "pdf",
                "file_path": "attachments/abc_a.pdf",
                "file_hash": "a" * 64,
                "success": True,
                "extraction_method": "pdf_mixed",
                "requires_ocr": True,
                "error": None,
                "pages": [
                    {
                        "page_number": 1,
                        "text": "Embedded page one.",
                        "ocr_text": None,
                        "ocr_engine": None,
                        "ocr_language": None,
                        "ocr_error": None,
                        "extraction_method": "embedded_text",
                        "requires_ocr": False,
                        "ocr_reason": None,
                        "readable_word_share": 0.95,
                    },
                    {
                        "page_number": 2,
                        "text": "",
                        "ocr_text": "स्क्यान पृष्ठ दुई",
                        "ocr_engine": "tesseract",
                        "ocr_language": "ne+eng",
                        "ocr_error": None,
                        "extraction_method": "ocr",
                        "requires_ocr": True,
                        "ocr_reason": "no_embedded_text",
                        "readable_word_share": 0.0,
                    },
                ],
            },
        ],
    }


def test_build_scraped_document_has_v1_schema_fields():
    notice = make_notice()
    doc = build_scraped_document(notice, "test_source", "Test Source")

    assert doc["schema_version"] == "scraped-document-v1"
    assert doc["extractor_version"] == "gov-scraper-1.0"
    assert doc["language_detected"] == "ne+en"
    assert doc["extraction_status"] == "ready"
    assert doc["document_text"] == "मुख्य सूचना पाठ।\n\nEmbedded page one.\n\nस्क्यान पृष्ठ दुई"
    assert doc["text_sha256"] == doc["source"]["content_sha256"]
    assert doc["source"]["document_title"] == "परीक्षण सूचना"
    assert doc["source"]["source_page_url"] == "https://gov.test/notices/first"
    assert doc["source"]["direct_document_url"] == "https://gov.test/notices/first"
    assert doc["source"]["publication_date_raw"] == "७ पुष, २०८३"
    assert doc["source"]["file_type"] == "mixed"
    assert doc["source"]["authority_id"] is None
    assert doc["source"]["archive_storage_key"] is None
    assert len(doc["assets"]) == 1
    assert doc["assets"][0]["source_url"] == "https://gov.test/files/a.pdf"
    assert doc["assets"][0]["sha256"] == "a" * 64
    assert doc["assets"][0]["page_count"] == 2
    assert doc["assets"][0]["status"] == "fetched"
    assert "document_id" in doc
    assert "document_version_id" in doc


def test_build_scraped_document_failed_status():
    notice = make_notice()
    notice["status"] = "failed"
    notice["text"] = ""
    notice["attachments"] = []
    doc = build_scraped_document(notice, "test_source", "Test Source")
    assert doc["extraction_status"] == "failed"
    assert "INSUFFICIENT_SUBSTANTIVE_TEXT" in doc["quality_flags"]


def test_build_scraped_document_no_devanagari_is_unknown_language():
    notice = make_notice()
    notice["text"] = "English only notice."
    notice["attachments"] = []
    doc = build_scraped_document(notice, "test_source", "Test Source")
    assert doc["language_detected"] == "unknown"


def test_scraped_document_filename_is_stable_and_safe():
    notice = make_notice()
    name1 = scraped_document_filename(notice)
    name2 = scraped_document_filename(notice)
    assert name1 == name2
    assert name1.startswith("doc_") and name1.endswith(".json")


def test_write_scraped_document_creates_json_and_manifest_entry(tmp_path):
    notice = make_notice()
    entry = write_scraped_document(notice, tmp_path, "test_source", "Test Source")

    assert entry["file"] == f"test_source/scraped_documents/{scraped_document_filename(notice)}"
    assert entry["document_id"]
    assert entry["source_page_url"] == notice["notice_url"]
    assert entry["extraction_status"] == "ready"
    assert entry["language_detected"] == "ne+en"
    assert entry["asset_count"] == 1

    doc_path = tmp_path / entry["file"]
    raw = doc_path.read_bytes()
    assert b"\r\n" not in raw
    doc = json.loads(raw.decode("utf-8"))
    assert doc["schema_version"] == "scraped-document-v1"


def test_write_scraped_documents_manifest(tmp_path):
    notice = make_notice()
    entry1 = write_scraped_document(notice, tmp_path, "test_source", "Test Source")
    entry2 = write_scraped_document(notice, tmp_path, "test_source", "Test Source")

    manifest_path = tmp_path / "test_source" / "scraped_documents_manifest.json"
    write_scraped_documents_manifest(
        manifest_path,
        source_key="test_source",
        source_name="Test Source",
        entries=[entry1, entry2],
        generated_at="2026-12-25T10:00:00Z",
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["source_key"] == "test_source"
    assert manifest["schema_version"] == "scraped-document-v1"
    assert len(manifest["documents"]) == 2


def test_cli_parser_supports_scraped_doc_flag():
    import main as scraper_main

    args = scraper_main.build_parser().parse_args(["--scraped-doc"])
    assert args.scraped_doc is True
    default_args = scraper_main.build_parser().parse_args([])
    assert default_args.scraped_doc is False
