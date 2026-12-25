from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from core.extraction_engine import (
    ExtractionEngine,
    OCRBackendError,
    TextQualityThresholds,
    assess_embedded_text,
    identify_file_type,
)
from core.http_client import DownloadResult, HTTPRequestError
from tests.helpers import (
    GOOD_EMBEDDED_TEXT,
    UNICODE_EMBEDDED_TEXT,
    UNICODE_OCR_TEXT,
    make_encrypted_pdf_bytes,
    make_image_bytes,
    make_pdf_bytes,
)

NOTICE_KEYS = {
    "source_url",
    "file_type",
    "file_path",
    "file_hash",
    "success",
    "extraction_method",
    "requires_ocr",
    "error",
    "pages",
}
PAGE_KEYS = {
    "page_number",
    "text",
    "ocr_text",
    "ocr_engine",
    "ocr_language",
    "ocr_error",
    "extraction_method",
    "requires_ocr",
    "ocr_reason",
    "readable_word_share",
}


class FakeHTTP:
    def __init__(self, files: dict[str, bytes] | None = None, failing: set[str] | None = None):
        self.files = files or {}
        self.failing = failing or set()
        self.download_calls: list[str] = []

    def download(self, url, destination, *, max_bytes=None, chunk_size=65536):
        self.download_calls.append(url)
        if url in self.failing:
            raise HTTPRequestError(f"HTTP 503 for {url}", url=url, status_code=503)
        data = self.files[url]
        if max_bytes is not None and len(data) > max_bytes:
            raise HTTPRequestError(f"Download from {url} exceeded the {max_bytes}-byte limit", url=url)
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        return DownloadResult(
            url=url,
            final_url=url,
            status_code=200,
            bytes_written=len(data),
            content_type="application/octet-stream",
            elapsed_seconds=0.01,
        )


def make_engine(tmp_path, http, ocr, **kwargs):
    return ExtractionEngine(http, tmp_path, ocr_backend=ocr, **kwargs)


# ---------------------------------------------------------------------------
# Identification and embedded-text assessment
# ---------------------------------------------------------------------------
def test_identify_file_type_uses_magic_bytes():
    assert identify_file_type(b"%PDF-1.7\n") == "pdf"
    assert identify_file_type(b"prefix" + b"%PDF-1.4") == "pdf"
    assert identify_file_type(b"\xff\xd8\xff\xe0jpeg") == "jpeg"
    assert identify_file_type(b"\x89PNG\r\n\x1a\nrest") == "png"
    assert identify_file_type(b"GIF87arest") == "gif"
    assert identify_file_type(b"GIF89arest") == "gif"
    assert identify_file_type(b"RIFF1234WEBPrest") == "webp"
    assert identify_file_type(b"PK\x03\x04docx") == "unknown"
    assert identify_file_type(b"") == "unknown"


def test_assess_embedded_text_thresholds_and_reasons():
    good = assess_embedded_text(GOOD_EMBEDDED_TEXT)
    assert good.requires_ocr is False
    assert good.reason is None
    assert good.readable_word_share == 1.0
    assert good.readable_word_count >= 20

    empty = assess_embedded_text("")
    assert (empty.requires_ocr, empty.reason) == (True, "no_embedded_text")
    assert assess_embedded_text("   \n\t").reason == "no_embedded_text"

    no_words = assess_embedded_text("@@@@ #### $$$$")
    assert (no_words.requires_ocr, no_words.reason) == (True, "no_embedded_words")

    short = assess_embedded_text("Kathmandu Metropolitan City\nNotice")
    assert short.requires_ocr is True
    assert short.reason == "too_few_readable_words"
    assert short.readable_word_count == 4

    mixed_garbage = " ".join(["valid"] * 20 + ["@@@@a"] * 20)
    low_share = assess_embedded_text(mixed_garbage)
    assert low_share.requires_ocr is True
    assert low_share.reason == "low_readable_word_share"
    assert low_share.readable_word_share == pytest.approx(0.5)

    # Configurable thresholds: the same letterhead can pass if explicitly allowed.
    relaxed = assess_embedded_text(
        "Kathmandu Metropolitan City Notice",
        TextQualityThresholds(min_readable_words=3, min_readable_word_share=0.5),
    )
    assert relaxed.requires_ocr is False


