from __future__ import annotations

import json
from datetime import date, timedelta

from tests.market.jquants_columns import fy_columns
from app.market.chart_fund import actual_fy_eps, fund_steps
from app.models import Statement

FY25, FY26 = date(2025, 3, 31), date(2026, 3, 31)


def _st(no: str, day: str, time: str, period: str, fy_end: date, op: float | None = None,
        doc: str | None = None, **raw) -> Statement:
    kind = "FY" if period == "FY" else period
    return Statement(disclosure_no=no, code="99990", disclosed_date=date.fromisoformat(day), disclosed_time=time,
                     type_of_period=period, fiscal_year_end=fy_end,
                     type_of_document=doc or f"{kind}FinancialStatements_Consolidated_JP",
                     operating_profit=op, is_revision=doc is not None and "Revision" in doc,
                     raw_json=json.dumps({k: str(v) for k, v in raw.items()}), **fy_columns(raw))


def _days(start: str, end: str) -> list[date]:
    d, e, out = date.fromisoformat(start), date.fromisoformat(end), []
    while d <= e:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _rows(f: dict) -> list[tuple]:
    return list(zip(f["t"], f["eps"], f["op_q"], f["op_ttm"]))


def test_steps_are_point_in_time() -> None:
    days = _days("2024-07-01", "2025-12-31")
    stmts = [
        _st("1", "2024-07-31", "14:00:00", "1Q", FY25, 100, FEPS=50),
        _st("2", "2024-10-31", "14:00:00", "2Q", FY25, 220, FEPS=50),
        _st("3", "2025-01-31", "15:00:00", "3Q", FY25, 330, FEPS=52),
        _st("4", "2025-05-09", "15:00:00", "FY", FY25, 450, NxFEPS=60),
        _st("5", "2025-08-01", "16:00:00", "1Q", FY26, 130, FEPS=60),
        _st("6", "2025-09-01", "15:00:00", "FY", FY26, doc="EarnForecastRevision", FEPS=66),
        _st("7", "2025-09-02", "15:00:00", "FY", FY26, doc="DividendForecastRevision", FEPS=""),
        _st("8", "2025-09-10", "15:00:00", "2Q", FY25, 999, FEPS=1),
    ]
    rows = _rows(fund_steps(stmts, days, [1.0] * len(days)))
    assert rows == [
        ("2024-07-31", 50, 100, None),
        ("2024-10-31", 50, 120, None),
        ("2025-01-31", 52, 110, None),
        ("2025-05-09", 60, 120, 450),
        ("2025-08-04", 60, 130, 480),
        ("2025-09-01", 66, 130, 480),
    ]


def test_eps_follows_splits_after_the_disclosure() -> None:
    days = _days("2025-04-01", "2026-03-31")
    split1 = days.index(date(2025, 12, 29))
    factors = [1.0] * len(days)
    factors[split1] = 0.2
    stmts = [
        _st("1", "2025-05-02", "15:00:00", "FY", FY25, 450, NxFEPS=600),
        _st("2", "2025-11-05", "15:00:00", "2Q", FY26, 300, FEPS=125),
        _st("3", "2026-02-06", "15:00:00", "3Q", FY26, 450, FEPS=126),
    ]
    eps = fund_steps(stmts, days, factors)["eps"]
    assert eps == [120, 125, 126]

    late = [_st("1", "2025-05-02", "15:00:00", "FY", FY25, 450, NxFEPS=600),
            _st("2", "2025-06-02", "15:00:00", "FY", FY26, doc="EarnForecastRevision", FEPS=130)]
    assert fund_steps(late, days, factors)["eps"] == [120, 26]


def test_eps_from_forecast_profit_when_eps_is_blank() -> None:
    days = _days("2024-04-01", "2025-03-31")
    stmts = [
        _st("1", "2024-04-26", "15:00:00", "FY", date(2024, 3, 31), 450, NP=1000, EPS=10, NxFNp=1500, NxFEPS=""),
        _st("2", "2024-07-31", "15:00:00", "1Q", FY25, 100, AvgSh=120, NP=300, EPS=2, FNP=1800, FEPS=""),
        _st("3", "2024-09-02", "15:00:00", "FY", FY25, doc="EarnForecastRevision", FNP=2400, FEPS=""),
        _st("4", "2024-10-31", "15:00:00", "2Q", FY25, 220, ShOutFY=130, TrShFY=10, FNP=2400, FEPS=""),
        _st("5", "2024-11-15", "15:00:00", "FY", FY25, doc="EarnForecastRevision", FNP=3600, FEPS=""),
        _st("6", "2025-01-31", "15:00:00", "3Q", FY25, 330, FNP=3600, FEPS=""),
        _st("7", "2025-02-14", "15:00:00", "FY", FY25, doc="EarnForecastRevision", FNP=4800, FEPS=""),
    ]
    assert fund_steps(stmts, days, [1.0] * len(days))["eps"] == [15, 15, 20, 20, 30, None]


