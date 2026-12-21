from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


from fastapi.testclient import TestClient

from app.db import SessionLocal, init_db, upsert
from app.main import app
from app.market.analytics import compute_earnings_events, first_disclosures
from app.models import DailyPrice, EarningsEvent, LimitMoveReason, Statement, Stock, StockClassInterval, TdnetDisclosure, Topix

D = date.fromisoformat
FY = D("2027-03-31")


def test_first_disclosures() -> None:
    got = first_disclosures([
        ("11110", D("2026-10-14"), "15:30:00", FY, "2Q", False),
        ("11110", D("2026-11-04"), "15:30:00", FY, "2Q", False),
        ("11110", D("2026-10-14"), "13:00:00", FY, "FY", True),
        ("22220", D("2026-10-30"), "16:00:00", FY, "2Q", False),
        ("22220", D("2026-10-30"), "13:00:00", FY, "1Q", False),
    ])
    assert got == {("11110", D("2026-10-14")): "15:30:00", ("22220", D("2026-10-30")): "13:00:00"}


def _stmt(no, code, d, t, period="2Q", revision=False):
    return {"disclosure_no": no, "code": code, "disclosed_date": D(d), "disclosed_time": t,
            "type_of_period": period, "fiscal_year_end": FY, "is_revision": revision}


def test_batch_marks_first_disclosure() -> None:
    init_db()
    db = SessionLocal()
    try:
        upsert(db, Statement, [
            _stmt("a1", "11110", "2026-10-14", "15:30:00"),
            _stmt("a2", "11110", "2026-10-21", "15:30:00"),
            _stmt("a3", "11110", "2026-10-14", "13:00:00", revision=True),
            _stmt("a4", "11110", "2026-10-22", "15:30:00", period="3Q"),
        ])
        days = [D("2026-10-13") + timedelta(days=i) for i in range(12)]
        upsert(db, DailyPrice, [{"code": "11110", "date": d, "open": 100, "high": 110, "low": 90,
                                 "close": 105, "adj_open": 100, "adj_close": 105} for d in days])
        upsert(db, Topix, [{"date": d, "open": 2000, "close": 2000} for d in days])
        compute_earnings_events(db)
        e = db.get(EarningsEvent, ("11110", D("2026-10-14")))
        assert (e.is_first, e.disclosed_time, e.base_date) == (True, "15:30:00", D("2026-10-15"))
        assert db.get(EarningsEvent, ("11110", D("2026-10-21"))).is_first is False
        assert (e.next_disclosed_date, e.end_date, e.return_to_next, e.alpha_to_next) == \
            (D("2026-10-22"), D("2026-10-21"), 5.0, 5.0)
        e = db.get(EarningsEvent, ("11110", D("2026-10-22")))
        assert (e.next_disclosed_date, e.end_date, e.return_to_next) == (None, D("2026-10-24"), 5.0)
    finally:
        db.close()


def _ev(code, d, r, a, t="15:30:00", first=True, nxt=None):
    return {"code": code, "disclosed_date": D(d), "base_date": D(d) + timedelta(days=1),
            "base_price": 1000, "return_to_next": r, "alpha_to_next": a, "return_to_date": -1,
            "disclosed_time": t, "is_first": first, "next_disclosed_date": D(nxt) if nxt else None,
            "end_date": D(nxt) - timedelta(days=1) if nxt else D("2026-11-05")}


