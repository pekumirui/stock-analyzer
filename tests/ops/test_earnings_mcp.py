from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import earnings_tools as et
import log_mcp as m

from app import corpus

_G = lambda *v: {k: {"pct": p, "state": "up"} for k, p in zip(("net_sales", "operating_profit", "ordinary_profit", "profit"), v)}

ACTUAL = {
    "restated": False, "forecast_revision": {"direction": "up", "pct": 12.5},
    "disclosure_no": "20260806511357", "code": "26740", "name": "ハードオフ", "disclosed_time": "14:00:00",
    "period": "1Q", "fiscal_year_end": "2027-03-31", "fy_label": "FY27.3",
    "qoq": {**_G(1.6, 9.4, 10.8, 97.6), "gross_profit": {"pct": 2.7, "state": "up"}},
    "yoy": {**_G(30.0, 34.4, 26.6, 167.6), "gross_profit": {"pct": 28.1, "state": "up"}},
    "single": {"net_sales": 11251e6, "gross_profit": 7702e6, "operating_profit": 1058e6, "ordinary_profit": 1061e6, "profit": 1456e6},
    "cumulative": {"net_sales": 11251e6, "gross_profit": 7801e6, "operating_profit": 1058e6, "ordinary_profit": 1061e6, "profit": 1456e6},
    "forecast_fy": {"net_sales": 45700e6, "operating_profit": 4050e6, "eps": 237.19},
    "progress": {"cur": {"net_sales": 24.6, "operating_profit": 26.1, "ordinary_profit": 25.3, "profit": 52.0},
                 "prev": {"net_sales": 22.9, "operating_profit": 23.2, "ordinary_profit": 23.5, "profit": 24.4}},
    "sector33": "小売業", "pts": {"price": 2000, "chg_pct": 8.2, "base_close": 1848, "as_of": "23:45"},
}
ACTUAL2 = {**ACTUAL, "code": "72030", "name": "トヨタ", "disclosure_no": "X2", "sector33": "輸送用機器",
           "period": "FY", "forecast_revision": None, "restated": True, "disclosed_time": "13:25:00",
           "pts": {"price": 1, "chg_pct": -3.0, "base_close": 1, "as_of": "23:45"}}
ACTUAL3 = {**ACTUAL, "code": "99840", "name": "SBG", "disclosure_no": "X3", "sector33": "情報･通信業",
           "pts": None, "disclosed_time": "15:30:00", "progress": {"cur": ACTUAL["progress"]["cur"], "prev": None}}
SCHED = {"code": "67580", "name": "ソニー", "sector33": "電気機器", "periods": [{"fq": "2Q", "fye": "0331", "label": "FY27.3"}],
         "latest": {"fiscal_year_end": "2027-03-31", "period": "1Q", "yoy": _G(1, 2), "qoq": _G(3, -4)},
         "pts": None}

REVISED = {
    "scope": "fy", "mark": "up", "disclosure_no": "R1", "code": "658A0", "name": "ｅｓｔｉｅ", "disclosed_time": "15:30:00",
    "fiscal_year_end": "2026-12-31", "fy_label": "FY26.12", "op_pct": 30.0,
    "values": {"net_sales": 3880e6, "operating_profit": 325e6, "ordinary_profit": 313e6, "profit": 350e6, "eps": 35.21},
    "growth": {"net_sales": {"pct": 0.0, "state": "flat"}, "operating_profit": {"pct": 30.0, "state": "up"},
               "ordinary_profit": {"pct": 29.9, "state": "up"}, "profit": {"pct": None, "state": "turn_profit"},
               "eps": {"pct": None, "state": "turn_profit"}},
    "progress": {"cur": {"net_sales": 72.3, "operating_profit": 56.3, "ordinary_profit": 61.0, "profit": -23.7},
                 "prev": {"net_sales": 72.3, "operating_profit": 73.2, "ordinary_profit": 79.3, "profit": None}},
    "sector33": "情報･通信業", "pts": {"price": 661, "chg_pct": 6.8, "base_close": 619, "as_of": "23:45"},
}
NO_VALUES = dict.fromkeys(("net_sales", "operating_profit", "ordinary_profit", "profit", "eps"))
REVISED_HALF = {**REVISED, "scope": "h", "mark": "revised", "disclosure_no": "R2", "code": "33600", "sector33": "卸売業",
                "values": {**NO_VALUES, "profit": 20000e6, "eps": 220.0}, "bounds": {"profit": [19000e6, 21000e6]},
                "growth": {"profit": {"pct": 25.0, "state": "up"}}, "op_pct": None, "progress": None, "pts": None}
WITHDRAWN = {**REVISED_HALF, "scope": "fy", "mark": "withdrawn", "disclosure_no": "R3", "code": "40000",
             "values": NO_VALUES, "growth": None}
WITHDRAWN.pop("bounds")

