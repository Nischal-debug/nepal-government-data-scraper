"""Adapter for Lalitpur Metropolitan City (lmc.gov.np).

Listing page
------------
``/en/category/सूचना-तथा-समाचार/`` embeds all notices in a server-rendered
Ninja Tables table (``div.lmc-notice-table table``). Typical columns:

``S.N. | Notice Table | Category | Published | View file | View Image | View Post``

The title cell holds the canonical post URL. Some older rows have an empty
"View Post" cell, so the title link is preferred and "View Post" is only a
fallback. The file/image columns contain direct attachment URLs; unsupported
formats (for example a stray DOCX) are ignored. Attachment URLs from the
listing are kept even when the detail page cannot be fetched or has no post
link.

Detail page
-----------
Content lives inside ``#main-content`` rather than an ``<article>``. The page
has several unrelated H1 elements in its site header, so the title selector is
strictly scoped to ``#main-content h1``. ``article:published_time`` (UTC ISO)
is preferred over the listing's date-only value when present. ``admin`` is
whatever the site exposes as author; no publisher is invented.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from bs4 import Tag

from adapters import ListingPage, NoticeDetail, NoticeStub
from config.sources import SourceConfig
from core import html_extractor as hx
from core.http_client import HTTPClient


def _url_is_supported_attachment(url: str | None) -> bool:
    if not url:
        return False
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    return path.endswith(hx.SUPPORTED_ATTACHMENT_EXTENSIONS)


def _url_is_image(url: str | None) -> bool:
    if not url:
        return False
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    return path.endswith(tuple(hx.SUPPORTED_ATTACHMENT_EXTENSIONS[1:]))


class LMCAdapter:
    """Website adapter for Lalitpur Metropolitan City notices."""

    def __init__(self, source: SourceConfig, http_client: HTTPClient) -> None:
        self.source = source
        self.http = http_client

    # ------------------------------------------------------------------
    # Listing/discovery
    # ------------------------------------------------------------------
    def discover_notices(self, page: int = 1) -> ListingPage:
        # The entire archive is on one page. Requests for page > 1 are treated
        # as empty so the collector's generic pagination loop terminates.
        if page > 1:
            return ListingPage(notices=[], current_page=page, has_more=False, total_pages=1)
        result = self.http.get(self.source.listing_url)
        return self.parse_listing(result.text, page=1)

    def _column_indices(self, table: Tag) -> dict[str, int]:
        """Map logical columns to indexes using the header row when possible."""

        fallbacks: dict[str, int] = dict(
            self.source.setting(
                "table_column_fallbacks",
                {"title": 1, "date": 3, "file": 4, "image": 5, "post": 6},
            )
            or {}
        )
        indices = dict(fallbacks)
        header_cells = table.select("thead th")
        if not header_cells:
            first_row = table.select_one("tbody tr")
            if first_row is not None:
                maybe_header = first_row.find_all("th", recursive=False)
                header_cells = maybe_header
        if not header_cells:
            return indices

        for position, cell in enumerate(header_cells):
            label = hx.clean_text(cell.get_text(" ", strip=True)).lower()
            if "notice" in label and ("table" in label or "title" in label):
                indices["title"] = position
            elif label in {"category", "श्रेणी"}:
                indices["category"] = position
            elif "publish" in label or label in {"date", "मिति"}:
                indices["date"] = position
            elif "file" in label or "pdf" in label:
                indices["file"] = position
            elif "image" in label or "photo" in label:
                indices["image"] = position
            elif "post" in label or "view" in label and position == len(header_cells) - 1:
                indices["post"] = position
        return indices

    @staticmethod
    def _cell(cells: list[Tag], index: int | None) -> Tag | None:
        if index is None or index < 0 or index >= len(cells):
            return None
        return cells[index]

    @staticmethod
    def _cell_attachment_urls(cell: Tag | None, base_url: str) -> list[str]:
        if cell is None:
            return []
        urls: list[str] = []
        for anchor in cell.select("a[href]"):
            absolute = hx.resolve_url(base_url, anchor.get("href"))
            if absolute and _url_is_supported_attachment(absolute):
                urls.append(absolute)
        # A few cells may embed the attachment directly without an anchor.
        for image in cell.select("img[src], img[data-src]"):
            for attribute in ("src", "data-src"):
                candidate = image.get(attribute)
                if isinstance(candidate, str) and candidate.strip():
                    absolute = hx.resolve_url(base_url, candidate)
                    if absolute and _url_is_supported_attachment(absolute):
                        urls.append(absolute)
                        break
        return urls

    def parse_listing(self, html: str, page: int = 1) -> ListingPage:
        """Parse the LMC Ninja Tables archive (pure function for tests)."""

        soup = hx.parse_html(html)
        table_selector = str(
            self.source.setting("table_selector", "div.lmc-notice-table table")
        )
        table = soup.select_one(table_selector)
        if table is None:
            return ListingPage(notices=[], current_page=page, has_more=False, total_pages=1)

        indices = self._column_indices(table)
        rows = table.select("tbody tr")
        base_url = self.source.base_url.rstrip("/") + "/"
        notices: list[NoticeStub] = []
        seen: set[str] = set()
        skipped_rows = 0

        for row in rows:
            cells = row.find_all("td", recursive=False)
            if not cells:
                skipped_rows += 1
                continue

            title_cell = self._cell(cells, indices.get("title"))
            post_cell = self._cell(cells, indices.get("post"))
            date_cell = self._cell(cells, indices.get("date"))
            file_cell = self._cell(cells, indices.get("file"))
            image_cell = self._cell(cells, indices.get("image"))

            title = ""
            title_url: str | None = None
            if title_cell is not None:
                anchor = title_cell.select_one("a[href]")
                if anchor is not None:
                    title_url = hx.resolve_url(base_url, anchor.get("href"))
                    title = hx.clean_text(
                        anchor.get_text(" ", strip=True)
                        or anchor.get("title")
                        or anchor.get("aria-label")
                        or ""
                    )
                if not title:
                    title = hx.clean_text(title_cell.get_text(" ", strip=True))

            post_url: str | None = None
            if post_cell is not None:
                post_anchor = post_cell.select_one("a[href]")
                if post_anchor is not None:
                    post_url = hx.resolve_url(base_url, post_anchor.get("href"))

            notice_url = title_url or post_url
            if not notice_url:
                skipped_rows += 1
                continue
            if notice_url in seen:
                skipped_rows += 1
                continue

            # Attachment links are direct URLs and do not depend on whether the
            # detail page still exists.
            attachments: list[str] = []
            attachments.extend(self._cell_attachment_urls(file_cell, base_url))
            attachments.extend(self._cell_attachment_urls(image_cell, base_url))
            attachments = hx.dedupe_preserve_order(attachments)

            published_date = None
            if date_cell is not None:
                published_date = hx.normalize_date_value(
                    date_cell.get_text(" ", strip=True)
                )

            seen.add(notice_url)
            notices.append(
                NoticeStub(
                    notice_url=notice_url,
                    title=title,
                    published_date=published_date,
                    publisher=None,
                    attachment_urls=attachments,
                    is_listing_only=post_url is None,
                )
            )

        return ListingPage(
            notices=notices,
            current_page=page,
            has_more=False,
            total_pages=1,
        )

    # ------------------------------------------------------------------
    # Detail page
    # ------------------------------------------------------------------
    def parse_notice(self, html: str, url: str, stub: NoticeStub) -> NoticeDetail:
        settings = self.source.settings
        page = hx.extract_page(
            html,
            url,
            title_selectors=settings.get("title_selectors"),
            content_selectors=settings.get("content_selectors"),
            # LMC's content container includes its own headings and embeds;
            # metadata fallbacks from the generic extractor are sufficient.
            attachment_selectors=settings.get("content_attachment_selectors"),
        )
        title = hx.clean_text(page.get("title")) or stub.title
        published_date = (
            page.get("published_date") or stub.published_date
        )
        author = page.get("author")
        publisher = page.get("publisher") or stub.publisher
        # Listing attachments first (they are the official "View file" and
        # "View Image" columns), then any additional supported files linked
        # from the post content. When the listing already supplies the notice
        # image, WordPress's resized content variants of that same image are
        # redundant and would only cause extra downloads/OCR.
        content_attachments = list(page.get("attachments") or [])
        if any(_url_is_image(url) for url in stub.attachment_urls):
            content_attachments = [
                url for url in content_attachments if not _url_is_image(url)
            ]
        attachments = hx.dedupe_preserve_order(
            [*stub.attachment_urls, *content_attachments]
        )
        return NoticeDetail(
            title=title,
            published_date=published_date,
            publisher=publisher,
            author=author,
            text=page.get("text") or "",
            attachment_urls=attachments,
        )
