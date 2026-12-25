"""Adapter for the Ministry of Law, Justice and Parliamentary Affairs.

The ``/notice`` page renders notice cards server-side and appends the modal
markup containing full notice text and PDF links *after* the closing
``</html>`` tag. lxml drops trailing markup after ``</html>``, so this adapter
parses with ``html.parser`` for this site.

Because the modal markup has no standalone URL, each notice stub uses the
page anchor URL ``/notice#notice-modal-N``. Fetching it returns the listing
page, and ``parse_notice`` uses the stub's fragment to select the matching
modal and extract its raw text and document links.
"""

from __future__ import annotations

import html as html_lib
import re
from typing import Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from adapters import ListingPage, NoticeDetail, NoticeStub
from config.sources import SourceConfig
from core import html_extractor as hx
from core.http_client import HTTPClient

_WINDOW_OPEN_RE = re.compile(r"window\.open\(\s*['\"]([^'\"]+)['\"]")


def _parse_with_html_parser(html: str) -> BeautifulSoup:
    return BeautifulSoup(html or "", "html.parser")


class MOLJPAAdapter:
    """Adapter for moljpa.gov.np/notice (modal-based notices)."""

    def __init__(self, source: SourceConfig, http_client: HTTPClient | None) -> None:
        self.source = source
        self.http = http_client

    def discover_notices(self, page: int = 1) -> ListingPage:
        if page > 1:
            return ListingPage(notices=[], current_page=page, has_more=False, total_pages=1)
        if self.http is None:
            raise RuntimeError("MOLJPAAdapter.discover_notices requires an HTTP client")
        result = self.http.get(self.source.listing_url)
        return self.parse_listing(result.text, page=1)

    def parse_listing(self, html: str, page: int = 1) -> ListingPage:
        soup = _parse_with_html_parser(html)
        seen: set[str] = set()
        notices: list[NoticeStub] = []
        base = self.source.listing_url.split("#", 1)[0]
        for card in soup.select(".notice__card[data-bs-target]"):
            target = str(card.get("data-bs-target") or "").strip()
            if not target.startswith("#"):
                continue
            modal_id = target[1:]
            notice_url = f"{base}#{modal_id}"
            if notice_url in seen:
                continue
            heading = card.select_one("h3")
            title = hx.clean_text(
                heading.get_text(" ", strip=True) if heading is not None else ""
            )
            if not title:
                continue
            date_element = card.select_one(".date")
            published_date = None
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
        return ListingPage(
            notices=notices,
            current_page=1,
            has_more=False,
            total_pages=1,
        )

    @staticmethod
    def _modal_id_from_stub(stub: NoticeStub) -> str | None:
        fragment = urlsplit(stub.notice_url or "").fragment
        return fragment or None

    def parse_notice(self, html: str, url: str, stub: NoticeStub) -> NoticeDetail:
        soup = _parse_with_html_parser(html)
        modal_id = self._modal_id_from_stub(stub)
        modal = soup.find(id=modal_id) if modal_id else None
        if modal is None:
            return NoticeDetail(
                title=stub.title,
                published_date=stub.published_date,
                text="",
                attachment_urls=list(stub.attachment_urls),
            )

        heading = modal.select_one("h3")
        title = hx.clean_text(
            heading.get_text(" ", strip=True) if heading is not None else ""
        ) or stub.title
        date_element = modal.select_one(".date")
        published_date = None
        if date_element is not None:
            published_date = hx.normalize_date_value(
                date_element.get_text(" ", strip=True)
            )
        published_date = published_date or stub.published_date

        body = modal.select_one(".modal-body") or modal
        text = hx.clean_text(
            hx.extract_clean_text(body, selectors=[".notice__text"], fallback_to_page=False)
            or body.get_text(" ", strip=True)
        )

        attachment_urls: list[str] = []
        base = self.source.base_url.rstrip("/") + "/"
        raw_modal = str(modal)
        candidates: list[str] = []
        for match in _WINDOW_OPEN_RE.finditer(raw_modal):
            candidates.append(html_lib.unescape(match.group(1)))
        for anchor in modal.select("a[href]"):
            href = anchor.get("href")
            if isinstance(href, str) and href:
                candidates.append(href)
        for candidate in candidates:
            absolute = hx.resolve_url(base, candidate.strip())
            if not absolute:
                continue
            try:
                path = urlsplit(absolute).path.lower()
            except ValueError:
                continue
            if path.endswith(hx.SUPPORTED_ATTACHMENT_EXTENSIONS):
                attachment_urls.append(absolute)
        attachment_urls = hx.dedupe_preserve_order(
            [*attachment_urls, *(stub.attachment_urls or [])]
        )

        return NoticeDetail(
            title=title,
            published_date=published_date,
            publisher=stub.publisher,
            author=None,
            text=text,
            attachment_urls=attachment_urls,
        )
