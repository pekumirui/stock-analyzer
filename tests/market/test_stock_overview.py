from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pytest

from tests.market.jquants_columns import fy_columns
from app.db import SessionLocal
from app.models import (DailyPrice, EarningsDatePub, LendingFee, MarginAlert, MarginBalance, ShortPosition, Statement, Stock,
                        StockClassInterval)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

import earnings_tools


def _st(no: str, day: str, doc: str, **raw) -> Statement:
    d = date.fromisoformat(day)
    period = doc[:2] if "FinancialStatements" in doc else "FY"
    closed = doc.startswith("FYFinancialStatements") or d.month <= 3
    fy_end = date(d.year if closed else d.year + 1, 3, 31)
    return Statement(disclosure_no=no, code="99990", disclosed_date=d, disclosed_time="15:30:00",
                     type_of_document=doc, type_of_period=period, fiscal_year_end=fy_end,
                     raw_json=json.dumps(raw), **fy_columns(raw))


def _seed() -> None:
    db = SessionLocal()
    try:
        db.add(Stock(code="99990", name="テスト工業", market="プライム", sector33="金属製品"))
        db.add(Stock(code="99980", name="株価なし"))
        db.add_all([
            DailyPrice(code="99990", date=date(2026, 10, 22), close=1000.0, adj_close=500.0, market_cap=24500.0),
            DailyPrice(code="99990", date=date(2026, 10, 23), close=510.0, adj_close=510.0, market_cap=24990.0),
        ])
        db.add_all([
            _st("1", "2026-05-12", "FYFinancialStatements_Consolidated_JP",
                NxFEPS="40.0", NxFDivAnn="15.0", BPS="600.0", ROE="0.071", EqAR="0.45"),
            _st("2", "2026-08-05", "1QFinancialStatements_Consolidated_JP",
                FEPS="40.0", FDivAnn="15.0", BPS="", EqAR="0.46"),
            _st("3", "2026-09-30", "EarnForecastRevision", FEPS="51.0"),
            _st("4", "2026-10-01", "DividendForecastRevision", FDivAnn="", FEPS=""),
        ])
        db.add_all([
            EarningsDatePub(code="99990", fq_name="2Q", pub_date=date(2026, 10, 1), sch_date=date(2026, 11, 10),
                            fye="0331", co_name="テスト工業"),
            EarningsDatePub(code="99990", fq_name="2Q", pub_date=date(2026, 10, 20), sch_date=date(2026, 11, 7),
                            fye="0331", co_name="テスト工業"),
            EarningsDatePub(code="99980", fq_name="2Q", pub_date=date(2026, 10, 20), sch_date=None,
                            fye="0331", co_name="株価なし"),
        ])
        db.commit()
    finally:
        db.close()


def test_overview(c) -> None:
    _seed()
    r = c.get("/api/stock/9999/overview?today=2026-10-26")
    assert r.status_code == 200
    d = r.json()
    assert (d["code"], d["name"], d["market"], d["sector33"]) == ("99990", "テスト工業", "プライム", "金属製品")
    q = d["quote"]
    assert q["date"] == "2026-10-23" and q["close"] == 510.0 and q["market_cap"] == 24990.0
    assert abs(q["change_pct"] - 0.02) < 1e-9 and abs(q["change"] - 10.0) < 1e-6
    assert d["next_earnings"] == {"date": "2026-11-07", "fq": "2Q"}
    m = d["metrics"]
    assert m["per"] == 510.0 / 51.0
    assert m["pbr"] == 510.0 / 600.0
    assert m["dividend_yield"] == 15.0 / 510.0
    assert m["roe"] == 0.071 and m["equity_ratio"] == 0.46

    assert c.get("/api/stock/9999/overview?today=2026-11-08").json()["next_earnings"] is None

    d = c.get("/api/stock/9998/overview?today=2026-10-26").json()
    assert d["quote"] is None
    assert d["next_earnings"] == {"date": None, "fq": None}
    assert d["metrics"] == {"per": None, "pbr": None, "dividend_yield": None, "roe": None, "equity_ratio": None}

    assert c.get("/api/stock/1234/overview").status_code == 404
    assert c.get("/api/stock/xx/overview").status_code == 400


