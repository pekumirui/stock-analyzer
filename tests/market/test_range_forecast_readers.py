from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import pytest

from app.db import SessionLocal
from app.market.analytics import next_year_forecast
from app.market.forecasts import forecast_points, latest_forecast, stated_value
from app.market.ingest import _statement_row, upsert_statements
from app.market.withdrawals import no_withdrawals
from app.models import Statement, Stock
from app.xbrl.statements import merge_into, statement_row

CODE = "95560"
B = 1_000_000_000
FY_START, FY_END = date(2025, 8, 1), date(2026, 7, 31)
NX_START, NX_H1_END, NX_END = date(2026, 8, 1), date(2027, 1, 31), date(2027, 7, 31)
Q1_END = date(2026, 10, 31)
FY_NO, Q1_NO = "20260911500001", "20261211500002"


def _fact(code, kind, target, start, end, value, side="point", consolidated=1):
    return SimpleNamespace(code=code, value_kind=kind, target_period=target, period_start=start, period_end=end,
                           is_consolidated=consolidated, value=value, range_side=side)


def _range(code, target, start, end, lower, upper, consolidated=1):
    return [_fact(code, "forecast", target, start, end, lower, "lower", consolidated),
            _fact(code, "forecast", target, start, end, upper, "upper", consolidated)]


def _filing(no: str, doc_type: str, period: str, at: datetime):
    return SimpleNamespace(doc_id="0812" + no, disclosure_no=no, code=CODE, doc_type=doc_type, period_type=period,
                           fiscal_year_end=FY_END, submitted_at=at,
                           title="決算短信〔日本基準〕（連結）", accounting_standard="JPGAAP")


def _fy_facts():
    return [
        _fact("net_sales", "actual", "FY", FY_START, FY_END, 42 * B),
        _fact("operating_income", "actual", "FY", FY_START, FY_END, 4 * B),
        _fact("net_income", "actual", "FY", FY_START, FY_END, 2.5 * B),
        _fact("eps_basic", "actual", "FY", FY_START, FY_END, 165.0),
        *_range("net_sales", "FY", NX_START, NX_END, 48 * B, 50.5 * B),
        *_range("net_sales", "H1", NX_START, NX_H1_END, 23 * B, 24 * B),
        *_range("net_income", "FY", NX_START, NX_END, 2.8 * B, 3.1 * B),
        *_range("eps_basic", "FY", NX_START, NX_END, 186.0, 206.0),
        *_range("dps", "annual", NX_START, NX_END, 40.0, 50.0, consolidated=0),
    ]


def _q1_facts():
    return [
        _fact("net_sales", "actual", "Q1", NX_START, Q1_END, 12 * B),
        _fact("operating_income", "actual", "Q1", NX_START, Q1_END, 1.2 * B),
        _fact("net_income", "actual", "Q1", NX_START, Q1_END, 0.8 * B),
        _fact("eps_basic", "actual", "Q1", NX_START, Q1_END, 53.0),
        *_range("net_sales", "FY", NX_START, NX_END, 48 * B, 50.5 * B),
        *_range("operating_income", "FY", NX_START, NX_END, 4.2 * B, 4.7 * B),
        *_range("net_income", "FY", NX_START, NX_END, 2.8 * B, 3.1 * B),
        *_range("eps_basic", "FY", NX_START, NX_END, 186.0, 206.0),
    ]


def _jquants(no: str, period: str, day: str, fy_start: date, fy_end: date, period_end: date, **values) -> dict:
    blank = ("FSales", "FOP", "FOdP", "FNP", "FEPS", "FSales2Q", "FOP2Q", "FOdP2Q", "FNP2Q", "FEPS2Q", "FDivAnn",
             "NxFSales", "NxFOP", "NxFOdP", "NxFNp", "NxFEPS", "NxFSales2Q", "NxFOP2Q", "NxFOdP2Q", "NxFNp2Q",
             "NxFEPS2Q", "NxFDivAnn")
    return {"DiscNo": no, "Code": CODE, "DiscDate": day, "DiscTime": "15:30:00", "CurPerType": period,
            "DocType": f"{period}FinancialStatements_Consolidated_JP", "CurPerSt": fy_start.isoformat(),
            "CurPerEn": period_end.isoformat(), "CurFYSt": fy_start.isoformat(), "CurFYEn": fy_end.isoformat(),
            **{k: "" for k in blank}, **values}


