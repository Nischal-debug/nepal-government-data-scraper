from __future__ import annotations

from core import html_extractor as hx


def test_clean_text_collapses_nbsp_and_preserves_devanagari():
    raw = "  काठमाडौं\u00a0महानगरपालिका\u200d\u00a0\n\t सूचना २०८३  "
    assert hx.clean_text(raw) == "काठमाडौं महानगरपालिका\u200d सूचना २०८३"


def test_clean_node_text_skips_scripts_styles_exclusions_and_formats_blocks():
    html = """
    <div id="content">
      <h2>शीर्षक</h2>
      <p>पहिलो लाइन<br>दोस्रो लाइन</p>
      <script>alert('ignore')</script>
      <style>.x { color: red }</style>
      <div class="share">Share on Facebook</div>
      <ul><li>एक</li><li>दुई</li></ul>
    </div>
    """
    node = hx.parse_html(html).select_one("#content")
    text = hx.clean_node_text(node, exclude_selectors=[".share"])
    assert "alert" not in text
    assert "color: red" not in text
    assert "Facebook" not in text
    assert text.splitlines() == ["शीर्षक", "पहिलो लाइन", "दोस्रो लाइन", "एक", "दुई"]


def test_extract_clean_text_uses_selector_and_avoids_footer_fallback():
    html = """
    <html><body>
      <nav>Home About Contact</nav>
      <article><p>Real notice text</p><footer>Footer chrome</footer></article>
    </body></html>
    """
    assert hx.extract_clean_text(html, selectors=["#missing"]) == "Real notice text"


def test_extract_title_priority_ignores_site_header_h1():
    html = """
    <body>
      <header><h1>Site Name</h1></header>
      <main><h1>Notice Heading</h1></main>
    </body>
    """
    assert hx.extract_title(html) == "Notice Heading"
    assert hx.extract_title(html, ["#missing"]) == "Notice Heading"


def test_extract_title_uses_og_title_when_no_heading():
    html = "<html><head><meta property='og:title' content='OG Notice'></head><body></body></html>"
    assert hx.extract_title(html) == "OG Notice"


def test_normalize_date_value_handles_formats_and_preserves_unparseable():
    assert hx.normalize_date_value("23 December 2026, 08:29 PM") == "2026-12-23T20:29:00"
    assert hx.normalize_date_value("3 Dec 2026") == "2026-12-03"
    assert hx.normalize_date_value("2026-12-15") == "2026-12-15"
    assert hx.normalize_date_value("2026-12-15T11:16:38+00:00") == "2026-12-15T11:16:38+00:00"
    assert hx.normalize_date_value("2026-12-15T11:16:38Z") == "2026-12-15T11:16:38+00:00"
    assert hx.normalize_date_value("पुस १०, २०८३") == "पुस १०, २०८३"
    assert hx.normalize_date_value("") is None
    assert hx.normalize_date_value("   ") is None


def test_extract_date_prefers_meta_and_json_ld_fallbacks():
    html = """
    <html><head>
      <meta property="article:published_time" content="2026-12-15T11:16:38+00:00">
    </head><body></body></html>
    """
    assert hx.extract_date(html) == "2026-12-15T11:16:38+00:00"

    json_ld = """
    <script type="application/ld+json">{"@type":"NewsArticle","datePublished":"2026-12-20"}</script>
    """
    assert hx.extract_date(f"<html><body>{json_ld}</body></html>") == "2026-12-20"
    assert hx.extract_date("<html><body><time datetime='2026-11-02'>Nov 2</time></body></html>") == "2026-11-02"
    assert hx.extract_date("<html><body>no date</body></html>") is None


def test_extract_author_and_publisher():
    html = """
    <html><head>
      <meta name="author" content="admin">
      <meta name="publisher" content="Municipality">
    </head><body></body></html>
    """
    assert hx.extract_author(html) == "admin"
    assert hx.extract_publisher(html) == "Municipality"
    assert hx.extract_publisher("<html><body>none</body></html>") is None


def test_resolve_url_filters_schemes_and_strips_fragments():
    assert hx.resolve_url("https://example.test/en/page", "/files/a.pdf#page=2") == "https://example.test/files/a.pdf"
    assert hx.resolve_url("https://example.test/en/page", "../b.jpg") == "https://example.test/b.jpg"
    assert hx.resolve_url("https://example.test/en/page", "javascript:void(0)") is None
    assert hx.resolve_url("https://example.test/en/page", "mailto:a@b.c") is None
    assert hx.resolve_url("https://example.test/en/page", "#section") is None
    assert hx.resolve_url("https://example.test/en/page", "data:image/png;base64,AAAA") is None
    assert hx.resolve_url("https://example.test/en/page", None) is None


def test_discover_attachment_links_filters_supported_types_and_dedupes():
    html = """
    <html><body>
      <nav><a href="/logo.png">Logo</a></nav>
      <div class="content">
        <a href="/files/a.pdf">PDF</a>
        <a href="/files/a.pdf#view=FitH">Same PDF</a>
        <a href="/docs/form.docx">DOCX ignored</a>
        <a href="https://other.test/photo.JPG?size=large">Photo</a>
        <a href="https://example.test/post">Web page</a>
        <img src="/img/picture.png" alt="Notice image">
        <img data-src="/img/lazy.png">
        <img src="/img/picture.png">
        <img src="data:image/png;base64,AAAA">
      </div>
    </body></html>
    """
    urls = hx.discover_attachment_links(
        html, "https://example.test/en/notices/1", selectors=[".content"]
    )
    assert urls == [
        "https://example.test/files/a.pdf",
        "https://other.test/photo.JPG?size=large",
        "https://example.test/img/picture.png",
        "https://example.test/img/lazy.png",
    ]


def test_discover_attachment_links_can_exclude_images():
    html = """<div class="content"><a href="/a.pdf">P</a><img src="/b.jpg"></div>"""
    urls = hx.discover_attachment_links(
        html, "https://example.test/", selectors=[".content"], include_images=False
    )
    assert urls == ["https://example.test/a.pdf"]


def test_extract_page_returns_all_generic_fields():
    html = """
    <html><head>
      <meta property="og:title" content="Fallback title">
      <meta name="author" content="Author Meta">
    </head><body>
      <article>
        <header><h1>Article Title</h1><time datetime="2026-01-02">2 Jan</time></header>
        <div class="body"><p>Body text</p><a href="/file.pdf">Attachment</a></div>
      </article>
    </body></html>
    """
    result = hx.extract_page(
        html,
        "https://example.test/notice",
        title_selectors=["article h1"],
        content_selectors=[".body"],
        attachment_selectors=[".body a[href]"],
    )
    assert result["title"] == "Article Title"
    assert result["published_date"] == "2026-01-02"
    assert result["author"] == "Author Meta"
    assert result["publisher"] is None
    assert result["text"] == "Body text\nAttachment"
    assert result["attachments"] == ["https://example.test/file.pdf"]