def test_fy_actual_without_forecast_hides_per(c) -> None:
    db = SessionLocal()
    try:
        db.add(Stock(code="99940", name="予想なし工業"))
        db.add(DailyPrice(code="99940", date=date(2026, 10, 23), close=1000.0, adj_factor=1.0))
        q3 = _st("8", "2026-02-10", "3QFinancialStatements_Consolidated_JP", FEPS="30.0")
        fy = _st("9", "2026-05-12", "FYFinancialStatements_Consolidated_JP", NxFEPS="", FEPS="")
        q3.type_of_period, fy.type_of_period = "3Q", "FY"
        for r in (q3, fy):
            r.code, r.fiscal_year_end = "99940", date(2026, 3, 31)
        db.add_all([q3, fy])
        db.commit()
    finally:
        db.close()
    assert c.get("/api/stock/9994/overview").json()["metrics"]["per"] is None


def test_overview_after_split(c) -> None:
    db = SessionLocal()
    try:
        db.add(Stock(code="99970", name="分割工業"))
        db.add_all([
            DailyPrice(code="99970", date=date(2026, 5, 12), close=40000.0, adj_factor=1.0),
            DailyPrice(code="99970", date=date(2026, 6, 29), close=4000.0, adj_factor=0.1),
            DailyPrice(code="99970", date=date(2026, 10, 23), close=4100.0, adj_factor=1.0),
        ])
        fy = _st("97", "2026-05-12", "FYFinancialStatements_Consolidated_JP",
                 NxFEPS="400.0", NxFDivAnn="100.0", BPS="6000.0")
        fy.code, fy.type_of_period, fy.fiscal_year_end = "99970", "FY", date(2026, 3, 31)
        db.add(fy)
        db.commit()
    finally:
        db.close()
    m = c.get("/api/stock/9997/overview?today=2026-10-26").json()["metrics"]
    assert abs(m["pbr"] - 4100.0 / 600.0) < 1e-9
    assert abs(m["per"] - 4100.0 / 40.0) < 1e-9
    assert abs(m["dividend_yield"] - 10.0 / 4100.0) < 1e-9


def test_withdrawn_dividend_forecast_hides_yield(c) -> None:
    db = SessionLocal()
    try:
        db.add(Stock(code="99960", name="取り下げ工業"))
        db.add(DailyPrice(code="99960", date=date(2026, 10, 23), close=1000.0, adj_factor=1.0))
        rows = [
            _st("961", "2026-05-12", "FYFinancialStatements_Consolidated_JP", NxFEPS="50.0", NxFDivAnn="25.0"),
            _st("962", "2026-08-14", "EarnForecastRevision", FDivAnn="", FEPS=""),
        ]
        for r in rows:
            r.code = "99960"
        db.add_all(rows)
        db.commit()
        assert c.get("/api/stock/9996/overview").json()["metrics"]["dividend_yield"] == 25.0 / 1000.0
        rows[1].withdrawn_forecasts = ("net_sales", "operating_profit", "ordinary_profit", "profit", "eps",
                                       "div_annual")
        db.commit()
    finally:
        db.close()
    m = c.get("/api/stock/9996/overview").json()["metrics"]
    assert m["dividend_yield"] is None and m["per"] is None


def test_spa_stock_sub_tabs() -> None:
    html = (ROOT / "static/index.html").read_text(encoding="utf-8")
    tabs = (ROOT / "static/js/tabs.js").read_text(encoding="utf-8")
    js = (ROOT / "static/js/stock.js").read_text(encoding="utf-8")
    for sub in ("summary", "price", "news", "holders"):
        assert f'data-sub="{sub}"' in html and f'id="st-sub-{sub}"' in html
    assert 'data-sub="decks"' not in html and 'id="st-sub-decks"' in html
    assert 'id="st-deck-list"' not in html and "← ニュース" in html and "← 説明資料" not in html
    st_tabs = html[html.index('id="st-tabs"') - 80:html.index('id="st-tabs"') + 80]
    assert 'class="nav-tabs"' in st_tabs and "fin-tabs" not in st_tabs
    assert 'id="st-quote"' in html and 'id="st-news" class="sheet"' in html and 'id="st-back"' in html
    assert 'id="st-filing"' not in html
    assert "/api/stock/${code}/overview" in js
    assert 'writeRoute("stock", stockRoutePath(), true)' in js
    assert '"popstate"' in tabs
    assert "history.pushState" in tabs


