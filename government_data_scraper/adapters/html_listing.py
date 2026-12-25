"""Configurable HTML listing adapter for non-CMS municipal/ministry sites.

Supports two common patterns through settings:

* card grids such as Kirtipur's ``/announcements`` page;
* table/list rows such as the Home Ministry's ``/page/notice`` table.

The listing page, optional direct attachments (table file columns), detail
selectors, and pagination parameter are all supplied by ``SourceConfig``.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from adapters import ListingPage, NoticeDetail, NoticeStub
from adapters.common import (
    matches_url_regex,
    normalize_extracted_date,
    page_url_with_param,
    parse_detail_with_selectors,
    parse_pagination_total_pages,
    parse_anchor_title,
)
from config.sources import SourceConfig
from core import html_extractor as hx
from core.http_client import HTTPClient


def _supported_attachment(url: str) -> bool:
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    return path.endswith(hx.SUPPORTED_ATTACHMENT_EXTENSIONS)


class HTMLListingAdapter:
    """Generic selector-driven listing + detail adapter."""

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
            raise RuntimeError(
                "HTMLListingAdapter.discover_notices requires an HTTP client"
            )
        result = self.http.get(self._page_url(page))
        return self.parse_listing(result.text, page=page)

    def parse_listing(self, html: str, page: int = 1) -> ListingPage:
        soup = hx.parse_html(html)
        item_selector = str(self._setting("item_selector", ".grid-item"))
        link_selector = str(self._setting("link_selector", "a[href]"))
        title_selector = self._setting("title_selector")
        url_regex = self._setting("notice_url_regex")
        date_selector = self._setting("date_selector")
        date_regex = self._setting("listing_date_regex")
        attachment_selector = self._setting("attachment_selector")
        date_prefixes = self._setting("date_label_prefixes")
        base = self.source.listing_url

        notices: list[NoticeStub] = []
        seen: set[str] = set()

        for item in soup.select(item_selector):
            notice_url: str | None = None
            title = ""
            chosen_anchor = None

            anchors = item.select(link_selector)
            # Prefer an anchor that carries a visible title.
            for anchor in anchors:
                candidate = hx.resolve_url(base, anchor.get("href"))
                if not candidate or not matches_url_regex(candidate, str(url_regex or "")):
                    continue
                candidate_title = parse_anchor_title(
                    anchor, str(title_selector) if title_selector else None
                )
                if candidate_title:
                    notice_url = candidate
                    title = candidate_title
                    chosen_anchor = anchor
                    break
                if notice_url is None:
                    notice_url = candidate
                    chosen_anchor = anchor

            if not notice_url or notice_url in seen:
                continue

            if not title and chosen_anchor is not None:
                title = parse_anchor_title(
                    chosen_anchor, str(title_selector) if title_selector else None
                )
            if not title and title_selector:
                try:
                    heading = item.select_one(str(title_selector))
                except Exception:
                    heading = None
                if heading is not None:
                    title = hx.clean_text(heading.get_text(" ", strip=True))
            if not title:
                continue

            published_date = None
            if date_selector:
                try:
                    date_element = item.select_one(str(date_selector))
                except Exception:
                    date_element = None
                if date_element is not None:
                    published_date = normalize_extracted_date(
                        date_element.get_text(" ", strip=True),
                        prefixes=date_prefixes if date_prefixes is not None else (),
                    )
            if published_date is None and date_regex:
                import re

                match = re.search(str(date_regex), item.get_text(" ", strip=True))
                if match:
                    published_date = hx.normalize_date_value(match.group(0))

            attachments: list[str] = []
            if attachment_selector:
                for element in item.select(str(attachment_selector)):
                    href = element.get("href") or element.get("src")
                    if not href:
                        continue
                    candidate = hx.resolve_url(base, href)
                    if candidate and _supported_attachment(candidate):
                        attachments.append(candidate)
            attachments = hx.dedupe_preserve_order(attachments)

            seen.add(notice_url)
            notices.append(
                NoticeStub(
                    notice_url=notice_url,
                    title=title,
                    published_date=published_date,
                    attachment_urls=attachments,
                )
            )

        param = str(self._setting("pagination_param", "page"))
        total_pages = parse_pagination_total_pages(soup, param)
        next_selector = str(
            self._setting("next_page_selector", "a[rel='next']")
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

    def parse_notice(self, html: str, url: str, stub: NoticeStub) -> NoticeDetail:
        return parse_detail_with_selectors(self.source, html, url, stub)