def test_quarter_flash_revision_is_not_a_full_year_forecast() -> None:
    fy27 = date(2027, 3, 31)
    days = _days("2026-05-01", "2026-09-30")
    stmts = [
        _st("1", "2026-05-12", "15:30:00", "FY", FY26, 1000, NxFEPS=46.85),
        _st("2", "2026-07-30", "15:30:00", "1Q", fy27, doc="EarnForecastRevision",
            FSales=5_949_000_000, FNP=439_000_000, FEPS=9.88),
        _st("3", "2026-08-10", "15:30:00", "1Q", fy27, 300, FSales=28_000_000_000, FEPS=46.85),
    ]
    f = fund_steps(stmts, days, [1.0] * len(days))
    assert list(zip(f["t"], f["eps"])) == [("2026-05-13", 46.85), ("2026-08-11", 46.85)]

    no_forecast = [
        _st("1", "2026-05-12", "15:30:00", "FY", FY26, 1000),
        _st("2", "2026-07-30", "15:30:00", "1Q", fy27, doc="EarnForecastRevision", FEPS=93.03),
    ]
    assert fund_steps(no_forecast, days, [1.0] * len(days))["eps"] == [None]


def test_report_of_the_shortened_year_switches_to_the_next_year_forecast() -> None:
    feb26, feb27 = date(2026, 2, 28), date(2027, 2, 28)
    days = _days("2026-02-01", "2026-08-31")
    stmts = [
        _st("1", "2026-02-16", "15:00:00", "3Q", FY26, 300, FEPS=30),
        _st("2", "2026-04-17", "15:00:00", "FY", feb26, 380, NxFEPS=40),
        _st("3", "2026-07-15", "15:00:00", "1Q", feb27, 120, FEPS=41),
    ]
    for s, start in zip(stmts, (date(2025, 4, 1), date(2025, 4, 1), date(2026, 3, 1))):
        s.fiscal_year_start = start
    f = fund_steps(stmts, days, [1.0] * len(days))
    assert list(zip(f["t"], f["eps"])) == [("2026-02-16", 30), ("2026-04-17", 40), ("2026-07-15", 41)]


def test_half_year_revision_is_still_a_full_year_forecast() -> None:
    days = _days("2025-05-01", "2025-12-31")
    stmts = [
        _st("1", "2025-05-12", "15:30:00", "FY", FY25, 1000, NxFEPS=46.85),
        _st("2", "2025-10-30", "15:30:00", "2Q", FY26, doc="EarnForecastRevision", FEPS=50.1),
    ]
    assert fund_steps(stmts, days, [1.0] * len(days))["eps"] == [46.85, 50.1]


def test_withdrawn_forecast_has_no_eps_until_the_next_report() -> None:
    fy27 = date(2027, 3, 31)
    days = _days("2026-05-01", "2026-11-30")
    withdrawn = _st("2", "2026-08-14", "15:30:00", "FY", fy27, doc="EarnForecastRevision")
    withdrawn.withdrawn_forecasts = ("net_sales", "operating_profit", "ordinary_profit", "profit", "eps")
    stmts = [
        _st("1", "2026-05-12", "15:30:00", "FY", FY26, 1000, NxFEPS=71.2),
        withdrawn,
        _st("3", "2026-09-01", "15:30:00", "FY", fy27, doc="EarnForecastRevision", FSales2Q=500),
        _st("4", "2026-11-10", "15:30:00", "2Q", fy27, 400, FEPS=55),
        _st("5", "2026-11-20", "15:30:00", "FY", fy27, doc="EarnForecastRevision", FEPS=60),
    ]
    f = fund_steps(stmts, days, [1.0] * len(days))
    assert list(zip(f["t"], f["eps"])) == [("2026-05-13", 71.2), ("2026-08-17", None), ("2026-11-11", 55),
                                           ("2026-11-23", 60)]
    withdrawn.withdrawn_forecasts = None
    f = fund_steps(stmts, days, [1.0] * len(days))
    assert list(zip(f["t"], f["eps"])) == [("2026-05-13", 71.2), ("2026-11-11", 55), ("2026-11-23", 60)]