def test_earnings_perf_ranking() -> None:
    db = SessionLocal()
    try:
        db.query(EarningsEvent).delete()
        db.query(DailyPrice).delete()
        db.commit()
        db.query(Topix).delete()
        upsert(db, Stock, [{"code": c, "name": n, "market": mk, "sector33": sec} for c, n, mk, sec in
                           (("11110", "Ａ社", "プライム", "小売業"), ("22220", "B社", "グロース", "情報・通信業"),
                            ("44440", "D社", None, None))])
        upsert(db, Topix, [{"date": D(x), "close": 1} for x in
                           ("2026-09-30", "2026-10-01", "2026-10-30", "2026-11-02", "2026-11-04", "2026-11-05")])
        upsert(db, EarningsEvent, [
            _ev("11110", "2026-10-14", 5.0, 3.0), _ev("11110", "2026-11-04", 50.0, 50.0, first=False),
            _ev("22220", "2026-10-30", 12.5, 10.0, t="13:00:00"), _ev("33330", "2026-10-20", 99.0, 99.0, first=False),
            _ev("44440", "2026-09-30", 1.0, 1.0, t="15:00:00", nxt="2026-10-01"),
            _ev("44440", "2026-10-01", None, None, t="16:00:00"),
        ])
        upsert(db, DailyPrice, [{"code": "11110", "date": D("2026-11-05"), "close": 1}])
    finally:
        db.close()
    c = TestClient(app)
    d = c.get("/api/ranking/earnings-perf").json()
    assert d["months"] == ["2026-10", "2026-09"]
    assert d["month"] == "2026-10" and d["as_of"] == "2026-11-05"
    got = [(r["rank"], r["code"], r["session"], r["return_to_next"]) for r in d["rows"]]
    assert got == [(1, "22220", "intraday", 12.5), (2, "11110", "after", 5.0), (3, "44440", "after", None)]
    top = d["rows"][0]
    assert top["name"] == "B社" and top["alpha_to_next"] == 10.0 and top["disclosed_time"] == "13:00"
    assert (top["market"], top["sector33"]) == ("グロース", "情報・通信業")
    assert (top["next_disclosed_date"], top["end_date"], top["bdays"]) == (None, "2026-11-05", 3)
    sep = c.get("/api/ranking/earnings-perf", params={"month": "2026-09"}).json()
    assert [(r["code"], r["session"], r["end_date"], r["bdays"]) for r in sep["rows"]] == \
        [("44440", "intraday", "2026-09-30", 0)]
    assert c.get("/api/ranking/earnings-perf", params={"month": "2026-08"}).json()["rows"] == []
    for bad in ("2026-13", "2026/10", "26-10"):
        assert c.get("/api/ranking/earnings-perf", params={"month": bad}).status_code == 400


def test_pts_tab_moved_into_ranking() -> None:
    html = (ROOT / "static/index.html").read_text(encoding="utf-8")
    tabs = (ROOT / "static/js/tabs.js").read_text(encoding="utf-8")
    rk = (ROOT / "static/js/ranking.js").read_text(encoding="utf-8")
    rkm = (ROOT / "static/js/ranking-move.js").read_text(encoding="utf-8")
    pts = (ROOT / "static/js/pts.js").read_text(encoding="utf-8")
    nav = html[html.index("<nav id=\"app-nav\">"):html.index("</nav>")]
    ranking = html[html.index('id="tab-ranking"'):html.index('id="tab-monthly"')]
    assert 'data-tab="pts"' not in html and 'id="tab-pts"' not in html
    assert 'data-tab="pts"' not in nav
    assert 'id="rk-menu"' in ranking and 'id="rk-sub-move"' in ranking
    assert 'id="rk-sub-perf"' in ranking and 'id="rk-sub-pts"' in ranking
    assert ">決算発表後パフォーマンス<" in rk and ">夜間 PTS ランキング<" in rk
    for el in ('id="pts-date"', 'id="pts-ranking"', 'id="pts-at"', 'id="pts-info"',
               'id="pts-summary"', 'id="pts-tbl"', 'data-ranking="night_up"',
               'data-ranking="night_down"', 'data-ranking="night_volume"'):
        assert el in ranking
    assert 'id="rk-kind"' in ranking and 'id="rk-tbl"' in ranking and 'id="rk-move-tbl"' in ranking
    tabs_lit = tabs.split("const TABS")[1].split(";")[0]
    assert '"pts"' not in tabs_lit
    assert '"pts"' in tabs.split("const RANKING_SUBS")[1].split(";")[0]
    assert '"stop_high"' in tabs.split("const RANKING_SUBS")[1].split(";")[0]
    assert 'if(tab === "pts")' in tabs and 'code: "pts"' in tabs
    assert "showRankingSub" in tabs and "showRankingSub" in rk
    assert 'rkSub === "pts"' in rk and "loadPriceRanking" in rkm
    assert "$(\"#pts-date\")" in pts and "$(\"#pts-tbl\")" in pts
    assert 'id="pts-tbl" class="sheet"' in html
    assert "shortName(raw)" in pts
    assert "<thead>" in pts and "</tbody>" in pts