# ---------------------------------------------------------------------------
# PDF extraction
# ---------------------------------------------------------------------------
def test_pdf_embedded_text_extracts_each_page_without_ocr(tmp_path, ocr_factory):
    pdf = make_pdf_bytes([{"text": GOOD_EMBEDDED_TEXT}, {"text": GOOD_EMBEDDED_TEXT + " Page two."}])
    url = "https://files.test/embedded.pdf"
    http = FakeHTTP({url: pdf})
    ocr = ocr_factory(outputs="SHOULD NOT BE CALLED")
    engine = make_engine(tmp_path, http, ocr)

    outcome = engine.process_attachment(url)
    attachment = outcome.attachment

    assert set(attachment.keys()) == NOTICE_KEYS
    assert attachment["source_url"] == url
    assert attachment["file_type"] == "pdf"
    assert attachment["file_hash"] == hashlib.sha256(pdf).hexdigest()
    assert attachment["success"] is True
    assert attachment["extraction_method"] == "pdf_embedded_text"
    assert attachment["requires_ocr"] is False
    assert attachment["error"] is None
    assert len(attachment["pages"]) == 2
    assert (tmp_path / attachment["file_path"]).read_bytes() == pdf
    assert outcome.downloaded is True and outcome.processed is True
    assert outcome.extraction_failed is False and outcome.cache_hit is False
    assert ocr.calls == 0

    for index, page in enumerate(attachment["pages"], start=1):
        assert set(page.keys()) == PAGE_KEYS
        assert page["page_number"] == index
        assert "Kathmandu Metropolitan City publishes" in page["text"]
        assert page["ocr_text"] is None
        assert page["ocr_engine"] is None
        assert page["ocr_language"] is None
        assert page["ocr_error"] is None
        assert page["extraction_method"] == "embedded_text"
        assert page["requires_ocr"] is False
        assert page["ocr_reason"] is None
        assert page["readable_word_share"] >= 0.9
    assert "Page two." in attachment["pages"][1]["text"]


def test_scanned_pdf_ocrs_every_page_and_preserves_raw_ocr(tmp_path, ocr_factory):
    scan = make_image_bytes(fmt="PNG")
    pdf = make_pdf_bytes([{"image": scan}, {"image": scan}])
    url = "https://files.test/scanned.pdf"
    http = FakeHTTP({url: pdf})
    ocr = ocr_factory(outputs=["सूचना पहिलो पृष्ठ", "Second page OCR"])
    engine = make_engine(tmp_path, http, ocr)

    attachment = engine.process_attachment(url).attachment

    assert attachment["success"] is True
    assert attachment["extraction_method"] == "pdf_ocr"
    assert attachment["requires_ocr"] is True
    assert attachment["error"] is None
    assert len(attachment["pages"]) == 2
    assert ocr.calls == 2
    assert all(width > 1000 and height > 1000 for width, height in ocr.image_sizes)

    first, second = attachment["pages"]
    assert first["text"] == ""
    assert first["ocr_text"] == "सूचना पहिलो पृष्ठ"
    assert second["ocr_text"] == "Second page OCR"
    for page in attachment["pages"]:
        assert page["ocr_engine"] == "tesseract"
        assert page["ocr_language"] == "ne+eng"
        assert page["ocr_error"] is None
        assert page["extraction_method"] == "ocr"
        assert page["requires_ocr"] is True
        assert page["ocr_reason"] == "no_embedded_text"
        assert page["readable_word_share"] == 0.0


