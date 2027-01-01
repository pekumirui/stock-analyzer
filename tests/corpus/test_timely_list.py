from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, select

from app import irbank_api
from app.corpus import JST, timely_list
from app.db import SessionLocal
from app.models import Stock, TdnetDisclosure
from jobs.corpus import timely_list_irbank as job


@pytest.fixture(autouse=True)
def _tables():
    with SessionLocal() as db:
        db.execute(delete(TdnetDisclosure))
        db.execute(delete(Stock))
        db.commit()
    yield
    with SessionLocal() as db:
        db.execute(delete(TdnetDisclosure))
        db.execute(delete(Stock))
        db.commit()


def _stock(code: str, *, cat: str = "011", name: str = "テスト株") -> None:
    with SessionLocal() as db:
        db.add(Stock(code=code, product_category=cat, name=name))
        db.commit()


DEFAULT_AT = datetime(2026, 11, 18, 15, tzinfo=JST).replace(tzinfo=None)


def _disclosure(no: str, code: str, origin: str, *, title: str = "開示", at: datetime = DEFAULT_AT) -> None:
    with SessionLocal() as db:
        db.add(TdnetDisclosure(disclosure_no=no, code=code, disclosed_at=at, title=title, origin=origin))
        db.commit()


def _row(doc_id: str, title: str, at: str = "2025-10-01T06:00:00.000Z", source: str = "tdnet") -> dict:
    return {"doc_id": doc_id, "source": source, "title": title, "disclosed_at": at}


@pytest.fixture
def dest(tmp_path: Path) -> Path:
    d = tmp_path / "timely"
    d.mkdir()
    return d


