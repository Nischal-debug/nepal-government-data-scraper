from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import main as scraper_main
from adapters import ListingPage, NoticeDetail, NoticeStub
from core import extraction_engine
from core.extraction_engine import ExtractionEngine, OCRBackendError
from core.http_client import HTTPRequestError, HTTPResult
from tests.helpers import (
    GOOD_EMBEDDED_TEXT,
    UNICODE_OCR_TEXT,
    FakeOCR,
    make_image_bytes,
    make_pdf_bytes,
)

NOTICE_KEYS = [
    "source_name",
    "title",
    "published_date",
    "publisher",
    "author",
    "notice_url",
    "final_url",
    "retrieval_timestamp",
    "status",
    "text",
    "error",
    "attachments",
]
ATTACHMENT_KEYS = [
    "source_url",
    "file_type",
    "file_path",
    "file_hash",
    "success",
    "extraction_method",
    "requires_ocr",
    "error",
    "pages",
]
PAGE_KEYS = [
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
]


class FakeHTTP:
    def __init__(self, files: dict[str, bytes] | None = None, failing: set[str] | None = None):
        self.files = files or {}
        self.failing = failing or set()
        self.download_calls: list[str] = []

    def download(self, url, destination, *, max_bytes=None, chunk_size=65536):
        self.download_calls.append(url)
        if url in self.failing:
            raise HTTPRequestError("synthetic download failure", url=url)
        data = self.files[url]
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        from core.http_client import DownloadResult

        return DownloadResult(
            url=url,
            final_url=url,
            status_code=200,
            bytes_written=len(data),
            content_type="application/octet-stream",
            elapsed_seconds=0.01,
        )


class FakeAdapter:
    def __init__(self, source, detail_html: str | None = None, *, error: BaseException | None = None):
        self.source = source
        self.detail_html = detail_html or ""
        self.error = error
        self.parse_calls = 0

    def discover_notices(self, page=1):
        raise NotImplementedError

    def parse_notice(self, html, url, stub):
        self.parse_calls += 1
        if self.error is not None:
            raise self.error
        return NoticeDetail(
            title="Parsed Title",
            published_date="2026-12-23T20:29:00",
            publisher="Parsed Publisher",
            author="Parsed Author",
            text="शीर्षक\nBody text with Unicode २०८३.",
            attachment_urls=list(stub.attachment_urls),
        )


def test_capture_notice_success_has_exact_schema_and_timestamp(tmp_path, ocr_factory):
    from capture_notice import capture_notice
    from config.sources import KMC

    png = make_image_bytes(fmt="PNG")
    pdf = make_pdf_bytes([{"text": GOOD_EMBEDDED_TEXT}])
    url_img = "https://files.test/notice.png"
    url_pdf = "https://files.test/notice.pdf"
    http = FakeHTTP({url_img: png, url_pdf: pdf})
    engine = ExtractionEngine(http, tmp_path, ocr_backend=ocr_factory(outputs="Image OCR"))
    adapter = FakeAdapter(KMC)

    stub = NoticeStub(
        notice_url="https://kathmandu.gov.np/en/notices/test",
        title="Stub Title",
        published_date="2026-12-22",
        publisher="Stub Publisher",
        attachment_urls=[url_pdf, url_img],
    )

    class FakeDetailHTTP:
        def get(self, url):
            return HTTPResult(
                url=url,
                final_url=url + "?final=1",
                status_code=200,
                content=b"<html></html>",
                content_type="text/html",
                elapsed_seconds=0.01,
            )

    result = capture_notice(
        adapter,
        stub,
        FakeDetailHTTP(),
        engine,
        clock=lambda: "2026-12-25T10:00:00Z",
    )
    notice = result.notice

    assert list(notice.keys()) == NOTICE_KEYS
    assert notice["source_name"] == KMC.name
    assert notice["title"] == "Parsed Title"
    assert notice["published_date"] == "2026-12-23T20:29:00"
    assert notice["publisher"] == "Parsed Publisher"
    assert notice["author"] == "Parsed Author"
    assert notice["notice_url"] == stub.notice_url
    assert notice["final_url"] == stub.notice_url + "?final=1"
    assert notice["retrieval_timestamp"] == "2026-12-25T10:00:00Z"
    assert notice["status"] == "success"
    assert "Body text with Unicode २०८३." in notice["text"]
    assert notice["error"] is None
    assert len(notice["attachments"]) == 2
    assert result.detail_fetched is True
    assert result.detail_error is None
    for attachment in notice["attachments"]:
        assert list(attachment.keys()) == ATTACHMENT_KEYS
        assert attachment["success"] is True
        for page in attachment["pages"]:
            assert list(page.keys()) == PAGE_KEYS


