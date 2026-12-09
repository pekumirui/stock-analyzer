from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import insert

from app.db import engine as stock_engine
from app.models import DailyPrice, Statement, Stock, XbrlFiling, XbrlFinancial, XbrlStdItem

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "analyzer" / "agent_forecast"))
import pit

CODE = "60360"
NOW = datetime(2026, 12, 1)
ITEMS = {1: ("net_sales", "PL", "売上高"), 2: ("operating_income", "PL", "営業利益"), 3: ("total_assets", "BS", "総資産"),
         4: ("eps_basic", "OTHER", "EPS")}
ONE_MINUTE = timedelta(minutes=1)


def _at(raw: str) -> datetime:
    return datetime.fromisoformat(raw)


def _filing(conn, fid: int, source: str, doc_id: str, doc_type: str, period_type: str, period_end: str, at: str,
            *, amendment: bool = False) -> None:
    conn.execute(insert(XbrlFiling).values(
        id=fid, code=CODE, source=source, doc_id=doc_id, doc_type=doc_type, period_type=period_type,
        fiscal_year_end=date.fromisoformat(period_end), submitted_at=_at(at), is_amendment=amendment,
        raw_path=f"{source}:{doc_id}", parse_status="parsed", created_at=NOW,
    ))


def _value(conn, fid: int, item: int, start: str | None, end: str, yen: float, period_type: str, *, unit: str = "JPY") -> None:
    conn.execute(insert(XbrlFinancial).values(
        code=CODE, filing_id=fid, std_item_id=item, is_consolidated=False, period_type=period_type,
        period_start=date.fromisoformat(start) if start else None, period_end=date.fromisoformat(end), value=yen,
        unit=unit, value_kind="actual", range_side="point", target_period=period_type, generated_at=NOW,
    ))


def _statement(conn, no: str, day: str, clock: str, period: str, fye: str, *, document: str = "FYFinancialStatements",
               **cols) -> None:
    conn.execute(insert(Statement).values(
        disclosure_no=no, code=CODE, disclosed_date=date.fromisoformat(day), disclosed_time=clock, type_of_period=period,
        type_of_document=document, fiscal_year_end=date.fromisoformat(fye), raw_json="{}", **cols,
    ))


def _seed_stock() -> None:
    m = 1_000_000
    with stock_engine.begin() as conn:
        conn.execute(insert(Stock).values(code=CODE, name="テスト技研"))
        for i, (code, statement, label) in ITEMS.items():
            conn.execute(insert(XbrlStdItem).values(id=i, code=code, statement=statement, label_ja=label,
                                                    display_order=i, sign="natural", is_required=False))
        _filing(conn, 1, "tdnet_pdf", "20250515500001", "quarterly", "Q3", "2025-03-31", "2025-05-15 15:30:00")
        _value(conn, 1, 1, "2024-07-01", "2025-03-31", 18000 * m, "Q3")
        _value(conn, 1, 2, "2024-07-01", "2025-03-31", 4000 * m, "Q3")
        _value(conn, 1, 3, None, "2025-03-31", 30000 * m, "Q3")
        _filing(conn, 2, "tdnet_pdf", "20250814500002", "annual", "FY", "2025-06-30", "2025-08-14 15:30:00")
        _value(conn, 2, 1, "2024-07-01", "2025-06-30", 25000 * m, "FY")
        _value(conn, 2, 2, "2024-07-01", "2025-06-30", 6000 * m, "FY")
        _filing(conn, 3, "tdnet_pdf", "20250820500003", "annual", "FY", "2025-06-30", "2025-08-20 10:00:00", amendment=True)
        _value(conn, 3, 1, "2024-07-01", "2025-06-30", 25100 * m, "FY")
        _filing(conn, 4, "tdnet_pdf", "20260515500004", "quarterly", "Q3", "2026-03-31", "2026-05-15 15:30:00")
        _value(conn, 4, 1, "2025-07-01", "2026-03-31", 19000 * m, "Q3")
        _value(conn, 4, 2, "2025-07-01", "2026-03-31", 4500 * m, "Q3")
        _value(conn, 4, 1, "2024-07-01", "2025-03-31", 17500 * m, "Q3")
        _filing(conn, 5, "tdnet", "081220260814500005", "annual", "FY", "2026-06-30", "2026-08-14 15:30:00")
        _value(conn, 5, 1, "2025-07-01", "2026-06-30", 27000 * m, "FY")
        _value(conn, 5, 2, "2025-07-01", "2026-06-30", 7000 * m, "FY")
        _value(conn, 5, 4, "2025-07-01", "2026-06-30", 300.0, "FY", unit="JPYPerShares")
        _statement(conn, "20250515500001", "2025-05-15", "15:30:00", "3Q", "2025-06-30", period_end=date(2025, 3, 31), eps=150.0)
        _statement(conn, "20260515500004", "2026-05-15", "15:30:00", "3Q", "2026-06-30", period_end=date(2026, 3, 31),
                   fy_net_sales=26500 * m, fy_operating_profit=6500 * m, eps=160.0)
        _statement(conn, "20250814500002", "2025-08-14", "15:30:00", "FY", "2025-06-30", period_end=date(2025, 6, 30),
                   eps=310.0)
        conn.execute(insert(DailyPrice).values(code=CODE, date=date(2025, 7, 1), close=1000.0, ex_rt="1"))
        _statement(conn, "20260810500006", "2026-08-10", "16:00:00", "FY", "2026-06-30", document="EarnForecastRevision",
                   fy_net_sales=26800 * m, fy_operating_profit=6600 * m, is_revision=True)
        _statement(conn, "20260814500005", "2026-08-14", "15:30:00", "FY", "2026-06-30", eps=300.0)


