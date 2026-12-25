from __future__ import annotations

import pytest
import requests

from core.http_client import (
    HTTPClient,
    HTTPRequestError,
    decode_html_bytes,
)


class FakeResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        content: bytes = b"",
        headers: dict[str, str] | None = None,
        url: str | None = None,
        chunks: list[bytes] | None = None,
        chunk_exception: BaseException | None = None,
        content_exception: BaseException | None = None,
        final_url: str | None = None,
    ) -> None:
        self.status_code = status_code
        self._content = content
        self.headers = headers or {}
        self.url = final_url
        self.request_url = url
        self._chunks = chunks
        self._chunk_exception = chunk_exception
        self.content_exception = content_exception
        self.closed = False

    @property
    def content(self) -> bytes:
        if self.content_exception is not None:
            raise self.content_exception
        return self._content

    def iter_content(self, chunk_size: int = 1024):
        if self._chunks is not None:
            for chunk in self._chunks:
                yield chunk
        else:
            for index in range(0, len(self._content), chunk_size):
                yield self._content[index : index + chunk_size]
        if self._chunk_exception is not None:
            raise self._chunk_exception

    def close(self) -> None:
        self.closed = True


class FakeSession:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.headers: dict[str, str] = {}
        self.calls: list[tuple[str, dict]] = []
        self.closed = False

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if not self.outcomes:
            raise AssertionError(f"Unexpected HTTP request: {url}")
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def close(self) -> None:
        self.closed = True


def make_client(session, **kwargs) -> HTTPClient:
    kwargs.setdefault("max_retries", 2)
    kwargs.setdefault("backoff_factor", 0.5)
    kwargs.setdefault("delay_seconds", 0.0)
    return HTTPClient(session=session, sleep=kwargs.pop("sleep", lambda _: None), **kwargs)


def test_get_success_reuses_session_and_decodes_utf8():
    session = FakeSession(
        [
            FakeResponse(content="सूचना / Notice २०८३".encode("utf-8"), final_url="https://x.test/final"),
            FakeResponse(content=b"second"),
        ]
    )
    client = make_client(session)
    first = client.get("https://x.test/start")
    second = client.get("https://x.test/two")

    assert first.content == "सूचना / Notice २०८३".encode("utf-8")
    assert first.text == "सूचना / Notice २०८३"
    assert first.final_url == "https://x.test/final"
    assert second.content == b"second"
    assert len(session.calls) == 2
    assert "User-Agent" in session.headers
    assert session.closed is False
    client.close()
    assert session.closed is True


def test_get_retries_transient_connection_error_then_succeeds():
    sleeps: list[float] = []
    session = FakeSession(
        [
            requests.exceptions.ConnectionError("connection reset"),
            Response := FakeResponse(content=b"ok"),
        ]
    )
    client = make_client(session, max_retries=2, backoff_factor=0.5, sleep=sleeps.append)
    result = client.get("https://x.test/retry")

    assert result.content == b"ok"
    assert len(session.calls) == 2
    assert sleeps == [0.5]
    assert Response.closed is True


def test_get_retries_503_honouring_retry_after_then_succeeds():
    sleeps: list[float] = []
    session = FakeSession(
        [
            FakeResponse(status_code=503, headers={"Retry-After": "3"}),
            FakeResponse(status_code=200, content=b"recovered"),
        ]
    )
    client = make_client(session, max_retries=2, sleep=sleeps.append)
    result = client.get("https://x.test/retry-after")

    assert result.content == b"recovered"
    assert sleeps == [3.0]


def test_get_404_is_not_retried():
    session = FakeSession([FakeResponse(status_code=404)])
    client = make_client(session, max_retries=3)
    with pytest.raises(HTTPRequestError) as excinfo:
        client.get("https://x.test/missing")

    assert excinfo.value.status_code == 404
    assert excinfo.value.attempts == 1
    assert len(session.calls) == 1
    assert "HTTP 404" in str(excinfo.value)


def test_get_retry_exhaustion_reports_attempts_and_last_error():
    session = FakeSession(
        [
            requests.exceptions.Timeout("slow 1"),
            requests.exceptions.Timeout("slow 2"),
            requests.exceptions.Timeout("slow 3"),
        ]
    )
    client = make_client(session, max_retries=2, backoff_factor=0.25)
    with pytest.raises(HTTPRequestError) as excinfo:
        client.get("https://x.test/timeout")

    assert excinfo.value.attempts == 3
    assert "slow 3" in str(excinfo.value)
    assert len(session.calls) == 3


def test_get_rejects_invalid_url_without_retry():
    calls: list[float] = []
    session = FakeSession([requests.exceptions.MissingSchema("bad url")])
    client = make_client(session, sleep=calls.append)
    with pytest.raises(HTTPRequestError) as excinfo:
        client.get("not-a-url")
    assert excinfo.value.attempts == 1
    assert "Invalid URL" in str(excinfo.value)
    assert calls == []


