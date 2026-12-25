from __future__ import annotations

from adapters.lmc import LMCAdapter
from config.sources import LMC

LMC_LISTING = """
<html><body>
<div class="lmc-notice-table">
  <table>
    <thead><tr>
      <th>S.N.</th><th>Notice Table</th><th>Category</th><th>Published</th>
      <th>View file</th><th>View Image</th><th>View Post</th>
    </tr></thead>
    <tbody>
      <tr>
        <td>1</td>
        <td><a href="https://lmc.gov.np/en/notice-one/">पहिलो सूचना</a></td>
        <td>Information / News</td><td>2026-12-22</td>
        <td></td>
        <td><a href="https://lmc.gov.np/wp-content/uploads/2026/12/one.jpg"></a></td>
        <td></td>
      </tr>
      <tr>
        <td>2</td>
        <td><a href="https://lmc.gov.np/en/notice-two/">Second Notice</a></td>
        <td>Information / News</td><td>2026-12-16</td>
        <td><a href="https://lmc.gov.np/wp-content/uploads/2026/12/two.pdf"></a></td>
        <td><a href="https://lmc.gov.np/wp-content/uploads/2026/12/two.jpg"></a></td>
        <td><a href="https://lmc.gov.np/en/other-post/">View Post</a></td>
      </tr>
      <tr>
        <td>3</td>
        <td><a href="/en/notice-three/">तीस्रो सूचना</a></td>
        <td>Information / News</td><td>2026-12-15</td>
        <td><a href="https://lmc.gov.np/wp-content/uploads/form.docx"></a></td>
        <td><a href="/wp-content/uploads/three.png"></a></td>
        <td></td>
      </tr>
      <tr>
        <td>4</td>
        <td>Post-link-only title</td>
        <td>Information / News</td><td>2026-12-14</td><td></td><td></td>
        <td><a href="/en/notice-four/">View Post</a></td>
      </tr>
      <tr>
        <td>5</td>
        <td>No URL anywhere</td>
        <td>Information / News</td><td>2026-12-13</td><td></td><td></td><td></td>
      </tr>
      <tr>
        <td>6</td>
        <td><a href="https://lmc.gov.np/en/notice-one/">Duplicate</a></td>
        <td>Information / News</td><td>2026-12-01</td><td></td><td></td><td></td>
      </tr>
    </tbody>
  </table>
</div>
</body></html>
"""

LMC_DETAIL_WITH_IMAGE = """
<html><head>
  <meta property="article:published_time" content="2026-12-22T10:54:27+00:00">
  <meta name="author" content="admin">
  <title>Site title</title>
</head><body>
  <header><h1>Unrelated Site Header</h1></header>
  <div id="main-content"><div class="main main-content">
    <div class="category">Information / News</div>
    <h1>भूमि प्रशासन तथा नापी सेवा सञ्चालन सम्बन्धी सार्वजनिक सूचना।</h1>
    <div>पुस ७, २०८३</div>
    <div class="lmc-post-content">
      <p>सूचना — Nepal government office notice with Unicode २०८३.</p>
      <a href="https://lmc.gov.np/wp-content/uploads/2026/12/one-scaled.jpg">same image</a>
      <img src="https://lmc.gov.np/wp-content/uploads/2026/12/one-1024x724.jpg">
      <a href="https://lmc.gov.np/wp-content/uploads/2026/12/extra.pdf">Additional PDF</a>
      <a href="https://lmc.gov.np/en/contact/">Contact page</a>
    </div>
  </div></div>
  <footer><h1>Footer Heading</h1></footer>
</body></html>
"""