def test_capture_notice_detail_failure_still_processes_listing_attachments(tmp_path, ocr_factory):
    from capture_notice import capture_notice
    from config.sources import LMC

    png = make_image_bytes(fmt="PNG")
    url = "https://lmc.gov.np/wp-content/uploads/notice.png"
    engine = ExtractionEngine(
        FakeHTTP({url: png}), tmp_path, ocr_backend=ocr_factory(outputs="Stub attachment OCR")
    )
    adapter = FakeAdapter(LMC)

    class FailingHTTP:
        def get(self, url):
            raise HTTPRequestError("HTTP 503 for detail page", url=url, status_code=503)

    stub = NoticeStub(
        notice_url="https://lmc.gov.np/en/failed-detail/",
        title="ललितपुर सूचना",
        published_date="2026-12-22",
        publisher=None,
        attachment_urls=[url],
    )
    result = capture_notice(adapter, stub, FailingHTTP(), engine)
    notice = result.notice

    assert list(notice.keys()) == NOTICE_KEYS
    assert notice["status"] == "failed"
    assert "HTTP 503" in notice["error"]
    assert notice["title"] == "ललितपुर सूचना"
    assert notice["published_date"] == "2026-12-22"
    assert notice["publisher"] is None
    assert notice["author"] is None
    assert notice["text"] == ""
    assert notice["final_url"] == stub.notice_url
    assert len(notice["attachments"]) == 1
    assert notice["attachments"][0]["success"] is True
    assert notice["attachments"][0]["pages"][0]["ocr_text"] == "Stub attachment OCR"
    assert result.detail_fetched is False
    assert result.detail_error is not None


def test_capture_notice_parse_failure_is_graceful(tmp_path, ocr_factory):
    from capture_notice import capture_notice
    from config.sources import LMC

    engine = ExtractionEngine(FakeHTTP(), tmp_path, ocr_backend=ocr_factory())
    adapter = FakeAdapter(LMC, error=ValueError("bad HTML structure"))

    class OkHTTP:
        def get(self, url):
            return HTTPResult(url, url, 200, b"<html></html>", "text/html", 0.01)

    stub = NoticeStub(notice_url="https://lmc.gov.np/en/broken/", title="Broken")
    result = capture_notice(adapter, stub, OkHTTP(), engine)
    assert result.notice["status"] == "failed"
    assert "bad HTML structure" in result.notice["error"]
    assert result.notice["title"] == "Broken"


def test_capture_notice_limits_attachments_and_skips_when_disabled(tmp_path, ocr_factory):
    from capture_notice import capture_notice
    from config.sources import LMC

    png = make_image_bytes(fmt="PNG")
    urls = [f"https://files.test/{index}.png" for index in range(3)]
    http = FakeHTTP({url: png for url in urls})
    engine = ExtractionEngine(http, tmp_path, ocr_backend=ocr_factory(outputs="OCR"))
    adapter = FakeAdapter(LMC)

    class OkHTTP:
        def get(self, url):
            return HTTPResult(url, url, 200, b"<html></html>", "text/html", 0.01)

    stub = NoticeStub(notice_url="https://lmc.gov.np/en/x/", title="X", attachment_urls=urls)
    limited = capture_notice(adapter, stub, OkHTTP(), engine, max_attachments=1)
    assert len(limited.notice["attachments"]) == 1
    assert limited.attachment_urls_total == 3
    assert limited.attachments_skipped_limit == 2

    disabled = capture_notice(adapter, stub, OkHTTP(), engine, process_attachments=False)
    assert disabled.notice["attachments"] == []
    assert disabled.attachment_urls_total == 3
    assert disabled.attachments_skipped_limit == 0