def test_eps_is_profit_over_shares_known_at_each_step() -> None:
    days = _days("2026-04-01", "2026-12-31")
    fy27 = date(2027, 3, 31)
    stmts = [
        _st("1", "2026-04-27", "15:30:00", "FY", FY26, 100, NxFNp=70000000000, NxFEPS=353.31,
            ShOutFY=199954180, TrShFY=1966478, AvgSh=198121090, NP=69447000000, EPS=350.53),
        _st("2", "2026-07-29", "15:30:00", "1Q", fy27, 20, FNP=70000000000, FEPS=406.46,
            ShOutFY=166454180, TrShFY=1972462, AvgSh=189609594, NP=9894000000, EPS=52.18),
        _st("3", "2026-10-30", "15:30:00", "FY", fy27, doc="EarnForecastRevision", FNP=75000000000),
        _st("4", "2026-11-13", "15:30:00", "2Q", fy27, 40, doc="2QFinancialStatements_Consolidated_JP"),
    ]
    rows = _rows(fund_steps(stmts, days, [1.0] * len(days)))
    after_buyback = 166454180 - 1972462
    assert [(t, eps) for t, eps, *_ in rows[:3]] == [
        ("2026-04-28", round(70000000000 / (199954180 - 1966478), 2)),
        ("2026-07-30", round(70000000000 / after_buyback, 2)),
        ("2026-11-02", round(75000000000 / after_buyback, 2)),
    ]


def test_profit_over_shares_counts_only_splits_after_the_disclosure() -> None:
    days = _days("2026-06-01", "2026-12-31")
    fy = date(2026, 9, 30)
    q3 = _st("1", "2026-08-07", "15:00:00", "3Q", fy, 40, FNP=31500000000, FEPS=138.73,
             ShOutFY=232138368, TrShFY=4868864, AvgSh=226988425, NP=26578000000, EPS=117.09)
    restated = [0.5 if d == date(2026, 6, 29) else 1.0 for d in days]
    later = [0.5 if d == date(2026, 9, 1) else 1.0 for d in days]
    per_share = round(31500000000 / (232138368 - 4868864), 2)
    assert _rows(fund_steps([q3], days, restated))[0][1] == per_share
    assert _rows(fund_steps([q3], days, later))[0][1] == round(per_share * 0.5, 2)


def test_actual_fy_eps_picks_consolidated_latest_and_adjusts_later_splits() -> None:
    days = _days("2023-04-01", "2026-06-30")
    factors = [0.25 if d == date(2023, 9, 28) else 1.0 for d in days]
    fy23 = Statement(disclosure_no="1", code="99990", disclosed_date=date(2023, 4, 26), disclosed_time="15:00:00",
                     type_of_period="FY", fiscal_year_start=date(2022, 4, 1), fiscal_year_end=date(2023, 3, 31),
                     type_of_document="FYFinancialStatements_Consolidated_IFRS", eps=400.0, is_revision=False)
    fy24_nc = Statement(disclosure_no="2", code="99990", disclosed_date=date(2024, 4, 26), disclosed_time="15:00:00",
                        type_of_period="FY", fiscal_year_start=date(2023, 4, 1), fiscal_year_end=date(2024, 3, 31),
                        type_of_document="FYFinancialStatements_NonConsolidated_JP", eps=50.0, is_revision=False)
    fy24 = Statement(disclosure_no="3", code="99990", disclosed_date=date(2024, 4, 26), disclosed_time="15:00:00",
                     type_of_period="FY", fiscal_year_start=date(2023, 4, 1), fiscal_year_end=date(2024, 3, 31),
                     type_of_document="FYFinancialStatements_Consolidated_IFRS", eps=80.0, is_revision=False)
    fy24_restated = Statement(disclosure_no="4", code="99990", disclosed_date=date(2024, 5, 10), disclosed_time="15:00:00",
                              type_of_period="FY", fiscal_year_start=date(2023, 4, 1), fiscal_year_end=date(2024, 3, 31),
                              type_of_document="FYFinancialStatements_Consolidated_IFRS", eps=84.45, is_revision=False)
    short = Statement(disclosure_no="5", code="99990", disclosed_date=date(2025, 10, 30), disclosed_time="15:00:00",
                      type_of_period="FY", fiscal_year_start=date(2025, 4, 1), fiscal_year_end=date(2025, 9, 30),
                      type_of_document="FYFinancialStatements_Consolidated_IFRS", eps=40.0, is_revision=False)
    assert actual_fy_eps([fy23, fy24_nc, fy24, fy24_restated, short], days, factors) == [
        {"start": "2022-04-01", "end": "2023-03-31", "disclosed": "2023-04-26", "eps": 100.0},
        {"start": "2023-04-01", "end": "2024-03-31", "disclosed": "2024-05-10", "eps": 84.45},
    ]
