"""Reusable HTTP client with timeouts, retries and streaming downloads.

Only the standard ``requests`` library is used. A single instance owns one
``requests.Session`` so TCP/TLS connections are reused across notices and
attachments. Requests are deliberately sequential: the target websites are
small government servers, and sequential processing keeps memory use low on
an 8 GB Windows machine.

The client converts all failures into :class:`HTTPRequestError` with a concise
message. Callers never need to know whether a failure was a timeout, a
connection reset or an HTTP 503 after retries were exhausted.
"""

from __future__ import annotations

import codecs
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlsplit

import requests

LOGGER = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": DEFAULT_USER_AGENT,
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9,ne;q=0.8",
}

RETRYABLE_STATUSES: frozenset[int] = frozenset({408, 425, 429, 500, 502, 503, 504})

# Exceptions that indicate a transient network/transport problem. Invalid
# URLs and missing schemes are handled separately and are never retried.
_TRANSIENT_EXCEPTIONS = (
    requests.exceptions.Timeout,
    requests.exceptions.ConnectionError,
    requests.exceptions.ChunkedEncodingError,
    requests.exceptions.ContentDecodingError,
)
_INVALID_URL_EXCEPTIONS = (
    requests.exceptions.MissingSchema,
    requests.exceptions.InvalidSchema,
    requests.exceptions.InvalidURL,
    requests.exceptions.URLRequired,
)


class HTTPClientError(Exception):
    """Base class for HTTP client failures."""


class HTTPRequestError(HTTPClientError):
    """A request failed after validation, retries or streaming."""

    def __init__(
        self,
        message: str,
        *,
        url: str | None = None,
        status_code: int | None = None,
        attempts: int = 0,
    ) -> None:
        super().__init__(message)
        self.url = url
        self.status_code = status_code
        self.attempts = attempts


@dataclass
class HTTPResult:
    """A fully read HTTP response."""

    url: str
    final_url: str
    status_code: int
    content: bytes
    content_type: str
    elapsed_seconds: float

    @property
    def text(self) -> str:
        """Decode HTML/text bytes robustly (UTF-8 first, declared charset too)."""

        return decode_html_bytes(self.content, self.content_type)


@dataclass
class DownloadResult:
    """Metadata for a streamed download written directly to disk."""

    url: str
    final_url: str
    status_code: int
    bytes_written: int
    content_type: str
    elapsed_seconds: float


def _valid_encoding(name: str | None) -> str | None:
    if not name:
        return None
    name = name.strip().strip("\"'")
    try:
        return codecs.lookup(name).name
    except (LookupError, ValueError):
        return None


def _header_charset(content_type: str | None) -> str | None:
    if not content_type:
        return None
    match = re.search(r"charset\s*=\s*[\"']?\s*([A-Za-z0-9._-]+)", content_type, re.I)
    return match.group(1) if match else None


def _meta_charset(content: bytes) -> str | None:
    head = content[:8192]
    match = re.search(
        br"<meta[^>]+charset\s*=\s*[\"']?\s*([A-Za-z0-9._-]+)", head, re.I
    )
    return match.group(1).decode("ascii", "ignore") if match else None


def decode_html_bytes(content: bytes, content_type: str | None = None) -> str:
    """Decode HTML bytes without crashing on bad encodings.

    Order: BOM, strict UTF-8, explicitly declared charset, then replacement
    decoding. Trying UTF-8 before a declared legacy charset protects against
    the common server misconfiguration ``text/html; charset=ISO-8859-1`` on
    pages that are actually UTF-8 (needed for Devanagari content).
    """

    if not content:
        return ""

    if content.startswith(codecs.BOM_UTF8):
        return content.decode("utf-8-sig", errors="replace")
    # Check UTF-32 before UTF-16: the UTF-32-LE BOM starts with the UTF-16-LE BOM.
    if content.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return content.decode("utf-32", errors="replace")
    if content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return content.decode("utf-16", errors="replace")

    declared = [_valid_encoding(_header_charset(content_type)), _valid_encoding(_meta_charset(content))]
    declared = [encoding for encoding in declared if encoding]

    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        pass

    for encoding in declared:
        try:
            return content.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue

    for encoding in [*declared, "windows-1252"]:
        try:
            return content.decode(encoding, errors="replace")
        except LookupError:
            continue
    return content.decode("utf-8", errors="replace")