def test_write_json_is_utf8_non_escaped_and_atomic(tmp_path):
    from main import _write_json

    path = tmp_path / "nested" / "page_001.json"
    data = [{"title": "काठमाडौं सूचना", "text": "नेपाल २०८३ / Rs. 5000", "missing": None}]
    _write_json(path, data)
    raw = path.read_bytes()
    assert "काठमाडौं".encode("utf-8") in raw
    assert b"\\u0915" not in raw
    assert "काठमाडौं".encode("utf-8") in raw  # UTF-8, not escaped ASCII
    assert json.loads(raw.decode("utf-8")) == data
    assert not list(path.parent.glob(".*.tmp"))


# ---------------------------------------------------------------------------
# End-to-end main() with synthetic website, HTTP layer and OCR backend
# ---------------------------------------------------------------------------
KMC_LISTING_HTML = """
<html><body>
  <div class="marquee-track"><a href="/en/notices/test-notice"><h2>Ticker duplicate</h2></a></div>
  <div class="group relative flex">
    <a href="/en/notices/test-notice"><h2>परीक्षण सूचना</h2></a>
    <span>23 Dec 2026</span>
    <a data-badge-link="true">Social Development Department</a>
  </div>
  <div class="group relative flex">
    <a href="/en/notices/second-notice"><h2>Second Notice</h2></a>
    <span>22 Dec 2026</span>
    <a data-badge-link="true">Health Department</a>
  </div>
  <div class="group relative flex">
    <a href="/en/notices/third-notice"><h2>Third Notice</h2></a>
    <span>21 Dec 2026</span>
    <a data-badge-link="true">Education Department</a>
  </div>
  <script>self.__next_f.push([1,"{\\"currentPage\\":1,\\"totalPages\\":2}"])</script>
</body></html>
"""


def kmc_detail_html(number: int) -> str:
    return f"""
    <html><body><article>
      <header>
        <h1>परीक्षण सूचना {number}</h1>
        <span>Published : 23 December 2026, 08:29 PM</span>
        <span>Published by : Super Admin</span>
      </header>
      <div aria-label="Notice content" class="prose">
        <p>काठमाडौं महानगरपालिका सूचना number {number}. Notice body text.</p>
      </div>
      <div aria-label="Attachments">
        <a href="https://files.test/pdf-{number}.pdf">PDF</a>
        <a href="https://files.test/image-{number}.png">IMAGE</a>
      </div>
    </article></body></html>
    """


class EndToEndHTTPClient:
    """Stands in for core.http_client.HTTPClient inside main.run_collection."""

    instances: list["EndToEndHTTPClient"] = []
    downloads: list[str] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.get_calls: list[str] = []
        self.files = EndToEndHTTPClient.files
        EndToEndHTTPClient.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url):
        self.get_calls.append(url)
        if url in EndToEndHTTPClient.failing_urls:
            raise HTTPRequestError(f"HTTP 503 for {url}", url=url, status_code=503)
        if url == "https://kathmandu.gov.np/en/notices":
            content = KMC_LISTING_HTML.encode("utf-8")
        elif url == "https://kathmandu.gov.np/en/notices/test-notice":
            content = kmc_detail_html(1).encode("utf-8")
        elif url == "https://kathmandu.gov.np/en/notices/second-notice":
            content = kmc_detail_html(2).encode("utf-8")
        elif url == "https://kathmandu.gov.np/en/notices/third-notice":
            content = kmc_detail_html(3).encode("utf-8")
        else:
            raise HTTPRequestError(f"HTTP 404 for {url}", url=url, status_code=404)
        return HTTPResult(
            url=url,
            final_url=url,
            status_code=200,
            content=content,
            content_type="text/html; charset=utf-8",
            elapsed_seconds=0.01,
        )

    def download(self, url, destination, *, max_bytes=None, chunk_size=65536):
        EndToEndHTTPClient.downloads.append(url)
        if url in EndToEndHTTPClient.failing_downloads:
            raise HTTPRequestError(f"download failed: {url}", url=url)
        data = self.files[url]
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        from core.http_client import DownloadResult

        return DownloadResult(
            url=url,
            final_url=url,
            status_code=200,
            bytes_written=len(data),
            content_type="application/octet-stream",
            elapsed_seconds=0.01,
        )


