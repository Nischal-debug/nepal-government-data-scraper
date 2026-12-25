"""Adapter for Kathmandu Metropolitan City (kathmandu.gov.np).

Listing pages
-------------
``/en/notices`` is a Next.js page with 20 server-rendered notice cards. Cards
contain an anchor whose URL path is ``/en/notices/<slug>``, a title in ``h2``,
a human-readable date and a department badge. Pagination is ``?page=N``; the
total page count is present in the embedded React Server Component payload.

Detail pages
------------
``article header h1`` holds the title. The article header text contains
"Published : <date>" and "Published by : <author>"; the clean notice body is
``div[aria-label='Notice content']`` (also carrying the ``prose`` class).
Attachments sit in ``div[aria-label='Attachments']``, and inline content links
or images can also be attachments.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from adapters import ListingPage, NoticeDetail, NoticeStub
from config.sources import SourceConfig
from core import html_extractor as hx
from core.http_client import HTTPClient

_DATE_IN_CARD_RE = re.compile(
    r"\b(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{4})\b",
    re.I,
)
_TOTAL_PAGES_RE = re.compile(
    r'currentPage\\?"\s*:\s*(\d+)\s*,\s*\\?"totalPages\\?"\s*:\s*(\d+)'
)
_ANY_TOTAL_PAGES_RE = re.compile(r'totalPages\\?"\s*:\s*(\d+)')
_ANY_CURRENT_PAGE_RE = re.compile(r'currentPage\\?"\s*:\s*(\d+)')


class KMCAdapter:
    """Website adapter for Kathmandu Metropolitan City notices."""

    def __init__(self, source: SourceConfig, http_client: HTTPClient) -> None:
        self.source = source
        self.http = http_client

    # ------------------------------------------------------------------
    # Listing/discovery
    # ------------------------------------------------------------------
    def _page_url(self, page: int) -> str:
        if page <= 1:
            return self.source.listing_url
        param = str(self.source.setting("pagination_param", "page"))
        parts = urlsplit(self.source.listing_url)
        query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != param]
        query.append((param, str(page)))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))

    def discover_notices(self, page: int = 1) -> ListingPage:
        result = self.http.get(self._page_url(page))
        return self.parse_listing(result.text, page=page)

    def parse_listing(self, html: str, page: int = 1) -> ListingPage:
        """Parse one KMC listing page (pure function, used directly in tests)."""

        soup = hx.parse_html(html)
        prefix: str = str(self.source.setting("notice_path_prefix", "/en/notices/"))
        base_for_links = self.source.base_url.rstrip("/") + "/"
        page_size = int(self.source.setting("page_size", 20))

        notices: list[NoticeStub] = []
        seen: set[str] = set()

        for anchor in soup.select("a[href]"):
            href = anchor.get("href")
            absolute = hx.resolve_url(base_for_links, href)
            if not absolute:
                continue
            path = urlsplit(absolute).path
            if not path.startswith(prefix) or path.rstrip("/") == prefix.rstrip("/"):
                continue
            if absolute in seen:
                continue
            # The site header has animated marquee tickers that also link to
            # notices. They are not part of the notice list and repeat URLs.
            if self._inside_ticker(anchor):
                continue

            heading = anchor.select_one("h2, h3")
            title = hx.clean_text(
                (heading or anchor).get_text(" ", strip=True)
                or anchor.get("title")
                or anchor.get("aria-label")
                or ""
            )
            if not title:
                # A card link with no accessible name is not useful; keep the URL
                # only if a nearby heading provides a title.
                continue

            card = self._find_card(anchor)
            card_text = hx.clean_text(card.get_text(" ", strip=True)) if card is not None else ""
            date_match = _DATE_IN_CARD_RE.search(card_text)
            published_date = (
                hx.normalize_date_value(date_match.group(1)) if date_match else None
            )
            publisher: str | None = None
            if card is not None:
                badge = card.select_one("a[data-badge-link='true'], [data-badge-link='true']")
                if badge is not None:
                    publisher = hx.clean_text(badge.get_text(" ", strip=True)) or None

            seen.add(absolute)
            notices.append(
                NoticeStub(
                    notice_url=absolute,
                    title=title,
                    published_date=published_date,
                    publisher=publisher,
                )
            )

        current_page, total_pages = self._parse_pagination(html)
        current_page = current_page or page
        if total_pages is not None:
            has_more = current_page < total_pages
        else:
            # Defensive fallback for a markup change: a full page suggests more.
            has_more = len(notices) >= page_size

        return ListingPage(
            notices=notices,
            current_page=current_page,
            has_more=has_more,
            total_pages=total_pages,
        )

    @staticmethod
    def _inside_ticker(anchor: Any) -> bool:
        """Return True when an anchor is inside the header's marquee ticker."""

        node = anchor
        for _ in range(8):
            node = node.parent
            if node is None:
                break
            classes = node.get("class") or []
            if isinstance(classes, str):
                classes = classes.split()
            if any(
                "marquee" in str(class_name).lower() or "ticker" in str(class_name).lower()
                for class_name in classes
            ):
                return True
        return False

    @staticmethod
    def _find_card(anchor: Any) -> Any:
        nearest_with_link = None
        try:
            nearest_with_link = anchor.find_parent(
                "div",
                class_=lambda value: bool(value)
                and any(
                    item == "group" or item.startswith("group/")
                    for item in (value if isinstance(value, list) else str(value).split())
                ),
            )
        except Exception:
            nearest_with_link = None
        if nearest_with_link is not None:
            return nearest_with_link

        # Fallback: climb until an ancestor contains a readable date.
        node = anchor
        for _ in range(5):
            node = node.parent
            if node is None:
                break
            if _DATE_IN_CARD_RE.search(hx.clean_text(node.get_text(" ", strip=True))):
                return node
        return anchor.parent

    @staticmethod
    def _parse_pagination(html: str) -> tuple[int | None, int | None]:
        match = _TOTAL_PAGES_RE.search(html)
        if match:
            return int(match.group(1)), int(match.group(2))
        total_match = _ANY_TOTAL_PAGES_RE.search(html)
        current_match = _ANY_CURRENT_PAGE_RE.search(html)
        total = int(total_match.group(1)) if total_match else None
        current = int(current_match.group(1)) if current_match else None
        return current, total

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
            attachment_selectors=settings.get("attachment_selectors"),
        )
        soup = hx.parse_html(html)
        header_date, header_author = self._extract_header_metadata(soup)

        published_date = (
            hx.normalize_date_value(header_date)
            or page.get("published_date")
            or stub.published_date
        )
        author = hx.clean_text(header_author) or page.get("author")
        title = hx.clean_text(page.get("title")) or stub.title
        publisher = stub.publisher or page.get("publisher")
        attachments = hx.dedupe_preserve_order(
            [*(page.get("attachments") or []), *stub.attachment_urls]
        )
        return NoticeDetail(
            title=title,
            published_date=published_date,
            publisher=publisher,
            author=author or None,
            text=page.get("text") or "",
            attachment_urls=attachments,
        )

    @staticmethod
    def _extract_header_metadata(soup: Any) -> tuple[str | None, str | None]:
        """Extract KMC's "Published : ..." and "Published by : ..." header fields."""

        header = soup.select_one("article header") or soup.select_one("header")
        if header is None:
            return None, None

        published_text: str | None = None
        author: str | None = None
        for span in header.select("span"):
            text = hx.clean_text(span.get_text(" ", strip=True))
            if not text:
                continue
            author_match = re.match(r"^Published\s+by\s*:\s*(.+)$", text, re.I)
            if author_match and author is None:
                author = hx.clean_text(author_match.group(1)) or None
                continue
            published_match = re.match(r"^Published\s*:\s*(.+)$", text, re.I)
            if published_match and published_text is None:
                published_text = hx.clean_text(published_match.group(1)) or None

        if published_text is None:
            header_text = hx.clean_text(header.get_text(" ", strip=True))
            match = re.search(
                r"Published\s*:\s*(.+?)(?:\s+Published\s+by\s*:|$)", header_text, re.I
            )
            if match:
                published_text = hx.clean_text(match.group(1)) or None
        return published_text, author
