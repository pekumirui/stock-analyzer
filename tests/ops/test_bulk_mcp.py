from __future__ import annotations

import gzip
import json
import os
import sqlite3
import sys
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import analyst_mcp
import bulk_tools
import oauth

from app.bulk.datasets import DATASETS
from app.paper_trade import accounts
from app.paper_trade import db as pt_db

BASE = "https://kabukpi.com"
MONTH = "td/list/historical/2026/td_list_202611.csv.gz"
DAY = "td/list/live/td_list_20261224.csv.gz"
UNDATED = "monthly/values/undated/monthly_values_undated.csv.gz"
CONTENTS = {
    MONTH: b"november",
    "td/list/live/td_list_20261201.csv.gz": b"first",
    DAY: b"eve",
    "monthly/values/historical/2026/monthly_values_202611.csv.gz": b"values",
    UNDATED: b"undated",
}


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MCP_APP_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path / "data"))
    for name in ("MCP_OAUTH_DB", "PAPER_TRADE_DB"):
        monkeypatch.delenv(name, raising=False)
    for key, text in CONTENTS.items():
        path = tmp_path / "data/bulk" / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(text, mtime=0))
        os.utime(path, (1_800_000_000, 1_800_000_000))
    (tmp_path / "data/bulk/td/list/.built").touch()
    (tmp_path / "data/bulk" / f"{DAY}.part").write_bytes(b"half")
    return tmp_path


@pytest.fixture
def tokens(root: Path) -> dict[str, str]:
    engine = pt_db.open_engine(pt_db.db_path(root))
    return {
        acct: accounts.create(engine, accounts.Opening(acct, acct, date(2026, 12, 16), date(2026, 12, 15), 2900.0))
        for acct in ("claude-1", "gpt-1")
    }


@pytest.fixture
def client(root: Path) -> TestClient:
    return TestClient(analyst_mcp.create_app(root), base_url=BASE)


def _call(client: TestClient, token: str, name: str, **args: Any) -> tuple[str, bool]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
    result = client.post("/analyst/mcp", json=body, headers={"Authorization": f"Bearer {token}"}).json()["result"]
    return result["content"][0]["text"], result["isError"]


def _list(client: TestClient, token: str, **args: str) -> dict:
    text, is_error = _call(client, token, "bulk_list", **args)
    assert not is_error, text
    return json.loads(text)


def _get(client: TestClient, token: str, **args: Any) -> dict:
    text, is_error = _call(client, token, "bulk_get", **args)
    assert not is_error, text
    return json.loads(text)


def _changed(url: str, **changes: str | None) -> str:
    query = {**dict(parse_qsl(urlsplit(url).query)), **changes}
    return urlsplit(url)._replace(query=urlencode({k: v for k, v in query.items() if v is not None})).geturl()


def _reads(root: Path) -> list[tuple]:
    with sqlite3.connect(pt_db.db_path(root)) as conn:
        return conn.execute("SELECT account_id, tool, args FROM pt_reads ORDER BY read_id").fetchall()


def test_a_listed_file_downloads_with_the_listed_size_and_time(client: TestClient, tokens: dict[str, str]) -> None:
    listed = _list(client, tokens["claude-1"], dataset="td/list")
    assert [f["Key"] for f in listed["data"]] == [MONTH, "td/list/live/td_list_20261201.csv.gz", DAY]
    for file in listed["data"]:
        got = _get(client, tokens["claude-1"], key=file["Key"])
        assert {k: got[k] for k in file} == file == {**file, "LastModified": "2027-01-15T08:00:00+00:00"}
        reply = client.get(got["url"])
        assert reply.status_code == 200
        assert len(reply.content) == file["Size"] == int(reply.headers["content-length"])
        assert gzip.decompress(reply.content) == CONTENTS[file["Key"]]


@pytest.mark.parametrize("keys", [[DAY, MONTH, DAY], f"{DAY},{MONTH}"])
def test_several_keys_give_one_url_each_in_the_asked_order(client: TestClient, tokens: dict[str, str], keys) -> None:
    got = _get(client, tokens["claude-1"], keys=keys)["data"]
    assert [f["Key"] for f in got] == [DAY, MONTH]
    for file in got:
        assert gzip.decompress(client.get(file["url"]).content) == CONTENTS[file["Key"]]