@pytest.fixture(scope="module")
def db() -> Path:
    _seed_stock()
    return Path(stock_engine.url.database)


def _build(db: Path, tmp_path: Path, as_of: str, *, period_type: str = "FY", period_end: str = "2026-06-30") -> Path:
    target = pit.Target(CODE, period_type, date.fromisoformat(period_end), pit.parse_as_of(as_of))
    pit.build(target, db, tmp_path)
    return tmp_path / target.id


def _minute_before(at: str) -> str:
    return (datetime.fromisoformat(at) - ONE_MINUTE).isoformat()


@pytest.mark.parametrize(("as_of", "start", "end", "net_sales"), [
    (_minute_before("2026-05-15T15:30"), "2025-07-01", "2026-03-31", None),
    ("2026-05-15T15:30", "2025-07-01", "2026-03-31", 19000.0),
    (_minute_before("2026-05-15T15:30"), "2024-07-01", "2025-03-31", 18000.0),
    ("2026-05-15T15:30", "2024-07-01", "2025-03-31", 17500.0),
    (_minute_before("2025-08-20T10:00"), "2024-07-01", "2025-06-30", 25000.0),
    ("2025-08-20T10:00", "2024-07-01", "2025-06-30", 25100.0),
])
def test_baselines_take_each_cumulative_from_the_last_filing_out_by_as_of(db: Path, as_of: str, start: str, end: str,
                                                                           net_sales: float | None) -> None:
    with pit.connect(db) as con:
        found = [c for c in pit.cumulative(con, CODE, pit.parse_as_of(as_of)) if (c["period_start"], c["period_end"]) == (start, end)]
    assert [c["values"]["net_sales"] for c in found] == ([net_sales] if net_sales is not None else [])


def test_company_forecasts_for_the_baseline_are_cut_by_disclosure_time(db: Path) -> None:
    with pit.connect(db) as con:
        before = pit.summaries(con, CODE, pit.parse_as_of(_minute_before("2026-08-10T16:00")))
        at = pit.summaries(con, CODE, pit.parse_as_of("2026-08-10T16:00"))
    assert [s["disclosure_no"] for s in before] == ["20250515500001", "20250814500002", "20260515500004"]
    assert at[-1]["forecasts"] == [{"fiscal_year_end": "2026-06-30", "span": "FY", "net_sales": 26800.0, "operating_profit": 6600.0}]


def test_answer_has_the_actual_and_both_baselines(db: Path, tmp_path: Path) -> None:
    base = _build(db, tmp_path, _minute_before("2026-08-14T15:30"))
    actual = json.loads((base / "answer" / "actual.json").read_text())
    assert actual["announced_at"] == "2026-08-14 15:30"
    assert actual["standalone"] == {"values": {"net_sales": 8000.0, "operating_income": 2500.0, "eps": 140.0}, "excluded": {}}
    assert actual["baselines"]["company_forecast"]["values"] == {"net_sales": 7800.0, "operating_income": 2100.0}
    prior = actual["baselines"]["prior_year"]
    assert prior["values"] == {"net_sales": 7600.0, "operating_income": 2000.0}
    assert list(prior["excluded"]) == ["eps"] and "2025-07-01" in prior["excluded"]["eps"]
    assert "prices" not in actual
    assert sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()) == ["answer/actual.json", "manifest.json"]