def _px(code: str, d: str, c: float, *, h: float | None = None, lo: float | None = None,
        factor: float = 1.0, ul: int = 0, ll: int = 0, turn: float = 1e8, cap: float = 10000.0) -> dict:
    hi = c if h is None else h
    lw = c if lo is None else lo
    return {
        "code": code, "date": D(d),
        "open": c, "high": hi, "low": lw, "close": c,
        "volume": 10000.0, "turnover": turn, "adj_factor": factor,
        "adj_open": c * factor, "adj_high": hi * factor, "adj_low": lw * factor, "adj_close": c * factor,
        "adj_volume": 10000.0, "market_cap": cap,
        "upper_limit": ul, "lower_limit": ll,
    }


def test_price_rankings_and_limit_reasons() -> None:
    from datetime import datetime

    init_db()
    db = SessionLocal()
    try:
        db.query(LimitMoveReason).delete()
        db.query(TdnetDisclosure).delete()
        db.query(StockClassInterval).delete()
        db.query(DailyPrice).delete()
        db.query(Stock).delete()
        db.commit()
        stocks = [
            {"code": "10010", "name": "上昇トップ社", "market": "グロース", "sector33": "情報・通信業", "product_category": "011"},
            {"code": "10020", "name": "下落トップ社", "market": "プライム", "sector33": "電気機器", "product_category": "011"},
            {"code": "10030", "name": "分割新高値社", "market": "スタンダード", "sector33": "機械", "product_category": "011"},
            {"code": "10040", "name": "両方向制限社", "market": "グロース", "sector33": "サービス業", "product_category": "011"},
            {"code": "99990", "name": "対象外ETF", "market": "その他", "sector33": None, "product_category": "099"},
        ]
        upsert(db, Stock, stocks)
        upsert(db, StockClassInterval, [
            {
                "code": s["code"], "valid_from": D("0001-01-01"), "valid_to": D("9999-12-31"),
                "sector33": s["sector33"], "market": s["market"], "scale_category": None,
                "product_category": s["product_category"],
            }
            for s in stocks
        ])
        prices = [
            _px("10010", "2025-12-19", 400),
            _px("10010", "2025-12-30", 500),
            _px("10010", "2026-11-20", 800),
            _px("10010", "2026-11-30", 850),
            _px("10010", "2026-12-14", 900),
            _px("10010", "2026-12-18", 1000, h=1020, lo=980),
            _px("10010", "2026-12-21", 1300, h=1300, lo=1150, ul=1),
            _px("10020", "2025-12-19", 2000),
            _px("10020", "2025-12-30", 1900),
            _px("10020", "2026-11-20", 1600),
            _px("10020", "2026-11-30", 1500),
            _px("10020", "2026-12-14", 1400),
            _px("10020", "2026-12-18", 1200, h=1210, lo=1180),
            _px("10020", "2026-12-21", 900, h=950, lo=900, ll=1),
            _px("10030", "2025-12-30", 2000, h=2100, lo=1950, factor=0.5),
            _px("10030", "2026-06-10", 2200, h=2200, lo=2000, factor=0.5),
            _px("10030", "2026-12-18", 1080, h=1100, lo=1050, factor=1.0),
            _px("10030", "2026-12-21", 1120, h=1150, lo=1090, factor=1.0),
            _px("10040", "2026-12-18", 500),
            _px("10040", "2026-12-21", 520, h=600, lo=400, ul=1, ll=1),
            _px("99990", "2026-12-18", 100),
            _px("99990", "2026-12-21", 200),
        ]
        upsert(db, DailyPrice, prices)
        upsert(db, TdnetDisclosure, [{
            "disclosure_no": "20261221000123",
            "code": "10010",
            "disclosed_at": datetime(2026, 12, 21, 15, 30),
            "title": "通期業績予想の上方修正に関するお知らせ",
            "origin": "tdnet_list",
        }])
    finally:
        db.close()

    c = TestClient(app)
    meta = c.get("/api/ranking/dates").json()
    assert meta["date"] == "2026-12-21" and meta["latest_date"] == "2026-12-21"
    assert meta["stop_high_count"] == 2 and meta["stop_low_count"] == 2

    up1d = c.get("/api/ranking/price", params={"kind": "up_1d"}).json()
    assert [(r["code"], r["chg_pct"]) for r in up1d["rows"]] == [
        ("10010", 30.0), ("10040", 4.0), ("10030", 3.7),
    ]
    assert "99990" not in {r["code"] for r in up1d["rows"]}

    dn1d = c.get("/api/ranking/price", params={"kind": "down_1d"}).json()
    assert [(r["code"], r["chg_pct"]) for r in dn1d["rows"]] == [("10020", -25.0)]

    for kind, top_code, expected_pct in (
        ("up_wtd", "10010", 30.0),
        ("up_1w", "10010", 44.44),
        ("up_mtd", "10010", 52.94),
        ("up_1m", "10010", 62.5),
        ("up_ytd", "10010", 160.0),
        ("up_1y", "10010", 225.0),
    ):
        res = c.get("/api/ranking/price", params={"kind": kind}).json()
        assert res["rows"][0]["code"] == top_code and res["rows"][0]["chg_pct"] == expected_pct, kind

    ytd_split = next(r for r in c.get("/api/ranking/price", params={"kind": "up_ytd"}).json()["rows"] if r["code"] == "10030")
    assert (ytd_split["close"], ytd_split["base_close"], ytd_split["chg_pct"]) == (1120.0, 1000.0, 12.0)

    h52 = c.get("/api/ranking/price", params={"kind": "high_52w"}).json()
    by_code = {r["code"]: r for r in h52["rows"]}
    assert set(by_code) == {"10010", "10030", "10040"}
    assert (by_code["10030"]["extremum"], by_code["10030"]["prev_extremum"]) == (1150.0, 1100.0)

    l52 = c.get("/api/ranking/price", params={"kind": "low_52w"}).json()
    assert {r["code"] for r in l52["rows"]} == {"10020", "10040"}

    hytd = c.get("/api/ranking/price", params={"kind": "high_ytd"}).json()
    assert {r["code"] for r in hytd["rows"]} == {"10010", "10030", "10040"}

    lytd = c.get("/api/ranking/price", params={"kind": "low_ytd"}).json()
    assert {r["code"] for r in lytd["rows"]} == {"10020", "10040"}

    past = c.get("/api/ranking/price", params={"kind": "up_1d", "date": "2026-12-18"}).json()
    assert past["date"] == "2026-12-18" and past["latest_date"] == "2026-12-21"
    assert past["rows"][0]["code"] == "10010"

    assert c.post(
        "/api/ranking/limit-reasons",
        json={"code": "1001", "date": "2026-12-21", "reason": "上方修正"},
        headers={"X-Forwarded-For": "203.0.113.10"},
    ).status_code == 403

    assert c.post(
        "/api/ranking/limit-reasons",
        json={"code": "1001", "date": "2026-12-21", "reason": "上方修正", "author_ai": "Gemini Carbon"},
    ).status_code == 400

    assert c.post(
        "/api/ranking/limit-reasons",
        json={"code": "1003", "date": "2026-12-21", "reason": "S高ではない"},
    ).status_code == 404

    assert c.post(
        "/api/ranking/limit-reasons",
        json={"code": "1004", "date": "2026-12-21", "reason": "両方到達"},
    ).status_code == 400

    bad = c.post(
        "/api/ranking/limit-reasons",
        json={
            "code": "1001", "date": "2026-12-21", "reason": "",
            "sources": [{"title": "x", "url": "ftp://bad"}],
        },
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "LIMIT_REASON_INVALID"

    dry = c.post(
        "/api/ranking/limit-reasons",
        json={"code": "1001", "date": "2026-12-21", "reason": "乾走テスト", "dry_run": True},
    ).json()
    assert dry["dry_run"] is True and dry["saved"] is False and dry["id"] is None

    saved1 = c.post(
        "/api/ranking/limit-reasons",
        json={
            "code": "1001",
            "date": "2026-12-21",
            "reason": "通期営業利益予想を前期比45%増へ上方修正、期末配当も増配",
            "sources": [{"title": "通期業績予想の上方修正に関するお知らせ", "url": "/api/stock/pdf/20261221000123", "date": "2026-12-21"}],
        },
    )
    assert saved1.status_code == 200
    s1 = saved1.json()
    assert s1["saved"] is True and s1["unchanged"] is False and s1["side"] == "upper"
    assert "author_ai" not in s1

    dup = c.post(
        "/api/ranking/limit-reasons",
        json={
            "code": "1001",
            "date": "2026-12-21",
            "reason": "通期営業利益予想を前期比45%増へ上方修正、期末配当も増配",
            "sources": [{"title": "通期業績予想の上方修正に関するお知らせ", "url": "/api/stock/pdf/20261221000123", "date": "2026-12-21"}],
        },
    ).json()
    assert dup["saved"] is False and dup["unchanged"] is True and dup["id"] == s1["id"]

    both_ok = c.post(
        "/api/ranking/limit-reasons",
        json={
            "code": "1004", "date": "2026-12-21", "side": "upper",
            "reason": "大型受注の報道で一時ストップ高",
        },
    )
    assert both_ok.status_code == 200

    sh = c.get("/api/ranking/price", params={"kind": "stop_high"}).json()
    sh_top = next(r for r in sh["rows"] if r["code"] == "10010")
    assert sh_top["reason"] == "通期営業利益予想を前期比45%増へ上方修正、期末配当も増配"
    assert "reason_author" not in sh_top
    assert sh_top["reason_sources"][0]["url"] == "/api/stock/pdf/20261221000123"

    targets = c.get("/api/ranking/limit-reasons", params={"date": "2026-12-21"}).json()
    t10010 = next(r for r in targets["rows"] if r["code"] == "10010" and r["side"] == "upper")
    assert t10010["disclosures"][0]["disclosure_no"] == "20261221000123"
    missing = c.get("/api/ranking/limit-reasons", params={"date": "2026-12-21", "missing_only": "true"}).json()
    assert ("10010", "upper") not in {(r["code"], r["side"]) for r in missing["rows"]}
    assert ("10020", "lower") in {(r["code"], r["side"]) for r in missing["rows"]}

    deleted = c.delete(f"/api/ranking/limit-reasons/{s1['id']}")
    assert deleted.status_code == 200 and deleted.json()["deleted"] is True
    assert "author_ai" not in deleted.json()
    assert c.delete(f"/api/ranking/limit-reasons/{s1['id']}").status_code == 404


def test_migrate_limit_move_reasons_drop_author() -> None:
    from sqlalchemy import text

    from app.db import engine, migrate_limit_move_reasons_drop_author

    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS limit_move_reasons"))
        conn.execute(text(
            "CREATE TABLE limit_move_reasons ("
            "id INTEGER PRIMARY KEY, code VARCHAR(5) NOT NULL, date DATE NOT NULL, "
            "side VARCHAR(8) NOT NULL, ai_vendor VARCHAR(32) NOT NULL, ai_model VARCHAR(64), "
            "ai_version VARCHAR(120), author_ai VARCHAR(120) NOT NULL, reason TEXT NOT NULL, "
            "sources_json TEXT NOT NULL, doc_hash VARCHAR(64) NOT NULL, saved_at DATETIME NOT NULL)"
        ))
        conn.execute(text(
            "INSERT INTO limit_move_reasons VALUES "
            "(7, '44980', '2026-12-21', 'upper', 'Gemini', 'Carbon', NULL, 'Gemini Carbon', "
            "'PQC関連として物色', '[]', 'abc', '2026-12-21 15:00:00')"
        ))
    assert migrate_limit_move_reasons_drop_author() is True
    assert migrate_limit_move_reasons_drop_author() is False
    with engine.connect() as conn:
        cols = [r[1] for r in conn.execute(text("PRAGMA table_info(limit_move_reasons)")).fetchall()]
        assert cols == ["id", "code", "date", "side", "reason", "sources_json", "doc_hash", "saved_at"]
        row = conn.execute(text("SELECT id, code, reason FROM limit_move_reasons")).fetchone()
        assert tuple(row) == (7, "44980", "PQC関連として物色")
