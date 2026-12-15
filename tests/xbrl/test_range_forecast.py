from __future__ import annotations

import json
from datetime import date, datetime
from types import SimpleNamespace

from app.db import SessionLocal, init_db
from app.market.forecast_range import parse_raw
from app.market.forecasts import num
from app.models import Statement, XbrlFiling, XbrlFinancial, XbrlStdItem
from app.xbrl.mappings import apply_mappings
from app.xbrl.statements import statement_row, sync_statements

CODE = "95560"
FY_START, Q1_END, H1_END, FY_END = date(2026, 8, 1), date(2026, 10, 31), date(2027, 1, 31), date(2027, 7, 31)
NX_START, NX_H1_END, NX_END = date(2027, 8, 1), date(2028, 1, 31), date(2028, 7, 31)
PL_CODES = ("net_sales", "operating_income", "ordinary_income", "net_income", "eps_basic")


def _filing(doc_type="quarterly", period_type="Q1", doc_id="081220261211500001"):
    return SimpleNamespace(doc_id=doc_id, disclosure_no=doc_id[-14:], code=CODE, doc_type=doc_type, period_type=period_type,
                           fiscal_year_end=FY_END, submitted_at=datetime(2026, 12, 11, 15, 30),
                           title="2027年7月期 第1四半期決算短信〔日本基準〕（連結）", accounting_standard="JPGAAP")


def _r(code, kind, target, start, end, value, side="point", consolidated=1):
    return SimpleNamespace(code=code, value_kind=kind, target_period=target, period_start=start, period_end=end,
                           is_consolidated=consolidated, value=value, range_side=side)


def _range(code, target, start, end, lower, upper, consolidated=1):
    return [_r(code, "forecast", target, start, end, lower, "lower", consolidated),
            _r(code, "forecast", target, start, end, upper, "upper", consolidated)]


def _q1_actuals():
    return [
        _r("net_sales", "actual", "Q1", FY_START, Q1_END, 11_000_000_000),
        _r("operating_income", "actual", "Q1", FY_START, Q1_END, 1_100_000_000),
        _r("net_income", "actual", "Q1", FY_START, Q1_END, 700_000_000),
    ]


INTLOOP_FY = {
    "net_sales": (48_000_000_000, 50_500_000_000),
    "operating_income": (4_200_000_000, 4_700_000_000),
    "ordinary_income": (4_200_000_000, 4_700_000_000),
    "net_income": (2_800_000_000, 3_100_000_000),
    "eps_basic": (186.43, 206.41),
}


def _intloop_rows():
    rows = _q1_actuals()
    for code, (lo, hi) in INTLOOP_FY.items():
        rows += _range(code, "FY", FY_START, FY_END, lo, hi)
    return rows


def test_all_range_quarter_keeps_bounds_and_puts_the_midpoint_in_the_columns() -> None:
    row = statement_row(_filing(), _intloop_rows())
    assert row["fy_net_sales"] == 49_250_000_000 and row["fy_operating_profit"] == 4_450_000_000
    assert row["fy_profit"] == 2_950_000_000 and row["fy_eps"] == 196.42
    assert row["forecast_ranges"] == {
        "FSales": [48_000_000_000, 50_500_000_000], "FOP": [4_200_000_000, 4_700_000_000],
        "FOdP": [4_200_000_000, 4_700_000_000], "FNP": [2_800_000_000, 3_100_000_000], "FEPS": [186.43, 206.41],
    }
    assert num(json.loads(row["raw_json"]), "FSales") == 49_250_000_000


def test_items_of_one_filing_mix_points_and_ranges() -> None:
    rows = [*_q1_actuals(), _r("net_sales", "forecast", "FY", FY_START, FY_END, 50_000_000_000),
            *_range("operating_income", "FY", FY_START, FY_END, 4_000_000_000, 5_000_000_000)]
    row = statement_row(_filing(), rows)
    assert row["fy_net_sales"] == 50_000_000_000 and row["fy_operating_profit"] == 4_500_000_000
    assert row["forecast_ranges"] == {"FOP": [4_000_000_000, 5_000_000_000]}


def test_half_year_range_goes_to_f2() -> None:
    rows = [*_q1_actuals(), *_range("net_sales", "H1", FY_START, H1_END, 23_000_000_000, 24_000_000_000)]
    row = statement_row(_filing(), rows)
    assert row["f2_net_sales"] == 23_500_000_000 and row["fy_net_sales"] is None
    assert row["forecast_ranges"] == {"FSales2Q": [23_000_000_000, 24_000_000_000]}


def test_point_only_filing_has_no_ranges() -> None:
    rows = [*_q1_actuals(), _r("net_sales", "forecast", "FY", FY_START, FY_END, 50_000_000_000)]
    assert statement_row(_filing(), rows)["forecast_ranges"] is None