@pytest.fixture(scope="module", autouse=True)
def _seeded(_fresh_db_per_file):
    db = SessionLocal()
    try:
        db.merge(Stock(code=CODE, name="インターループ"))
        merge_into(db, statement_row(_filing(FY_NO, "annual", "FY", datetime(2026, 9, 11, 15, 30)), _fy_facts()))
        merge_into(db, statement_row(_filing(Q1_NO, "quarterly", "Q1", datetime(2026, 12, 11, 15, 30)), _q1_facts()))
        db.commit()
        upsert_statements(db, [
            _statement_row(_jquants(FY_NO, "FY", "2026-09-11", FY_START, FY_END, FY_END,
                                    Sales="42000000000", OP="4000000000", NP="2500000000", EPS="165.0")),
            _statement_row(_jquants(Q1_NO, "1Q", "2026-12-11", NX_START, NX_END, Q1_END,
                                    Sales="12000000000", OP="1200000000", NP="800000000", EPS="53.0")),
        ])
    finally:
        db.close()


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


def test_jquants_blanked_the_raw_forecasts(db) -> None:
    s = db.get(Statement, FY_NO)
    assert '"NxFSales": ""' in s.raw_json and s.forecast_ranges["NxFSales"] == [48 * B, 50.5 * B]


def test_next_year_forecast_reads_the_midpoint(db) -> None:
    fy_end, half, full = next_year_forecast(db.get(Statement, FY_NO))
    assert fy_end == NX_END
    assert full["net_sales"] == 49.25 * B and full["profit"] == 2.95 * B and full["eps"] == 196.0
    assert full["operating_profit"] is None and half["net_sales"] == 23.5 * B


def test_forecast_points_and_stated_value_read_the_midpoint(db) -> None:
    fy = db.get(Statement, FY_NO)
    points = forecast_points([fy], withdrawn=no_withdrawals)
    assert latest_forecast(points, "div_annual").value == 45.0
    assert latest_forecast(points, "net_sales").value == 49.25 * B
    assert stated_value(fy, "eps") == 196.0


def test_quarter_columns_hold_the_midpoint(db) -> None:
    q1 = db.get(Statement, Q1_NO)
    assert q1.fy_net_sales == 49.25 * B and q1.fy_operating_profit == 4.45 * B
    points = forecast_points([db.get(Statement, FY_NO), q1], withdrawn=no_withdrawals)
    assert latest_forecast(points, "operating_profit").value == 4.45 * B


def _detail(c, no: str) -> dict:
    r = c.get(f"/api/earnings/detail/{CODE}", params={"disclosure_no": no})
    assert r.status_code == 200, r.text
    return r.json()


def _kind(rows: list[dict], kind: str) -> dict:
    return next(r for r in rows if r["kind"] == kind)


def test_detail_of_a_full_year_report_returns_next_year_bounds(c) -> None:
    d = _detail(c, FY_NO)
    fy = _kind(d["cumulative"], "forecast_fy")
    assert fy["values"]["net_sales"] == 49.25 * B and fy["values"]["operating_profit"] is None
    assert fy["bounds"] == {"net_sales": [48 * B, 50.5 * B], "profit": [2.8 * B, 3.1 * B], "eps": [186.0, 206.0]}
    assert _kind(d["cumulative"], "forecast_h")["bounds"] == {"net_sales": [23 * B, 24 * B]}
    assert "bounds" not in _kind(d["cumulative"], "actual_current")


def test_detail_of_a_quarter_divides_progress_by_the_midpoint(c) -> None:
    d = _detail(c, Q1_NO)
    assert _kind(d["cumulative"], "forecast_fy")["bounds"]["operating_profit"] == [4.2 * B, 4.7 * B]
    now = _kind(d["progress"], "actual_current")
    assert now["base"]["net_sales"] == 49.25 * B and now["progress"]["net_sales"] == round(12 / 49.25 * 100, 1)
    assert now["base_bounds"]["net_sales"] == [48 * B, 50.5 * B]