def test_chart_tab_moved_into_stock_price() -> None:
    html = (ROOT / "static/index.html").read_text(encoding="utf-8")
    tabs = (ROOT / "static/js/tabs.js").read_text(encoding="utf-8")
    js = (ROOT / "static/js/stock-price.js").read_text(encoding="utf-8")
    assert 'data-tab="chart"' not in html and 'id="tab-chart"' not in html
    assert not (ROOT / "static/js/chart-tab.js").exists()
    sub = html[html.index('id="st-sub-price"'):html.index('id="st-sub-news"')]
    for el in ('id="tf"', 'id="mas"', 'id="chart-sub"', 'id="chart-fund"', 'id="chart-hl"', 'id="chart-band"',
               'id="chart-log"', 'id="rel"',
               'id="chart"', 'id="perf-tbl" class="sheet"', 'class="evt-toggles"'):
        assert el in sub
    assert 'onclick="loadChart()"' not in html
    assert '"chart"' not in tabs.split("const TABS")[1].split(";")[0]
    assert 'if(tab === "chart")' in tabs and "`${code}/price`" in tabs
    assert 'showStock(code, "price")' in js
    assert "#stock/${c.code}/price" in (ROOT / "static/js/supply.js").read_text(encoding="utf-8")


def test_summary_reuses_earnings_tables() -> None:
    html = (ROOT / "static/index.html").read_text(encoding="utf-8")
    js = (ROOT / "static/js/stock.js").read_text(encoding="utf-8")
    sub = html[html.index('id="st-sub-summary"'):html.index('id="st-sub-price"')]
    for t in ("cum", "q", "prog", "rev"):
        assert f'data-stfin="{t}"' in sub and f'class="sheet fin" id="st-{t}-tbl"' in sub
    assert "data-fin=" not in sub
    assert "/api/earnings/detail/${code}?history=all`" in js
    for fn in ("renderFin($(\"#st-cum-tbl\")", "renderFin($(\"#st-q-tbl\")", "renderProg(", "renderRev("):
        assert fn in js


def test_same_day_reports_pick_the_newest_period(c) -> None:
    db = SessionLocal()
    try:
        db.add(Stock(code="99950", name="訂正工業"))
        db.add(DailyPrice(code="99950", date=date(2026, 11, 12), close=1000.0, adj_factor=1.0))
        old_1q = _st("20261112576239", "2026-11-12", "1QFinancialStatements_Consolidated_JP",
                     BPS="1800.0", EqAR="0.60")
        new_2q = _st("20261112576228", "2026-11-12", "2QFinancialStatements_Consolidated_JP",
                     BPS="1100.0", EqAR="0.64")
        old_1q.type_of_period, old_1q.fiscal_year_end = "1Q", date(2026, 3, 31)
        new_2q.type_of_period, new_2q.fiscal_year_end = "2Q", date(2027, 3, 31)
        for r in (old_1q, new_2q):
            r.code = "99950"
        db.add_all([old_1q, new_2q])
        db.commit()
    finally:
        db.close()
    m = c.get("/api/stock/9995/overview").json()["metrics"]
    assert m["pbr"] == 1000.0 / 1100.0 and m["equity_ratio"] == 0.64


def test_per_and_pbr_use_shares_after_buyback(c) -> None:
    db = SessionLocal()
    try:
        db.add(Stock(code="99930", name="買戻し工業"))
        db.add(DailyPrice(code="99930", date=date(2026, 11, 25), close=5710.0, adj_factor=1.0))
        rows = [
            _st("20260420506537", "2026-04-27", "FYFinancialStatements_Consolidated_JP", BPS="3340.44",
                ShEq="", ShOutFY="199954180", TrShFY="1966478", NxFNp="70000000000", NxFEPS="353.31"),
            _st("20261028557458", "2026-10-30", "EarnForecastRevision", FNP="75000000000", FEPS="435.5"),
            _st("20261028557709", "2026-10-30", "2QFinancialStatements_Consolidated_JP", BPS="",
                ShEq="449691000000", ShOutFY="166454180", TrShFY="1968286", AvgSh="178842968",
                NP="31321000000", EPS="175.13", FNP="75000000000", FEPS="435.5"),
            _st("20261112576755", "2026-11-13", "2QFinancialStatements_Consolidated_JP", BPS="", ShEq="",
                ShOutFY="", TrShFY="", FNP="", FEPS=""),
        ]
        for r in rows:
            r.code = "99930"
        db.add_all(rows)
        db.commit()
    finally:
        db.close()
    m = c.get("/api/stock/9993/overview").json()["metrics"]
    shares = 166454180 - 1968286
    assert abs(m["per"] - 5710.0 / round(75000000000 / shares, 2)) < 1e-9 and round(m["per"], 1) == 12.5
    assert abs(m["pbr"] - 5710.0 / round(449691000000 / shares, 2)) < 1e-9 and round(m["pbr"], 2) == 2.09


