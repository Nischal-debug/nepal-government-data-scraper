from __future__ import annotations

from core.text_export import (
    build_notice_text,
    collect_notice_text_segments,
    notice_text_filename,
    write_notice_text,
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
            {
                "source_url": "https://gov.test/files/b.png",
                "file_type": "png",
                "file_path": "attachments/def_b.png",
                "file_hash": "b" * 64,
                "success": True,
                "extraction_method": "image_ocr",
                "requires_ocr": True,
                "error": None,
                "pages": [
                    {
                        "page_number": 1,
                        "text": "",
                        "ocr_text": "छवि पाठ",
                        "ocr_engine": "tesseract",
                        "ocr_language": "ne+eng",
                        "ocr_error": None,
                        "extraction_method": "ocr",
                        "requires_ocr": True,
                        "ocr_reason": "image_attachment",
                        "readable_word_share": 0.0,
                    }
                ],
            },
            {
                "source_url": "https://gov.test/files/bad.pdf",
                "file_type": None,
                "file_path": None,
                "file_hash": None,
                "success": False,
                "extraction_method": None,
                "requires_ocr": None,
                "error": "download failed",
                "pages": [],
            },
        ],
    }


def test_build_notice_text_combines_html_pdf_embedded_and_tesseract_ocr():
    notice = make_notice()
    combined, spans = build_notice_text(notice)

    assert combined == (
        "मुख्य सूचना पाठ।\n\n"
        "Embedded page one.\n\n"
        "स्क्यान पृष्ठ दुई\n\n"
        "छवि पाठ"
    )
    assert [span["extraction_method"] for span in spans] == [
        "html_text",
        "pdf_embedded_text",
        "tesseract_ocr",
        "tesseract_ocr",
    ]
    assert [span["page_number"] for span in spans] == [None, 1, 2, 1]
    assert spans[0]["source_url"] == "https://gov.test/notices/first"
    assert spans[1]["source_url"] == "https://gov.test/files/a.pdf"
    assert spans[1]["file_path"] == "attachments/abc_a.pdf"
    assert spans[1]["file_hash"] == "a" * 64
    assert spans[2]["ocr_engine"] == "tesseract"
    assert spans[2]["ocr_language"] == "ne+eng"
    assert spans[3]["source_url"] == "https://gov.test/files/b.png"

    for span in spans:
        assert combined[span["start_char"] : span["end_char"]]
        assert span["char_count"] == span["end_char"] - span["start_char"]


def test_collect_segments_skips_empty_failed_attachments():
    notice = make_notice()
    notice["attachments"] = [notice["attachments"][-1]]
    assert collect_notice_text_segments(notice)[0]["kind"] == "notice_html"
    assert len(collect_notice_text_segments(notice)) == 1


def test_write_notice_text_creates_utf8_txt_and_returns_manifest_entry(tmp_path):
    notice = make_notice()
    entry = write_notice_text(notice, tmp_path, "test_source")

    expected_name = notice_text_filename(notice)
    assert expected_name == notice_text_filename(notice)
    assert expected_name.startswith("notice_") and expected_name.endswith(".txt")
    assert entry["file"] == f"test_source/text/{expected_name}"
    assert entry["notice_url"] == notice["notice_url"]
    assert entry["retrieval_timestamp"] == notice["retrieval_timestamp"]
    assert entry["has_text"] is True
    assert len(entry["segments"]) == 4

    text_path = tmp_path / entry["file"]
    raw = text_path.read_bytes()
    assert raw.decode("utf-8") == build_notice_text(notice)[0]
    assert b"\r\n" not in raw
    assert "स्क्यान पृष्ठ दुई".encode("utf-8") in raw
    assert entry["char_count"] == len(raw.decode("utf-8"))


def test_write_notice_text_writes_empty_file_for_notice_without_text(tmp_path):
    notice = {
        "source_name": "Test Municipality",
        "title": "Empty",
        "notice_url": "https://gov.test/notices/empty",
        "final_url": "https://gov.test/notices/empty",
        "retrieval_timestamp": "2026-12-25T10:00:00Z",
        "status": "failed",
        "text": "",
        "attachments": [],
    }
    entry = write_notice_text(notice, tmp_path, "test_source")
    assert entry["has_text"] is False
    assert entry["segments"] == []
    assert entry["char_count"] == 0
    assert (tmp_path / entry["file"]).read_bytes() == b""


def test_cli_parser_supports_no_text_files_and_write_json_flags():
    import main as scraper_main

    args = scraper_main.build_parser().parse_args(["--no-text-files"])
    assert args.no_text_files is True
    default_args = scraper_main.build_parser().parse_args([])
    assert default_args.no_text_files is False
    assert default_args.write_json is False
    assert scraper_main.build_parser().parse_args(["--write-json"]).write_json is True
