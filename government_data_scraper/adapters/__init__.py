"""Website adapters and their small shared data structures.

Only website-specific listing/detail parsing lives under ``adapters``. The
collector and document extraction engine are source-independent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from config.sources import SourceConfig

if TYPE_CHECKING:  # pragma: no cover - typing only
    from core.http_client import HTTPClient


@dataclass
class NoticeStub:
    """A notice discovered on a listing/archive page, before its detail is fetched."""

    notice_url: str
    title: str = ""
    published_date: str | None = None
    publisher: str | None = None
    attachment_urls: list[str] = field(default_factory=list)
    is_listing_only: bool = False


@dataclass
class ListingPage:
    """One listing page returned by an adapter's discovery method."""

    notices: list[NoticeStub]
    current_page: int = 1
    has_more: bool = False
    total_pages: int | None = None


@dataclass
class NoticeDetail:
    """Fields extracted from a notice detail page by an adapter."""

    title: str = ""
    published_date: str | None = None
    publisher: str | None = None
    author: str | None = None
    text: str = ""
    attachment_urls: list[str] = field(default_factory=list)


class NoticeAdapter(Protocol):
    """Interface every website adapter implements."""

    def discover_notices(self, page: int = 1) -> ListingPage: ...

    def parse_notice(self, html: str, url: str, stub: NoticeStub) -> NoticeDetail: ...


def create_adapter(source: SourceConfig, http_client: "HTTPClient") -> NoticeAdapter:
    """Instantiate the adapter named by ``source.adapter``."""

    if source.adapter == "kmc":
        from adapters.kmc import KMCAdapter

        return KMCAdapter(source, http_client)
    if source.adapter == "lmc":
        from adapters.lmc import LMCAdapter

        return LMCAdapter(source, http_client)
    if source.adapter == "cms":
        from adapters.cms import CMSAdapter

        return CMSAdapter(source, http_client)
    if source.adapter == "html":
        from adapters.html_listing import HTMLListingAdapter

        return HTMLListingAdapter(source, http_client)
    if source.adapter == "page":
        from adapters.page import DirectPageAdapter

        return DirectPageAdapter(source, http_client)
    if source.adapter == "moljpa":
        from adapters.moljpa import MOLJPAAdapter

        return MOLJPAAdapter(source, http_client)
    raise ValueError(
        f"Unknown adapter {source.adapter!r} for source {source.key!r}. "
        "Register it in adapters.create_adapter."
    )