def test_letterhead_only_pdf_triggers_ocr_and_keeps_embedded_and_ocr_separate(
    tmp_path, ocr_factory
):
    scan = make_image_bytes(fmt="PNG")
    letterhead = "Kathmandu Metropolitan City\nNotice"
    pdf = make_pdf_bytes([{"text": letterhead, "image": scan}])
    url = "https://files.test/letterhead-scan.pdf"
    ocr = ocr_factory(outputs=UNICODE_OCR_TEXT)
    engine = make_engine(tmp_path, FakeHTTP({url: pdf}), ocr)

    attachment = engine.process_attachment(url).attachment
    page = attachment["pages"][0]

    assert attachment["extraction_method"] == "pdf_ocr"
    assert attachment["requires_ocr"] is True
    assert ocr.calls == 1
    assert "Kathmandu Metropolitan City" in page["text"]
    assert page["ocr_text"] == UNICODE_OCR_TEXT
    assert page["text"] != page["ocr_text"]
    assert page["extraction_method"] == "ocr"
    assert page["requires_ocr"] is True
    assert page["ocr_reason"] == "too_few_readable_words"
    assert page["readable_word_share"] == 1.0


def test_mixed_pdf_ocrs_only_scanned_pages(tmp_path, ocr_factory):
    scan = make_image_bytes(fmt="JPEG")
    pdf = make_pdf_bytes(
        [
            {"text": GOOD_EMBEDDED_TEXT + " First page."},
            {"image": scan},
            {"text": GOOD_EMBEDDED_TEXT + " Third page."},
        ]
    )
    url = "https://files.test/mixed.pdf"
    ocr = ocr_factory(outputs="Scanned second page")
    engine = make_engine(tmp_path, FakeHTTP({url: pdf}), ocr)

    attachment = engine.process_attachment(url).attachment

    assert attachment["success"] is True
    assert attachment["extraction_method"] == "pdf_mixed"
    assert attachment["requires_ocr"] is True
    assert ocr.calls == 1
    pages = attachment["pages"]
    assert [page["page_number"] for page in pages] == [1, 2, 3]
    assert pages[0]["extraction_method"] == "embedded_text"
    assert pages[0]["requires_ocr"] is False
    assert pages[0]["ocr_text"] is None
    assert pages[0]["ocr_reason"] is None
    assert pages[1]["extraction_method"] == "ocr"
    assert pages[1]["requires_ocr"] is True
    assert pages[1]["text"] == ""
    assert pages[1]["ocr_text"] == "Scanned second page"
    assert pages[1]["ocr_reason"] == "no_embedded_text"
    assert pages[2]["extraction_method"] == "embedded_text"
    assert pages[2]["requires_ocr"] is False
    assert pages[2]["ocr_text"] is None
    assert ocr.image_sizes and len(ocr.image_sizes) == 1


def test_mixed_pdf_records_page_ocr_failure_and_continues(tmp_path, ocr_factory):
    scan = make_image_bytes(fmt="PNG")
    pdf = make_pdf_bytes(
        [{"image": scan}, {"image": scan}, {"text": GOOD_EMBEDDED_TEXT + " Embedded."}]
    )
    url = "https://files.test/partial-failure.pdf"
    ocr = ocr_factory(
        outputs=["Second page recovered"],
        errors=[OCRBackendError("first page OCR exploded"), None],
    )
    engine = make_engine(tmp_path, FakeHTTP({url: pdf}), ocr)

    outcome = engine.process_attachment(url)
    attachment = outcome.attachment

    assert attachment["success"] is True
    assert attachment["error"] is None
    assert attachment["extraction_method"] == "pdf_mixed"
    assert ocr.calls == 2
    first, second, third = attachment["pages"]
    assert first["ocr_text"] is None
    assert "first page OCR exploded" in first["ocr_error"]
    assert first["requires_ocr"] is True
    assert first["text"] == ""
    assert second["ocr_text"] == "Second page recovered"
    assert second["ocr_error"] is None
    assert third["extraction_method"] == "embedded_text"
    assert third["ocr_error"] is None