def test_per_keeps_company_eps_when_eps_is_not_profit_over_shares(c) -> None:
    db = SessionLocal()
    try:
        db.add(Stock(code="99920", name="優先株工業"))
        db.add(DailyPrice(code="99920", date=date(2026, 11, 25), close=1000.0, adj_factor=1.0))
        q2 = _st("9921", "2026-11-10", "2QFinancialStatements_Consolidated_JP", ShOutFY="10000000",
                 NP="500000000", EPS="30.0", AvgSh="10000000", FNP="1000000000", FEPS="80.0")
        q2.code = "99920"
        db.add(q2)
        db.commit()
    finally:
        db.close()
    assert c.get("/api/stock/9992/overview").json()["metrics"]["per"] == 1000.0 / 80.0


def test_per_keeps_company_eps_when_average_shares_count_preferred_as_common(c) -> None:
    db = SessionLocal()
    try:
        db.add(Stock(code="99910", name="参加型優先株工業"))
        db.add(DailyPrice(code="99910", date=date(2026, 11, 25), close=313.0, adj_factor=1.0))
        q2 = _st("9911", "2026-11-16", "2QFinancialStatements_Consolidated_JP", ShOutFY="39511728",
                 TrShFY="818777", AvgSh="171516511", NP="5760000000", EPS="33.59",
                 FNP="6000000000", FEPS="34.09")
        q2.code = "99910"
        db.add(q2)
        db.commit()
    finally:
        db.close()
    assert c.get("/api/stock/9991/overview").json()["metrics"]["per"] == 313.0 / 34.09


def test_pbr_hides_negative_equity(c) -> None:
    db = SessionLocal()
    try:
        db.add(Stock(code="99900", name="債務超過工業"))
        db.add(DailyPrice(code="99900", date=date(2026, 11, 25), close=300.0, adj_factor=1.0))
        fy = _st("9901", "2026-02-13", "FYFinancialStatements_Consolidated_JP", BPS="50.02",
                 ShEq="201000000", ShOutFY="4025671")
        q3 = _st("9902", "2026-11-13", "3QFinancialStatements_Consolidated_JP", BPS="",
                 ShEq="-25000000", ShOutFY="4086331")
        fy.fiscal_year_end = date(2025, 12, 31)
        q3.fiscal_year_end = date(2026, 12, 31)
        for r in (fy, q3):
            r.code = "99900"
        db.add_all([fy, q3])
        db.commit()
    finally:
        db.close()
    assert c.get("/api/stock/9990/overview").json()["metrics"]["pbr"] is None


def _add_reports(code: str, reports: list[Statement]) -> None:
    db = SessionLocal()
    try:
        db.add(Stock(code=code, name="訂正の多い工業"))
        for r in reports:
            r.code = code
        db.add_all(reports)
        db.commit()
    finally:
        db.close()


def _of(period_end: date, report: Statement) -> Statement:
    report.fiscal_year_end = period_end
    return report


def test_late_correction_of_an_older_period_does_not_replace_the_newest_ratios(c) -> None:
    this_year, last_year = date(2027, 3, 31), date(2026, 3, 31)
    _add_reports("99890", [
        _of(last_year, _st("8901", "2026-05-14", "FYFinancialStatements_Consolidated_JP", ROE="0.08", EqAR="0.50")),
        _of(this_year, _st("8902", "2026-11-11", "2QFinancialStatements_Consolidated_JP", EqAR="0.559")),
        _of(this_year, _st("8903", "2026-11-25", "1QFinancialStatements_Consolidated_JP", EqAR="0.576")),
        _of(date(2025, 3, 31), _st("8904", "2026-11-26", "FYFinancialStatements_Consolidated_JP", ROE="-0.006")),
    ])
    m = c.get("/api/stock/9989/overview").json()["metrics"]
    assert (m["roe"], m["equity_ratio"]) == (0.08, 0.559)