DETAIL = {
    "code": "26740", "name": "ハードオフ", "disclosure_no": "20260806511357", "disclosed_date": "2026-08-06",
    "disclosed_time": "14:00:00", "label": "FY27.3_1Q", "notes": {"no_ordinary": True, "single_unavailable": False, "half_forecast": "fy_only"},
    "revision_source": "jquants",
    "cumulative": [{"range": "27.3", "period": "1Q", "kind": "actual_current", "disclosed_date": "2026-08-06",
                    "values": {"net_sales": 11251e6, "eps": 104.71}, "growth": {"net_sales": {"pct": 30.0}}}],
    "quarterly": [], "revisions": [],
    "progress": [{"range": "27.3", "period": "1Q", "kind": "actual_current", "disclosed_date": "2026-08-06",
                  "values": {"operating_profit": 1058e6}, "base": {"operating_profit": 4050e6},
                  "progress": {"operating_profit": 26.1}}],
}
FILINGS = {"name": "ハードオフ", "sector33": "小売業", "market": "プライム", "filings": [
    {"key": "t20261201500009", "source": "tdnet", "disclosure_no": "20261201500009", "doc_id": None,
     "submitted_at": "2026-12-01 15:00", "title": "大型受注に関するお知らせ", "category": "timely", "label": "受注",
     "is_amendment": False, "attribution": None, "documents": [],
     "link": "https://www.release.tdnet.info/inbs/140120261201500009.pdf"},
    {"key": "t20261110500010", "source": "tdnet", "disclosure_no": "20261110500010", "doc_id": None,
     "submitted_at": "2026-11-10 15:00", "title": "人事異動に関するお知らせ", "category": "other", "label": "その他",
     "is_amendment": False, "attribution": None, "documents": [], "link": None},
    {"key": "t20240105000011", "source": "tdnet", "disclosure_no": "20240105000011", "doc_id": None,
     "submitted_at": "2024-01-05 15:00", "title": "自己株式の取得状況に関するお知らせ", "category": "other", "label": "その他",
     "is_amendment": False, "attribution": None, "documents": [], "link": None},
    {"key": "eS100ABCD", "source": "edinet", "disclosure_no": None, "doc_id": "S100ABCD",
     "submitted_at": "2026-09-20 10:00", "title": "有価証券報告書", "category": "edinet", "label": "有報",
     "is_amendment": False, "attribution": None, "documents": [],
     "link": "https://disclosure2.edinet-fsa.go.jp/WZEK0040.aspx?S100ABCD,,"},
    {"key": "t20260806511357", "source": "tdnet", "disclosure_no": "20260806511357", "doc_id": "081220260806511357",
     "submitted_at": "2026-08-06 14:00", "title": "決算短信", "category": "earnings", "label": "決算",
     "is_amendment": False, "attribution": None, "link": None,
     "documents": [{"seq": 0, "part": "summary"}, {"seq": 1, "part": "qualitative"}]},
    {"key": "t20260806000001", "source": "tdnet", "disclosure_no": "20260806000001", "doc_id": None,
     "submitted_at": "2026-08-06 15:00", "title": "説明資料", "category": "briefing", "label": "説明資料",
     "is_amendment": False, "attribution": None, "documents": [], "link": None},
    {"key": "t20240101000001", "source": "tdnet", "disclosure_no": "20240101000001", "doc_id": None,
     "submitted_at": "2024-01-01 15:00", "title": "古い短信", "category": "earnings", "label": "決算",
     "is_amendment": True, "attribution": "IR BANK（TDnet）", "link": None,
     "documents": [{"seq": 0, "part": "pdf", "pages": 12}]},
]}
DECK_HEAD = {"key": "tdnet-abc", "document_id": "140120260806000001", "pubdate": "2026-08-06 15:00:00",
             "title": "説明資料", "url": "https://example.test/a.pdf", "pdf_url": "/api/stock/26740/decks/tdnet-abc/pdf",
             "indexed": True, "pages": 2, "text_status": "partial_no_text", "has_no_text": False, "no_text_pages": 1}
DECK_PENDING = {**DECK_HEAD, "key": "tdnet-new", "document_id": "140120260807000002", "title": "新しい資料",
                "indexed": False, "pages": None, "text_status": None, "no_text_pages": None}
DECKS = {"code": "26740", "decks": [DECK_PENDING, DECK_HEAD]}
OVERVIEW = {"code": "26740", "name": "ハードオフ", "market": "プライム", "sector33": "小売業",
            "quote": {"date": "2026-10-16", "close": 2000.0, "change_pct": 0.01, "market_cap": 28000.0},
            "next_earnings": {"date": "2026-11-10", "fq": "2Q"},
            "metrics": {"per": 8.4, "pbr": 1.5, "dividend_yield": 0.03, "roe": 0.12, "equity_ratio": 0.6}}
DAYS = [f"2025-{m_:02d}-{d:02d}" for m_ in range(1, 13) for d in (5, 12, 19, 26)] * 6
CHART = {"t": sorted(set(DAYS)) + [f"2026-10-{d:02d}" for d in range(1, 17)],
         "o": [95.0 + i for i in range(48 + 16)], "c": [100.0 + i for i in range(48 + 16)], "h": [110.0 + i for i in range(48 + 16)],
         "l": [90.0 + i for i in range(48 + 16)], "v": [1000] * 64,
         "fund": {"t": ["2025-01-01"], "eps": [10.0], "op_q": [None], "op_ttm": [None]}}
PERF = [{"disclosed_date": "2026-08-06", "return_1d": 5.0, "alpha_1d": 4.0}]


@contextmanager
def _app_stub():
    seen: list[str] = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def do_GET(self):
            u = urlparse(self.path)
            seen.append(self.path)
            q = parse_qs(u.query)
            revised = [REVISED, REVISED_HALF, WITHDRAWN] if q.get("date") == ["2026-12-23"] else []
            routes = {
                "/api/earnings": {"kind": "mixed", "actuals": [ACTUAL, ACTUAL2, ACTUAL3], "revisions": revised, "scheduled": [SCHED]},
                "/api/earnings/detail/26740": DETAIL,
                "/api/stock/26740/filings": FILINGS,
                "/api/stock/26740/decks": DECKS,
                "/api/stock/26740/overview": OVERVIEW,
                "/api/chart/26740": CHART,
                "/api/earnings-performance/26740": PERF,
            }
            if u.path in routes:
                if u.path == "/api/earnings" and "date" not in q:
                    self.send_response(400)
                    self.end_headers()
                    return
                body, ctype = json.dumps(routes[u.path], ensure_ascii=False).encode(), "application/json"
            else:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b'{"error":"nf"}')
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        yield srv.server_address[1], seen
    finally:
        srv.shutdown()


