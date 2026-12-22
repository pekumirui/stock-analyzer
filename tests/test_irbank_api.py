from __future__ import annotations

from datetime import date
from functools import partial

import httpx
import pytest

from app import config, irbank_api


def test_client_sends_the_key_as_bearer_and_pdf_url_is_the_api(monkeypatch) -> None:
    monkeypatch.setattr(config, "IRBANK_API_KEY", "irbk_key_x")
    with irbank_api.client() as http:
        assert http.headers["authorization"] == "Bearer irbk_key_x"
    assert irbank_api.pdf_url("20260212558113") == "https://api.irbank.net/v1/disclosures/20260212558113/pdf"


def test_client_needs_the_key(monkeypatch) -> None:
    monkeypatch.setattr(config, "IRBANK_API_KEY", "")
    with pytest.raises(ValueError, match="IRBANK_API_KEY"):
        irbank_api.client()


def _http(responses: list[httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda req: responses.pop(0)))


def test_get_waits_on_the_minute_limit_and_retries_server_errors(monkeypatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(irbank_api.time, "sleep", waits.append)
    http = _http([
        httpx.Response(429, headers={"retry-after": "7", irbank_api.DAILY_REMAINING: "10"}),
        httpx.Response(503),
        httpx.Response(200, content=b"ok"),
    ])
    assert irbank_api.get(http, "https://x/v1/usage").content == b"ok"
    assert waits == [7, 10]


def test_get_stops_on_the_daily_limit_and_after_repeated_server_errors(monkeypatch) -> None:
    monkeypatch.setattr(irbank_api.time, "sleep", lambda s: None)
    with pytest.raises(irbank_api.DailyLimit):
        irbank_api.get(_http([httpx.Response(429, headers={irbank_api.DAILY_REMAINING: "0"})]), "https://x/a")
    with pytest.raises(irbank_api.Unavailable):
        irbank_api.get(_http([httpx.Response(503) for _ in range(irbank_api.RETRIES)]), "https://x/a")


def test_a_list_cut_by_the_daily_limit_is_not_returned_as_complete() -> None:
    http = _http([
        httpx.Response(200, json={"disclosures": [{"doc_id": "1"}], "next_cursor": "c1"}),
        httpx.Response(429, headers={irbank_api.DAILY_REMAINING: "0"}),
    ])
    with pytest.raises(irbank_api.DailyLimit):
        irbank_api.disclosures(partial(irbank_api.get, http), "7203", date(2000, 1, 1), date(2026, 12, 23))