@pytest.mark.parametrize(("args", "said"), [
    ({"keys": [DAY, "td/list/live/td_list_20261225.csv.gz"]}, "td_list_20261225"),
    ({"keys": [DAY, "../paper_trade/paper_trade.db"]}, "paper_trade.db"),
    ({"keys": [DAY], "key": MONTH}, "一緒に使えない"),
    ({"keys": [f"{DAY}{n}" for n in range(51)]}, "50 個まで"),
])
def test_several_keys_are_refused_whole_when_one_is_wrong(client: TestClient, tokens: dict[str, str], args, said) -> None:
    text, is_error = _call(client, tokens["claude-1"], "bulk_get", **args)
    assert is_error and said in text and "url" not in text


def test_a_download_is_a_plain_gzip_file_that_no_cache_keeps(client: TestClient, tokens: dict[str, str]) -> None:
    url = _get(client, tokens["claude-1"], key=DAY)["url"]
    assert url.startswith(f"{BASE}/analyst/bulk?")
    assert not [t for t in tokens.values() if t in url or accounts.token_hash(t) in url]
    for reply in (client.get(url), client.head(url), client.get(f"{BASE}/analyst/bulk")):
        assert "no-store" in reply.headers["cache-control"]
        assert reply.headers["cloudflare-cdn-cache-control"] == "no-store"
        assert "content-encoding" not in reply.headers
    assert client.get(url).headers["content-type"] == "application/gzip"
    assert client.get(url).headers["content-disposition"] == 'attachment; filename="td_list_20261224.csv.gz"'


def test_the_list_describes_every_column(client: TestClient, tokens: dict[str, str]) -> None:
    listed = _list(client, tokens["claude-1"], date="2026-11")
    assert listed["datasets"].keys() == DATASETS.keys()
    for name, about in listed["datasets"].items():
        assert about["about"] and about["columns"] == DATASETS[name].columns
    assert listed["datasets"]["td/list"]["CheckedAt"] and listed["datasets"]["fins/segments"]["CheckedAt"] is None


@pytest.mark.parametrize(("args", "keys"), [
    ({"dataset": "td/list", "from": "2026-12"}, ["td/list/live/td_list_20261201.csv.gz", DAY]),
    ({"dataset": "/td/list", "to": "20261130"}, [MONTH]),
    ({"dataset": "td/list", "from": "2026-11-20", "to": "2026-12-01"}, [MONTH, "td/list/live/td_list_20261201.csv.gz"]),
    ({"dataset": "td/list", "from": "202701"}, []),
    ({"date": "2026-12-24"}, [UNDATED, DAY]),
    ({"dataset": "monthly/values", "from": "2030-01"}, [UNDATED]),
])
def test_the_period_picks_the_files_that_cover_it(client: TestClient, tokens: dict[str, str], args: dict, keys: list[str]) -> None:
    assert [f["Key"] for f in _list(client, tokens["claude-1"], **args)["data"]] == keys


def test_a_dataset_and_a_date_name_one_file(client: TestClient, tokens: dict[str, str]) -> None:
    assert _get(client, tokens["claude-1"], dataset="td/list", date="2026-12-24")["Key"] == DAY
    assert _get(client, tokens["claude-1"], dataset="td/list", date="202611")["Key"] == MONTH
    assert _get(client, tokens["claude-1"], dataset="monthly/values", date="2026-11")["Key"].endswith("202611.csv.gz")


@pytest.mark.parametrize(("name", "args"), [
    ("bulk_list", {}), ("bulk_list", {"dataset": "equities/bars/daily"}), ("bulk_list", {"dataset": "td/list", "from": "2026-13"}),
    ("bulk_list", {"from": "2026-01"}), ("bulk_list", {"endpoint": "td/list"}), ("bulk_list", {"date": "2026-12", "to": "2026-12"}),
    ("bulk_get", {}), ("bulk_get", {"key": DAY, "date": "2026-12-24"}), ("bulk_get", {"dataset": "td/list"}),
    ("bulk_get", {"dataset": "td/list", "date": "2026-12"}), ("bulk_get", {"dataset": "td/list", "date": "2026-12-25"}),
    ("bulk_get", {"key": f"{DAY}.part"}), ("bulk_get", {"key": "../paper_trade/paper_trade.db"}),
    ("bulk_get", {"key": "td/list/live/td_list_20261225.csv.gz"}), ("bulk_get", {"key": "td/list/.built"}),
])
def test_bad_requests_are_explained(client: TestClient, tokens: dict[str, str], name: str, args: dict) -> None:
    text, is_error = _call(client, tokens["claude-1"], name, **args)
    assert is_error and text and "url" not in text


