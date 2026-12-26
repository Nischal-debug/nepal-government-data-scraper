from __future__ import annotations

import argparse

import pytest

from adapters import create_adapter
from adapters.cms import CMSAdapter
from adapters.html_listing import HTMLListingAdapter
from adapters.moljpa import MOLJPAAdapter
from adapters.page import DirectPageAdapter
from config.sources import (
    KIRTIPUR,
    KMC,
    LMC,
    MOHA,
    MOLJPA,
    SOURCES,
    SourceConfig,
    list_sources,
)
from core.http_client import HTTPRequestError, HTTPResult

CMS_LISTING = """
<html><body>
  <div class="grid__card">
    <div class="card__img">
      <a href=" /content/101/first-notice/ "><img src="/img/one.png"></a>
    </div>
    <div class="card__details">
      <h3 class="card__title">
        <a href=" /content/101/first-notice/ "> पहिलो सूचना </a>
      </h3>
      <div class="post__meta">
        <div class="meta post__date"><p><i class="fas fa-clock"></i> ७ पुष, २०८३ </p></div>
      </div>
    </div>
  </div>
  <div class="grid__card">
    <h3 class="card__title"><a href="/content/102/second-notice/">Second Notice</a></h3>
    <div class="meta post__date">८ पुष, २०८३</div>
  </div>
  <a href="/content/102/second-notice/">duplicate link outside card</a>
  <nav class="pagination">
    <a class="pagination__btn next__pagination" href="?page=2">Next</a>
    <a href="?page=3">3</a>
  </nav>
</body></html>
"""

CMS_DETAIL = """
<html><head><title>Site</title></head><body>
  <h1 class="news__title"> पहिलो सूचना </h1>
  <div class="post__meta">
    <div class="meta date">
      <p><i></i> सिर्जना मिति: ७ पुष, २०८३, १२:३० बजे </p>
      <p><i></i> पछिल्लो अद्यावधिक मिति: ७ पुष, २०८३, १२:५७ बजे </p>
    </div>
  </div>
  <div class="detail__page-desc">
    <div class="details__desc">
      <p>मूल पाठ सूचनाको विवरण</p>
      <a href="/media/inline.pdf">Inline PDF</a>
      <img src="/media/inline.png" alt="inline image">
    </div>
  </div>
  <div class="detail-secondary-pdfs">
    <a class="detail-secondary-pdfs__download" href="https://cdn.test/secondary.pdf">Download</a>
  </div>
</body></html>
"""

KIRTIPUR_LISTING = """
<html><body>
  <div class="grid-item group card mb-6">
    <a href="https://kirtipurmun.gov.np/announcements/first?lang=ne">
      <figure><img src="/curator/first.jpeg" alt=""></figure>
    </a>
    <div class="group card-body px-4 py-2.5 pt-5">
      <a href="https://kirtipurmun.gov.np/announcements/first?lang=ne">
        <h2 class="mb-3 font-medium"> पदपुर्ति सम्बन्धी सूचना </h2>
        <div class="flex gap-3 text-sm fw-text-muted">
          <img src="/calendar.svg" alt="Calendar"> पुष ८ गते, २०८३
        </div>
      </a>
    </div>
  </div>
  <div class="grid-item group card">
    <div class="card-body">
      <a href="https://kirtipurmun.gov.np/announcements/second?lang=ne">
        <h2>दोस्रो सूचना</h2>
        <div class="flex gap-3 text-sm fw-text-muted">पुष ९ गते, २०८३</div>
      </a>
    </div>
  </div>
  <nav>
    <a href="https://kirtipurmun.gov.np/announcements?page=2">2</a>
    <a href="https://kirtipurmun.gov.np/announcements?page=11">11</a>
  </nav>
</body></html>
"""

KIRTIPUR_DETAIL = """
<html><body>
  <article class="col-span-12 md:col-span-8">
    <h2> पदपुर्ति सम्बन्धी सूचना </h2>
    <div class="mb-4"><p class="font-medium italic text-[#656565]"> Last Updated. : भदौ १८ गते, २०८१ </p></div>
    <figure class="mb-4">
      <a class="js-smartPhoto" href="https://kirtipurmun.gov.np/storage/media/first.jpeg">
        <img src="/curator/media/first.jpeg?s=abc" alt="">
      </a>
    </figure>
    <article class="fw-editor">
      <div class="lead"><p>आवेदन फारम डाउनलोड गर्नुहोस् ।</p>
        <a href="https://drive.google.com/file/d/xyz/view">Drive form</a>
      </div>
    </article>
  </article>
</body></html>
"""