def test_roe_is_blank_when_the_newest_full_year_reports_none(c) -> None:
    _add_reports("99880", [
        _of(date(2025, 3, 31), _st("8801", "2025-05-14", "FYFinancialStatements_Consolidated_JP", ROE="0.144")),
        _of(date(2026, 3, 31), _st("8802", "2026-05-14", "FYFinancialStatements_Consolidated_JP", ROE="")),
    ])
    assert c.get("/api/stock/9988/overview").json()["metrics"]["roe"] is None


def test_roe_survives_a_correction_that_leaves_it_blank(c) -> None:
    fy = date(2026, 3, 31)
    _add_reports("99870", [
        _of(fy, _st("8701", "2026-05-14", "FYFinancialStatements_Consolidated_JP", ROE="0.04")),
        _of(fy, _st("8702", "2026-11-13", "FYFinancialStatements_Consolidated_JP", ROE="")),
    ])
    assert c.get("/api/stock/9987/overview").json()["metrics"]["roe"] == 0.04


def test_roe_ignores_the_fourth_quarter_of_a_fifteen_month_year(c) -> None:
    _add_reports("99860", [
        _of(date(2025, 9, 30), _st("8601", "2025-11-12", "FYFinancialStatements_Consolidated_JP", ROE="0.278")),
        _of(date(2026, 12, 31), _st("8602", "2026-11-12", "4QFinancialStatements_Consolidated_JP", ROE="")),
    ])
    assert c.get("/api/stock/9986/overview").json()["metrics"]["roe"] == 0.278


def _seed_undecided_full_year(code: str, reports: list[tuple[str, str, date]]) -> None:
    db = SessionLocal()
    try:
        db.add(Stock(code=code, name="延期工業"))
        db.add_all([
            EarningsDatePub(code=code, fq_name="FY", pub_date=date(2026, 3, 3), sch_date=date(2026, 5, 13),
                            fye="0331", co_name="延期工業"),
            EarningsDatePub(code=code, fq_name="FY", pub_date=date(2026, 5, 13), sch_date=None,
                            fye="0331", co_name="延期工業"),
        ])
        for i, (day, doc, fy_end) in enumerate(reports):
            s = _st(f"{code}{i}", day, doc)
            s.code, s.fiscal_year_end = code, fy_end
            db.add(s)
        db.commit()
    finally:
        db.close()


FY_REPORT, Q3_REPORT = "FYFinancialStatements_Consolidated_JP", "3QFinancialStatements_Consolidated_JP"
FY25, FY26 = date(2025, 3, 31), date(2026, 3, 31)


@pytest.mark.parametrize(("code", "reports", "expected"), [
    ("97710", [("2025-05-13", FY_REPORT, FY25), ("2026-08-07", FY_REPORT, FY26)], None),
    ("97711", [("2025-05-13", FY_REPORT, FY25), ("2026-05-13", FY_REPORT, FY26)], None),
    ("97712", [("2025-05-13", FY_REPORT, FY25)], {"date": None, "fq": None}),
    ("97713", [("2025-05-13", FY_REPORT, FY25), ("2026-08-07", Q3_REPORT, FY26)], {"date": None, "fq": None}),
    ("97714", [("2026-05-08", FY_REPORT, FY26), ("2026-08-07", FY_REPORT, FY26)], {"date": None, "fq": None}),
], ids=["あとで発表した", "未定と同じ日に発表した", "まだ出していない", "別の四半期だけ出した", "出し終えた期の訂正だけ出した"])
def test_未定の決算は_その期の短信が出たら未定と出さない(c, code, reports, expected) -> None:
    _seed_undecided_full_year(code, reports)
    assert c.get(f"/api/stock/{code}/overview?today=2026-12-22").json()["next_earnings"] == expected


FLAGS = ("restricted", "daily_publication", "monitoring", "restricted_by_jsf", "precaution_by_jsf", "unclear_or_sec_on_alert")