def test_find_targets_lists_first_tanshin_after_the_cutoff_with_as_of_one_minute_before(db: Path) -> None:
    with pit.connect(db) as con:
        targets = pit.find_targets(con, datetime(2025, 8, 1))
    assert [(t.period_type, t.period_end.isoformat(), t.as_of.isoformat()) for t in targets] == [
        ("FY", "2025-06-30", "2025-08-14T15:29:00"),
        ("Q3", "2026-03-31", "2026-05-15T15:29:00"),
        ("FY", "2026-06-30", "2026-08-14T15:29:00"),
    ]


def test_prior_year_eps_is_left_out_when_a_split_comes_after_the_prior_year_disclosure(db: Path, tmp_path: Path) -> None:
    base = _build(db, tmp_path, _minute_before("2026-05-15T15:30"), period_type="Q3", period_end="2026-03-31")
    prior = json.loads((base / "answer" / "actual.json").read_text())["baselines"]["prior_year"]
    assert "2025-07-01" in prior["excluded"]["eps"]
    assert "eps" not in prior["values"]


def test_forecast_revision_between_the_previous_quarter_and_as_of_is_flagged(db: Path, tmp_path: Path) -> None:
    def flag(as_of: str) -> dict:
        return json.loads((_build(db, tmp_path / as_of.replace(":", ""), as_of) / "manifest.json").read_text())["forecast_revision"]

    assert flag(_minute_before("2026-08-10T16:00")) == {
        "previous_announcement": "2026-05-15 15:30", "revisions": [], "revised": False,
    }
    after = flag("2026-08-14T15:29")
    assert after["revised"] is True
    assert after["revisions"] == [{"disclosed_at": "2026-08-10 16:00", "disclosure_no": "20260810500006"}]


def _forecasts(*spans: tuple[str, dict]) -> list[dict]:
    return [{"disclosed_at": f"2026-0{i + 1}-01 15:00", "disclosure_no": str(i),
             "forecasts": [{"fiscal_year_end": "2027-03-31", "span": span, **values}]} for i, (span, values) in enumerate(spans)]


PREV = {"period_end": "2026-06-30", "consolidated": True, "values": {"net_sales": 100.0, "operating_income": 10.0, "eps_basic": 5.0}}


@pytest.mark.parametrize(("period_type", "spans", "expected"), [
    ("FY", [("FY", {"net_sales": 500.0}), ("FY", {"net_sales": 520.0, "operating_profit": 50.0})],
     {"net_sales": 420.0, "operating_income": 40.0}),
    ("Q2", [("FY", {"net_sales": 500.0}), ("H1", {"net_sales": 230.0, "eps": 12.0})], {"net_sales": 130.0, "eps": 7.0}),
    ("Q2", [("FY", {"net_sales": 500.0})], None),
    ("Q1", [("FY", {"net_sales": 500.0}), ("H1", {"net_sales": 230.0})], None),
    ("Q3", [("FY", {"net_sales": 500.0}), ("H1", {"net_sales": 230.0})], None),
])
def test_company_forecast_baseline_only_where_a_subtraction_decides_the_quarter(period_type, spans, expected) -> None:
    target = pit.Target(CODE, period_type, date(2026, 9, 30), datetime(2026, 10, 30))
    got = pit.forecast_baseline(target, "2026-04-01", PREV, _forecasts(*spans), {})
    assert got["values"] == expected
    assert expected is not None or got["reason"]


@pytest.mark.parametrize(("splits", "prev_shares", "cur_shares", "prev_consolidated", "expected"), [
    ([], 1_000_000, 1_010_000, True, set()),
    ([date(2026, 8, 1)], None, None, True, {"eps"}),
    ([date(2026, 5, 1), date(2026, 12, 1)], None, None, True, set()),
    ([], 1_000_000, 2_000_000, True, {"eps"}),
    ([], None, None, False, {"all"}),
])
def test_broken_difference_marks_splits_and_consolidation_changes(splits, prev_shares, cur_shares, prev_consolidated, expected) -> None:
    prev = {**PREV, "consolidated": prev_consolidated}
    reasons = pit.broken_difference(prev, datetime(2026, 7, 31, 15, 30), datetime(2026, 10, 30, 15, 30), True, splits,
                                    prev_shares, cur_shares, {})
    assert set(reasons) == expected


def test_split_removes_eps_from_the_standalone_but_keeps_amounts() -> None:
    got = pit._standalone({"net_sales": 300.0, "eps_basic": 3.0}, PREV, False, {"eps": "分割"})
    assert got == {"values": {"net_sales": 200.0}, "excluded": {"eps": "分割"}}


