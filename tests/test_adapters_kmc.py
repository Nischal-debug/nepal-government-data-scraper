from __future__ import annotations

from adapters import NoticeStub
from adapters.kmc import KMCAdapter
from config.sources import KMC
from core.http_client import HTTPResult

KMC_LISTING = r"""
<html><body>
  <div class="marquee-track">
    <div class="animate-marquee-rtl"><a href="/en/notices/ticker-one"><h2>Ticker One</h2></a></div>
  </div>
  <main>
    <div class="group relative flex rounded-lg">
      <div class="flex-1 min-w-0">
        <a href="/en/notices/first-notice"><h2>First Notice</h2></a>
        <span>23 Dec 2026</span>
        <a data-badge-link="true" href="/en/departments/social">Social Development Department</a>
      </div>
    </div>
    <div class="group relative flex rounded-lg">
      <div class="flex-1 min-w-0">
        <a href="/en/notices/second-notice"><h2>Second Notice</h2></a>
        <span>22 December 2026</span>
        <a data-badge-link="true">Health Department</a>
      </div>
    </div>
    <a href="/en/notices">All notices</a>
    <a href="/en/notices-other/page">Other link</a>
  </main>
  <script>self.__next_f.push([1,"{\"currentPage\":1,\"totalPages\":180}"])</script>
</body></html>
"""

KMC_DETAIL = """
<html><head>
  <meta property="og:url" content="https://kathmandu.gov.np/en/notices/first-notice">
  <meta name="author" content="Kathmandu Metropolitan City, Office of Municipal Executive">
</head><body>
<article>
  <header>
    <h1>First Notice</h1>
    <span>Published : 23 December 2026, 08:29 PM</span>
    <span>Published by : Super Admin</span>
  </header>
  <div aria-label="Notice content" class="prose">
    <h2>Notice Regarding Children</h2>
    <p>काठमाडौं महानगरपालिका सूचना — Children's suggestions are invited.</p>
    <a href="https://files.kathmandu.gov.np/uploads/inline.pdf">Inline PDF</a>
    <img src="/uploads/inline.jpg" alt="inline">
  </div>
  <div aria-label="Attachments">
    <a href="https://files.kathmandu.gov.np/uploads/main.pdf">Download PDF</a>
    <a href="/en/departments/social">Department page (not a file)</a>
  </div>
</article>
</body></html>
"""


def test_kmc_listing_extracts_cards_and_skips_marquee_ticker():
    adapter = KMCAdapter(KMC, None)
    listing = adapter.parse_listing(KMC_LISTING, page=1)

    assert listing.current_page == 1
    assert listing.total_pages == 180
    assert listing.has_more is True
    assert [notice.notice_url for notice in listing.notices] == [
        "https://kathmandu.gov.np/en/notices/first-notice",
        "https://kathmandu.gov.np/en/notices/second-notice",
    ]
    first = listing.notices[0]
    assert first.title == "First Notice"
    assert first.published_date == "2026-12-23"
    assert first.publisher == "Social Development Department"
    assert listing.notices[1].published_date == "2026-12-22"
    assert listing.notices[1].publisher == "Health Department"


def test_kmc_listing_detects_last_page_from_total_pages():
    adapter = KMCAdapter(KMC, None)
    html = KMC_LISTING.replace(
        r"\"currentPage\":1,\"totalPages\":180", r"\"currentPage\":180,\"totalPages\":180"
    )
    listing = adapter.parse_listing(html, page=180)
    assert listing.current_page == 180
    assert listing.total_pages == 180
    assert listing.has_more is False


def test_kmc_discover_uses_page_query_and_parses_response():
    class FakeHTTP:
        def __init__(self):
            self.urls = []

        def get(self, url):
            self.urls.append(url)
            html = KMC_LISTING.replace("First Notice", "Page Two Notice").replace(
                r"\"currentPage\":1,\"totalPages\":180",
                r"\"currentPage\":2,\"totalPages\":180",
            )
            return HTTPResult(
                url=url,
                final_url=url,
                status_code=200,
                content=html.encode("utf-8"),
                content_type="text/html; charset=utf-8",
                elapsed_seconds=0.1,
            )

    http = FakeHTTP()
    adapter = KMCAdapter(KMC, http)
    listing = adapter.discover_notices(2)
    assert http.urls == ["https://kathmandu.gov.np/en/notices?page=2"]
    assert listing.current_page == 2
    assert listing.notices[0].title == "Page Two Notice"
    assert adapter._page_url(1) == "https://kathmandu.gov.np/en/notices"


def test_kmc_detail_extracts_header_metadata_content_and_attachments():
    adapter = KMCAdapter(KMC, None)
    stub = NoticeStub(
        notice_url="https://kathmandu.gov.np/en/notices/first-notice",
        title="Listing title",
        published_date="2026-12-23",
        publisher="Social Development Department",
        attachment_urls=["https://files.kathmandu.gov.np/uploads/main.pdf"],
    )
    detail = adapter.parse_notice(KMC_DETAIL, stub.notice_url, stub)

    assert detail.title == "First Notice"
    assert detail.published_date == "2026-12-23T20:29:00"
    assert detail.publisher == "Social Development Department"
    assert detail.author == "Super Admin"
    assert "Children's suggestions are invited." in detail.text
    assert "काठमाडौं महानगरपालिका सूचना" in detail.text
    assert "Department page (not a file)" not in detail.text.split("Inline PDF")[0]
    assert detail.attachment_urls == [
        "https://files.kathmandu.gov.np/uploads/main.pdf",
        "https://files.kathmandu.gov.np/uploads/inline.pdf",
        "https://kathmandu.gov.np/uploads/inline.jpg",
    ]


def test_kmc_detail_falls_back_to_stub_fields_and_meta_author():
    adapter = KMCAdapter(KMC, None)
    stub = NoticeStub(
        notice_url="https://kathmandu.gov.np/en/notices/fallback",
        title="Stub Title",
        published_date="2026-12-20",
        publisher="Stub Department",
    )
    html = """
    <html><head><meta name="author" content="Meta Author"></head>
    <body><article><header><h1></h1></header>
    <div aria-label="Notice content"><p>Body only</p></div></article></body></html>
    """
    detail = adapter.parse_notice(html, stub.notice_url, stub)
    assert detail.title == "Stub Title"
    assert detail.published_date == "2026-12-20"
    assert detail.publisher == "Stub Department"
    assert detail.author == "Meta Author"
    assert detail.text == "Body only"