def test_end_to_end_collection_via_main(tmp_path, monkeypatch):
    pdf_embedded = make_pdf_bytes([{"text": GOOD_EMBEDDED_TEXT}])
    pdf_scanned = make_pdf_bytes([{"image": make_image_bytes(fmt="PNG")}])
    png = make_image_bytes(fmt="PNG", text="Notice")
    # Third notice has a failing attachment download; the notice should still
    # succeed and the other attachments should continue processing.
    missing_url = "https://files.test/image-3.png"

    EndToEndHTTPClient.instances = []
    EndToEndHTTPClient.downloads = []
    EndToEndHTTPClient.files = {
        "https://files.test/pdf-1.pdf": pdf_embedded,
        "https://files.test/image-1.png": png,
        "https://files.test/pdf-2.pdf": pdf_scanned,
        "https://files.test/image-2.png": png,
        "https://files.test/pdf-3.pdf": pdf_scanned,
    }
    EndToEndHTTPClient.failing_urls = {"https://kathmandu.gov.np/en/notices/second-notice"}
    EndToEndHTTPClient.failing_downloads = {missing_url}

    monkeypatch.setattr(scraper_main, "HTTPClient", EndToEndHTTPClient)

    ocr_calls = {"count": 0}

    class EndToEndOCR(FakeOCR):
        def __init__(self, *args, **kwargs):
            super().__init__(language=kwargs.get("language", "ne+eng"), outputs=UNICODE_OCR_TEXT)

        def image_to_text(self, image):
            ocr_calls["count"] += 1
            return super().image_to_text(image)

    monkeypatch.setattr(extraction_engine, "TesseractOCR", EndToEndOCR)

    exit_code = scraper_main.main(
        [
            "--source",
            "kmc",
            "--output-dir",
            str(tmp_path),
            "--max-pages",
            "1",
            "--max-notices",
            "3",
            "--delay",
            "0",
            "--retries",
            "0",
            "--write-json",
        ]
    )
    assert exit_code == 0

    page_path = tmp_path / "kmc" / "page_001.json"
    summary_path = tmp_path / "run_summary.json"
    assert page_path.is_file() and summary_path.is_file()
    notices = json.loads(page_path.read_text(encoding="utf-8"))
    summary = json.loads(summary_path.read_text(encoding="utf-8"))

    assert len(notices) == 3
    assert [notice["title"] for notice in notices] == [
        "परीक्षण सूचना 1",
        "Second Notice",
        "परीक्षण सूचना 3",
    ]
    # Second detail fetch failed -> listing metadata and attachments still kept.
    second = notices[1]
    assert second["status"] == "failed"
    assert "HTTP 503" in second["error"]
    assert second["title"] == "Second Notice"
    assert second["publisher"] == "Health Department"
    assert second["text"] == ""
    # KMC attachments live on the detail page, so none can be discovered here.
    assert second["attachments"] == []
    third = notices[2]
    assert third["status"] == "success"
    assert third["attachments"][0]["success"] is True
    assert third["attachments"][1]["success"] is False
    assert "download failed" in third["attachments"][1]["error"]
    for notice in notices:
        assert list(notice.keys()) == NOTICE_KEYS
        assert notice["retrieval_timestamp"].endswith("Z")
        for attachment in notice["attachments"]:
            assert list(attachment.keys()) == ATTACHMENT_KEYS
            for page in attachment["pages"]:
                assert list(page.keys()) == PAGE_KEYS

    # First PDF has enough readable text (no OCR); the image and the scanned
    # PDF on notice 3 do OCR. OCR text is preserved verbatim.
    first = notices[0]
    assert first["attachments"][0]["extraction_method"] == "pdf_embedded_text"
    assert first["attachments"][0]["requires_ocr"] is False
    assert first["attachments"][1]["extraction_method"] == "image_ocr"
    assert first["attachments"][1]["pages"][0]["ocr_text"] == UNICODE_OCR_TEXT
    assert third["attachments"][0]["extraction_method"] == "pdf_ocr"
    assert third["attachments"][0]["pages"][0]["ocr_text"] == UNICODE_OCR_TEXT
    assert ocr_calls["count"] == 2  # one image + one scanned PDF page

    totals = summary["totals"]
    assert totals["listing_pages_fetched"] == 1
    assert totals["notices_discovered"] == 3
    assert totals["notices_selected"] == 3
    assert totals["notices_processed"] == 3
    assert totals["notices_succeeded"] == 2
    assert totals["notices_failed"] == 1
    assert totals["attachments_referenced"] == 4
    assert totals["attachments_downloaded"] == 3
    assert totals["attachments_fetch_failed"] == 1
    assert totals["attachments_processed"] == 3
    assert totals["attachments_extraction_failed"] == 0
    assert totals["attachment_pages_ocr"] == 2
    assert totals["attachment_pages_embedded_text"] == 1
    assert totals["attachment_pages_ocr_failed"] == 0
    assert summary["ocr_verification"]["available"] is True
    assert summary["ocr_verification"]["required_languages"] == ["ne", "eng"]

    # Files are referenced by relative path and exist inside the output dir.
    for notice in notices:
        for attachment in notice["attachments"]:
            if attachment["file_path"]:
                assert not Path(attachment["file_path"]).is_absolute()
                assert (tmp_path / attachment["file_path"]).is_file()

    # One plain .txt per notice plus a source text manifest, written in UTF-8
    # with no correction/rewriting of the extracted content.
    source_summary = summary["sources"][0]
    assert len(source_summary["text_files"]) == 3
    manifest_path = tmp_path / source_summary["text_manifest"]
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["source_key"] == "kmc"
    assert len(manifest["notices"]) == 3
    entries_by_url = {entry["notice_url"]: entry for entry in manifest["notices"]}
    for notice in notices:
        entry = entries_by_url[notice["notice_url"]]
        text_path = tmp_path / entry["file"]
        assert text_path.is_file()
        assert entry["file"].startswith("kmc/text/notice_")
        raw = text_path.read_bytes()
        assert b"\r\n" not in raw
        combined = raw.decode("utf-8")
        assert entry["char_count"] == len(combined)
        for segment in entry["segments"]:
            assert combined[segment["start_char"] : segment["end_char"]]

    first_entry = entries_by_url["https://kathmandu.gov.np/en/notices/test-notice"]
    first_text = (tmp_path / first_entry["file"]).read_text(encoding="utf-8")
    assert "number 1. Notice body text." in first_text
    assert UNICODE_OCR_TEXT in first_text
    assert {segment["extraction_method"] for segment in first_entry["segments"]} == {
        "html_text",
        "pdf_embedded_text",
        "tesseract_ocr",
    }
    second_entry = entries_by_url["https://kathmandu.gov.np/en/notices/second-notice"]
    assert second_entry["has_text"] is False
    assert (tmp_path / second_entry["file"]).read_bytes() == b""
    third_entry = entries_by_url["https://kathmandu.gov.np/en/notices/third-notice"]
    assert UNICODE_OCR_TEXT in (tmp_path / third_entry["file"]).read_text(
        encoding="utf-8"
    )
    assert summary["settings"]["text_files_enabled"] is True
    assert EndToEndHTTPClient.downloads == [
        "https://files.test/pdf-1.pdf",
        "https://files.test/image-1.png",
        "https://files.test/pdf-3.pdf",
        "https://files.test/image-3.png",
    ]