WORKMAN_Q1_GOODS = {"net_sales": 37798.0, "cost_of_sales": 30974.0, "gross_profit": 20837.0, "operating_income": 12031.0}
WORKMAN_Q1_TOTAL = {**WORKMAN_Q1_GOODS, "net_sales": 51812.0}
WORKMAN_H1 = {"net_sales": 93216.0, "cost_of_sales": 56976.0, "gross_profit": 36240.0, "operating_income": 21000.0}


@pytest.mark.parametrize(("prev_values", "cur_values", "values", "excluded"), [
    (WORKMAN_Q1_TOTAL, WORKMAN_H1, {"net_sales": 41404.0, "gross_profit": 15403.0, "operating_income": 8969.0}, set()),
    (WORKMAN_Q1_GOODS, WORKMAN_H1, {"operating_income": 8969.0}, {"net_sales", "gross_profit"}),
    (WORKMAN_Q1_TOTAL, {**WORKMAN_H1, "net_sales": 67941.0}, {"operating_income": 8969.0}, {"net_sales", "gross_profit"}),
    ({"net_sales": 37798.0, "operating_income": 12031.0}, {"net_sales": 93216.0, "operating_income": 21000.0},
     {"net_sales": 55418.0, "operating_income": 8969.0}, set()),
])
def test_standalone_leaves_out_sales_and_gross_profit_when_a_cumulative_does_not_add_up(prev_values, cur_values, values, excluded) -> None:
    prev = {**PREV, "values": prev_values}
    breaks = pit.broken_difference(prev, datetime(2026, 7, 31, 15, 30), datetime(2026, 11, 6, 15, 30), True, [],
                                   None, None, cur_values)
    got = pit._standalone(cur_values, prev, False, breaks)
    assert got["values"] == values
    assert set(got["excluded"]) == excluded


def test_q1_excludes_eps_only_when_a_split_happens_after_as_of_before_announcement(tmp_path: Path) -> None:
    q1_code = "60370"
    m = 1_000_000
    with stock_engine.begin() as conn:
        conn.execute(insert(Stock).values(code=q1_code, name="分割Q1技研"))
        conn.execute(insert(XbrlFiling).values(
            id=9101, code=q1_code, source="tdnet", doc_id="081220261116581145", doc_type="quarterly",
            period_type="Q1", fiscal_year_end=date(2026, 9, 30), submitted_at=_at("2026-11-16 15:30:00"),
            is_amendment=False, raw_path="tdnet:q1", parse_status="parsed", created_at=NOW,
        ))
        conn.execute(insert(XbrlFinancial).values(
            code=q1_code, filing_id=9101, std_item_id=1, is_consolidated=False, period_type="Q1",
            period_start=date(2026, 7, 1), period_end=date(2026, 9, 30), value=5000 * m, unit="JPY",
            value_kind="actual", range_side="point", target_period="Q1", generated_at=NOW,
        ))
        conn.execute(insert(XbrlFinancial).values(
            code=q1_code, filing_id=9101, std_item_id=4, is_consolidated=False, period_type="Q1",
            period_start=date(2026, 7, 1), period_end=date(2026, 9, 30), value=22.59, unit="JPYPerShares",
            value_kind="actual", range_side="point", target_period="Q1", generated_at=NOW,
        ))
        conn.execute(insert(DailyPrice).values(code=q1_code, date=date(2026, 10, 29), close=3000.0, adj_factor=0.5, ex_rt=None))
    db_path = Path(str(stock_engine.url).removeprefix("sqlite:///"))
    before_split = pit.Target(q1_code, "Q1", date(2026, 9, 30), _at("2026-10-15 15:00:00"))
    pit.build(before_split, db_path, tmp_path / "before")
    ans_before = json.loads((tmp_path / "before" / before_split.id / "answer" / "actual.json").read_text())
    assert "eps" not in ans_before["standalone"]["values"]
    assert "2026-10-29" in ans_before["standalone"]["excluded"]["eps"]

    after_split = pit.Target(q1_code, "Q1", date(2026, 9, 30), _at("2026-11-16 15:29:00"))
    pit.build(after_split, db_path, tmp_path / "after")
    ans_after = json.loads((tmp_path / "after" / after_split.id / "answer" / "actual.json").read_text())
    assert ans_after["standalone"]["values"]["eps"] == 22.59
    assert "eps" not in ans_after["standalone"]["excluded"]