@pytest.fixture()
def app_env(tmp_path, monkeypatch):
    db = tmp_path / "stock.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE daily_prices (code TEXT, date TEXT, close REAL, market_cap REAL)")
    conn.execute("CREATE TABLE earnings_events (code TEXT, disclosed_date TEXT, return_1d REAL, alpha_1d REAL, "
                 "return_5d REAL, alpha_5d REAL)")
    conn.executemany("INSERT INTO daily_prices VALUES (?,?,?,?)", [
        ("26740", "2026-08-05", 1800.0, 25000.0), ("26740", "2026-08-06", 1848.0, 26000.0),
        ("26740", "2026-08-07", 2100.0, 30000.0), ("72030", "2026-08-06", None, None),
        ("72030", "2026-08-04", 2600.0, 4200000.0),
    ])
    conn.execute("INSERT INTO earnings_events VALUES ('26740','2026-08-06',9.1,8.0,10.0,9.0)")
    conn.execute("CREATE TABLE statements (disclosure_no TEXT PRIMARY KEY, raw_json TEXT, forecast_ranges JSON)")
    conn.executemany("INSERT INTO statements VALUES (?,?,?)", [
        ("X2", '{"NxFEPS": ""}', '{"NxFEPS": [250.0, 270.0]}'), ("X3", '{"NxFEPS": ""}', None),
        ("X4", "not json", None)])
    conn.commit()
    conn.close()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db}")
    with _app_stub() as (port, seen):
        monkeypatch.setenv("MCP_APP_HTTP", f"http://127.0.0.1:{port}")
        yield seen


def _call(name, args):
    text, err = m.call_tool(name, args)
    assert not err, text
    return text


def _table(text: str, section: str) -> list[dict[str, str]]:
    block = text.split(f"## {section}\n", 1)[1].split("\n\n", 1)[0].splitlines()
    if block == ["なし"]:
        return []
    head = block[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in block[1:]]


def test_tools_are_listed():
    names = {t["name"] for t in m.tools_list()}
    assert {"earnings_day", "earnings_detail", "earnings_docs", "stock_overview", "market_context"} <= names
    assert "earnings_doc_read" not in names


def test_earnings_day_description_states_the_default_limit():
    desc = next(t["description"] for t in m.tools_list() if t["name"] == "earnings_day")
    assert f"既定で {et.DEFAULT_DAY_LIMIT} 行まで" in desc


def test_earnings_day_rows(app_env):
    text = _call("earnings_day", {"date": "2026-08-06", "today": "2026-08-06"})
    assert "開示=3件 未発表=1社 PTSあり=2" in text
    assert app_env[0].startswith("/api/earnings?date=2026-08-06&today=2026-08-06")
    rows = _table(text, "開示")
    assert [r["code"] for r in rows] == ["2674", "7203", "9984"]
    r = rows[0]
    assert r["通期営利予想修正"] == "上方+12.5"
    assert r["PTS%"] == "+8.2"
    assert r["終値"] == "1848" and r["時価総額億"] == "260"
    assert r["予想PER"] == "7.8"
    assert r["売上累計"] == "11,251" and r["営利YoY%"] == "+34.4" and r["純利QoQ%"] == "+97.6"
    assert [r[k] for k in ("粗利累計", "粗利YoY%", "粗利3か月", "粗利QoQ%")] == ["7,801", "+28.1", "7,702", "+2.7"]
    assert {k: v for k, v in r.items() if "進捗%" in k} == {
        "売上進捗%": "24.6", "売上前年同期進捗%": "22.9", "営利進捗%": "26.1", "前年同期進捗%": "23.2",
        "経利進捗%": "25.3", "経利前年同期進捗%": "23.5", "純利進捗%": "52.0", "純利前年同期進捗%": "24.4"}
    assert rows[2]["純利進捗%"] == "52.0" and rows[2]["純利前年同期進捗%"] == ""
    assert r["翌日騰落%"] == "+9.1" and r["翌日対TOPIX%"] == "+8.0"
    assert r["disclosure_no"] == "20260806511357"
    assert rows[1]["Q"] == "4Q" and rows[1]["訂正"] == "訂正"
    assert rows[1]["終値"] == "2600" and rows[1]["予想PER"] == "10.0"
    sched = _table(text, "未発表")
    assert sched[0]["code"] == "6758" and sched[0]["予定の期"] == "27.32Q" and sched[0]["直近営利QoQ%"] == "-4.0"


def test_earnings_day_sort_filter_page(app_env):
    text = _call("earnings_day", {"date": "2026-08-06", "sort": "pts_down"})
    assert [r["code"] for r in _table(text, "開示")] == ["7203", "2674", "9984"]
    text = _call("earnings_day", {"date": "2026-08-06", "sort": "pts_abs"})
    assert [r["code"] for r in _table(text, "開示")] == ["2674", "7203", "9984"]
    text = _call("earnings_day", {"date": "2026-08-06", "quarters": ["4Q"]})
    assert [r["code"] for r in _table(text, "開示")] == ["7203"]
    assert "## 未発表" not in text
    text = _call("earnings_day", {"date": "2026-08-06", "sectors": ["電気機器"]})
    assert "## 開示" not in text and "6758" in text
    text = _call("earnings_day", {"date": "2026-08-06", "codes": ["9984"]})
    assert [r["code"] for r in _table(text, "開示")] == ["9984"]
    text = _call("earnings_day", {"date": "2026-08-06", "limit": 2, "offset": 2})
    assert [r["code"] for r in _table(text, "開示")] == ["9984"]
    assert [r["code"] for r in _table(text, "未発表")] == ["6758"]
    assert "3〜4 行目" in text
    text = _call("earnings_day", {"date": "2026-08-06", "limit": 1})
    assert "続きは offset=1" in text


def test_earnings_day_lists_solo_revisions_in_their_own_table(app_env):
    text = _call("earnings_day", {"date": "2026-12-23"})
    assert "開示=3件 未発表=1社 PTSあり=3" in text and "修正=3件" in text
    assert "絞り込み後 7 行（開示 3 / 修正 3 / 未発表 1）" in text
    assert list(_table(text, "開示")[0]) == et.ACTUAL_HEAD
    r, half, gone = _table(text, "修正")
    assert {k: r[k] for k in ("code", "name", "sector", "time", "fye", "種類", "印", "PTS%", "disclosure_no")} == {
        "code": "658A", "name": "ｅｓｔｉｅ", "sector": "情報･通信業", "time": "15:30", "fye": "26.12", "種類": "通予",
        "印": "上方+30.0", "PTS%": "+6.8", "disclosure_no": "R1"}
    assert r["営利新予想"] == "325" and r["営利前回予想比%"] == "+30.0" and r["売上前回予想比%"] == "+0.0"
    assert r["純利新予想"] == "350" and r["純利前回予想比%"] == "黒転" and r["EPS新予想"] == "35.21"
    assert r["営利進捗%新"] == "56.3" and r["営利進捗%旧"] == "73.2" and r["純利進捗%旧"] == ""
    assert (half["種類"], half["印"], half["純利新予想"], half["純利前回予想比%"], half["予想PER"]) == (
        "中予", "修正", "19,000〜21,000", "+25.0", "")
    assert (gone["種類"], gone["印"], gone["営利新予想"], gone["営利進捗%新"]) == ("通予", "取下", "", "")