MOHA_LISTING = """
<html><body>
  <table>
    <tr class="d-none d-md-table-row">
      <th>मिति</th><th>सूचना विवरण</th><th>फाईलहरु</th><th>एक्सन</th>
    </tr>
    <tr>
      <td>२०८३-०९-०८</td>
      <td>
        <a href="https://moha.gov.np/post/first-notice">
          <h6>निर्वाचन सम्बन्धी सूचना</h6>
          <small>२ दिन अगाडी</small>
        </a>
      </td>
      <td>
        <a href="https://moha.gov.np/upload/a/files/first.pdf">first.pdf</a>
        <a href="https://moha.gov.np/upload/a/files/second.docx">second.docx</a>
      </td>
      <td><a href="https://moha.gov.np/page/notice">Action</a></td>
    </tr>
  </table>
  <ul class="pagination">
    <li><button type="button" dusk="nextPage" wire:click="nextPage('page')">next</button></li>
    <li><button type="button" wire:click="gotoPage(5, 'page')">5</button></li>
  </ul>
</body></html>
"""

MOHA_DETAIL = """
<html><body>
  <div class="detail page_content">
    <h1 id="main-heading">निर्वाचन सम्बन्धी सूचना</h1>
    <div class="hstack">
      <span><i class="fa fa-clock-o"></i> २ दिन अगाडी</span>
      <span class="ms-auto"><i class="fa fa-calendar"></i> २०८३-०९-०८</span>
    </div>
    <hr>
    <p>सूचनाको मुख्य पाठ</p>
    <a href="https://moha.gov.np/images/notice.jpg"><img src="https://moha.gov.np/images/notice.jpg"></a>
    <a href="https://moha.gov.np/upload/a/files/first.pdf">first.pdf</a>
  </div>
</body></html>
"""

MOLJPA_LISTING = """
<html><body>
  <div class="notice__card" type="button" data-bs-toggle="modal" data-bs-target="#notice-modal-0">
    <h3>प्रेस विज्ञप्ती</h3>
    <div class="date">२०८३ असार २३, मंगलवार</div>
  </div>
  <div class="notice__card" data-bs-target="#notice-modal-1">
    <h3>दोस्रो सूचना</h3>
    <div class="date">२०८३ असार २४, बुधबार</div>
  </div>
</body></html>
<!-- Modal markup is appended after </html> by the source site -->
<div class="modal fade" id="notice-modal-0">
  <div class="modal-body">
    <div class="notice__text">
      <h3>प्रेस विज्ञप्ती</h3>
      <p>मन्त्रालयको मूल पाठ</p>
      <div class="notice__grid" onclick="window.open('https://www.moljpa.gov.np/public/uploads/a.pdf')"></div>
      <a href="/files/unsupported.docx">docx</a>
      <a href="/files/second.pdf">second.pdf</a>
    </div>
  </div>
</div>
"""

PAGE_DETAIL = """
<html><head><title>Fallback Page</title></head><body>
  <header><h1>Site header</h1></header>
  <main>
    <h1>Scholarship Page Title</h1>
    <time datetime="2026-12-20">20 December 2026</time>
    <p>Scholarship description text.</p>
    <a href="https://files.test/form.pdf">Application form</a>
    <a href="https://files.test/not-a-file.html">Other page</a>
  </main>
</body></html>
"""


class FakeHTTP:
    def __init__(self, html: str = ""):
        self.html = html
        self.urls: list[str] = []

    def get(self, url: str) -> HTTPResult:
        self.urls.append(url)
        return HTTPResult(
            url=url,
            final_url=url,
            status_code=200,
            content=self.html.encode("utf-8"),
            content_type="text/html; charset=utf-8",
            elapsed_seconds=0.01,
        )


def test_cms_listing_and_pagination_are_config_driven():
    source = SourceConfig(
        key="test_cms",
        name="Test CMS",
        base_url="https://mun.test",
        listing_url="https://mun.test/category/news-notice/",
        adapter="cms",
    )
    adapter = CMSAdapter(source, FakeHTTP(CMS_LISTING))

    listing = adapter.parse_listing(CMS_LISTING, page=1)
    assert [notice.title for notice in listing.notices] == [
        "पहिलो सूचना",
        "Second Notice",
    ]
    assert [notice.notice_url for notice in listing.notices] == [
        "https://mun.test/content/101/first-notice/",
        "https://mun.test/content/102/second-notice/",
    ]
    assert listing.notices[0].published_date == "७ पुष, २०८३"
    assert listing.notices[1].published_date == "८ पुष, २०८३"
    assert listing.total_pages == 3
    assert listing.has_more is True

    second = adapter.discover_notices(2)
    assert adapter.http.urls[-1] == "https://mun.test/category/news-notice/?page=2"
    assert second.current_page == 2
    assert second.has_more is True

    last = adapter.parse_listing(CMS_LISTING, page=3)
    assert last.has_more is False