def _alert(code: str, app: str, pub: str, *on: str, reg: str = "001") -> MarginAlert:
    return MarginAlert(code=code, app_date=date.fromisoformat(app), pub_date=date.fromisoformat(pub), reg_class=reg,
                       short_out=400.0, long_out=1000.0, short_std_out=300.0, short_neg_out=100.0, long_std_out=600.0,
                       long_neg_out=400.0, **{f: int(f in on) for f in FLAGS})


@pytest.fixture
def margin_stock() -> str:
    code = "95550"
    with SessionLocal() as db:
        for model in (LendingFee, MarginAlert, MarginBalance, ShortPosition, StockClassInterval):
            db.query(model).delete()
        if db.get(Stock, code) is None:
            db.add(Stock(code=code, name="信用工業"))
        db.add_all([
            StockClassInterval(code=code, valid_from=date(2026, 1, 5), valid_to=date(2026, 12, 21), margin_type="信用"),
            StockClassInterval(code=code, valid_from=date(2026, 12, 21), valid_to=date.max, margin_type="貸借"),
            _alert(code, "2026-12-17", "2026-12-18", "restricted_by_jsf", "daily_publication", reg="002"),
            _alert(code, "2026-12-18", "2026-12-21", "restricted", "precaution_by_jsf", reg="003"),
            _alert("13010", "2026-12-21", "2026-12-22", "restricted_by_jsf"),
            MarginBalance(code=code, date=date(2026, 12, 16), pub_date=date(2026, 12, 17), iss_type="1", short_vol=0.0,
                          long_vol=900.0),
            MarginBalance(code=code, date=date(2026, 12, 21), pub_date=date(2026, 12, 22), iss_type="2", short_vol=2000.0,
                          long_vol=5000.0, short_std_vol=2000.0, short_neg_vol=0.0, long_std_vol=1000.0, long_neg_vol=4000.0),
            *(ShortPosition(disc_date=date(2026, 12, 21), seq=i, code=code, calc_date=date(2026, 12, 17), seller=f"売り手{i}",
                            fund="ファンド" if i == 7 else None, ratio=0.005 + i / 1000, shares=1000.0 * i) for i in range(8)),
        ])
        db.commit()
    return code


def _on(c, code: str, day: str) -> tuple:
    mg = c.get(f"/api/stock/{code}/overview?today={day}").json()["margin"]
    alert, balance = mg["alert"], mg["balance"]
    return (mg["margin_type"], mg["alerts_date"], alert and [f for f in FLAGS if alert[f]],
            balance and (balance["app_date"], balance["pub_date"], balance["long_vol"], balance["ratio"]), len(mg["short_reports"]))


def test_margin_section_shows_only_what_was_public_that_night(c, margin_stock) -> None:
    assert _on(c, margin_stock, "2026-01-04") == (None, None, None, None, 0)
    assert _on(c, margin_stock, "2026-12-17") == ("信用", None, None, ("2026-12-16", "2026-12-17", 900.0, None), 0)
    assert _on(c, margin_stock, "2026-12-18") == (
        "信用", "2026-12-17", ["daily_publication", "restricted_by_jsf"], ("2026-12-17", "2026-12-18", 1000.0, 2.5), 0)
    assert _on(c, margin_stock, "2026-12-21") == (
        "貸借", "2026-12-18", ["restricted", "precaution_by_jsf"], ("2026-12-18", "2026-12-21", 1000.0, 2.5), 8)
    assert _on(c, margin_stock, "2026-12-22") == ("貸借", "2026-12-21", None, ("2026-12-21", "2026-12-22", 5000.0, 2.5), 8)


def _text(c, code: str, day: str) -> str:
    def get_json(path, params, _timeout):
        return c.get(path, params={**(params or {}), "today": day} if path.endswith("/overview") else params).json()

    return earnings_tools.tool_stock_overview({}, get_json, code).split("## 信用・空売り\n")[1]


