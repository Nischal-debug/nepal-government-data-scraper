"""Shared HTML extraction helpers.

This module deliberately knows nothing about any particular municipality. It
provides:

* robust HTML parsing (malformed markup included),
* clean multi-line page text with Unicode preserved,
* title / date / author / publisher extraction,
* attachment-link discovery and URL normalization.

Website adapters supply selectors from ``config/sources.py`` and add only the
site-specific fields that cannot be expressed as generic selectors.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, Comment, FeatureNotFound, NavigableString, Tag

SUPPORTED_ATTACHMENT_EXTENSIONS: tuple[str, ...] = (
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
)

_SKIP_TAGS = frozenset(
    {
        "script",
        "style",
        "noscript",
        "template",
        "svg",
        "canvas",
        "iframe",
        "object",
        "embed",
        "button",
        "select",
        "textarea",
    }
)
_FALLBACK_CHROME_TAGS = frozenset({"nav", "footer", "aside"})
_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "blockquote",
        "dd",
        "div",
        "dl",
        "dt",
        "figcaption",
        "figure",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "hr",
        "li",
        "main",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tbody",
        "thead",
        "tfoot",
        "tr",
        "ul",
    }
)
_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp"})

_MONTH_RE = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*"
_DATE_FORMATS: tuple[str, ...] = (
    "%d %B %Y, %I:%M %p",
    "%d %B %Y %I:%M %p",
    "%d %b %Y, %I:%M %p",
    "%d %b %Y %I:%M %p",
    "%d %B %Y, %H:%M",
    "%d %b %Y, %H:%M",
    "%d %B %Y",
    "%d %b %Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%d/%m/%Y",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
)


# ---------------------------------------------------------------------------
# Parsing and text cleaning
# ---------------------------------------------------------------------------
def parse_html(html: str | bytes | None) -> BeautifulSoup:
    """Parse HTML with lxml when available, falling back to html.parser."""

    if html is None:
        html = ""
    try:
        return BeautifulSoup(html, "lxml")
    except FeatureNotFound:
        return BeautifulSoup(html, "html.parser")


def clean_text(value: Any) -> str:
    """Collapse all whitespace (including NBSP) to single spaces and strip."""

    if value is None:
        return ""
    text = str(value).replace("\xa0", " ")
    return " ".join(text.split())


def _normalize_multiline(raw: str) -> str:
    raw = raw.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    lines: list[str] = []
    for line in raw.split("\n"):
        line = re.sub(r"[ \t\f\v]+", " ", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _render_text(
    node: Tag | NavigableString,
    *,
    skip_ids: set[int],
    skip_tags: frozenset[str],
) -> str:
    if isinstance(node, Comment):
        return ""
    if isinstance(node, NavigableString):
        return str(node)
    if not isinstance(node, Tag):
        return ""
    if id(node) in skip_ids or node.name in skip_tags:
        return ""
    if node.name == "br":
        return "\n"
    if node.name in {"img", "meta", "link", "input"}:
        return ""

    inner = "".join(
        _render_text(child, skip_ids=skip_ids, skip_tags=skip_tags)
        for child in node.children
    )
    if node.name in _BLOCK_TAGS:
        return f"\n{inner}\n"
    if node.name in {"td", "th"}:
        return f"{inner}\t"
    return inner


def clean_node_text(
    node: Tag,
    *,
    exclude_selectors: Sequence[str] | None = None,
    skip_broad_chrome: bool = False,
) -> str:
    """Return clean multi-line text from a BeautifulSoup node without mutating it."""

    skip_tags = set(_SKIP_TAGS)
    if skip_broad_chrome:
        skip_tags |= _FALLBACK_CHROME_TAGS
    skip_ids: set[int] = set()
    for selector in exclude_selectors or ():
        try:
            skip_ids.update(id(match) for match in node.select(selector))
        except Exception:  # malformed selector should not crash extraction
            continue
    raw = _render_text(node, skip_ids=skip_ids, skip_tags=frozenset(skip_tags))
    return _normalize_multiline(raw)


def _container_text(node: Tag) -> str:
    return clean_node_text(node, skip_broad_chrome=True)


def extract_clean_text(
    html_or_node: str | bytes | Tag,
    *,
    selectors: Sequence[str] | None = None,
    exclude_selectors: Sequence[str] | None = None,
    fallback_to_page: bool = True,
) -> str:
    """Extract clean text from the first matching selector.

    If none of the supplied selectors yields text, ``article``, ``main``,
    ``[role=main]`` and finally ``body`` are tried when ``fallback_to_page`` is
    true. Navigation, footer and aside chrome is skipped during that fallback.
    Missing or malformed elements simply produce an empty string.
    """

    soup = html_or_node if isinstance(html_or_node, Tag) else parse_html(html_or_node)
    # If a Tag was supplied that is itself a soup/root, use it directly.
    root: Tag = soup

    for selector in selectors or ():
        try:
            matches = root.select(selector)
        except Exception:
            continue
        for match in matches:
            text = clean_node_text(
                match,
                exclude_selectors=exclude_selectors,
                skip_broad_chrome=False,
            )
            if text:
                return text

    if not fallback_to_page:
        return ""

    for selector in ("article", "main", "[role='main']", "body"):
        try:
            match = root.select_one(selector)
        except Exception:
            match = None
        if match is not None:
            text = clean_node_text(
                match,
                exclude_selectors=exclude_selectors,
                skip_broad_chrome=True,
            )
            if text:
                return text
    return ""


# ---------------------------------------------------------------------------
# Titles and metadata
# ---------------------------------------------------------------------------
def _selector_value(node: Tag) -> str:
    """Read a meaningful value from a meta/time/normal element."""

    if node.name == "meta":
        return clean_text(node.get("content"))
    if node.name == "time":
        return clean_text(node.get("datetime") or node.get_text(" ", strip=True))
    if node.name in {"img", "area"}:
        return clean_text(node.get("alt"))
    if node.name in {"a", "link"}:
        text = clean_text(node.get_text(" ", strip=True))
        return text or clean_text(node.get("title") or node.get("aria-label"))
    return clean_text(node.get_text(" ", strip=True)) or clean_text(
        node.get("datetime") or node.get("content") or node.get("title")
    )


def _first_selector_value(root: Tag, selectors: Sequence[str] | None) -> str:
    for selector in selectors or ():
        try:
            matches = root.select(selector)
        except Exception:
            continue
        for match in matches:
            value = _selector_value(match)
            if value:
                return value
    return ""


def extract_title(
    html_or_soup: str | bytes | BeautifulSoup | Tag,
    selectors: Sequence[str] | None = None,
) -> str:
    """Return a page title using configured selectors then standard fallbacks."""

    soup = (
        html_or_soup
        if isinstance(html_or_soup, (BeautifulSoup, Tag))
        else parse_html(html_or_soup)
    )
    value = _first_selector_value(soup, selectors)
    if value:
        return value

    # Prefer a meaningful article/main heading over site-wide h1 elements.
    for selector in ("article h1", "main h1", "[role='main'] h1", "h1"):
        for h1 in soup.select(selector):
            candidate = clean_text(h1.get_text(" ", strip=True))
            if candidate:
                return candidate

    meta_value = _first_selector_value(
        soup,
        [
            "meta[property='og:title']",
            "meta[name='twitter:title']",
            "meta[name='title']",
        ],
    )
    if meta_value:
        return meta_value

    if soup.title:
        return clean_text(soup.title.get_text(" ", strip=True))
    return ""


def normalize_date_value(value: Any) -> str | None:
    """Normalize common Gregorian date strings to ISO 8601.

    * Dates with a source-supplied timezone keep that offset.
    * Date-only values stay ``YYYY-MM-DD``.
    * Naive date-times are emitted without inventing a timezone.
    * A non-empty value that cannot be parsed is returned cleaned as-is so
      source information is never silently discarded. Bikram Sambat dates are
      therefore preserved rather than converted.
    """

    text = clean_text(value)
    if not text:
        return None

    # Date only.
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text

    # ISO 8601 date-time (with or without offset).
    try:
        iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
        parsed = datetime.fromisoformat(iso_candidate)
        return parsed.isoformat()
    except ValueError:
        pass

    # Remove ordinal suffixes such as 23rd / 1st.
    candidate = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", text, flags=re.I)
    candidate = re.sub(r"\s+", " ", candidate).strip()
    # Some sites omit the comma between year and time; try both.
    candidates = [candidate]
    if "," not in candidate:
        match = re.match(r"^(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})\s+(.+)$", candidate)
        if match:
            candidates.append(f"{match.group(1)}, {match.group(2)}")

    for item in candidates:
        for fmt in _DATE_FORMATS:
            try:
                parsed = datetime.strptime(item, fmt)
            except ValueError:
                continue
            if "%H" in fmt or "%I" in fmt:
                return parsed.isoformat()
            return parsed.date().isoformat()

    return text


def _json_ld_values(soup: BeautifulSoup) -> list[Any]:
    """Collect JSON-LD objects; malformed blocks are skipped."""

    found: list[Any] = []
    for script in soup.select("script[type='application/ld+json']"):
        raw = script.string or script.get_text() or ""
        raw = raw.strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if isinstance(data, list):
            found.extend(data)
        elif isinstance(data, dict):
            found.append(data)
    return found


def _find_json_ld_key(values: Iterable[Any], key: str) -> str | None:
    for item in values:
        if isinstance(item, dict):
            candidate = item.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
            nested_graph = item.get("@graph")
            if isinstance(nested_graph, (list, dict)):
                nested = _find_json_ld_key(
                    nested_graph if isinstance(nested_graph, list) else [nested_graph],
                    key,
                )
                if nested:
                    return nested
        elif isinstance(item, list):
            nested = _find_json_ld_key(item, key)
            if nested:
                return nested
    return None


def extract_date(
    html_or_soup: str | bytes | BeautifulSoup | Tag,
    selectors: Sequence[str] | None = None,
) -> str | None:
    """Extract and normalize a published date from selectors/meta/time/JSON-LD."""

    soup = (
        html_or_soup
        if isinstance(html_or_soup, (BeautifulSoup, Tag))
        else parse_html(html_or_soup)
    )
    configured = _first_selector_value(soup, selectors)
    if configured:
        return normalize_date_value(configured)

    value = _first_selector_value(
        soup,
        [
            "meta[property='article:published_time']",
            "meta[name='article:published_time']",
            "meta[property='og:article:published_time']",
            "meta[name='pubdate']",
            "meta[name='publish-date']",
            "meta[name='publish_date']",
            "meta[name='date']",
            "meta[itemprop='datePublished']",
            "time[datetime]",
            "time",
        ],
    )
    if value:
        return normalize_date_value(value)

    json_ld_date = _find_json_ld_key(_json_ld_values(soup), "datePublished")
    if json_ld_date:
        return normalize_date_value(json_ld_date)
    return None


def extract_author(
    html_or_soup: str | bytes | BeautifulSoup | Tag,
    selectors: Sequence[str] | None = None,
) -> str | None:
    """Extract an author from configured selectors or standard metadata."""

    soup = (
        html_or_soup
        if isinstance(html_or_soup, (BeautifulSoup, Tag))
        else parse_html(html_or_soup)
    )
    value = _first_selector_value(soup, selectors)
    if not value:
        value = _first_selector_value(
            soup,
            [
                "meta[name='author']",
                "meta[property='article:author']",
                "meta[name='twitter:creator']",
                "[rel='author']",
            ],
        )
    value = clean_text(value)
    return value or None


def extract_publisher(
    html_or_soup: str | bytes | BeautifulSoup | Tag,
    selectors: Sequence[str] | None = None,
) -> str | None:
    """Extract a publisher only when configured or explicitly present in meta."""

    soup = (
        html_or_soup
        if isinstance(html_or_soup, (BeautifulSoup, Tag))
        else parse_html(html_or_soup)
    )
    value = _first_selector_value(soup, selectors)
    if not value:
        value = _first_selector_value(
            soup,
            [
                "meta[name='publisher']",
                "meta[property='article:publisher']",
            ],
        )
    value = clean_text(value)
    return value or None


# ---------------------------------------------------------------------------
# URL and attachment discovery
# ---------------------------------------------------------------------------
def resolve_url(base_url: str, href: str | None) -> str | None:
    """Resolve a link against ``base_url``; return None for non-HTTP links."""

    if not href:
        return None
    href = str(href).strip()
    if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
        return None
    try:
        absolute = urljoin(base_url, href)
        parts = urlsplit(absolute)
    except ValueError:
        return None
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return None
    # Fragments identify positions in a page, not a different attachment.
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def _url_extension(url: str) -> str:
    try:
        path = unquote(urlsplit(url).path)
    except ValueError:
        return ""
    filename = path.rsplit("/", 1)[-1]
    if "." not in filename:
        return ""
    return "." + filename.rsplit(".", 1)[-1].lower()


def _first_srcset_url(srcset: str | None) -> str | None:
    if not srcset:
        return None
    for candidate in srcset.split(","):
        candidate = candidate.strip()
        if candidate:
            return candidate.split()[0]
    return None


def _image_candidates(tag: Tag) -> list[str]:
    candidates: list[str] = []
    for attribute in (
        "src",
        "data-src",
        "data-lazy-src",
        "data-original",
        "data-url",
    ):
        value = tag.get(attribute)
        if isinstance(value, str) and value.strip():
            candidates.append(value.strip())
    srcset = _first_srcset_url(tag.get("srcset") or tag.get("data-srcset"))
    if srcset and srcset not in candidates:
        candidates.append(srcset)
    # Ignore obvious inline data URIs and placeholder sources.
    return [c for c in candidates if not c.lower().startswith("data:")]


def _extract_links_from_node(
    node: Tag,
    *,
    base_url: str,
    include_images: bool,
    extensions: frozenset[str],
) -> list[tuple[str, bool]]:
    """Return ``(absolute_url, is_image_tag)`` candidates from a matched node."""

    results: list[tuple[str, bool]] = []

    def add_anchor(anchor: Tag) -> None:
        url = resolve_url(base_url, anchor.get("href"))
        if url and _url_extension(url) in extensions:
            results.append((url, False))

    def add_image(image: Tag) -> None:
        if not include_images:
            return
        for candidate in _image_candidates(image):
            url = resolve_url(base_url, candidate)
            if url and _url_extension(url) in _IMAGE_EXTENSIONS:
                results.append((url, True))
                break

    if node.name == "a":
        add_anchor(node)
    elif node.name == "img":
        add_image(node)
    else:
        for anchor in node.select("a[href]"):
            add_anchor(anchor)
        if include_images:
            for image in node.select("img"):
                add_image(image)
    return results


def discover_attachment_links(
    html_or_soup: str | bytes | BeautifulSoup | Tag,
    base_url: str,
    *,
    selectors: Sequence[str] | None = None,
    include_images: bool = True,
    extensions: Sequence[str] = SUPPORTED_ATTACHMENT_EXTENSIONS,
) -> list[str]:
    """Find supported attachment URLs within selected page regions.

    Only links whose URL path ends with a supported extension are returned.
    This prevents navigation links, Google Forms links and other web pages
    from being mistaken for downloadable attachments. Order is preserved and
    exact duplicates are removed.
    """

    soup = (
        html_or_soup
        if isinstance(html_or_soup, (BeautifulSoup, Tag))
        else parse_html(html_or_soup)
    )
    allowed = frozenset(extension.lower() for extension in extensions)
    found: list[str] = []
    seen: set[str] = set()

    for selector in selectors or ():
        try:
            matches = soup.select(selector)
        except Exception:
            continue
        for match in matches:
            for url, _ in _extract_links_from_node(
                match,
                base_url=base_url,
                include_images=include_images,
                extensions=allowed,
            ):
                if url not in seen:
                    seen.add(url)
                    found.append(url)
    return found


def dedupe_preserve_order(values: Iterable[str]) -> list[str]:
    """Remove duplicate strings while preserving first-seen order."""

    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


# ---------------------------------------------------------------------------
# High-level page extraction
# ---------------------------------------------------------------------------
def extract_page(
    html: str | bytes,
    url: str,
    *,
    title_selectors: Sequence[str] | None = None,
    content_selectors: Sequence[str] | None = None,
    date_selectors: Sequence[str] | None = None,
    author_selectors: Sequence[str] | None = None,
    publisher_selectors: Sequence[str] | None = None,
    attachment_selectors: Sequence[str] | None = None,
    exclude_selectors: Sequence[str] | None = None,
    include_images: bool = True,
    attachment_extensions: Sequence[str] = SUPPORTED_ATTACHMENT_EXTENSIONS,
) -> dict[str, Any]:
    """Extract generic notice fields from one detail page."""

    soup = parse_html(html)
    return {
        "title": extract_title(soup, title_selectors),
        "published_date": extract_date(soup, date_selectors),
        "author": extract_author(soup, author_selectors),
        "publisher": extract_publisher(soup, publisher_selectors),
        "text": extract_clean_text(
            soup,
            selectors=content_selectors,
            exclude_selectors=exclude_selectors,
        ),
        "attachments": discover_attachment_links(
            soup,
            url,
            selectors=attachment_selectors,
            include_images=include_images,
            extensions=attachment_extensions,
        ),
    }