SEASONAL = {
    2022: ((70, None), (70, None), (70, None), (70, None)),
    2023: ((100, None), (100, None), (100, None), (100, None)),
    2024: ((110, 10), (120, 10), (130, 10), (140, 10)),
    2025: ((110, 12), (110, 8), (130, 10), (150, None)),
    2026: ((120, 12),),
}


def _seed_quarters(code: str, first_id: int, split: date | None = None) -> None:
    m = 1_000_000
    fid = first_id
    with stock_engine.begin() as conn:
        conn.execute(insert(Stock).values(code=code, name="季節技研"))
        for year, quarters in SEASONAL.items():
            sales, op = 0.0, 0.0
            for q, (s, o) in enumerate(quarters):
                end = (date(year, 6, 30), date(year, 9, 30), date(year, 12, 31), date(year + 1, 3, 31))[q]
                at = (f"{year}-08-10", f"{year}-11-10", f"{year + 1}-02-10", f"{year + 1}-05-14")[q] + " 15:30:00"
                period_type = pit.PERIOD_TYPES[q]
                fid += 1
                conn.execute(insert(XbrlFiling).values(
                    id=fid, code=code, source="tdnet", doc_id=f"{code}{fid}", doc_type="annual" if q == 3 else "quarterly",
                    period_type=period_type, fiscal_year_end=end, submitted_at=_at(at), is_amendment=False,
                    raw_path=f"tdnet:{code}{fid}", parse_status="parsed", created_at=NOW,
                ))
                sales += s
                op = None if op is None or o is None else op + o
                for item, value, unit in ((1, sales * m, "JPY"), (2, op and op * m, "JPY"), (4, sales / 10, "JPYPerShares")):
                    if value is not None:
                        conn.execute(insert(XbrlFinancial).values(
                            code=code, filing_id=fid, std_item_id=item, is_consolidated=False, period_type=period_type,
                            period_start=date(year, 4, 1), period_end=end, value=value, unit=unit, value_kind="actual",
                            range_side="point", target_period=period_type, generated_at=NOW,
                        ))
        if split is not None:
            conn.execute(insert(DailyPrice).values(code=code, date=split, close=1000.0, adj_factor=0.5))


@pytest.fixture(scope="module")
def seasonal(db: Path) -> Path:
    _seed_quarters("60380", 9200)
    _seed_quarters("60390", 9300, split=date(2025, 9, 1))
    return db


def _scale(db: Path, tmp_path: Path, code: str, as_of: str, period_type: str = "Q1", period_end: str = "2026-06-30") -> dict:
    target = pit.Target(code, period_type, date.fromisoformat(period_end), pit.parse_as_of(as_of))
    pit.build(target, db, tmp_path)
    return json.loads((tmp_path / target.id / "answer" / "actual.json").read_text())["baselines"]["seasonal_scale"]


@pytest.mark.parametrize(("as_of", "net_sales", "eps"), [
    ("2026-08-10T15:29", (10 + 20 + 30 + 40 + 0 + 10 + 0 + 10) / 8, 1.5),
    ("2026-05-13T15:00", (30 + 10 + 20 + 30 + 40 + 0 + 10 + 0) / 8, 1.75),
])
def test_seasonal_scale_is_the_mean_gap_to_the_same_quarter_a_year_before_over_the_latest_eight_pairs_by_as_of(
        seasonal: Path, tmp_path: Path, as_of: str, net_sales: float, eps: float) -> None:
    got = _scale(seasonal, tmp_path, "60380", as_of)
    assert got["values"] == {"net_sales": net_sales, "eps": eps}
    assert got["pairs"]["net_sales"] == 8


def test_seasonal_scale_needs_four_pairs(seasonal: Path, tmp_path: Path) -> None:
    got = _scale(seasonal, tmp_path, "60380", "2026-08-10T15:29")
    assert got["pairs"]["operating_income"] == 3
    assert "operating_income" not in got["values"] and got["excluded"]["operating_income"]

    early = _scale(seasonal, tmp_path, "60380", "2024-03-01T15:00", period_type="FY", period_end="2024-03-31")
    assert early["pairs"]["net_sales"] == 3
    assert early["values"] == {} and set(early["excluded"]) == {"net_sales", "eps"}


def test_seasonal_scale_leaves_out_only_eps_across_a_split(seasonal: Path, tmp_path: Path) -> None:
    got = _scale(seasonal, tmp_path, "60390", "2026-08-10T15:29")
    assert got["values"] == {"net_sales": 15.0}
    assert "eps" in got["excluded"]