def test_default_text_only_output_has_no_json_or_saved_attachments(tmp_path, monkeypatch):
    EndToEndHTTPClient.instances = []
    EndToEndHTTPClient.downloads = []
    EndToEndHTTPClient.files = {
        "https://files.test/pdf-1.pdf": make_pdf_bytes(
            [{"text": GOOD_EMBEDDED_TEXT}]
        ),
        "https://files.test/image-1.png": make_image_bytes(fmt="PNG", text="Notice"),
    }
    EndToEndHTTPClient.failing_urls = set()
    EndToEndHTTPClient.failing_downloads = set()
    monkeypatch.setattr(scraper_main, "HTTPClient", EndToEndHTTPClient)

    class TxtOnlyOCR(FakeOCR):
        def __init__(self, *args, **kwargs):
            kwargs.pop("language", None)
            kwargs.pop("outputs", None)
            super().__init__(
                *args,
                language="ne+eng",
                outputs=UNICODE_OCR_TEXT,
                **kwargs,
            )

    monkeypatch.setattr(extraction_engine, "TesseractOCR", TxtOnlyOCR)

    exit_code = scraper_main.main(
        [
            "--source",
            "kmc",
            "--output-dir",
            str(tmp_path),
            "--max-pages",
            "1",
            "--max-notices",
            "1",
            "--delay",
            "0",
            "--retries",
            "0",
        ]
    )
    assert exit_code == 0

    # Default mode: only .txt files remain; no page JSON, run_summary.json,
    # text_manifest.json, or downloaded attachment files.
    assert list(tmp_path.rglob("*.json")) == []
    assert not (tmp_path / "attachments").exists()
    assert not (tmp_path / "run_summary.json").exists()

    text_files = list((tmp_path / "kmc" / "text").glob("*.txt"))
    assert len(text_files) == 1
    text = text_files[0].read_text(encoding="utf-8")
    assert "number 1. Notice body text." in text
    assert "Kathmandu Metropolitan City publishes this public notice" in text
    assert UNICODE_OCR_TEXT in text

    manifest_path = tmp_path / "kmc" / "text_manifest.txt"
    assert manifest_path.is_file()
    manifest = manifest_path.read_text(encoding="utf-8")
    assert "source_key\tkmc" in manifest
    assert "https://kathmandu.gov.np/en/notices/test-notice" in manifest
    assert "html_text" in manifest
    assert "pdf_embedded_text" in manifest
    assert "tesseract_ocr" in manifest
    assert "https://files.test/image-1.png" in manifest
    assert EndToEndHTTPClient.downloads == [
        "https://files.test/pdf-1.pdf",
        "https://files.test/image-1.png",
    ]


