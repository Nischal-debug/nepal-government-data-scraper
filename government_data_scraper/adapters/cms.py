"""Configurable adapter for the shared Nepali municipal/ministry CMS.

Many Nepali municipality and federal ministry websites run the same CMS:

* category/listing pages contain ``div.grid__card`` cards with a
  ``h3.card__title`` anchor to ``/content/<id>/<slug>/`` and a date in
  ``.post__date``;
* pagination uses ``?page=N`` links and ``.pagination__btn``;
* detail pages put the title in ``h1.news__title``, the body in
  ``.details__desc`` and downloadable documents in
  ``.detail-secondary-pdfs``.

The selectors and URL patterns are configurable through
``SourceConfig.settings`` so site variations need configuration rather than
new adapter classes. No notice text is translated, summarized or invented.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from urllib.parse import urljoin, urlsplit

from adapters import ListingPage, NoticeDetail, NoticeStub
from adapters.common import (
    DEFAULT_DATE_LABEL_PREFIXES,
    matches_url_regex,
    page_url_with_param,
    parse_detail_with_selectors,
    parse_pagination_total_pages,
)
from config.sources import SourceConfig
from core import html_extractor as hx
from core.http_client import HTTPClient

DEFAULT_NOTICE_URL_REGEX = r"/content/\d+(?:/|$)"

# Shared detail-page selectors for the municipal/ministry CMS. Sites can
# override any key in ``SourceConfig.settings``.
DEFAULT_DETAIL_SELECTORS: dict[str, Any] = {
    "title_selectors": ["h1.news__title", ".news__title", "h1"],
    "content_selectors": [
        ".detail__page-desc .details__desc",
        ".details__desc",
        ".detail__page-desc",
    ],
    "date_selectors": [
        ".post__meta .meta.date p:first-of-type",
        ".post__meta .meta.date",
        ".meta.date",
        "time[datetime]",
    ],
    "attachment_selectors": [
        ".detail-secondary-pdfs__download",
        ".detail-secondary-pdfs a[href]",
        ".details__desc a[href]",
        ".details__desc img",
        ".detail__page-desc a[href]",
        ".detail__page-desc img",
    ],
    "date_label_prefixes": DEFAULT_DATE_LABEL_PREFIXES,
}


class CMSAdapter:
    """Adapter driven entirely by selectors/settings in ``SourceConfig``."""

    def __init__(self, source: SourceConfig, http_client: HTTPClient | None) -> None:
        self.source = source
        self.http = http_client

    def _setting(self, name: str, default: Any = None) -> Any:
        return self.source.setting(name, default)

    def _page_url(self, page: int) -> str:
        param = str(self._setting("pagination_param", "page"))
        return page_url_with_param(self.source.listing_url, page, param)

    def discover_notices(self, page: int = 1) -> ListingPage:
        if self.http is None:
            raise RuntimeError("CMSAdapter.discover_notices requires an HTTP client")
        result = self.http.get(self._page_url(page))
        return self.parse_listing(result.text, page=page)

    # ------------------------------------------------------------------
    # Listing/discovery
    # ------------------------------------------------------------------
    def parse_listing(self, html: str, page: int = 1) -> ListingPage:
        """Parse one listing page and return notice stubs."""

        soup = hx.parse_html(html)
        item_selector = str(self._setting("item_selector", ".grid__card"))
        title_selector = str(
            self._setting("title_selector", "h3.card__title, .card__title")
        )
        date_selector = str(
            self._setting("date_selector", ".post__date, .meta.post__date")
        )
        url_regex = str(
            self._setting("notice_url_regex", DEFAULT_NOTICE_URL_REGEX)
        )
        base = self.source.listing_url

        notices: list[NoticeStub] = []
        seen: set[str] = set()
        for card in soup.select(item_selector):
            notice_url: str | None = None
            title = ""
            title_element = None
            try:
                title_element = card.select_one(title_selector)
            except Exception:
                title_element = None

            for anchor in card.select("a[href]"):
                candidate = hx.resolve_url(base, anchor.get("href"))
                if not candidate or not matches_url_regex(candidate, url_regex):
                    continue
                anchor_text = hx.clean_text(anchor.get_text(" ", strip=True))
                if notice_url is None:
                    notice_url = candidate
                if anchor_text:
                    notice_url = candidate
                    title = anchor_text
                    break

            if not notice_url or notice_url in seen:
                continue

            if title_element is not None:
                heading = hx.clean_text(title_element.get_text(" ", strip=True))
                if heading:
                    title = heading
            if not title:
                anchor = card.select_one("a[href]")
                if anchor is not None:
                    title = hx.clean_text(
                        anchor.get_text(" ", strip=True)
                        or anchor.get("title")
                        or anchor.get("aria-label")
                        or ""
                    )
            if not title:
                continue

            published_date = None
            if date_selector:
                try:
                    date_element = card.select_one(date_selector)
                except Exception:
                    date_element = None
                if date_element is not None:
                    published_date = hx.normalize_date_value(
                        date_element.get_text(" ", strip=True)
                    )

            seen.add(notice_url)
            notices.append(
                NoticeStub(
                    notice_url=notice_url,
                    title=title,
                    published_date=published_date,
                )
            )

        param = str(self._setting("pagination_param", "page"))
        total_pages = parse_pagination_total_pages(soup, param)
        next_selector = str(
            self._setting(
                "next_page_selector",
                ".pagination__btn.next__pagination, a[rel='next']",
            )
        )
        try:
            next_element = soup.select_one(next_selector)
        except Exception:
            next_element = None
        if total_pages is not None:
            has_more = page < total_pages and bool(notices)
        else:
            has_more = next_element is not None and bool(notices)

        return ListingPage(
            notices=notices,
            current_page=page,
            has_more=has_more,
            total_pages=total_pages,
        )

    # ------------------------------------------------------------------
    # Detail page
    # ------------------------------------------------------------------
    def parse_notice(self, html: str, url: str, stub: NoticeStub) -> NoticeDetail:
        merged_settings = {**DEFAULT_DETAIL_SELECTORS, **self.source.settings}
        source = replace(self.source, settings=merged_settings)
        return parse_detail_with_selectors(source, html, url, stub)