def test_cms_detail_uses_shared_selectors_and_keeps_raw_text_and_attachments():
    source = SourceConfig(
        key="test_cms",
        name="Test CMS",
        base_url="https://mun.test",
        listing_url="https://mun.test/category/news-notice/",
        adapter="cms",
    )
    adapter = CMSAdapter(source, None)
    from adapters import NoticeStub

    stub = NoticeStub(
        notice_url="https://mun.test/content/101/first-notice/",
        title="Listing title",
        published_date="listing date",
        attachment_urls=["https://mun.test/listing/extra.pdf"],
    )
    detail = adapter.parse_notice(CMS_DETAIL, stub.notice_url, stub)

    assert detail.title == "पहिलो सूचना"
    assert detail.published_date == "७ पुष, २०८३, १२:३० बजे"
    assert "मूल पाठ सूचनाको विवरण" in detail.text
    assert detail.attachment_urls == [
        "https://cdn.test/secondary.pdf",
        "https://mun.test/media/inline.pdf",
        "https://mun.test/media/inline.png",
        "https://mun.test/listing/extra.pdf",
    ]


def test_kirtipur_html_listing_and_detail_selectors():
    adapter = HTMLListingAdapter(KIRTIPUR, FakeHTTP(KIRTIPUR_LISTING))
    listing = adapter.parse_listing(KIRTIPUR_LISTING, page=1)

    assert [notice.notice_url for notice in listing.notices] == [
        "https://kirtipurmun.gov.np/announcements/first?lang=ne",
        "https://kirtipurmun.gov.np/announcements/second?lang=ne",
    ]
    assert listing.notices[0].title == "पदपुर्ति सम्बन्धी सूचना"
    assert listing.notices[0].published_date == "पुष ८ गते, २०८३"
    assert listing.total_pages == 11
    assert listing.has_more is True

    from adapters import NoticeStub

    detail = adapter.parse_notice(
        KIRTIPUR_DETAIL,
        listing.notices[0].notice_url,
        listing.notices[0],
    )
    assert detail.title == "पदपुर्ति सम्बन्धी सूचना"
    assert detail.published_date == "भदौ १८ गते, २०८१"
    assert "आवेदन फारम डाउनलोड गर्नुहोस्" in detail.text
    assert detail.attachment_urls == [
        "https://kirtipurmun.gov.np/storage/media/first.jpeg"
    ]


def test_moha_table_listing_detects_wire_pagination_and_supported_attachments():
    adapter = HTMLListingAdapter(MOHA, FakeHTTP(MOHA_LISTING))
    listing = adapter.parse_listing(MOHA_LISTING, page=1)

    assert len(listing.notices) == 1
    stub = listing.notices[0]
    assert stub.notice_url == "https://moha.gov.np/post/first-notice"
    assert stub.title == "निर्वाचन सम्बन्धी सूचना"
    assert stub.published_date == "२०८३-०९-०८"
    assert stub.attachment_urls == [
        "https://moha.gov.np/upload/a/files/first.pdf"
    ]
    assert listing.total_pages == 5
    assert listing.has_more is True

    detail = adapter.parse_notice(MOHA_DETAIL, stub.notice_url, stub)
    assert detail.title == "निर्वाचन सम्बन्धी सूचना"
    assert detail.published_date == "२०८३-०९-०८"
    assert "सूचनाको मुख्य पाठ" in detail.text
    assert detail.attachment_urls == [
        "https://moha.gov.np/images/notice.jpg",
        "https://moha.gov.np/upload/a/files/first.pdf",
    ]


def test_direct_page_adapter_serves_configured_entries_once():
    source = SourceConfig(
        key="test_pages",
        name="Test Pages",
        base_url="https://pages.test",
        listing_url="https://pages.test/a",
        adapter="page",
        settings={
            "entries": [
                {"url": "https://pages.test/a", "title": "Fallback Title"},
                {"url": "https://pages.test/b"},
                "https://pages.test/a",
                {"url": "  https://pages.test/c  "},
            ],
            "title_selectors": ["main h1", "h1"],
            "content_selectors": ["main"],
            "date_selectors": ["time[datetime]"],
            "attachment_selectors": ["main a[href]"],
        },
    )
    adapter = DirectPageAdapter(source, FakeHTTP(PAGE_DETAIL))
    listing = adapter.discover_notices(1)
    assert [notice.notice_url for notice in listing.notices] == [
        "https://pages.test/a",
        "https://pages.test/b",
        "https://pages.test/c",
    ]
    assert [notice.title for notice in listing.notices] == [
        "Fallback Title",
        "",
        "",
    ]
    assert listing.has_more is False
    assert adapter.discover_notices(2).notices == []

    detail = adapter.parse_notice(PAGE_DETAIL, "https://pages.test/a", listing.notices[0])
    assert detail.title == "Scholarship Page Title"
    assert detail.published_date == "2026-12-20"
    assert "Scholarship description text." in detail.text
    assert detail.attachment_urls == ["https://files.test/form.pdf"]


