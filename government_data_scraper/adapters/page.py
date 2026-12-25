"""Adapter for curated, directly configured pages (scholarships/universities).

Each configured entry is treated as one discoverable record. Its page is
fetched and parsed with configured selectors using the same notice schema and
attachment extraction pipeline as every other source. Entries are data, not
hard-coded site logic.
"""

from __future__ import annotations

from typing import Any

from adapters import ListingPage, NoticeDetail, NoticeStub
from adapters.common import parse_detail_with_selectors
from config.sources import SourceConfig
from core.http_client import HTTPClient


class DirectPageAdapter:
    """Serve configured URLs as notices and parse them on demand."""

    def __init__(self, source: SourceConfig, http_client: HTTPClient | None) -> None:
        self.source = source
        self.http = http_client

    def _entries(self) -> list[NoticeStub]:
        entries: list[Any] = list(self.source.setting("entries", []) or [])
        stubs: list[NoticeStub] = []
        seen: set[str] = set()
        for entry in entries:
            if isinstance(entry, str):
                url, title = entry, ""
            elif isinstance(entry, dict):
                url = str(entry.get("url") or "")
                title = str(entry.get("title") or "")
            else:
                continue
            url = url.strip()
            if not url or url in seen:
                continue
            seen.add(url)
            stubs.append(NoticeStub(notice_url=url, title=title))
        return stubs

    def discover_notices(self, page: int = 1) -> ListingPage:
        if page > 1:
            return ListingPage(notices=[], current_page=page, has_more=False, total_pages=1)
        stubs = self._entries()
        return ListingPage(
            notices=stubs,
            current_page=1,
            has_more=False,
            total_pages=1,
        )

    def parse_notice(self, html: str, url: str, stub: NoticeStub) -> NoticeDetail:
        return parse_detail_with_selectors(self.source, html, url, stub)