def test_earnings_day_filters_and_pages_across_the_three_tables(app_env):
    day = {"date": "2026-12-23"}
    text = _call("earnings_day", {**day, "quarters": ["4Q"]})
    assert [r["code"] for r in _table(text, "開示")] == ["7203"] and len(_table(text, "修正")) == 3
    text = _call("earnings_day", {**day, "sectors": ["情報･通信業"]})
    assert [r["code"] for r in _table(text, "開示")] == ["9984"]
    assert [r["code"] for r in _table(text, "修正")] == ["658A"] and "## 未発表" not in text
    text = _call("earnings_day", {**day, "codes": ["3360"]})
    assert "## 開示" not in text and [r["code"] for r in _table(text, "修正")] == ["3360"]
    text = _call("earnings_day", {**day, "limit": 2, "offset": 2})
    assert [r["code"] for r in _table(text, "開示")] == ["9984"]
    assert [r["code"] for r in _table(text, "修正")] == ["658A"]
    assert "3〜4 行目" in text and "続きは offset=4" in text and "## 未発表" not in text
    text = _call("earnings_day", {**day, "offset": 5})
    assert [r["code"] for r in _table(text, "修正")] == ["4000"]
    assert [r["code"] for r in _table(text, "未発表")] == ["6758"]


@pytest.mark.parametrize("args,needle", [
    ({"date": "2026/08/06"}, "YYYY-MM-DD"),
    ({"date": "2026-02-30"}, "valid date"),
    ({"date": "2026-08-06", "sort": "score"}, "sort must be"),
    ({"date": "2026-08-06", "quarters": ["FY"]}, "quarters"),
    ({"date": "2026-08-06", "limit": 0}, "limit"),
])
def test_earnings_day_rejects(app_env, args, needle):
    text, err = m.call_tool("earnings_day", args)
    assert err and needle in text


def test_earnings_detail(app_env):
    text = _call("earnings_detail", {"code": "2674", "disclosure_no": "20260806511357"})
    assert "/api/earnings/detail/26740?disclosure_no=20260806511357" in app_env
    assert "経常利益なし" in text
    assert "中間予想は会社が出していない（通期予想だけ）" in text and "来期の中間予想" not in text
    fy = et.tool_earnings_detail({}, lambda *_a: {**DETAIL, "label": "FY27.3",
                                                   "notes": {"half_forecast": "unknown"}}, "26740")
    assert "来期の中間予想は元データに項目が無く、出しているかは不明" in fy
    given = et.tool_earnings_detail({}, lambda *_a: {**DETAIL, "notes": {"half_forecast": "given"}}, "26740")
    assert "中間予想は" not in given
    cum = _table(text, "累計")
    assert list(cum[0]) == ["期", "Q", "種類", "発表日", "売上", "売上増減%", "EPS", "EPS増減%"]
    assert cum[0]["売上"] == "11,251" and cum[0]["売上増減%"] == "+30.0" and cum[0]["EPS"] == "104.71"
    prog = _table(text, "進捗率（分母: 過去は通期実績、actual_current は当期の通期予想）")
    assert prog == [{"期": "27.3", "Q": "1Q", "種類": "actual_current", "発表日": "2026-08-06", "営利進捗%": "26.1"}]
    two = et.tool_earnings_detail({}, lambda *_a: {**DETAIL, "cumulative": [
        {"range": "26.3", "period": "1Q", "kind": "actual", "disclosed_date": "2025-08-06",
         "values": {"net_sales": 8655e6, "ordinary_profit": 900e6}},
        {"range": "27.3", "period": "1Q", "kind": "actual_current", "disclosed_date": "2026-08-06",
         "values": {"net_sales": 11251e6}, "growth": {"net_sales": {"pct": 30.0}}}]}, "26740")
    cum = _table(two, "累計")
    assert list(cum[0]) == ["期", "Q", "種類", "発表日", "売上", "売上増減%", "経利", "経利増減%"]
    assert [(r["売上"], r["売上増減%"], r["経利"]) for r in cum] == [("8,655", "", "900"), ("11,251", "+30.0", "")]
    ranged = et.tool_earnings_detail({}, lambda *_a: {**DETAIL, "cumulative": [
        {"range": "27.3", "kind": "forecast_fy", "disclosed_date": "2026-08-06",
         "values": {"net_sales": 49250e6, "eps": 196.0},
         "bounds": {"net_sales": [48000e6, 50500e6], "eps": [186.0, 206.0]}}]}, "26740")
    assert "「下限〜上限」はレンジで出た会社予想" in ranged and "レンジ" not in text
    cum = _table(ranged, "累計")
    assert cum[0]["売上"] == "48,000〜50,500" and cum[0]["EPS"] == "186.00〜206.00"
    text, err = m.call_tool("earnings_detail", {"code": "2674", "disclosure_no": "../x"})
    assert err
    text, err = m.call_tool("earnings_detail", {"code": "7203/../x"})
    assert err


def _detail_years(years):
    def row(rng, kind, period="2Q"):
        return {"range": rng, "period": period, "kind": kind, "disclosed_date": "2026-11-05",
                "fiscal_year_end": "2027-03-31", "values": {"net_sales": 1e6},
                "progress": {"net_sales": 50.0}}
    fys = ["23.3", "24.3", "25.3", "26.3", "27.3"]
    payload = {**DETAIL,
               "cumulative": [row(fy, "actual") for fy in fys[:-1]] + [row("27.3", "actual_current"), row("27.3", "forecast_h", None),
                                                                       row("27.3", "forecast_fy", None), row("26.3", "actual_fy_prev", None)],
               "quarterly": [row(f"q{i}", "single") for i in range(12)],
               "progress": [row(fy, "actual") for fy in fys[:-1]] + [row("27.3", "actual_current")],
               "revisions": [row(fy, k, None) for fy in fys[1:] for k in ("forecast_initial", "actual_fy")]}
    args = {} if years is None else {"years": years}
    text = et.tool_earnings_detail(args, lambda *_a: payload, "26740")
    return {s: [(r["期"], r["種類"]) for r in _table(text, s)]
            for s in ("累計", "3か月", "進捗率（分母: 過去は通期実績、actual_current は当期の通期予想）", "通期予想の修正履歴")}