def test_next_year_and_dividend_ranges_of_a_full_year_report() -> None:
    rows = [
        _r("net_sales", "actual", "FY", FY_START, FY_END, 45_000_000_000),
        *_range("net_sales", "FY", NX_START, NX_END, 48_000_000_000, 50_000_000_000),
        *_range("net_sales", "H1", NX_START, NX_H1_END, 23_000_000_000, 24_000_000_000),
        *_range("eps_basic", "FY", NX_START, NX_END, 180.0, 200.0),
        *_range("dps", "annual", NX_START, NX_END, 40.0, 50.0, consolidated=0),
    ]
    row = statement_row(_filing("annual", "FY"), rows)
    assert row["fy_net_sales"] is None
    assert row["forecast_ranges"] == {"NxFSales": [48_000_000_000, 50_000_000_000],
                                      "NxFSales2Q": [23_000_000_000, 24_000_000_000],
                                      "NxFEPS": [180.0, 200.0], "NxFDivAnn": [40.0, 50.0]}
    raw = json.loads(row["raw_json"])
    assert num(raw, "NxFSales") == 49_000_000_000 and num(raw, "NxFDivAnn") == 45.0


def test_current_dividend_range_of_a_quarter() -> None:
    rows = [*_q1_actuals(), *_range("dps", "annual", FY_START, FY_END, 20.0, 30.0, consolidated=0)]
    row = statement_row(_filing(), rows)
    assert row["forecast_ranges"] == {"FDivAnn": [20.0, 30.0]}
    assert num(json.loads(row["raw_json"]), "FDivAnn") == 25.0


def test_consolidated_wins_over_individual_whether_point_or_range() -> None:
    consolidated_range = [*_q1_actuals(),
                          _r("net_sales", "forecast", "FY", FY_START, FY_END, 9.0, consolidated=0),
                          *_range("net_sales", "FY", FY_START, FY_END, 40.0, 60.0)]
    row = statement_row(_filing(), consolidated_range)
    assert row["fy_net_sales"] == 50.0 and row["forecast_ranges"] == {"FSales": [40.0, 60.0]}
    consolidated_point = [*_q1_actuals(), _r("net_sales", "forecast", "FY", FY_START, FY_END, 55.0),
                          *_range("net_sales", "FY", FY_START, FY_END, 1.0, 3.0, consolidated=0)]
    row = statement_row(_filing(), consolidated_point)
    assert row["fy_net_sales"] == 55.0 and row["forecast_ranges"] is None


def test_range_only_revision_makes_a_row() -> None:
    rows = _range("net_sales", "FY", FY_START, FY_END, 48_000_000_000, 50_500_000_000)
    row = statement_row(_filing("forecast_revision", "FY"), rows)
    assert row["is_revision"] is True and row["fy_net_sales"] == 49_250_000_000
    assert row["forecast_ranges"] == {"FSales": [48_000_000_000, 50_500_000_000]}


def _seed(db, doc_id: str, rows) -> XbrlFiling:
    std = {s.code: s.id for s in db.query(XbrlStdItem).all()}
    f = XbrlFiling(code=CODE, source="tdnet", doc_id=doc_id, doc_type="quarterly", period_type="Q1",
                   fiscal_year_end=FY_END, submitted_at=datetime(2026, 12, 11, 15, 30),
                   title="2027年7月期 第1四半期決算短信〔日本基準〕（連結）", accounting_standard="JPGAAP",
                   is_amendment=False, raw_path="x.zip", parse_status="parsed", created_at=datetime(2026, 12, 11))
    db.add(f)
    db.flush()
    for r in rows:
        db.add(XbrlFinancial(code=CODE, filing_id=f.id, std_item_id=std[r.code], is_consolidated=bool(r.is_consolidated),
                             period_type="Q1", period_start=r.period_start, period_end=r.period_end, value=r.value,
                             unit="JPY", value_kind=r.value_kind, range_side=r.range_side,
                             target_period=r.target_period, generated_at=datetime(2026, 12, 11)))
    db.commit()
    return f


def test_sync_stores_ranges_and_a_refiling_without_range_clears_them() -> None:
    init_db()
    db = SessionLocal()
    no = "20261211500077"
    try:
        apply_mappings(db)
        first = _seed(db, "0812" + no, _intloop_rows())
        sync_statements(db, date(2026, 12, 1))
        db.expire_all()
        s = db.get(Statement, no)
        assert s.fy_net_sales == 49_250_000_000 and s.forecast_ranges["FSales"] == [48_000_000_000, 50_500_000_000]
        assert num(parse_raw(s), "FSales") == 49_250_000_000

        db.query(XbrlFinancial).filter(XbrlFinancial.filing_id == first.id).delete()
        db.query(XbrlFiling).filter(XbrlFiling.id == first.id).delete()
        _seed(db, "0812" + no, [*_q1_actuals(), _r("net_sales", "forecast", "FY", FY_START, FY_END, 50_000_000_000)])
        sync_statements(db, date(2026, 12, 1))
        db.expire_all()
        s = db.get(Statement, no)
        assert s.fy_net_sales == 50_000_000_000 and s.forecast_ranges is None
    finally:
        db.close()
