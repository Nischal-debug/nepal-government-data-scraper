from __future__ import annotations

import pytest
import requests

from core.http_client import HTTPClient, HTTPRequestError
from tests.test_http_client import FakeResponse, FakeSession, make_client


def test_ssl_error_falls_back_to_unverified_tls_for_that_host_only():
    session = FakeSession(
        [
            requests.exceptions.SSLError("certificate verify failed"),
            FakeResponse(content=b"first"),
            FakeResponse(content=b"second"),
            FakeResponse(content=b"other"),
        ]
    )
    client = make_client(session, max_retries=1)

    assert client.get("https://bad.test/one").content == b"first"
    assert session.calls[0][1]["verify"] is True
    assert session.calls[1][1]["verify"] is False
    # The insecure decision is remembered for the same host.
    assert client.get("https://bad.test/two").content == b"second"
    assert session.calls[2][1]["verify"] is False
    # Other hosts still use certificate verification.
    assert client.get("https://good.test/").content == b"other"
    assert session.calls[3][1]["verify"] is True
    assert len(session.calls) == 4


def test_ssl_fallback_can_be_disabled():
    session = FakeSession(
        [
            requests.exceptions.SSLError("certificate verify failed"),
            requests.exceptions.SSLError("certificate verify failed"),
        ]
    )
    client = make_client(
        session,
        max_retries=1,
        verify_ssl=True,
        allow_insecure_tls_fallback=False,
    )

    with pytest.raises(HTTPRequestError) as excinfo:
        client.get("https://bad.test/one")
    assert excinfo.value.attempts == 2
    assert all(call[1]["verify"] is True for call in session.calls)
