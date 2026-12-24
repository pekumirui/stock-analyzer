from __future__ import annotations

import json
import re
from datetime import date

import pytest

from app.db import SessionLocal
from app.models import Statement, XbrlFinancial, XbrlStdItem
from app.xbrl.jobs import run_normalize
from app.xbrl.statements import sync_statements
from deploy.alert_patterns import ALERT_PATTERNS
from tests.xbrl.test_xbrl_forecast import (
    AXIS_C, AXIS_REV, AXIS_RF, AXIS_RG, CONS, CURRENT, FORECAST, LOWER, NCONS, PREVIOUS, RESULT, UPPER,
    _context, build_ixbrl, parse_and_normalize,
)

M = 1_000_000
YEAR = ("2026-04-01", "2027-03-31")
HALF = ("2026-04-01", "2026-09-30")
Q1 = ("2026-04-01", "2026-06-30")
SIDE = {"point": [(AXIS_RF, FORECAST)], "lower": [(AXIS_RG, LOWER)], "upper": [(AXIS_RG, UPPER)]}


def _html(cells: list[tuple]) -> str:
    contexts, facts = {}, []
    for (name, period, basis, members), values in cells:
        contexts[name] = _context(name, start=period[0], end=period[1], members=[(AXIS_C, basis), *members])
        facts += [("tse-ed-t", tag, name, "JPY", "6", str(v), "-6") for tag, v in values.items()]
    return build_ixbrl(facts=facts, contexts="".join(contexts.values()))


def _revision(kind: str, period: tuple[str, str], *, basis: str = NCONS, side: str = "point") -> tuple:
    prefix = {"09-30": "CurrentAccumulatedQ2Duration", "06-30": "CurrentAccumulatedQ1Duration"}.get(
        period[1][5:], "CurrentYearDuration")
    who = {CURRENT: "CurrentMember", PREVIOUS: "PreviousMember"}[kind]
    scope = {CONS: "ConsolidatedMember", NCONS: "NonConsolidatedMember"}[basis]
    tail = {"point": "ForecastMember", "lower": "LowerMember", "upper": "UpperMember"}[side]
    return f"{prefix}_{scope}_{who}_{tail}", period, basis, [(AXIS_REV, kind), *SIDE[side]]


def _tanshin(name: str, period: tuple[str, str], members: list[tuple[str, str]]) -> tuple:
    return name, period, CONS, members


CALENDAR_YEAR = ("2026-01-01", "2026-12-31")
R219A = [
    (_revision(CURRENT, CALENDAR_YEAR), {"NetSales": 467, "OperatingRevenues": -1756, "OrdinaryIncome": -1693}),
    (_revision(PREVIOUS, CALENDAR_YEAR), {"NetSales": 467, "OperatingRevenues": -2207, "OrdinaryIncome": -2155}),
]
R5268 = [
    (_revision(PREVIOUS, HALF), {"NetSales": 3400, "OperatingRevenues": 270, "OrdinaryIncome": 320}),
    (_revision(CURRENT, HALF), {"NetSales": 3400, "OperatingRevenues": 410, "OrdinaryIncome": 490}),
    (_revision(PREVIOUS, YEAR), {"NetSales": 7800, "OperatingRevenues": 620, "OrdinaryIncome": 700}),
    (_revision(CURRENT, YEAR), {"NetSales": 7800, "OperatingRevenues": 700, "OrdinaryIncome": 820}),
]
SEPTEMBER_YEAR = ("2025-10-01", "2026-09-30")
R4479 = [
    ((f"CurrentYearDuration_{i}", *_revision(kind, SEPTEMBER_YEAR, side=side)[1:]), values)
    for i, (kind, side, values) in enumerate([
        (PREVIOUS, "point", {"NetSales": 5400}),
        (PREVIOUS, "lower", {"OperatingRevenues": 670, "OrdinaryIncome": 670}),
        (PREVIOUS, "upper", {"OperatingRevenues": 800, "OrdinaryIncome": 800}),
        (CURRENT, "point", {"NetSales": 5850, "OperatingRevenues": 860, "OrdinaryIncome": 860}),
    ])
]
R6516 = [
    (_revision(PREVIOUS, HALF, basis=CONS), {"SalesIFRS": 62750, "OperatingRevenuesIFRS": 7570}),
    (_revision(CURRENT, HALF, basis=CONS), {"SalesIFRS": 66016, "OperatingRevenuesIFRS": 8956}),
    (_revision(CURRENT, YEAR, basis=CONS), {"SalesIFRS": 142250, "OperatingIncomeIFRS": 20020}),
]
Q3825 = [
    (_tanshin("CurrentAccumulatedQ1Duration", Q1, [(AXIS_RF, RESULT)]), {"NetSales": 6035, "OperatingIncome": -1717}),
    (_tanshin("CurrentYearDuration_Lower", YEAR, SIDE["lower"]), {"NetSales": 48777, "OperatingRevenues": 6723}),
    (_tanshin("CurrentYearDuration_Upper", YEAR, SIDE["upper"]), {"NetSales": 56112, "OperatingRevenues": 14058}),
]
RETAIL = [
    (_tanshin("CurrentAccumulatedQ2Duration", HALF, [(AXIS_RF, RESULT)]),
     {"OperatingRevenues": 4613, "NetSales": 4123, "OperatingIncome": 101}),
    (_tanshin("CurrentYearDuration", YEAR, SIDE["point"]),
     {"OperatingRevenues": 9252, "NetSales": 8296, "OperatingIncome": 158}),
]
REVENUE_ONLY = [
    (_revision(PREVIOUS, YEAR), {"OperatingRevenues": 254000, "OrdinaryIncome": 7000}),
    (_revision(CURRENT, YEAR), {"OperatingRevenues": 249300, "OrdinaryIncome": 6500}),
]