def test_earnings_detail_years():
    cum, single, prog, rev = _detail_years(None).values()
    assert cum == [("26.3", "actual"), ("27.3", "actual_current"), ("27.3", "forecast_h"),
                   ("27.3", "forecast_fy"), ("26.3", "actual_fy_prev")]
    assert [r[0] for r in single] == [f"q{i}" for i in range(4, 12)]
    assert prog == [("26.3", "actual"), ("27.3", "actual_current")]
    assert [r[0] for r in rev] == ["26.3", "26.3", "27.3", "27.3"]
    cum, single, prog, rev = _detail_years(5).values()
    assert (len(cum), len(single), len(prog), len(rev)) == (8, 12, 5, 8)
    cum, single, prog, rev = _detail_years(1).values()
    assert [r[1] for r in cum] == ["actual_current", "forecast_h", "forecast_fy", "actual_fy_prev"]
    assert (len(single), prog, [r[0] for r in rev]) == (4, [("27.3", "actual_current")], ["27.3", "27.3"])
    text, err = m.call_tool("earnings_detail", {"code": "2674", "years": 0})
    assert err and "years must be an integer 1-5" in text


def test_fake_deck_responses_have_the_shape_of_the_app_api():
    from app.api.stock_decks import Decks

    Decks.model_validate(DECKS)


def test_earnings_docs(app_env):
    text = _call("earnings_docs", {"code": "2674", "since": "2024-01-01"})
    docs = _table(text, "開示")
    assert [(d["種類"], d["番号"], d["doc_id"], d["章"], d["原文"]) for d in docs] == [
        ("受注", "20261201500009", "20261201500009", "", "https://www.release.tdnet.info/inbs/140120261201500009.pdf"),
        ("有報", "S100ABCD", "S100ABCD", "", ""),
        ("決算", "20260806511357", "081220260806511357", "", ""),
        ("決算", "20240101000001", "20240101000001", "", "PDF 12ページ"),
    ]
    assert docs[3]["訂正"] == "訂正"
    decks = _table(text, "決算説明資料")
    assert [(d["document_id"], d["索引"], d["ページ数"]) for d in decks] == [
        ("140120260807000002", "未", ""), ("140120260806000001", "済", "2")]
    assert decks[1]["文字"] == "一部のページに無い・文字なし 1 ページ"
    assert "briefing_page に document_id と page" in text
    assert "corpus_read" in text and "earnings_doc_read" not in text


def test_earnings_docs_lists_only_doc_ids_that_corpus_holds():
    def get_json(path, _params, _timeout):
        return FILINGS if path.endswith("/filings") else DECKS
    held = {"081220260806511357": ("results",), "140120261201500009": (), "S100OTHER": ()}
    text = et.tool_earnings_docs({"code": "2674", "since": "2024-01-01"}, get_json, "26740", lambda code: held if code == "26740" else {})
    docs = _table(text, "開示")
    assert [(d["番号"], d["doc_id"]) for d in docs] == [
        ("20261201500009", "140120261201500009"), ("S100ABCD", ""),
        ("20260806511357", "081220260806511357"), ("20240101000001", "")]
    assert "doc_id が空の書類は読めない" in text


def test_earnings_docs_names_the_sections_that_corpus_read_accepts(app_env, tmp_path, monkeypatch):
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path))
    engine = corpus.open_engine()

    def add(source, doc_id, extractor, sections, code="26740"):
        corpus.add(engine, corpus.Document(source, doc_id, code, "x", datetime(2026, 8, 6, 14, 0, tzinfo=corpus.JST), extractor, sections))

    tanshin = "081220260806511357"
    add(corpus.Source.TDNET, tanshin, "t-1", {"qualitative": "まるごと。"})
    add(corpus.Source.TDNET, tanshin, "t-2", {"other": "表紙。", "results": "増収。", "notes": "注記。"})
    add(corpus.Source.TDNET, "20240101000001", "p-1", {"qualitative": "分かれていない。"})
    add(corpus.Source.TIMELY, "20261201500009", "n-1", {"body": "受注した。"})
    add(corpus.Source.EDINET, "S100ABCD", "e-1", {"BusinessRisksTextBlock": "リスク。"})
    add(corpus.Source.TDNET, "081220260806999999", "t-2", {"outlook": "別の会社。"}, code="72030")

    text = _call("earnings_docs", {"code": "2674", "since": "2024-01-01"})
    docs = _table(text, "開示")
    assert [(d["doc_id"], d["章"], d["原文"]) for d in docs] == [
        ("20261201500009", "", "https://www.release.tdnet.info/inbs/140120261201500009.pdf"),
        ("S100ABCD", "", ""),
        (tanshin, "other results notes", ""),
        ("20240101000001", "qualitative", "PDF 12ページ"),
    ]
    read = {(d["doc_id"], name): json.loads(_call("corpus_read", {"doc_id": d["doc_id"], "section": name}))["text"]
            for d in docs for name in d["章"].split()}
    assert read == {(tanshin, "other"): "表紙。", (tanshin, "results"): "増収。", (tanshin, "notes"): "注記。",
                    ("20240101000001", "qualitative"): "分かれていない。"}
    _, refused = m.call_tool("corpus_read", {"doc_id": tanshin, "section": "qualitative"})
    assert refused
    assert "章の列の名前を 1 つ section に渡す" in text


def _docs(args):
    text = _call("earnings_docs", {"code": "2674", "as_of": "2026-12-22", **args})
    listed = [d["番号"] for d in _table(text, "開示")], [d["document_id"] for d in _table(text, "決算説明資料")]
    return text.splitlines()[1], *listed