def test_ocr_unavailable_marks_ocr_pages_but_keeps_embedded_pages(tmp_path, ocr_factory):
    scan = make_image_bytes(fmt="PNG")
    pdf = make_pdf_bytes([{"text": GOOD_EMBEDDED_TEXT + " Embedded."}, {"image": scan}])
    url = "https://files.test/no-ocr.pdf"
    ocr = ocr_factory(available=False)
    engine = make_engine(tmp_path, FakeHTTP({url: pdf}), ocr)

    attachment = engine.process_attachment(url).attachment

    assert attachment["success"] is True
    assert attachment["extraction_method"] == "pdf_mixed"
    assert ocr.calls == 0
    assert attachment["pages"][0]["extraction_method"] == "embedded_text"
    assert attachment["pages"][1]["ocr_text"] is None
    assert "Tesseract OCR unavailable" in attachment["pages"][1]["ocr_error"]


def test_corrupt_and_encrypted_pdf_fail_gracefully(tmp_path, ocr_factory):
    corrupt_url = "https://files.test/corrupt.pdf"
    encrypted_url = "https://files.test/encrypted.pdf"
    http = FakeHTTP(
        {
            corrupt_url: b"%PDF-1.7\nthis is not a real pdf",
            encrypted_url: make_encrypted_pdf_bytes(),
        }
    )
    engine = make_engine(tmp_path, http, ocr_factory())

    corrupt = engine.process_attachment(corrupt_url).attachment
    assert corrupt["success"] is False
    assert corrupt["file_type"] == "pdf"
    assert corrupt["pages"] == []
    assert corrupt["file_hash"] == hashlib.sha256(http.files[corrupt_url]).hexdigest()
    assert "Could not open PDF" in corrupt["error"]
    assert (tmp_path / corrupt["file_path"]).exists()

    encrypted = engine.process_attachment(encrypted_url).attachment
    assert encrypted["success"] is False
    assert encrypted["file_type"] == "pdf"
    assert encrypted["pages"] == []
    assert encrypted["error"] and "password" in encrypted["error"].lower()


def test_embedded_unicode_pdf_preserves_devanagari(tmp_path, ocr_factory, devanagari_font):
    pdf = make_pdf_bytes([{"text": UNICODE_EMBEDDED_TEXT, "fontfile": devanagari_font}])
    url = "https://files.test/unicode.pdf"
    ocr = ocr_factory(outputs="SHOULD NOT RUN")
    engine = make_engine(tmp_path, FakeHTTP({url: pdf}), ocr)

    attachment = engine.process_attachment(url).attachment
    page = attachment["pages"][0]

    assert attachment["success"] is True
    assert attachment["extraction_method"] == "pdf_embedded_text"
    assert attachment["requires_ocr"] is False
    assert ocr.calls == 0
    assert "काठमाडौं" in page["text"]
    assert "महानगरपालिका" in page["text"]
    assert "२०८३" in page["text"]
    assert "\ufffd" not in page["text"]