@pytest.fixture
def db():
    session = SessionLocal()
    yield session
    session.close()


def _load(db, tmp, cells, *, code, no, title="業績予想の修正に関するお知らせ", submitted_at="2026-11-10 16:00:00"):
    return parse_and_normalize(db, tmp, code=code, doc_id=f"0912{no}", title=title, html=_html(cells),
                               submitted_at=submitted_at)


def _values(db, filing) -> dict:
    rows = (db.query(XbrlFinancial, XbrlStdItem.code).join(XbrlStdItem, XbrlStdItem.id == XbrlFinancial.std_item_id)
            .filter(XbrlFinancial.filing_id == filing.id, XbrlStdItem.code.in_(("net_sales", "operating_income"))))
    return {(code, r.value_kind, r.target_period, r.range_side): int(r.value) // M for r, code in rows}


def _statement(db, tmp, cells, *, code, no) -> tuple[Statement, dict]:
    db.merge(Statement(
        disclosure_no=f"2026010100{code[:4]}", code=code, disclosed_date=date(2026, 1, 1),
        type_of_period="FY", type_of_document="FYFinancialStatements_NonConsolidated_JP",
        fiscal_year_end=date(2025, 12, 31),
    ))
    db.commit()
    _load(db, tmp, cells, code=code, no=no)
    sync_statements(db, date(2026, 11, 1))
    db.expire_all()
    row = db.get(Statement, no)
    return row, json.loads(row.raw_json)


def _warnings(capsys) -> list[str]:
    return [line for line in capsys.readouterr().out.splitlines() if "WARNING" in line]


def test_full_year_forecast_and_previous_forecast(db, tmp, capsys) -> None:
    filing = _load(db, tmp, R219A, code="219A0", no="20261223501192")
    assert _values(db, filing) == {
        ("net_sales", "forecast", "FY", "point"): 467,
        ("operating_income", "forecast", "FY", "point"): -1756,
        ("net_sales", "forecast_previous", "FY", "point"): 467,
        ("operating_income", "forecast_previous", "FY", "point"): -2207,
    }
    assert _warnings(capsys) == []


def test_half_year_forecast(db, tmp, capsys) -> None:
    filing = _load(db, tmp, R5268, code="52680", no="20260907532276")
    assert _values(db, filing) == {
        ("net_sales", "forecast", "H1", "point"): 3400, ("operating_income", "forecast", "H1", "point"): 410,
        ("net_sales", "forecast_previous", "H1", "point"): 3400,
        ("operating_income", "forecast_previous", "H1", "point"): 270,
        ("net_sales", "forecast", "FY", "point"): 7800, ("operating_income", "forecast", "FY", "point"): 700,
        ("net_sales", "forecast_previous", "FY", "point"): 7800,
        ("operating_income", "forecast_previous", "FY", "point"): 620,
    }
    assert _warnings(capsys) == []


def test_previous_forecast_given_as_a_range(db, tmp, capsys) -> None:
    filing = _load(db, tmp, R4479, code="44790", no="20260827526910")
    assert _values(db, filing) == {
        ("net_sales", "forecast", "FY", "point"): 5850, ("operating_income", "forecast", "FY", "point"): 860,
        ("net_sales", "forecast_previous", "FY", "point"): 5400,
        ("operating_income", "forecast_previous", "FY", "lower"): 670,
        ("operating_income", "forecast_previous", "FY", "upper"): 800,
    }
    assert _warnings(capsys) == []


def test_ifrs_half_year_forecast(db, tmp, capsys) -> None:
    filing = _load(db, tmp, R6516, code="65160", no="20261020553629")
    assert _values(db, filing) == {
        ("net_sales", "forecast", "H1", "point"): 66016, ("operating_income", "forecast", "H1", "point"): 8956,
        ("net_sales", "forecast_previous", "H1", "point"): 62750,
        ("operating_income", "forecast_previous", "H1", "point"): 7570,
        ("net_sales", "forecast", "FY", "point"): 142250, ("operating_income", "forecast", "FY", "point"): 20020,
    }
    assert _warnings(capsys) == []


def test_range_forecast_in_tanshin(db, tmp, capsys) -> None:
    filing = _load(db, tmp, Q3825, code="38250", no="20260812518068",
                   title="2027年３月期 第１四半期決算短信［日本基準］（連結）")
    assert _values(db, filing) == {
        ("net_sales", "actual", "Q1", "point"): 6035, ("operating_income", "actual", "Q1", "point"): -1717,
        ("net_sales", "forecast", "FY", "lower"): 48777, ("operating_income", "forecast", "FY", "lower"): 6723,
        ("net_sales", "forecast", "FY", "upper"): 56112, ("operating_income", "forecast", "FY", "upper"): 14058,
    }
    assert _warnings(capsys) == []


def test_statement_columns_and_raw_json(db, tmp) -> None:
    row, raw = _statement(db, tmp, R219A, code="219A0", no="20261223501192")
    assert (row.fy_net_sales, row.fy_operating_profit) == (467 * M, -1756 * M)
    assert (raw["FSales"], raw["FOP"]) == ("467000000", "-1756000000")

    row, raw = _statement(db, tmp, R5268, code="52680", no="20260907532276")
    assert (row.fy_net_sales, row.fy_operating_profit) == (7800 * M, 700 * M)
    assert (row.f2_net_sales, row.f2_operating_profit) == (3400 * M, 410 * M)
    assert (raw["FSales"], raw["FOP"]) == ("7800000000", "700000000")
    assert (raw["FSales2Q"], raw["FOP2Q"]) == ("3400000000", "410000000")


def test_listed_disclosure_with_other_values_is_left_alone_and_warned(db, tmp, capsys) -> None:
    cells = [(R219A[0][0], {"NetSales": 467, "OperatingRevenues": 9999}), (R219A[1][0], {"NetSales": 467})]
    filing = _load(db, tmp, cells, code="219A0", no="20261223501192")
    assert _values(db, filing) == {
        ("net_sales", "forecast", "FY", "point"): 9999,
        ("net_sales", "forecast_previous", "FY", "point"): 467,
    }
    [line] = _warnings(capsys)
    assert line.startswith("WARNING xbrl revenue-tag-fix-mismatch disclosure_no=20261223501192 code=219A0 ")
    assert "9999000000" in line


@pytest.mark.parametrize("cells,code,no,want", [
    (R219A, "219A0", "20261224000001", {
        ("net_sales", "forecast", "FY", "point"): -1756,
        ("net_sales", "forecast_previous", "FY", "point"): -2207,
    }),
    (R4479[:3], "44790", "20261224000002", {
        ("net_sales", "forecast_previous", "FY", "point"): 5400,
        ("net_sales", "forecast_previous", "FY", "lower"): 670,
        ("net_sales", "forecast_previous", "FY", "upper"): 800,
    }),
    (R6516[:2], "65160", "20261224000003", {
        ("net_sales", "forecast", "H1", "point"): 66016,
        ("net_sales", "forecast_previous", "H1", "point"): 62750,
    }),
])
def test_unlisted_disclosure_is_left_alone_and_warned_once(db, tmp, capsys, cells, code, no, want) -> None:
    filing = _load(db, tmp, cells, code=code, no=no)
    assert _values(db, filing) == want
    [line] = _warnings(capsys)
    assert line.startswith(f"WARNING xbrl revenue-tag-candidate disclosure_no={no} code={code} ")
    assert any(re.search(p.regex, line) for p in ALERT_PATTERNS if p.source == "batch")
    run_normalize(db)
    assert _warnings(capsys) == []


def test_retail_tanshin_with_all_three_items_is_unchanged(db, tmp, capsys) -> None:
    filing = _load(db, tmp, RETAIL, code="99500", no="20261030560585",
                   title="2027年3月期 第2四半期（中間期）決算短信〔日本基準〕（連結）")
    assert _values(db, filing) == {
        ("net_sales", "actual", "Q2", "point"): 4613, ("operating_income", "actual", "Q2", "point"): 101,
        ("net_sales", "forecast", "FY", "point"): 9252, ("operating_income", "forecast", "FY", "point"): 158,
    }
    assert _warnings(capsys) == []


def test_revenue_without_net_sales_is_unchanged(db, tmp, capsys) -> None:
    filing = _load(db, tmp, REVENUE_ONLY, code="82170", no="20260924539396")
    assert _values(db, filing) == {
        ("net_sales", "forecast", "FY", "point"): 249300,
        ("net_sales", "forecast_previous", "FY", "point"): 254000,
    }
    assert _warnings(capsys) == []