def test_end_to_end_source_listing_failure_continues(tmp_path, monkeypatch):
    EndToEndHTTPClient.instances = []
    EndToEndHTTPClient.downloads = []
    EndToEndHTTPClient.files = {}
    EndToEndHTTPClient.failing_urls = {"https://kathmandu.gov.np/en/notices"}
    EndToEndHTTPClient.failing_downloads = set()
    # Listing discovery uses no attachments, so the default FakeOCR handles any
    # engine construction path without real Tesseract calls.
    monkeypatch.setattr(scraper_main, "HTTPClient", EndToEndHTTPClient)
    monkeypatch.setattr(extraction_engine, "TesseractOCR", FakeOCR)

    exit_code = scraper_main.main(
        [
            "--source",
            "kmc",
            "--output-dir",
            str(tmp_path),
            "--max-notices",
            "1",
            "--delay",
            "0",
            "--retries",
            "0",
            "--write-json",
        ]
    )
    assert exit_code == 0
    summary = json.loads((tmp_path / "run_summary.json").read_text(encoding="utf-8"))
    assert summary["totals"]["listing_pages_failed"] == 1
    assert summary["totals"]["notices_processed"] == 0
    assert summary["sources"][0]["files"] == []
    assert summary["sources"][0]["errors"]
    assert summary["errors"]
    assert "HTTP 503" in summary["errors"][0]


def test_list_sources_cli(capsys):
    assert scraper_main.main(["--list-sources"]) == 0
    output = capsys.readouterr().out
    assert "kmc\tKathmandu Metropolitan City" in output
    assert "lmc\tLalitpur Metropolitan City" in output