# ---------------------------------------------------------------------------
# Image extraction
# ---------------------------------------------------------------------------
def test_image_ocr_preserves_mixed_unicode_and_uses_page_schema(tmp_path, ocr_factory):
    png = make_image_bytes(fmt="PNG", text="Notice")
    url = "https://cdn.test/notice.png"
    ocr = ocr_factory(outputs=UNICODE_OCR_TEXT)
    engine = make_engine(tmp_path, FakeHTTP({url: png}), ocr)

    outcome = engine.process_attachment(url)
    attachment = outcome.attachment

    assert set(attachment.keys()) == NOTICE_KEYS
    assert attachment["file_type"] == "png"
    assert attachment["success"] is True
    assert attachment["extraction_method"] == "image_ocr"
    assert attachment["requires_ocr"] is True
    assert attachment["error"] is None
    assert attachment["file_hash"] == hashlib.sha256(png).hexdigest()
    assert attachment["file_path"].startswith("attachments/")
    assert (tmp_path / attachment["file_path"]).read_bytes() == png
    assert len(attachment["pages"]) == 1
    page = attachment["pages"][0]
    assert set(page.keys()) == PAGE_KEYS
    assert page["page_number"] == 1
    assert page["text"] == ""
    assert page["ocr_text"] == UNICODE_OCR_TEXT
    assert "काठमाडौं महानगरपालिका" in page["ocr_text"]
    assert "Rs. 5,000" in page["ocr_text"]
    assert "२०८३" in page["ocr_text"]
    assert page["ocr_engine"] == "tesseract"
    assert page["ocr_language"] == "ne+eng"
    assert page["ocr_error"] is None
    assert page["extraction_method"] == "ocr"
    assert page["requires_ocr"] is True
    assert page["ocr_reason"] == "image_attachment"
    assert page["readable_word_share"] is None
    assert ocr.calls == 1


@pytest.mark.parametrize(
    ("fmt", "mode", "expected_type"),
    [
        ("JPEG", "RGB", "jpeg"),
        ("GIF", "P", "gif"),
        ("WEBP", "RGBA", "webp"),
    ],
)
def test_other_supported_image_formats_are_ocrd(
    tmp_path, ocr_factory, fmt, mode, expected_type
):
    data = make_image_bytes(fmt=fmt, mode=mode, text="Notice")
    url = f"https://cdn.test/notice.{fmt.lower()}"
    ocr = ocr_factory(outputs=f"OCR {expected_type}")
    engine = make_engine(tmp_path, FakeHTTP({url: data}), ocr)

    attachment = engine.process_attachment(url).attachment
    assert attachment["file_type"] == expected_type
    assert attachment["success"] is True
    assert attachment["extraction_method"] == "image_ocr"
    assert attachment["pages"][0]["ocr_text"] == f"OCR {expected_type}"
    assert ocr.calls == 1


def test_image_ocr_failure_and_unavailable_ocr_are_recorded_per_attachment(tmp_path, ocr_factory):
    png = make_image_bytes(fmt="PNG")
    ok_url = "https://cdn.test/failing-ocr.png"
    download_url = "https://cdn.test/image-download.png"
    ocr = ocr_factory(errors=OCRBackendError("synthetic OCR crash"))
    http = FakeHTTP({ok_url: png, download_url: png})
    engine = make_engine(tmp_path, http, ocr)

    failed = engine.process_attachment(ok_url)
    attachment = failed.attachment
    assert failed.extraction_failed is True
    assert attachment["success"] is False
    assert "synthetic OCR crash" in attachment["error"]
    assert attachment["extraction_method"] == "image_ocr"
    assert attachment["requires_ocr"] is True
    assert attachment["pages"][0]["ocr_text"] is None
    assert "synthetic OCR crash" in attachment["pages"][0]["ocr_error"]
    assert attachment["pages"][0]["text"] == ""
    assert (tmp_path / attachment["file_path"]).exists()

    unavailable_engine = make_engine(
        tmp_path / "second", FakeHTTP({download_url: png}), ocr_factory(available=False)
    )
    unavailable = unavailable_engine.process_attachment(download_url)
    attachment = unavailable.attachment
    assert unavailable.extraction_failed is True
    assert attachment["success"] is False
    assert "Tesseract OCR unavailable" in attachment["error"]
    assert "Tesseract OCR unavailable" in attachment["pages"][0]["ocr_error"]


