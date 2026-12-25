"""Small shared helpers used by the configurable website adapters."""

from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from adapters import NoticeDetail, NoticeStub
from config.sources import SourceConfig
from core import html_extractor as hx

DEFAULT_DATE_LABEL_PREFIXES: tuple[str, ...] = (
    "सिर्जना मिति:",
    "पछिल्लो अद्यावधिक मिति:",
    "प्रकाशित मिति:",
    "Last Updated. :",
    "Last Updated :",
    "Last Updated:",
    "Published :",
    "Published:",
)


def page_url_with_param(listing_url: str, page: int, param: str) -> str:
    """Return ``listing_url`` with its page query parameter set to ``page``."""

    if page <= 1:
        return listing_url
    parts = urlsplit(listing_url)
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key != param
    ]
    query.append((param, str(page)))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def strip_date_label(value: Any, prefixes: Iterable[str]) -> str:
    """Remove a human-readable date label such as ``Published :``."""

    text = hx.clean_text(value)
    for prefix in prefixes or ():
        if not prefix:
            continue
        if text.casefold().startswith(prefix.casefold()):
            return text[len(prefix) :].lstrip(" :-\u0964").strip()
    return text


def normalize_extracted_date(
    value: Any,
    *,
    prefixes: Iterable[str] = DEFAULT_DATE_LABEL_PREFIXES,
) -> str | None:
    """Strip a configured date label and normalize the remaining date value."""

    stripped = strip_date_label(value, prefixes)
    if not stripped:
        return None
    return hx.normalize_date_value(stripped)


def parse_detail_with_selectors(
    source: SourceConfig,
    html: str,
    url: str,
    stub: NoticeStub,
) -> NoticeDetail:
    """Extract one detail/configured page using ``source.settings`` selectors."""

    settings = source.settings
    page = hx.extract_page(
        html,
        url,
        title_selectors=settings.get("title_selectors"),
        content_selectors=settings.get("content_selectors"),
        date_selectors=settings.get("date_selectors"),
        author_selectors=settings.get("author_selectors"),
        publisher_selectors=settings.get("publisher_selectors"),
        attachment_selectors=settings.get("attachment_selectors"),
        exclude_selectors=settings.get("exclude_selectors"),
        include_images=bool(settings.get("include_images", True)),
    )

    prefixes = settings.get("date_label_prefixes", DEFAULT_DATE_LABEL_PREFIXES)
    title = hx.clean_text(page.get("title")) or stub.title
    published_date = normalize_extracted_date(
        page.get("published_date"), prefixes=prefixes
    ) or stub.published_date
    author = hx.clean_text(page.get("author")) or None
    publisher = hx.clean_text(page.get("publisher")) or stub.publisher
    attachments = hx.dedupe_preserve_order(
        [*(page.get("attachments") or []), *(stub.attachment_urls or [])]
    )
    return NoticeDetail(
        title=title,
        published_date=published_date,
        publisher=publisher,
        author=author,
        text=page.get("text") or "",
        attachment_urls=attachments,
    )


def parse_pagination_total_pages(
    soup: Any,
    page_param: str,
    *,
    selector: str = "a[href]",
) -> int | None:
    """Find the highest known page number from links or Livewire controls.

    Supports ordinary ``?<page_param>=N`` anchors and buttons such as
    ``wire:click="gotoPage(N, '<page_param>')"`` used by Livewire paginators
    (for example moha.gov.np).
    """

    max_page: int | None = None

    def remember(number: int) -> None:
        nonlocal max_page
        if number > 0 and (max_page is None or number > max_page):
            max_page = number

    for anchor in soup.select(selector):
        href = anchor.get("href")
        if not isinstance(href, str) or not href:
            continue
        try:
            query = urlsplit(href).query
        except ValueError:
            continue
        for key, value in parse_qsl(query, keep_blank_values=True):
            if key == page_param and value.isdigit():
                remember(int(value))

    for tag in soup.find_all(attrs={"wire:click": True}):
        expression = str(tag.get("wire:click") or "")
        if "gotoPage" not in expression:
            continue
        match = re.search(r"gotoPage\(\s*(\d+)", expression)
        if match:
            remember(int(match.group(1)))
    return max_page


def parse_anchor_title(anchor: Any, title_selector: str | None = None) -> str:
    """Return a clean title from an anchor or a heading inside it."""

    if title_selector:
        try:
            heading = anchor.select_one(title_selector)
        except Exception:
            heading = None
        if heading is not None:
            value = hx.clean_text(heading.get_text(" ", strip=True))
            if value:
                return value
    return hx.clean_text(
        anchor.get_text(" ", strip=True)
        or anchor.get("title")
        or anchor.get("aria-label")
        or ""
    )


def matches_url_regex(url: str, pattern: str | None) -> bool:
    if not pattern:
        return True
    try:
        return re.search(pattern, url) is not None
    except re.error:
        return False