def test_lmc_listing_parses_all_columns_and_filters_unsupported_files():
    adapter = LMCAdapter(LMC, None)
    listing = adapter.parse_listing(LMC_LISTING, page=1)

    assert listing.has_more is False
    assert listing.total_pages == 1
    assert [notice.notice_url for notice in listing.notices] == [
        "https://lmc.gov.np/en/notice-one/",
        "https://lmc.gov.np/en/notice-two/",
        "https://lmc.gov.np/en/notice-three/",
        "https://lmc.gov.np/en/notice-four/",
    ]
    first, second, third, fourth = listing.notices

    assert first.title == "पहिलो सूचना"
    assert first.published_date == "2026-12-22"
    assert first.publisher is None
    assert first.attachment_urls == ["https://lmc.gov.np/wp-content/uploads/2026/12/one.jpg"]
    assert first.is_listing_only is True

    assert second.attachment_urls == [
        "https://lmc.gov.np/wp-content/uploads/2026/12/two.pdf",
        "https://lmc.gov.np/wp-content/uploads/2026/12/two.jpg",
    ]
    assert second.is_listing_only is False
    # The title link is canonical; "View Post" is only a fallback.
    assert second.notice_url == "https://lmc.gov.np/en/notice-two/"

    assert third.notice_url == "https://lmc.gov.np/en/notice-three/"
    assert third.attachment_urls == ["https://lmc.gov.np/wp-content/uploads/three.png"]

    assert fourth.title == "Post-link-only title"
    assert fourth.notice_url == "https://lmc.gov.np/en/notice-four/"
    assert fourth.is_listing_only is False


def test_lmc_listing_falls_back_to_configured_column_indices_and_skips_bad_rows():
    html = """
    <div class="lmc-notice-table"><table><tbody>
      <tr><td>1</td><td><a href="/en/a/">A</a></td><td>Cat</td><td>2026-01-02</td>
          <td><a href="/a.pdf"></a></td><td></td><td></td></tr>
      <tr><td>malformed row only one cell</td></tr>
    </tbody></table></div>
    """
    adapter = LMCAdapter(LMC, None)
    listing = adapter.parse_listing(html)
    assert len(listing.notices) == 1
    assert listing.notices[0].attachment_urls == ["https://lmc.gov.np/a.pdf"]


def test_lmc_empty_listing_is_graceful():
    adapter = LMCAdapter(LMC, None)
    listing = adapter.parse_listing("<html><body>no table</body></html>")
    assert listing.notices == []
    assert listing.has_more is False


def test_lmc_detail_extracts_content_meta_and_filters_redundant_image_variants():
    adapter = LMCAdapter(LMC, None)
    listing = adapter.parse_listing(LMC_LISTING)
    first = listing.notices[0]

    detail = adapter.parse_notice(LMC_DETAIL_WITH_IMAGE, first.notice_url, first)
    assert detail.title == "भूमि प्रशासन तथा नापी सेवा सञ्चालन सम्बन्धी सार्वजनिक सूचना।"
    assert detail.published_date == "2026-12-22T10:54:27+00:00"
    assert detail.author == "admin"
    assert detail.publisher is None
    assert "Nepal government office notice with Unicode २०८३." in detail.text
    assert "Unrelated Site Header" not in detail.text
    assert "Footer Heading" not in detail.text
    # Listing image stays; resized content image variants are omitted; extra PDF kept.
    assert detail.attachment_urls == [
        "https://lmc.gov.np/wp-content/uploads/2026/12/one.jpg",
        "https://lmc.gov.np/wp-content/uploads/2026/12/extra.pdf",
    ]


def test_lmc_detail_keeps_content_images_when_listing_has_no_image():
    adapter = LMCAdapter(LMC, None)
    listing = adapter.parse_listing(LMC_LISTING)
    second = listing.notices[1]
    second.attachment_urls = ["https://lmc.gov.np/wp-content/uploads/2026/12/two.pdf"]
    detail = adapter.parse_notice(LMC_DETAIL_WITH_IMAGE, second.notice_url, second)
    assert detail.attachment_urls == [
        "https://lmc.gov.np/wp-content/uploads/2026/12/two.pdf",
        "https://lmc.gov.np/wp-content/uploads/2026/12/one-scaled.jpg",
        "https://lmc.gov.np/wp-content/uploads/2026/12/extra.pdf",
        "https://lmc.gov.np/wp-content/uploads/2026/12/one-1024x724.jpg",
    ]


def test_lmc_detail_falls_back_to_listing_title_and_date():
    adapter = LMCAdapter(LMC, None)
    listing = adapter.parse_listing(LMC_LISTING)
    stub = listing.notices[2]
    html = "<html><body><div id='main-content'><p>Attachment notice</p></div></body></html>"
    detail = adapter.parse_notice(html, stub.notice_url, stub)
    assert detail.title == stub.title
    assert detail.published_date == stub.published_date
    assert detail.text == "Attachment notice"