def _parse_retry_after(value: str | None) -> float | None:
    """Parse Retry-After seconds or an HTTP date. Returns None if absent."""

    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def _header_value(headers: Mapping[str, Any] | None, name: str) -> str:
    if not headers:
        return ""
    value = headers.get(name)
    if value is None:
        lowered = name.lower()
        for key, candidate in headers.items():
            if str(key).lower() == lowered:
                value = candidate
                break
    return "" if value is None else str(value)


class HTTPClient:
    """Session-based HTTP client shared by all collectors.

    Parameters
    ----------
    timeout:
        ``requests`` timeout: a number or a ``(connect, read)`` tuple.
    max_retries:
        Number of retries *after* the first attempt. Three means up to four
        attempts in total.
    backoff_factor:
        Delay before retry *n* is ``backoff_factor * 2**n`` seconds, capped at
        ``max_backoff``.
    delay_seconds:
        Minimum spacing between requests. Sequential spacing is polite to
        government servers and reduces connection-reset failures.
    session:
        Injectable session (used by tests). When omitted, a new
        ``requests.Session`` is created and owned by this client.
    sleep / clock:
        Injectable for deterministic tests.
    """

    def __init__(
        self,
        *,
        timeout: float | tuple[float, float] = (10.0, 45.0),
        max_retries: int = 3,
        backoff_factor: float = 0.75,
        max_backoff: float = 20.0,
        max_retry_after: float = 30.0,
        retry_statuses: Iterable[int] = RETRYABLE_STATUSES,
        headers: Mapping[str, str] | None = None,
        delay_seconds: float = 0.0,
        session: requests.Session | None = None,
        verify_ssl: bool = True,
        allow_insecure_tls_fallback: bool = True,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max(0, int(max_retries))
        self.backoff_factor = max(0.0, float(backoff_factor))
        self.max_backoff = max(0.0, float(max_backoff))
        self.max_retry_after = max(0.0, float(max_retry_after))
        self.retry_statuses = frozenset(int(status) for status in retry_statuses)
        self.delay_seconds = max(0.0, float(delay_seconds))
        self.verify_ssl = bool(verify_ssl)
        self.allow_insecure_tls_fallback = bool(allow_insecure_tls_fallback)
        self._insecure_hosts: set[str] = set()
        self._sleep = sleep
        self._clock = clock
        self._last_request_started: float | None = None
        self._owns_session = session is None
        self.session = session if session is not None else requests.Session()
        merged_headers = dict(DEFAULT_HEADERS)
        if headers:
            merged_headers.update(headers)
        self.session.headers.update(merged_headers)

    # ------------------------------------------------------------------
    # TLS verification fallback
    # ------------------------------------------------------------------
    @staticmethod
    def _url_host(url: str) -> str:
        try:
            return (urlsplit(url).hostname or "").lower()
        except ValueError:
            return ""

    def _verify_for(self, url: str) -> bool:
        if not self.verify_ssl:
            return False
        return self._url_host(url) not in self._insecure_hosts

    def _allow_insecure_retry(self, url: str, exc: BaseException) -> bool:
        """Fallback for public sites with expired/mismatched certificates.

        Some Nepali government and university sites present incomplete or
        mismatched certificate chains. When ``allow_insecure_tls_fallback`` is
        enabled, a certificate verification failure switches only that host to
        unverified TLS for the rest of the run and retries once immediately.
        Other hosts keep full verification. Set ``--strict-ssl`` to disable.
        """

        if not self.verify_ssl or not self.allow_insecure_tls_fallback:
            return False
        host = self._url_host(url)
        if not host or host in self._insecure_hosts:
            return False
        self._insecure_hosts.add(host)
        try:
            import urllib3

            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:  # pragma: no cover - optional warning suppression
            pass
        LOGGER.warning(
            "TLS certificate verification failed for %s (%s); retrying this host "
            "without certificate verification",
            host,
            type(exc).__name__,
        )
        return True

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def get(self, url: str, *, max_bytes: int | None = None) -> HTTPResult:
        """GET a URL and return the full response body, with retries."""

        started = self._clock()
        attempts = 0
        last_exception: BaseException | None = None

        while attempts <= self.max_retries:
            attempts += 1
            self._throttle()
            try:
                response = self.session.get(
                    url,
                    timeout=self.timeout,
                    allow_redirects=True,
                    verify=self._verify_for(url),
                )
            except _INVALID_URL_EXCEPTIONS as exc:
                raise HTTPRequestError(
                    f"Invalid URL {url!r}: {exc}", url=url, attempts=attempts
                ) from exc
            except requests.exceptions.SSLError as exc:
                if self._allow_insecure_retry(url, exc):
                    attempts -= 1
                    continue
                last_exception = exc
                if attempts <= self.max_retries:
                    self._backoff(attempts - 1)
                    continue
                raise self._transport_error(url, exc, attempts) from exc
            except _TRANSIENT_EXCEPTIONS as exc:
                last_exception = exc
                if attempts <= self.max_retries:
                    self._backoff(attempts - 1)
                    continue
                raise self._transport_error(url, exc, attempts) from exc
            except requests.exceptions.RequestException as exc:
                raise HTTPRequestError(
                    f"Request failed for {url}: {type(exc).__name__}: {exc}",
                    url=url,
                    attempts=attempts,
                ) from exc

            try:
                status = int(response.status_code)
                if status in self.retry_statuses and attempts <= self.max_retries:
                    retry_after = _parse_retry_after(_header_value(response.headers, "Retry-After"))
                    response.close()
                    self._backoff(attempts - 1, retry_after=retry_after)
                    continue
                if not 200 <= status < 300:
                    raise HTTPRequestError(
                        f"HTTP {status} for {url}",
                        url=url,
                        status_code=status,
                        attempts=attempts,
                    )
                try:
                    content = response.content
                except _TRANSIENT_EXCEPTIONS as exc:
                    last_exception = exc
                    if attempts <= self.max_retries:
                        self._backoff(attempts - 1)
                        continue
                    raise self._transport_error(url, exc, attempts) from exc

                if max_bytes is not None and len(content) > max_bytes:
                    raise HTTPRequestError(
                        f"Response from {url} is {len(content)} bytes, exceeding the "
                        f"{max_bytes}-byte limit",
                        url=url,
                        status_code=status,
                        attempts=attempts,
                    )
                return HTTPResult(
                    url=url,
                    final_url=str(getattr(response, "url", None) or url),
                    status_code=status,
                    content=content,
                    content_type=_header_value(response.headers, "Content-Type"),
                    elapsed_seconds=max(0.0, self._clock() - started),
                )
            finally:
                response.close()

        # The loop always returns or raises; this is a defensive fallback.
        raise self._transport_error(url, last_exception or RuntimeError("unknown error"), attempts)

    def download(
        self,
        url: str,
        destination: str | os.PathLike[str],
        *,
        max_bytes: int | None = None,
        chunk_size: int = 64 * 1024,
    ) -> DownloadResult:
        """Stream a URL directly to ``destination`` with retries.

        A partial file is removed if an attempt fails. The destination is
        overwritten on every attempt. ``Content-Length`` is checked before
        writing, and the incoming stream is counted as well so a missing or
        dishonest header cannot bypass ``max_bytes``.
        """

        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        started = self._clock()
        attempts = 0
        last_exception: BaseException | None = None

        while attempts <= self.max_retries:
            attempts += 1
            self._throttle()
            response: requests.Response | None = None
            try:
                try:
                    response = self.session.get(
                        url,
                        timeout=self.timeout,
                        stream=True,
                        allow_redirects=True,
                        verify=self._verify_for(url),
                    )
                except _INVALID_URL_EXCEPTIONS as exc:
                    raise HTTPRequestError(
                        f"Invalid URL {url!r}: {exc}", url=url, attempts=attempts
                    ) from exc
                except requests.exceptions.SSLError as exc:
                    if self._allow_insecure_retry(url, exc):
                        attempts -= 1
                        continue
                    last_exception = exc
                    if attempts <= self.max_retries:
                        self._backoff(attempts - 1)
                        continue
                    raise self._transport_error(url, exc, attempts) from exc
                except _TRANSIENT_EXCEPTIONS as exc:
                    last_exception = exc
                    if attempts <= self.max_retries:
                        self._backoff(attempts - 1)
                        continue
                    raise self._transport_error(url, exc, attempts) from exc
                except requests.exceptions.RequestException as exc:
                    raise HTTPRequestError(
                        f"Request failed for {url}: {type(exc).__name__}: {exc}",
                        url=url,
                        attempts=attempts,
                    ) from exc

                status = int(response.status_code)
                if status in self.retry_statuses and attempts <= self.max_retries:
                    retry_after = _parse_retry_after(_header_value(response.headers, "Retry-After"))
                    response.close()
                    response = None
                    self._backoff(attempts - 1, retry_after=retry_after)
                    continue
                if not 200 <= status < 300:
                    raise HTTPRequestError(
                        f"HTTP {status} for {url}",
                        url=url,
                        status_code=status,
                        attempts=attempts,
                    )

                declared_length = _header_value(response.headers, "Content-Length").strip()
                if max_bytes is not None and declared_length:
                    try:
                        if int(declared_length) > max_bytes:
                            raise HTTPRequestError(
                                f"Attachment at {url} declares {declared_length} bytes, "
                                f"exceeding the {max_bytes}-byte limit",
                                url=url,
                                status_code=status,
                                attempts=attempts,
                            )
                    except ValueError:
                        pass  # Ignore a malformed Content-Length; count bytes instead.

                written = 0
                try:
                    with dest.open("wb") as handle:
                        for chunk in response.iter_content(chunk_size=chunk_size):
                            if not chunk:
                                continue
                            written += len(chunk)
                            if max_bytes is not None and written > max_bytes:
                                raise HTTPRequestError(
                                    f"Download from {url} exceeded the {max_bytes}-byte limit",
                                    url=url,
                                    status_code=status,
                                    attempts=attempts,
                                )
                            handle.write(chunk)
                except _TRANSIENT_EXCEPTIONS as exc:
                    last_exception = exc
                    self._remove_partial(dest)
                    if attempts <= self.max_retries:
                        self._backoff(attempts - 1)
                        continue
                    raise self._transport_error(url, exc, attempts) from exc
                except requests.exceptions.RequestException as exc:
                    last_exception = exc
                    self._remove_partial(dest)
                    if attempts <= self.max_retries:
                        self._backoff(attempts - 1)
                        continue
                    raise self._transport_error(url, exc, attempts) from exc
                except HTTPRequestError:
                    self._remove_partial(dest)
                    raise
                except OSError as exc:
                    self._remove_partial(dest)
                    raise HTTPRequestError(
                        f"Could not write download to {dest}: {exc}",
                        url=url,
                        status_code=status,
                        attempts=attempts,
                    ) from exc

                return DownloadResult(
                    url=url,
                    final_url=str(getattr(response, "url", None) or url),
                    status_code=status,
                    bytes_written=written,
                    content_type=_header_value(response.headers, "Content-Type"),
                    elapsed_seconds=max(0.0, self._clock() - started),
                )
            finally:
                if response is not None:
                    response.close()

        raise self._transport_error(url, last_exception or RuntimeError("unknown error"), attempts)

    def close(self) -> None:
        """Close the underlying session."""

        self.session.close()

    def __enter__(self) -> "HTTPClient":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _throttle(self) -> None:
        now = self._clock()
        if (
            self.delay_seconds > 0.0
            and self._last_request_started is not None
            and now - self._last_request_started < self.delay_seconds
        ):
            self._sleep(self.delay_seconds - (now - self._last_request_started))
            now = self._clock()
        self._last_request_started = now

    def _backoff(self, retry_index: int, retry_after: float | None = None) -> None:
        if retry_after is not None:
            delay = min(self.max_retry_after, max(0.0, retry_after))
        else:
            delay = min(self.max_backoff, self.backoff_factor * (2**retry_index))
        if delay > 0.0:
            self._sleep(delay)

    def _transport_error(
        self, url: str, exc: BaseException, attempts: int
    ) -> HTTPRequestError:
        return HTTPRequestError(
            f"Request to {url} failed after {attempts} attempt(s): "
            f"{type(exc).__name__}: {exc}",
            url=url,
            attempts=attempts,
        )

    @staticmethod
    def _remove_partial(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