def test_earnings_docs_covers_one_year_and_says_what_is_older(app_env):
    line, filings, decks = _docs({})
    assert filings == ["20261201500009", "S100ABCD", "20260806511357"]
    assert len(decks) == 2
    assert line == ("2025-12-22 以降の書類。これより前に開示 1 件・説明資料 0 件がある（一番古いのは 2024-01-01）。"
                    "since に古い日付を渡すと出る。")
    line, filings, decks = _docs({"since": "2026-08-07"})
    assert (filings, decks) == (["20261201500009", "S100ABCD"], [])
    assert "これより前に開示 2 件・説明資料 2 件がある（一番古いのは 2024-01-01）" in line
    line, filings, _ = _docs({"since": "2024-01-01"})
    assert len(filings) == 4 and line == "2024-01-01 以降の書類。これより前の書類は無い。"


@pytest.mark.parametrize(("categories", "filings", "decks", "older"), [
    (["earnings"], ["20260806511357"], 0, "開示 1 件・説明資料 0 件"),
    (["timely", "edinet"], ["20261201500009", "S100ABCD"], 0, "これより前の書類は無い"),
    (["briefing"], [], 2, "これより前の書類は無い"),
    (["other"], ["20261110500010"], 0, "開示 1 件・説明資料 0 件"),
])
def test_earnings_docs_narrows_filings_and_decks_by_the_screen_category(app_env, categories, filings, decks, older):
    line, got_filings, got_decks = _docs({"categories": categories})
    assert (got_filings, len(got_decks)) == (filings, decks)
    assert f"種類は {'・'.join(categories)} だけ" in line and older in line


def test_earnings_docs_only_counts_the_other_filings_until_they_are_asked_for(app_env):
    line = "その他（自己株式の取得状況・人事・株主総会・製品の発表など）は {}で、下の表に出していない。categories に other を渡すと出る。"
    text = _call("earnings_docs", {"code": "2674", "as_of": "2026-12-22"})
    assert text.splitlines()[2] == line.format("1 件（これより前に 1 件）")
    assert "人事異動" not in text
    everything = _call("earnings_docs", {"code": "2674", "since": "2024-01-01"})
    assert everything.splitlines()[2] == line.format("2 件")
    asked = _call("earnings_docs", {"code": "2674", "as_of": "2026-12-22", "categories": ["other", "timely"]})
    assert "人事異動" in asked and "下の表に出していない" not in asked


def test_earnings_docs_refuses_an_unknown_category(app_env):
    text, err = m.call_tool("earnings_docs", {"code": "2674", "categories": ["news"]})
    assert err and "earnings, revision, briefing, monthly, edinet, timely, transcript, other" in text


def test_stock_overview(app_env):
    text = _call("stock_overview", {"code": "2674"})
    assert "時価総額 280億円" in text
    assert "予想PER 8.4 / PBR 1.50 / 予想配当利回り 3.00% / ROE 12.0% / 自己資本比率 60.0%" in text
    assert "次の決算予定 2026-11-10 2Q" in text
    assert "株価（調整後。2026-10-16 時点）" in text
    assert "52週高値 173.0（現値は -5.8%） / 52週安値 128.0（+27.3%）" in text
    assert "2026-08-06\t+0.7\t+5.0\t+4.0" in text


def test_stock_overview_appends_daily_bars_only_when_days_is_given(app_env):
    plain = _call("stock_overview", {"code": "2674"})
    assert "日足" not in plain
    text = _call("stock_overview", {"code": "2674", "days": 2})
    assert text == plain + (
        "\n\n## 日足（調整後。古い順）\n日付\t始値\t高値\t安値\t終値\t出来高\t前日比%\n"
        "2026-10-15\t157.0\t172.0\t152.0\t162.0\t1000\t+0.6\n"
        "2026-10-16\t158.0\t173.0\t153.0\t163.0\t1000\t+0.6"
    )


def test_stock_overview_daily_bars_stop_at_the_first_bar(app_env):
    bars = _call("stock_overview", {"code": "2674", "days": 250, "bars": "day"}).split("終値\t出来高\t前日比%\n")[1].split("\n")
    assert len(bars) == len(CHART["t"])
    assert bars[0].endswith("\t1000\t")


@pytest.mark.parametrize("days", [0, -1, "x", True])
def test_stock_overview_rejects_bad_days(app_env, days):
    text, err = m.call_tool("stock_overview", {"code": "2674", "days": days})
    assert err and "days must be an integer 1-250" in text


def _overview(chart, perf=(), **args):
    def get_json(path, _params, _timeout):
        return chart if path.startswith("/api/chart/") else OVERVIEW if path.endswith("/overview") else list(perf)
    return et.tool_stock_overview(args, get_json, "26740")


def _chart(closes):
    n = len(closes)
    return {"t": list(closes), "o": [1.0] * n, "h": [999.0] * n, "l": [1.0] * n, "c": list(closes.values()), "v": [10] * n,
            "fund": {"t": [], "eps": []}}


def test_stock_overview_reaction_is_against_the_close_before_the_report():
    chart = _chart({"2026-10-09": 100.0, "2026-10-13": 110.0, "2026-10-14": 99.0})
    perf = [{"disclosed_date": day, "reacts_next_day": after, "return_1d": -4.1}
            for day, after in (("2026-10-13", True), ("2026-10-13", False), ("2026-10-10", True), ("2026-10-14", True), ("2026-10-09", False))]
    rows = [line.split("\t") for line in _overview(chart, perf).split("60日対TOPIX%\n")[1].split("\n")]
    assert [r[1] for r in rows] == ["-10.0", "+10.0", "+10.0", "", ""]
    assert {r[2] for r in rows} == {"-4.1"}