def test_margin_section_as_text(c, margin_stock) -> None:
    assert _text(c, margin_stock, "2026-12-22") == (
        "貸借区分 貸借（制度信用の買い・空売りとも可） / 規制なし\n"
        "信用残高（申込日 2026-12-21、公表日 2026-12-22） 買残 5,000株（制度 1,000株・一般 4,000株） / "
        "売残 2,000株（制度 2,000株・一般 0株） / 信用倍率 2.50倍\n"
        "逆日歩の記録なし\n"
        "空売り報告 0.5% 以上（計算日が 1 年以内。売り手ごとの最新。8 件中 5 件）\n"
        "計算日\t公表日\t売り手\t割合%\t株数\n"
        "2026-12-17\t2026-12-21\t売り手7 / ファンド\t1.20\t7,000\n"
        "2026-12-17\t2026-12-21\t売り手6\t1.10\t6,000\n"
        "2026-12-17\t2026-12-21\t売り手5\t1.00\t5,000\n"
        "2026-12-17\t2026-12-21\t売り手4\t0.90\t4,000\n"
        "2026-12-17\t2026-12-21\t売り手3\t0.80\t3,000")
    assert ("規制 東証の規制（増担。1次）・日証金の貸株注意喚起（申込日 2026-12-18、公表日 2026-12-21）"
            in _text(c, margin_stock, "2026-12-21"))
    assert "信用倍率 出せない" in _text(c, margin_stock, "2026-12-17")
    assert _text(c, margin_stock, "2026-01-04") == (
        "貸借区分 記録なし / 規制の記録なし\n信用残高なし\n空売り報告 0.5% 以上なし（計算日が 1 年以内）")


def _fee(code: str, app_day: int, fee: float | None, days: int | None) -> LendingFee:
    day = date(2026, 12, app_day)
    return LendingFee(code=code, app_date=day, settle_date=day, over_lent=0, max_fee=4.8, fee=fee, days=days)


@pytest.mark.parametrize("fees,per_day,line", [
    ([("95550", 18, 0.45, 3)], 0.15, "逆日歩（申込日 2026-12-18） 1 株 1 日あたり 0.15円 0.01%（% は終値に対する） / 最高料率 4.8円"),
    ([("95550", 18, None, None)], 0, "逆日歩（申込日 2026-12-18） 1 株 1 日あたり 0円 / 最高料率 4.8円"),
    ([("95550", 17, 0.45, 3), ("13010", 18, 0.1, 1)], None, "逆日歩なし（申込日 2026-12-18 の一覧に無い）"),
    ([("95550", 18, 0.45, 3), ("95550", 21, 9.0, 1)], 0.15,
     "逆日歩（申込日 2026-12-18） 1 株 1 日あたり 0.15円 0.01%（% は終値に対する） / 最高料率 4.8円"),
], ids=["日数で割る", "満額", "一覧に無い", "まだ公表されていない申込日は見ない"])
def test_latest_lending_fee(c, margin_stock, fees, per_day, line) -> None:
    with SessionLocal() as db:
        db.merge(DailyPrice(code=margin_stock, date=date(2026, 12, 21), close=1500.0))
        db.add_all(_fee(*fee) for fee in fees)
        db.commit()
    got = c.get(f"/api/stock/{margin_stock}/overview?today=2026-12-21").json()["margin"]
    assert got["lending_fees_date"] == "2026-12-18"
    assert got["lending_fee"] == (None if per_day is None else {"per_day": pytest.approx(per_day), "max_per_day": 4.8})
    assert line in _text(c, margin_stock, "2026-12-21").split("\n")


def test_lending_fee_is_shown_only_for_lendable_stocks(c, margin_stock) -> None:
    with SessionLocal() as db:
        db.add(_fee(margin_stock, 17, 0.45, 3))
        db.commit()
    assert "逆日歩" not in _text(c, margin_stock, "2026-12-18")


@pytest.mark.parametrize("reg,on,label", [
    ("001", ["restricted_by_jsf"], "日証金の貸株申込制限（売り禁。新規の制度信用の空売り不可）"),
    ("002", ["daily_publication", "restricted_by_jsf"], "日証金の貸株申込制限（売り禁。新規の制度信用の空売り不可）・東証の日々公表"),
    ("004", ["restricted"], "東証の規制（増担。2次）"),
    ("101", ["unclear_or_sec_on_alert"], "東証の規制解除・不明確情報などの注意喚起"),
    ("102", ["restricted"], "監理銘柄・東証の規制（増担）"),
    ("001", [], "規制区分 001"),
])
def test_every_reason_of_a_restriction_is_named(reg, on, label) -> None:
    assert earnings_tools._alert_label({"reg_class": reg, **{f: f in on for f in FLAGS}}) == label