def test_get_enforces_max_bytes_and_closes_response():
    response = FakeResponse(content=b"x" * 50)
    session = FakeSession([response])
    client = make_client(session)
    with pytest.raises(HTTPRequestError) as excinfo:
        client.get("https://x.test/big", max_bytes=10)
    assert "exceeding" in str(excinfo.value)
    assert response.closed is True


def test_get_retries_when_content_read_is_interrupted():
    interrupted = FakeResponse(content_exception=requests.exceptions.ChunkedEncodingError("cut"))
    good = FakeResponse(content=b"complete")
    session = FakeSession([interrupted, good])
    client = make_client(session, max_retries=1)
    result = client.get("https://x.test/chunked")
    assert result.content == b"complete"
    assert interrupted.closed is True
    assert len(session.calls) == 2


def test_download_streams_to_disk_and_returns_metadata(tmp_path):
    destination = tmp_path / "nested" / "file.pdf"
    response = FakeResponse(
        content=b"",
        chunks=[b"%PDF-1.7 ", b"body"],
        headers={"Content-Type": "application/pdf"},
        final_url="https://cdn.test/final.pdf",
    )
    session = FakeSession([response])
    client = make_client(session)
    result = client.download("https://cdn.test/a.pdf", destination, chunk_size=4)

    assert destination.read_bytes() == b"%PDF-1.7 body"
    assert result.bytes_written == 13
    assert result.final_url == "https://cdn.test/final.pdf"
    assert result.content_type == "application/pdf"
    assert session.calls[0][1]["stream"] is True
    assert response.closed is True


def test_download_retries_partial_transfer_and_removes_partial(tmp_path):
    destination = tmp_path / "file.pdf"
    first = FakeResponse(chunks=[b"partial"], chunk_exception=requests.exceptions.ConnectionError("reset"))
    second = FakeResponse(chunks=[b"complete"])
    session = FakeSession([first, second])
    client = make_client(session, max_retries=1)

    result = client.download("https://cdn.test/a.pdf", destination)
    assert destination.read_bytes() == b"complete"
    assert result.bytes_written == 8
    assert len(session.calls) == 2


def test_download_max_bytes_from_content_length_writes_nothing(tmp_path):
    destination = tmp_path / "file.bin"
    response = FakeResponse(headers={"Content-Length": "1000"})
    session = FakeSession([response])
    client = make_client(session)
    with pytest.raises(HTTPRequestError) as excinfo:
        client.download("https://cdn.test/big.bin", destination, max_bytes=100)

    assert "exceeding" in str(excinfo.value)
    assert not destination.exists()
    assert response.closed is True


def test_download_max_bytes_while_streaming_deletes_partial(tmp_path):
    destination = tmp_path / "file.bin"
    chunks = [b"a" * 70, b"b" * 70]
    response = FakeResponse(chunks=chunks)
    session = FakeSession([response])
    client = make_client(session)
    with pytest.raises(HTTPRequestError) as excinfo:
        client.download("https://cdn.test/big.bin", destination, max_bytes=100)

    assert "exceeded" in str(excinfo.value)
    assert not destination.exists()
    assert response.closed is True


def test_download_http_error_is_not_retried(tmp_path):
    destination = tmp_path / "file.bin"
    session = FakeSession([FakeResponse(status_code=404)])
    client = make_client(session, max_retries=3)
    with pytest.raises(HTTPRequestError):
        client.download("https://cdn.test/missing.bin", destination)
    assert len(session.calls) == 1
    assert not destination.exists()


def test_download_retry_after_header_on_429(tmp_path):
    sleeps: list[float] = []
    destination = tmp_path / "file.bin"
    session = FakeSession(
        [
            FakeResponse(status_code=429, headers={"Retry-After": "1.5"}),
            FakeResponse(chunks=[b"ok"]),
        ]
    )
    client = make_client(session, max_retries=1, sleep=sleeps.append)
    result = client.download("https://cdn.test/file.bin", destination)
    assert destination.read_bytes() == b"ok"
    assert result.bytes_written == 2
    assert sleeps == [1.5]


def test_decode_html_bytes_prefers_utf8_even_when_header_claims_latin1():
    raw = "सूचना".encode("utf-8")
    text = decode_html_bytes(raw, "text/html; charset=ISO-8859-1")
    assert text == "सूचना"


def test_decode_html_bytes_handles_meta_charset_and_bom():
    nepali = "सूचना"
    windows = nepali.encode("utf-8")
    # Invalid UTF-8 for cp1252, with a meta declaration.
    cp1252_bytes = ("<html><head><meta charset='windows-1252'></head><body>caf\xe9</body></html>").encode(
        "latin-1"
    )
    assert "café" in decode_html_bytes(cp1252_bytes)
    assert decode_html_bytes(b"\xef\xbb\xbf" + windows) == nepali
    assert decode_html_bytes(b"") == ""


def test_parse_retry_after_http_date():
    from core.http_client import _parse_retry_after

    future = "Wed, 21 Oct 2099 07:28:00 GMT"
    seconds = _parse_retry_after(future)
    assert seconds is not None and seconds > 0
    assert _parse_retry_after("bogus") is None
    assert _parse_retry_after(None) is None