def test_stock_overview_long_spans_become_weeks():
    days = [date(2026, 1, 5) + timedelta(days=i) for i in range(180)]
    days = [d.isoformat() for d in days if d.weekday() < 5]
    chart = _chart({d: 100.0 + i for i, d in enumerate(days)})
    chart["o"] = [50.0 + i for i in range(len(days))]
    chart["h"], chart["l"] = [200.0 + i for i in range(len(days))], [10.0 + i for i in range(len(days))]
    assert "## 日足" in _overview(chart, days=60)
    text = _overview(chart, days=61)
    assert "## 週足" in text and "bars=day" in text
    last, n = text.split("\n")[-1].split("\t"), len(days)
    week = [i for i, d in enumerate(days) if date.fromisoformat(d).isocalendar()[:2] == date.fromisoformat(days[-1]).isocalendar()[:2]]
    assert last == [days[-1], str(50.0 + week[0]), str(200.0 + n - 1), str(10.0 + week[0]), str(100.0 + n - 1),
                    str(10 * len(week)), f"{((100.0 + n - 1) / (100.0 + week[0] - 1) - 1) * 100:+.1f}"]
    assert "## 週足" in _overview(chart, days=10, bars="week")
    with pytest.raises(ValueError, match="bars"):
        _overview(chart, days=10, bars="month")


def test_earnings_detail_shows_the_half_year_plan():
    plan = [{"kind": "initial", "disclosed_date": "2026-04-13", "values": {"net_sales": 31500e6, "operating_profit": 1150e6},
             "achieved": {"net_sales": 95.3, "operating_profit": 83.0}}]
    text = et.tool_earnings_detail({}, lambda *_a: {**DETAIL, "half_plan": plan}, "98460")
    row = _table(text, "中間期の会社計画（達成% = 今回の累計の実績 ÷ 計画。100 未満は未達）")[0]
    assert (row["計画"], row["営利"], row["営利達成%"]) == ("期初の計画", "1,150", "83.0")
    assert "中間期の会社計画" not in et.tool_earnings_detail({}, lambda *_a: DETAIL, "26740")


def test_stock_overview_says_when_daily_bars_are_missing():
    def get_json(path, _params, _timeout):
        if path.startswith("/api/chart/"):
            raise ValueError("HTTP 404")
        return OVERVIEW if path.endswith("/overview") else []

    assert et.tool_stock_overview({"days": 5}, get_json, "26740").endswith("日足を読めませんでした。")
    assert "日足" not in et.tool_stock_overview({}, get_json, "26740")


PER_TITLE = ("## 予想PERの過去の水準（各日の終値 ÷ その日の会社予想EPS。引け後の開示は翌営業日から効く。株式分割は調整後）\n")
PER_HEAD = "過去\t始まり\t予想PERのある日/株価のある日\t最小\t中央値\t最大\t今以下だった日%\n"


def _per_section(closes: dict[str, float], steps: dict[str, float | None]) -> str | None:
    days, prices = list(closes), list(closes.values())
    chart = {"t": days, **{k: prices for k in "ohlc"}, "v": [1000] * len(days),
             "fund": {"t": list(steps), "eps": list(steps.values())}}

    def get_json(path, _params, _timeout):
        return chart if path.startswith("/api/chart/") else OVERVIEW if path.endswith("/overview") else []

    text = et.tool_stock_overview({}, get_json, "26740")
    assert "## 株価（調整後。" in text
    return text.split(PER_TITLE)[1] if PER_TITLE in text else None


def test_stock_overview_per_range_over_1_3_5_years():
    closes = {"2021-12-24": 9000.0, "2021-12-27": 400.0, "2023-12-25": 300.0, "2025-12-24": 100.0,
              "2025-12-25": 200.0, "2026-06-01": 240.0, "2026-12-24": 500.0, "2026-12-25": 220.0}
    steps = {"2021-01-01": 10.0, "2026-06-01": 20.0, "2026-12-25": 10.0}
    assert _per_section(closes, steps) == (
        "今 22.00（2026-12-25）\n" + PER_HEAD +
        "1年\t2025-12-25\t4/4\t12.00\t21.00\t25.00\t75.0\n"
        "3年\t2023-12-25\t6/6\t10.00\t21.00\t30.00\t66.7\n"
        "5年\t2021-12-27\t7/7\t10.00\t22.00\t40.00\t57.1")


def test_stock_overview_per_range_leaves_out_days_without_a_positive_forecast():
    closes = {"2026-12-18": 100.0, "2026-12-21": 100.0, "2026-12-22": 100.0, "2026-12-23": 120.0, "2026-12-24": 100.0,
              "2026-12-25": 110.0}
    steps = {"2026-12-21": None, "2026-12-22": 10.0, "2026-12-24": -5.0, "2026-12-25": 10.0}
    row = "\t2026-12-18\t3/6\t10.00\t11.00\t12.00\t66.7"
    assert _per_section(closes, steps) == (
        "今 11.00（2026-12-25）\n" + PER_HEAD + "\n".join(f"{y}年{row}" for y in (1, 3, 5)))


def test_stock_overview_per_range_when_there_is_no_per_today():
    closes = {"2023-01-04": 100.0, "2023-01-05": 140.0, "2025-12-26": 100.0, "2026-12-25": 110.0}
    assert _per_section(closes, {"2023-01-04": 10.0, "2025-01-01": None}) == (
        "今（2026-12-25）の予想PERは無い（会社予想が無いか、予想EPSが 0 以下）。表は予想PERのあった日だけの値\n" + PER_HEAD +
        "1年\t2025-12-26\t0/2\t\t\t\t\n"
        "3年\t2025-12-26\t0/2\t\t\t\t\n"
        "5年\t2023-01-04\t2/4\t10.00\t12.00\t14.00\t")


@pytest.mark.parametrize("steps", [{}, {"2017-01-31": None}, {"2017-01-31": -3.0}, {"2017-01-31": 0.0}, {"2026-12-28": 10.0}])
def test_stock_overview_has_no_per_range_without_a_forecast(steps):
    assert _per_section({"2026-12-24": 100.0, "2026-12-25": 110.0}, steps) is None