def test_moljpa_parses_modals_after_html_end_and_extracts_attachments():
    adapter = MOLJPAAdapter(MOLJPA, FakeHTTP(MOLJPA_LISTING))
    listing = adapter.parse_listing(MOLJPA_LISTING)
    assert [notice.title for notice in listing.notices] == [
        "प्रेस विज्ञप्ती",
        "दोस्रो सूचना",
    ]
    assert listing.notices[0].notice_url == (
        "https://moljpa.gov.np/notice#notice-modal-0"
    )
    assert listing.notices[0].published_date == "२०८३ असार २३, मंगलवार"
    assert listing.has_more is False

    detail = adapter.parse_notice(
        MOLJPA_LISTING,
        listing.notices[0].notice_url,
        listing.notices[0],
    )
    assert detail.title == "प्रेस विज्ञप्ती"
    assert detail.published_date == "२०८३ असार २३, मंगलवार"
    assert "मन्त्रालयको मूल पाठ" in detail.text
    assert detail.attachment_urls == [
        "https://www.moljpa.gov.np/public/uploads/a.pdf",
        "https://moljpa.gov.np/files/second.pdf",
    ]


def test_factory_creates_new_configurable_adapters():
    class MinimalHTTP:
        def get(self, url):
            raise HTTPRequestError("not needed", url=url)

    assert isinstance(create_adapter(SOURCES["pokhara"], MinimalHTTP()), CMSAdapter)
    assert isinstance(create_adapter(KIRTIPUR, MinimalHTTP()), HTMLListingAdapter)
    assert isinstance(create_adapter(MOHA, MinimalHTTP()), HTMLListingAdapter)
    assert isinstance(create_adapter(MOLJPA, MinimalHTTP()), MOLJPAAdapter)
    assert isinstance(create_adapter(SOURCES["in_iccr"], MinimalHTTP()), DirectPageAdapter)


def test_catalog_has_expected_categories_countries_and_intact_base_sources():
    assert KMC.key == "kmc" and LMC.key == "lmc"
    assert SOURCES["kmc"] is KMC and SOURCES["lmc"] is LMC
    assert all(isinstance(source, SourceConfig) for source in list_sources())
    keys = [source.key for source in list_sources()]
    assert len(keys) == len(set(keys))

    municipalities = [
        source for source in list_sources() if source.category == "municipality"
    ]
    ministries = [source for source in list_sources() if source.category == "ministry"]
    scholarships = [
        source for source in list_sources() if source.category == "scholarship"
    ]
    # KMC/LMC plus the 26 additional verified municipalities (28 total).
    assert len(municipalities) == 28
    assert {"pokhara", "biratnagar", "kirtipur", "chandragiri", "bhaktapur", "bidur", "waling", "trishuli", "ilam", "dhankuta"} <= {
        source.key for source in municipalities
    }
    assert len(ministries) >= 16
    assert {"moha", "moljpa", "moest", "moys", "moid", "mowcsc"} <= {
        source.key for source in ministries
    }
    assert {source.country for source in scholarships} == {
        "India",
        "China",
        "Germany",
        "United States",
    }
    assert {"in_iccr", "in_nsp", "in_iitb", "in_jnu"} <= {
        source.key for source in scholarships
    }
    assert {"cn_embassy_edu", "cn_pku", "cn_tsinghua", "cn_zju"} <= {
        source.key for source in scholarships
    }
    assert {"de_deutschlandstipendium", "de_tum", "de_lmu"} <= {
        source.key for source in scholarships
    }
    assert {"us_fulbright", "us_mit", "us_harvard", "us_berkeley"} <= {
        source.key for source in scholarships
    }


def test_cli_catalog_filters_sources(capsys):
    import main as scraper_main

    args = argparse.Namespace(
        source=None,
        category=["scholarship"],
        country=["India"],
    )
    selected = scraper_main._selected_sources(args)
    assert selected
    assert {source.category for source in selected} == {"scholarship"}
    assert {source.country for source in selected} == {"India"}

    assert scraper_main.main(
        ["--list-sources", "--category", "scholarship", "--country", "Germany"]
    ) == 0
    output = capsys.readouterr().out
    assert "de_tum\t" in output
    assert "\tscholarship\tGermany\t" in output
    assert "kmc\t" not in output