def test_the_url_opens_only_its_own_file_for_its_own_account(client: TestClient, root: Path, tokens: dict[str, str]) -> None:
    url = _get(client, tokens["claude-1"], key=DAY)["url"]
    query = dict(parse_qsl(urlsplit(url).query))
    refused = {
        "another file": _changed(url, key=MONTH),
        "a file that does not exist": _changed(url, key="td/list/live/td_list_20261202.csv.gz"),
        "a half-written file": _changed(url, key=f"{DAY}.part"),
        "path traversal": _changed(url, key="td/list/live/../../../../mcp/oauth.db"),
        "absolute path": _changed(url, key=str(root / "data/bulk" / DAY)),
        "another account": _changed(url, account="gpt-1"),
        "an unknown account": _changed(url, account="ghost"),
        "a later expiry": _changed(url, expires=str(int(query["expires"]) + 1)),
        "a huge expiry": _changed(url, expires="9" * 5000),
        "a negative expiry": _changed(url, expires="-1"),
        "an altered signature": _changed(url, signature=query["signature"][:-1] + ("0" if query["signature"][-1] != "0" else "1")),
        "a non-ascii signature": _changed(url, signature="署名"),
        "no signature": _changed(url, signature=None),
        "nothing": f"{BASE}/analyst/bulk",
    }
    for why, bad in refused.items():
        reply = client.get(bad)
        assert (reply.status_code, reply.text) == (403, bulk_tools.REFUSED), why
    assert client.post(url).status_code == 405
    assert client.get(url).status_code == 200
    assert [r[:2] for r in _reads(root)] == [("claude-1", "bulk_get"), ("claude-1", "bulk_download")]


def test_the_url_expires_in_five_minutes(client: TestClient, tokens: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1_800_000_000.0]
    monkeypatch.setattr(bulk_tools.time, "time", lambda: clock[0])
    url = _get(client, tokens["claude-1"], key=DAY)["url"]
    clock[0] += 300
    assert client.get(url).status_code == 200
    clock[0] += 1
    assert client.get(url).status_code == 403


def test_a_rebuilt_file_needs_a_new_url(client: TestClient, root: Path, tokens: dict[str, str]) -> None:
    url = _get(client, tokens["claude-1"], key=DAY)["url"]
    path = root / "data/bulk" / DAY
    os.utime(path, (1_800_000_100, 1_800_000_100))
    assert client.get(url).status_code == 403
    assert client.get(_get(client, tokens["claude-1"], key=DAY)["url"]).status_code == 200


def test_a_suspended_account_cannot_use_its_url(client: TestClient, root: Path, tokens: dict[str, str]) -> None:
    url = _get(client, tokens["gpt-1"], key=DAY)["url"]
    accounts.set_status(pt_db.open_engine(pt_db.db_path(root)), "gpt-1", "suspended")
    assert client.get(url).status_code == 403


def test_urls_outlive_a_restart_but_not_another_server(client: TestClient, root: Path, tokens: dict[str, str], tmp_path_factory) -> None:
    url = _get(client, tokens["claude-1"], key=DAY)["url"]
    assert TestClient(analyst_mcp.create_app(root), base_url=BASE).get(url).status_code == 200
    first = oauth.OAuthStore(oauth.db_path(root)).signing_key("bulk")
    other = oauth.OAuthStore(tmp_path_factory.mktemp("other") / "oauth.db").signing_key("bulk")
    assert len(first) == 32 and first != other


def test_who_took_which_file_is_recorded(client: TestClient, root: Path, tokens: dict[str, str]) -> None:
    for acct, key in (("gpt-1", MONTH), ("claude-1", DAY)):
        client.get(_get(client, tokens[acct], key=key)["url"])
    taken = [(acct, json.loads(args)["key"]) for acct, tool, args in _reads(root) if tool == "bulk_download"]
    assert taken == [("gpt-1", MONTH), ("claude-1", DAY)]


def test_the_tools_need_an_account(client: TestClient, tokens: dict[str, str]) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "bulk_get", "arguments": {"key": DAY}}}
    assert client.post("/analyst/mcp", json=body).status_code == 401