def test_corrupt_image_unsupported_file_and_download_failure(tmp_path, ocr_factory):
    corrupt_png = b"\x89PNG\r\n\x1a\n" + b"not really a png"
    docx = b"PK\x03\x04" + b"docx bytes"
    failing = "https://cdn.test/down.pdf"
    http = FakeHTTP(
        {
            "https://cdn.test/corrupt.png": corrupt_png,
            "https://cdn.test/form.docx": docx,
        },
        failing={failing},
    )
    engine = make_engine(tmp_path, http, ocr_factory())

    corrupt = engine.process_attachment("https://cdn.test/corrupt.png")
    attachment = corrupt.attachment
    assert corrupt.extraction_failed is True
    assert attachment["success"] is False
    assert attachment["file_type"] == "png"
    assert attachment["pages"] == []
    assert "Could not decode image" in attachment["error"]
    assert attachment["file_hash"] == hashlib.sha256(corrupt_png).hexdigest()

    unsupported = engine.process_attachment("https://cdn.test/form.docx")
    attachment = unsupported.attachment
    assert unsupported.extraction_failed is True
    assert attachment["success"] is False
    assert attachment["file_type"] is None
    assert attachment["file_path"] is not None
    assert attachment["pages"] == []
    assert "Unsupported or unrecognized" in attachment["error"]
    assert set(attachment.keys()) == NOTICE_KEYS

    download = engine.process_attachment(failing)
    attachment = download.attachment
    assert download.download_failed is True
    assert download.downloaded is False and download.processed is False
    assert attachment["success"] is False
    assert attachment["file_type"] is None
    assert attachment["file_path"] is None
    assert attachment["file_hash"] is None
    assert attachment["pages"] == []
    assert "HTTP 503" in attachment["error"]
    assert set(attachment.keys()) == NOTICE_KEYS


# ---------------------------------------------------------------------------
# Caching / deduplication
# ---------------------------------------------------------------------------
def test_same_url_and_identical_hash_are_not_downloaded_or_processed_twice(tmp_path, ocr_factory):
    png = make_image_bytes(fmt="PNG", text="Same bytes")
    url_a = "https://cdn.test/a.png"
    url_b = "https://cdn.test/b.png"
    http = FakeHTTP({url_a: png, url_b: png})
    ocr = ocr_factory(outputs="Cached OCR")
    engine = make_engine(tmp_path, http, ocr)

    first = engine.process_attachment(url_a)
    second = engine.process_attachment(url_a)
    third = engine.process_attachment(url_b)
    fourth = engine.process_attachment(url_b)

    assert first.downloaded is True and first.processed is True and first.cache_hit is False
    assert second.cache_hit is True and second.downloaded is False and second.processed is False
    assert third.downloaded is True and third.processed is False and third.cache_hit is False
    assert fourth.cache_hit is True and fourth.downloaded is False
    assert http.download_calls == [url_a, url_b]
    assert ocr.calls == 1
    assert first.attachment["source_url"] == url_a
    assert second.attachment == first.attachment
    assert third.attachment["source_url"] == url_b
    assert third.attachment["file_hash"] == first.attachment["file_hash"]
    assert third.attachment["file_path"] == first.attachment["file_path"]
    assert third.attachment["pages"] == first.attachment["pages"]
    assert fourth.attachment == third.attachment


def test_download_failure_is_cached_by_url(tmp_path, ocr_factory):
    url = "https://cdn.test/missing.pdf"
    http = FakeHTTP(failing={url})
    engine = make_engine(tmp_path, http, ocr_factory())

    first = engine.process_attachment(url)
    second = engine.process_attachment(url)
    assert first.download_failed is True and first.cache_hit is False
    assert second.cache_hit is True and second.download_failed is False
    assert http.download_calls == [url]
    assert second.attachment == first.attachment


def test_invalid_attachment_url_does_not_touch_http(tmp_path, ocr_factory):
    http = FakeHTTP()
    engine = make_engine(tmp_path, http, ocr_factory())
    for invalid in ("not-a-url", "ftp://files.test/a.pdf", "http://[broken"):
        outcome = engine.process_attachment(invalid)
        assert outcome.download_failed is True
        assert outcome.attachment["success"] is False
        assert "Invalid attachment URL" in outcome.attachment["error"]
        assert set(outcome.attachment.keys()) == NOTICE_KEYS
    assert http.download_calls == []