@pytest.fixture
def run_job(monkeypatch, dest, capsys):
    monkeypatch.setattr(job.config, "IRBANK_API_KEY", "k")
    monkeypatch.setattr(irbank_api.time, "sleep", lambda s: None)

    def run(reply, *args: str) -> tuple[int, list[tuple[str, str | None]], str]:
        calls: list[tuple[str, str | None]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            code4 = request.url.path.split("/")[-2]
            cursor = request.url.params.get("cursor")
            calls.append((code4, cursor))
            return reply(code4, cursor)

        monkeypatch.setattr(irbank_api, "client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
        rc = job.main(["--since", "2021-08-01", "--until", "2026-11-20", "--sleep", "0", "--dest", str(dest), *args])
        return rc, calls, capsys.readouterr().out.splitlines()[-1]

    return run


def test_pending_issuers_skips_irbank_done_etfs_and_empty() -> None:
    _stock("13010")
    _stock("13060", cat="014", name="上場ETF")
    _stock("23790")
    _stock("31920")
    _stock("89510", cat="013", name="日本ビルファンド")  # excluded by ファンド
    _stock("89520", cat="013", name="ジャパンリアルエステイト投資法人")
    _stock("98280")
    _disclosure("20251001000001", "98280", "irbank")
    _disclosure("20261118000001", "23790", "tdnet_list")
    _disclosure("20250501000001", "31920", "xbrl")
    with SessionLocal() as db:
        found = timely_list.pending_issuers(db, {"13010": "empty"})
        assert not db.in_transaction()
    assert [i.code for i in found] == ["23790", "31920", "89520"]


def test_list_job_paginates_upserts_and_remembers_empty_issuers(run_job, dest) -> None:
    _stock("23790")
    _stock("31920")
    _stock("40000")
    _disclosure("20261118000001", "23790", "tdnet_list", title="TDnet正本")

    def reply(code4: str, cursor: str | None) -> httpx.Response:
        if code4 == "2379" and cursor is None:
            return httpx.Response(200, headers={irbank_api.DAILY_REMAINING: "3500"}, json={
                "disclosures": [
                    _row("20251001000001", "業績予想の修正に関するお知らせ"),
                    _row("20261118000001", "IRBANK側の題名"),
                    _row("S100ABCD", "有価証券報告書", source="edinet"),
                ],
                "next_cursor": "p2",
            })
        if code4 == "2379" and cursor == "p2":
            return httpx.Response(200, headers={irbank_api.DAILY_REMAINING: "3499"}, json={
                "disclosures": [_row("20241001000002", "配当予想の修正に関するお知らせ")],
                "next_cursor": None,
            })
        if code4 == "3192":
            return httpx.Response(404, headers={irbank_api.DAILY_REMAINING: "3498"})
        return httpx.Response(200, headers={irbank_api.DAILY_REMAINING: "3497"}, json={"disclosures": []})

    rc, calls, last = run_job(reply)
    assert rc == 0
    assert calls == [("2379", None), ("2379", "p2"), ("3192", None), ("4000", None)]
    assert last == (
        "timely_list_irbank stopped=done listed=3 done=1 empty=2 rows=3 changed=2 "
        "requests=4 failed=0 left=0 last=40000 remaining=3497"
    )
    with SessionLocal() as db:
        rows = {
            r.disclosure_no: (r.origin, r.title)
            for r in db.scalars(select(TdnetDisclosure))
        }
    assert rows == {
        "20261118000001": ("tdnet_list", "TDnet正本"),
        "20251001000001": ("irbank", "業績予想の修正に関するお知らせ"),
        "20241001000002": ("irbank", "配当予想の修正に関するお知らせ"),
    }
    assert json.loads((dest / job.EMPTY).read_text()) == {"31920": "empty", "40000": "empty"}

    # Re-run skips everything (23790 is in DB, 31920/40000 are in empty)
    rc2, calls2, last2 = run_job(reply)
    assert (rc2, calls2) == (0, [])
    assert "stopped=done listed=0" in last2

    # --retry-empty re-checks 31920 and 40000 only
    rc3, calls3, _ = run_job(reply, "--retry-empty")
    assert (rc3, calls3) == (0, [("3192", None), ("4000", None)])


def test_list_job_stops_on_limit_and_min_remaining_at_issuer_boundary(run_job) -> None:
    for code in ("13010", "23790", "31920"):
        _stock(code)

    def multi_page(code4: str, cursor: str | None) -> httpx.Response:
        if code4 == "1301" and cursor is None:
            return httpx.Response(200, headers={irbank_api.DAILY_REMAINING: "2000"}, json={
                "disclosures": [_row("20251001000001", "ページ1")],
                "next_cursor": "p2",
            })
        if code4 == "1301" and cursor == "p2":
            return httpx.Response(200, headers={irbank_api.DAILY_REMAINING: "1999"}, json={
                "disclosures": [_row("20250901000002", "ページ2")],
                "next_cursor": None,
            })
        return httpx.Response(200, headers={irbank_api.DAILY_REMAINING: "1890"}, json={
            "disclosures": [_row(f"20250801{code4}01", f"{code4}の開示")],
            "next_cursor": None,
        })

    # --limit 1 finishes the current issuer's second page atomically, then stops before the next issuer
    rc, calls, last = run_job(multi_page, "--limit", "1")
    assert rc == 0
    assert calls == [("1301", None), ("1301", "p2")]
    assert "stopped=limit listed=3 done=1" in last and "requests=2" in last and "left=2" in last

    # --min-remaining 1890 fetches 2379 (header=1890) and stops before 3192
    rc2, calls2, last2 = run_job(multi_page, "--min-remaining", "1890")
    assert rc2 == 0
    assert calls2 == [("2379", None)]
    assert "stopped=min_remaining listed=2 done=1" in last2
    assert "left=1 last=23790 remaining=1890" in last2


def test_list_job_keeps_issuer_unrecorded_when_daily_limit_hits_mid_pagination(run_job, dest) -> None:
    _stock("13010")
    _stock("23790")

    def hit_limit_on_page2(code4: str, cursor: str | None) -> httpx.Response:
        if cursor is None:
            return httpx.Response(200, headers={irbank_api.DAILY_REMAINING: "1"}, json={
                "disclosures": [_row("20251001000001", "ページ1")],
                "next_cursor": "p2",
            })
        return httpx.Response(429, headers={irbank_api.DAILY_REMAINING: "0"})

    rc, calls, last = run_job(hit_limit_on_page2)
    assert rc == 0
    assert calls == [("1301", None), ("1301", "p2")]
    assert "stopped=daily_limit listed=2 done=0 empty=0" in last and "left=2" in last and "remaining=0" in last
    with SessionLocal() as db:
        assert db.scalar(select(TdnetDisclosure.disclosure_no)) is None
    assert json.loads((dest / job.EMPTY).read_text()) == {}


@pytest.mark.parametrize("status", [401, 503])
def test_list_job_stops_with_exit_1_after_five_failures_in_a_row(run_job, dest, status: int) -> None:
    for i in range(1, 8):
        _stock(f"100{i}0")

    def reply(code4: str, cursor: str | None) -> httpx.Response:
        if code4 == "1001":
            return httpx.Response(200, json={"disclosures": [_row("20251001000001", "成功")]})
        return httpx.Response(status)

    rc, calls, last = run_job(reply)
    assert rc == 1
    seen = list(dict.fromkeys(c for c, _ in calls))
    assert seen == ["1001", "1002", "1003", "1004", "1005", "1006"]
    assert "stopped=failed_in_a_row listed=7 done=1 empty=0" in last and "failed=5 left=6" in last
    assert json.loads((dest / job.EMPTY).read_text()) == {}


def test_list_job_dry_run_and_missing_key(run_job, monkeypatch) -> None:
    _stock("23790")
    rc, calls, last = run_job(lambda c, cur: httpx.Response(500), "--dry-run")
    assert (rc, calls, last) == (0, [], "timely_list_irbank dry-run listed=1 empty=0")
    monkeypatch.setattr(job.config, "IRBANK_API_KEY", "")
    rc2, calls2, _ = run_job(lambda c, cur: httpx.Response(500))
    assert (rc2, calls2) == (2, [])