def test_stock_overview_realized_per_uses_only_disclosed_actual_fys():
    closes = {
        "2024-06-03": 200.0,
        "2024-12-02": 300.0,
        "2025-06-02": 400.0,
        "2026-03-31": 600.0,
        "2026-12-30": 900.0,
    }
    days, prices = list(closes), list(closes.values())
    actual_fy = [
        {"start": "2024-04-01", "end": "2025-03-31", "disclosed": "2025-04-25", "eps": 10.0},
        {"start": "2025-04-01", "end": "2026-03-31", "disclosed": "2026-04-27", "eps": 20.0},
        {"start": "2026-04-01", "end": "2027-03-31", "disclosed": "2027-04-27", "eps": 40.0},
    ]
    chart = {"t": days, **{k: prices for k in "ohlc"}, "v": [1000] * len(days),
             "fund": {"t": [], "eps": []}, "actual_fy": actual_fy}

    def get_json(path, _params, _timeout):
        return chart if path.startswith("/api/chart/") else OVERVIEW if path.endswith("/overview") else []

    text = et.tool_stock_overview({}, get_json, "26740")
    rows = _table(text, "実績EPSで割った過去PER（本決算が確定済みの期だけ。各日の終値 ÷ その期／翌期の確定実績EPS。株式分割は調整後）")
    by_key = {(r["区分"], r["過去"]): r for r in rows}
    assert by_key[("当期実績", "1年")] == {
        "区分": "当期実績", "過去": "1年", "始まり": "2026-03-31", "終わり": "2026-03-31",
        "確定日/株価のある日": "1/2", "最小": "30.00", "中央値": "30.00", "最大": "30.00",
    }
    assert by_key[("当期実績", "3年")] == {
        "区分": "当期実績", "過去": "3年", "始まり": "2024-06-03", "終わり": "2026-03-31",
        "確定日/株価のある日": "4/5", "最小": "20.00", "中央値": "25.00", "最大": "30.00",
    }
    assert ("来期実績", "1年") not in by_key
    assert by_key[("来期実績", "3年")] == {
        "区分": "来期実績", "過去": "3年", "始まり": "2024-06-03", "終わり": "2024-12-02",
        "確定日/株価のある日": "2/5", "最小": "10.00", "中央値": "12.50", "最大": "15.00",
    }


def test_app_get_stays_on_loopback_paths(monkeypatch):
    with pytest.raises(ValueError):
        et.app_get("http://127.0.0.1:1", "/etc/passwd", None, 1)
    with pytest.raises(ValueError):
        et.app_get("http://127.0.0.1:1", "/api/../etc", None, 1)
    monkeypatch.setenv("MCP_APP_HTTP", "http://example.com")
    text, err = m.call_tool("stock_overview", {"code": "2674"})
    assert err and "loopback" in text


def _quarter(fy, period, sales, consolidated=True):
    return {"range": f"{fy[2:4]}.{period}", "period": period, "kind": "single", "disclosed_date": "2026-10-13",
            "fiscal_year_end": fy, "consolidated": consolidated, "values": {"net_sales": sales * 1e6}, "growth": None}


def _detail_with_actuals(actuals, quarterly, **args):
    asked = []

    def get_json(path, params, _timeout):
        asked.append((path, params))
        if path.endswith("/model/context"):
            if actuals is None:
                raise ValueError("HTTP 500")
            return {"actuals": actuals}
        return {**DETAIL, "quarterly": quarterly}
    return et.tool_earnings_detail(args, get_json, "23790"), asked


SEGMENT_HEAD = ("事業別の3か月（百万円。売上は外部売上。事業名は開示のまま。2027-2Q は 2027 年に終わる期の 2Q。"
                "空欄は開示が無いか、3か月に分けられない期）")


def test_earnings_detail_adds_sga_and_segments_by_quarter():
    quarterly = [_quarter("2026-02-28", "FY", 12474), _quarter("2027-02-28", "1Q", 13719), _quarter("2027-02-28", "2Q", 11831)]
    actuals = {"quarters": {"2026-2Q": {"sga": 9000.0}, "2026-4Q": {"sga": 9918.16}, "2027-2Q": {"sga": 10800.0}},
               "segments": {"2025-4Q": {"items": {"古い事業": {"salesQ": 1.0, "profitQ": 1.0}}},
                            "2026-4Q": {"items": {"人材": {"salesQ": 10882.4, "profitQ": 2624.2}, "DX": {"salesQ": 1592.0, "profitQ": 853.0}}},
                            "2027-2Q": {"items": {"人材": {"salesQ": 10204.5, "profitQ": 247.3}, "DX": {"salesQ": 1626.1},
                                                  "調整項目": {"sales": None, "profitQ": -1796.9}}}}}
    text, asked = _detail_with_actuals(actuals, quarterly)
    single = _table(text, "3か月")
    assert [(r["販管費"], r["販管費増減%"]) for r in single] == [("9,918", ""), ("", ""), ("10,800", "+20.0")]
    assert _table(text, SEGMENT_HEAD) == [
        {"四半期": "2026-4Q", "人材 売上": "10,882", "人材 利益": "2,624", "DX 売上": "1,592", "DX 利益": "853", "調整項目 利益": ""},
        {"四半期": "2027-2Q", "人材 売上": "10,204", "人材 利益": "247", "DX 売上": "1,626", "DX 利益": "", "調整項目 利益": "-1,797"}]
    assert asked[-1] == ("/api/stock/23790/model/context", {"consolidation": "consolidated"})


def test_earnings_detail_reads_segments_as_of_the_report_and_its_basis():
    quarterly = [_quarter("2027-03-31", "1Q", 100, consolidated=False)]
    for args, cut in (({"as_of": "2026-09-01T12:00"}, "2026-09-01T12:00"), ({"disclosure_no": "20260806511357"}, "2026-08-06T14:00:00")):
        params = _detail_with_actuals({}, quarterly, **args)[1][-1][1]
        assert params["consolidation"] == "non_consolidated" and params["as_of"].startswith(cut)


def test_earnings_detail_without_segments_or_context():
    quarterly = [_quarter("2027-02-28", "1Q", 100)]
    one = {"segments": {"2027-1Q": {"items": {"全社": {"salesQ": 1.0, "profitQ": 1.0}}}}}
    assert "事業別" not in _detail_with_actuals(one, quarterly)[0]
    assert "事業別の3か月\n読めませんでした" in _detail_with_actuals(None, quarterly)[0]
    assert len(_detail_with_actuals({}, [])[1]) == 1
