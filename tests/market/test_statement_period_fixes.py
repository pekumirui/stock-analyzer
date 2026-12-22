from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path

import pytest


from app.db import SessionLocal, init_db
from app.market.analytics import single_from
from app.market.forecasts import forecast_points, latest_forecast
from app.market.ingest import (
    _statement_row,
    ingest_statements_for_code,
    ingest_statements_for_date,
    upsert_statements,
)
from app.market.period_fixes import (
    apply_period_fix,
    default_dropped_disclosures,
    default_value_fixes,
    load_dropped_disclosures,
    load_period_fixes,
    load_period_dates,
    load_period_months,
    load_period_types,
    load_value_fixes,
    next_year,
    period_candidates,
    shift_months,
)
from app.models import DIVIDEND_ITEM, EarningsEvent, Statement, TdnetPdfDocument
from app.xbrl.statements import RAW_MARKER, SOURCE_XBRL, merge_into
from deploy.alert_patterns import ALERT_PATTERNS
from tools.market.fix_statement_periods import main, plan, scan_candidates, write

FY_2121 = {
    "DiscDate": "2024-05-10", "DiscTime": "15:00", "Code": "21210", "DiscNo": "20240508585107",
    "DocType": "FYFinancialStatements_Consolidated_JP", "CurPerType": "FY",
    "CurPerSt": "2022-04-01", "CurPerEn": "2023-03-31", "CurFYSt": "2022-04-01", "CurFYEn": "2023-03-31",
    "NxtFYSt": "2024-04-01", "NxtFYEn": "2025-03-31",
    "Sales": "146868000000", "OP": "19177000000", "OdP": "", "NP": "", "EPS": "",
}
DROPPED = "20250521559959"
DROPPED_RAW = {
    "DiscDate": "2025-05-21", "DiscTime": "15:00", "Code": "13320", "DiscNo": DROPPED,
    "DocType": "FYFinancialStatements_Consolidated_JP", "CurPerType": "FY",
    "CurPerSt": "2024-04-01", "CurPerEn": "2025-03-31", "CurFYSt": "2024-04-01", "CurFYEn": "2025-03-31",
    "NxtFYSt": "2025-04-01", "NxtFYEn": "2026-03-31", "Sales": "1000", "NP": "27213000000", "EPS": "",
}
NEXT_ONLY = {
    "DiscDate": "2023-12-13", "Code": "92540", "DiscNo": "20231213502556",
    "DocType": "FYFinancialStatements_Consolidated_JP", "CurPerType": "FY",
    "CurPerSt": "2022-11-01", "CurPerEn": "2023-10-31", "CurFYSt": "2022-11-01", "CurFYEn": "2023-10-31",
    "NxtFYSt": "2024-11-01", "NxtFYEn": "2025-10-31", "Sales": "1000",
}


def _q(no: str, disc: str, sales: str, *, code: str = "17570", end: str = "2024-06-30") -> dict:
    return {
        "DiscDate": disc, "Code": code, "DiscNo": no, "DocType": "1QFinancialStatements_Consolidated_JP",
        "CurPerType": "1Q", "CurPerSt": "2024-04-01", "CurPerEn": end, "CurFYSt": "2024-04-01",
        "CurFYEn": "2025-03-31", "NxtFYSt": "", "Sales": sales,
    }


@pytest.fixture
def db():
    init_db()
    s = SessionLocal()
    for model in (Statement, EarningsEvent, TdnetPdfDocument):
        s.query(model).delete()
    s.commit()
    try:
        yield s
    finally:
        s.close()


def test_real_config() -> None:
    fixes = load_period_fixes()
    assert len(fixes) == 101
    assert fixes["20240508585107"] == date(2023, 3, 31)
    assert fixes["20260513530259"] == date(2025, 3, 31)
    for no in ("20260731505749", "20231213502556", "20240215537950", "20250720517365",
               "20260819522868", "20260911535254", "20260930543013", "20260930543580", "20261028557434"):
        assert no not in fixes


def test_duplicate_config(tmp_path: Path) -> None:
    path = tmp_path / "fixes.json"
    item = {"disclosure_no": "1", "period_end": "2023-03-31"}
    path.write_text(json.dumps({"fixes": [item, item]}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_period_fixes(path)


def test_drop_config(tmp_path: Path) -> None:
    path = tmp_path / "fixes.json"
    fix = {"disclosure_no": "1", "period_end": "2023-03-31"}
    drop = {"disclosure_no": "2", "code": "13320", "drop": True, "evidence": "x"}
    path.write_text(json.dumps({"fixes": [fix, drop]}), encoding="utf-8")
    assert load_period_fixes(path) == {"1": date(2023, 3, 31)}
    assert load_dropped_disclosures(path) == frozenset({"2"})
    for items in ([drop, drop], [fix, {**drop, "disclosure_no": "1"}], [drop, {**fix, "disclosure_no": "2"}]):
        path.write_text(json.dumps({"fixes": items}), encoding="utf-8")
        with pytest.raises(ValueError):
            load_period_fixes(path)
        with pytest.raises(ValueError):
            load_dropped_disclosures(path)
    assert DROPPED in default_dropped_disclosures()
    assert len(default_dropped_disclosures()) == 21
    assert DROPPED not in load_period_fixes()


SIGN = "20220204580550"
SIGN_RAW = {
    "DiscDate": "2022-02-04", "DiscTime": "15:00", "Code": "94750", "DiscNo": SIGN,
    "DocType": "3QFinancialStatements_Consolidated_JP", "CurPerType": "3Q",
    "CurPerSt": "2021-04-01", "CurPerEn": "2021-12-31", "CurFYSt": "2021-04-01", "CurFYEn": "2022-03-31",
    "Sales": "3560000000", "NP": "696000000", "EPS": "-38.34",
}


def test_value_config(tmp_path: Path) -> None:
    path = tmp_path / "fixes.json"
    value = {"disclosure_no": "3", "code": "94750", "values": {"profit": -1, "eps": 2}, "evidence": "x"}
    drop = {"disclosure_no": "2", "code": "13320", "drop": True, "evidence": "x"}
    path.write_text(json.dumps({"fixes": [value, drop]}), encoding="utf-8")
    assert load_value_fixes(path) == {"3": {"profit": -1.0, "eps": 2.0}}
    assert load_period_fixes(path) == {}
    bad = ({**value, "values": {"raw_json": 1}}, {**value, "values": {}})
    for items in ([value, value], [value, {**drop, "disclosure_no": "3"}], [bad[0]], [bad[1]]):
        path.write_text(json.dumps({"fixes": items}), encoding="utf-8")
        with pytest.raises(ValueError):
            load_value_fixes(path)
    assert default_value_fixes()[SIGN] == {"profit": -696000000.0}


def test_value_fix_applies_on_ingest_and_xbrl(db) -> None:
    row = _statement_row(dict(SIGN_RAW))
    assert (row["profit"], row["eps"]) == (-696000000.0, -38.34)
    assert json.loads(row["raw_json"])["NP"] == "696000000"
    upsert_statements(db, [row])
    assert db.get(Statement, SIGN).profit == -696000000.0
    xbrl = {**{k: row[k] for k in ("code", "disclosed_date", "disclosed_time", "type_of_period", "type_of_document",
                                   "period_start", "period_end", "fiscal_year_start", "fiscal_year_end", "is_revision")},
            "disclosure_no": SIGN, "profit": 696000000.0, "raw_json": json.dumps({RAW_MARKER: SOURCE_XBRL}),
            "forecast_ranges": None}
    merge_into(db, xbrl)
    db.commit()
    assert db.get(Statement, SIGN).profit == -696000000.0


def test_fix_tool_value(db) -> None:
    db.add(Statement(disclosure_no=SIGN, code="94750", disclosed_date=date(2022, 2, 4), profit=696000000.0,
                     eps=-38.34, raw_json=json.dumps(SIGN_RAW)))
    db.commit()
    by_no = {p.disclosure_no: p for p in plan(db)}
    assert by_no[SIGN].status == "set"
    assert by_no[SIGN].line() == f"set disclosure_no={SIGN} code=94750 profit=696000000->-696000000"
    write(db, plan(db))
    db.expire_all()
    got = db.get(Statement, SIGN)
    assert (got.profit, got.eps, json.loads(got.raw_json)["NP"]) == (-696000000.0, -38.34, "696000000")
    assert {p.disclosure_no: p.status for p in plan(db)}[SIGN] == "unchanged"


def test_next_year() -> None:
    assert next_year(date(2023, 3, 31)) == date(2024, 3, 31)
    assert next_year(date(2022, 4, 1)) == date(2023, 4, 1)
    assert next_year(date(2023, 2, 28)) == date(2024, 2, 29)
    assert next_year(date(2024, 2, 29)) == date(2025, 2, 28)
    assert next_year(date(2023, 6, 30)) == date(2024, 6, 30)
    assert next_year(None) is None


REIT_3281 = {
    "DiscDate": "2026-04-13", "DiscTime": "15:30", "Code": "32810", "DiscNo": "20260413502567",
    "DocType": "FYFinancialStatements_Consolidated_REIT", "CurPerType": "FY",
    "CurPerSt": "2026-03-01", "CurPerEn": "2026-08-31", "CurFYSt": "2026-03-01", "CurFYEn": "2026-08-31",
    "NxtFYSt": "2026-03-01", "NxtFYEn": "2026-08-31", "Sales": "28821000000", "NP": "14896000000",
}


def test_shift_months() -> None:
    assert shift_months(date(2026, 8, 31), -6) == date(2026, 2, 28)
    assert shift_months(date(2026, 3, 1), -6) == date(2025, 9, 1)
    assert shift_months(date(2027, 1, 31), -6) == date(2026, 7, 31)
    assert shift_months(date(2026, 8, 1), -6) == date(2026, 2, 1)
    assert shift_months(date(2023, 8, 31), 6) == date(2024, 2, 29)
    assert shift_months(date(2023, 3, 15), -15) == date(2021, 12, 15)
    assert shift_months(None, -6) is None


def test_months_config(tmp_path: Path) -> None:
    path = tmp_path / "fixes.json"
    year = {"disclosure_no": "1", "period_end": "2023-03-31"}
    half = {"disclosure_no": "2", "period_end": "2026-08-31", "months": -6}
    path.write_text(json.dumps({"fixes": [year, half]}), encoding="utf-8")
    assert load_period_fixes(path) == {"1": date(2023, 3, 31), "2": date(2026, 8, 31)}
    assert load_period_months(path) == {"2": -6}
    for bad in (0, "6", 1.5, True):
        path.write_text(json.dumps({"fixes": [{**half, "months": bad}]}), encoding="utf-8")
        with pytest.raises(ValueError):
            load_period_fixes(path)
    assert load_period_months() == {"20260413502567": -6, "20260917537640": -6}


def test_reit_row_moves_back_half_a_year_and_keeps_raw() -> None:
    row = _statement_row(dict(REIT_3281))
    assert (row["period_start"], row["period_end"]) == (date(2025, 9, 1), date(2026, 2, 28))
    assert (row["fiscal_year_start"], row["fiscal_year_end"]) == (date(2025, 9, 1), date(2026, 2, 28))
    assert json.loads(row["raw_json"]) == REIT_3281
    assert row["net_sales"] == 28821000000.0


def test_fix_tool_reit(db) -> None:
    raw = dict(REIT_3281)
    db.add(Statement(disclosure_no=raw["DiscNo"], code="32810", disclosed_date=date(2026, 4, 13),
                     period_start=date(2026, 3, 1), period_end=date(2026, 8, 31),
                     fiscal_year_start=date(2026, 3, 1), fiscal_year_end=date(2026, 8, 31),
                     raw_json=json.dumps(raw)))
    db.commit()
    got = {p.disclosure_no: p for p in plan(db)}[raw["DiscNo"]]
    assert got.status == "changed"
    assert "period_end=2026-08-31->2026-02-28" in got.line()
    write(db, plan(db))
    db.expire_all()
    st = db.get(Statement, raw["DiscNo"])
    assert (st.period_start, st.fiscal_year_end) == (date(2025, 9, 1), date(2026, 2, 28))
    assert {p.disclosure_no: p.status for p in plan(db)}[raw["DiscNo"]] == "unchanged"


def test_listed_row_moves_one_year_and_keeps_raw() -> None:
    row = _statement_row(dict(FY_2121))
    assert (row["period_start"], row["period_end"]) == (date(2023, 4, 1), date(2024, 3, 31))
    assert (row["fiscal_year_start"], row["fiscal_year_end"]) == (date(2023, 4, 1), date(2024, 3, 31))
    assert row["disclosed_date"] == date(2024, 5, 10)
    assert row["net_sales"] == 146868000000.0
    assert json.loads(row["raw_json"]) == FY_2121
    assert row == {**_statement_row(dict(FY_2121), {}), **{k: row[k] for k in (
        "period_start", "period_end", "fiscal_year_start", "fiscal_year_end")}}


def test_listed_but_period_end_differs(capsys) -> None:
    fixed_by_jquants = {**FY_2121, "CurPerSt": "2023-04-01", "CurPerEn": "2024-03-31",
                        "CurFYSt": "2023-04-01", "CurFYEn": "2024-03-31"}
    row = _statement_row(fixed_by_jquants)
    assert row == _statement_row(fixed_by_jquants, {})
    assert row["period_end"] == date(2024, 3, 31)
    out = capsys.readouterr().out
    assert "WARNING jquants statements period-fix-mismatch disclosure_no=20240508585107" in out
    assert any(re.search(p.regex, out) for p in ALERT_PATTERNS if p.source == "batch")


def test_unlisted_rows_unchanged() -> None:
    for raw in (NEXT_ONLY, {**FY_2121, "DiscNo": "99999999999999"},
                _q("20250720517365", "2025-08-07", "500")):
        assert _statement_row(dict(raw)) == _statement_row(dict(raw), {})


def test_apply_period_fix_only_listed() -> None:
    row = _statement_row(dict(FY_2121), {})
    assert apply_period_fix(row, {}) is row
    assert apply_period_fix(row, {"other": date(2023, 3, 31)}) is row


def test_upsert_stores_shifted_dates(db) -> None:
    upsert_statements(db, [_statement_row(dict(FY_2121))])
    st = db.get(Statement, "20240508585107")
    assert st.period_end == date(2024, 3, 31) and st.fiscal_year_end == date(2024, 3, 31)
    assert json.loads(st.raw_json)["CurPerEn"] == "2023-03-31"


def test_candidates(db) -> None:
    upsert_statements(db, [
        _statement_row(_q("A1", "2024-08-09", "1000")),
        _statement_row(_q("B1", "2024-08-09", "2000", code="38560")),
    ])
    reissue_same = _statement_row(_q("A2", "2025-08-07", "1000"))
    reissue_diff = _statement_row(_q("B2", "2025-08-07", "2100", code="38560"))
    fy_unlisted = _statement_row({**FY_2121, "DiscNo": "F1", "Code": "11110"})
    fy_listed = _statement_row(dict(FY_2121))
    next_only = _statement_row(dict(NEXT_ONLY))
    not_late = _statement_row(_q("C1", "2024-08-09", "1", code="99990"))
    items = [(reissue_same, None), (reissue_diff, None), (fy_unlisted, date(2024, 4, 1)),
             (fy_listed, date(2024, 4, 1)), (next_only, date(2024, 11, 1)), (not_late, None)]
    found = period_candidates(db, items)
    assert [(c.rule, c.disclosure_no) for c in found] == [("quarter", "B2"), ("fy", "F1")]
    assert "prev=B1" in found[0].line()
    assert "next_fy_start=2024-04-01" in found[1].line()
    fy_ok = _statement_row({**FY_2121, "DiscNo": "F2", "DiscDate": "2024-05-10", "CurPerSt": "2023-04-01",
                            "CurPerEn": "2024-03-31", "CurFYSt": "2023-04-01", "CurFYEn": "2024-03-31"})
    assert period_candidates(db, [(fy_ok, date(2024, 4, 1))]) == []
    for c in found:
        assert any(re.search(p.regex, c.line()) for p in ALERT_PATTERNS if p.source == "batch")


class _JQ:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def fins_summary(self, date: str | None = None, **kwargs) -> list[dict]:
        return [dict(r) for r in self.rows]


def test_ingest_warns_once_for_new_disclosures(db, capsys) -> None:
    raws = [{**FY_2121, "DiscNo": "F1", "Code": "11110"}, dict(FY_2121)]
    xbrl_raw = {RAW_MARKER: SOURCE_XBRL, "DiscNo": "F1"}
    db.add(Statement(disclosure_no="F1", code="11110", disclosed_date=date(2024, 5, 10),
                     raw_json=json.dumps(xbrl_raw), source=SOURCE_XBRL))
    db.commit()
    ingest_statements_for_date(db, _JQ(raws), "2024-05-10", warn=True)
    out = capsys.readouterr().out
    assert out.count("period-candidate") == 1 and "disclosure_no=F1" in out
    ingest_statements_for_date(db, _JQ(raws), "2024-05-10", warn=True)
    assert "period-candidate" not in capsys.readouterr().out
    db.query(Statement).filter(Statement.disclosure_no == "F1").delete()
    db.commit()
    ingest_statements_for_date(db, _JQ(raws), "2024-05-10")
    assert "period-candidate" not in capsys.readouterr().out
    st = db.get(Statement, "20240508585107")
    assert st.period_end == date(2024, 3, 31)
    assert json.loads(st.raw_json) == FY_2121


def test_fix_tool(db) -> None:
    old = _statement_row(dict(FY_2121), {})
    other = _statement_row({**FY_2121, "DiscNo": "F1", "Code": "11110"}, {})
    upsert_statements(db, [old, other])
    db.add(Statement(disclosure_no="20260513530259", code="92490", raw_json=json.dumps(
        {"DiscNo": "20260513530259", "Code": "92490", "CurPerEn": "2025-09-30"})))
    db.commit()
    before_other = {c.key: getattr(db.get(Statement, "F1"), c.key) for c in Statement.__table__.columns}
    planned = {p.disclosure_no: p for p in plan(db)}
    assert len(planned) == 125
    assert planned["20240508585107"].status == "changed"
    assert "period_end=2023-03-31->2024-03-31" in planned["20240508585107"].line()
    assert planned["20260513530259"].status == "mismatch"
    assert planned["20250514551471"].status == "missing"
    assert db.get(Statement, "20240508585107").period_end == date(2023, 3, 31)
    assert write(db, list(planned.values())) == 1
    db.expire_all()
    st = db.get(Statement, "20240508585107")
    assert (st.period_start, st.period_end, st.fiscal_year_start, st.fiscal_year_end) == (
        date(2023, 4, 1), date(2024, 3, 31), date(2023, 4, 1), date(2024, 3, 31))
    assert json.loads(st.raw_json) == FY_2121
    assert st.net_sales == old["net_sales"]
    assert {c.key: getattr(db.get(Statement, "F1"), c.key) for c in Statement.__table__.columns} == before_other
    assert {p.disclosure_no: p.status for p in plan(db)}["20240508585107"] == "unchanged"
    found = scan_candidates(db)
    assert [c.disclosure_no for c in found] == ["F1"]


def test_ingest_skips_dropped(db) -> None:
    kept = {**DROPPED_RAW, "DiscNo": "20250513546856", "DiscDate": "2025-05-13", "NP": "25381000000", "EPS": "81.66"}
    assert ingest_statements_for_date(db, _JQ([DROPPED_RAW, kept]), "2025-05-21") == 1
    assert db.get(Statement, DROPPED) is None
    assert db.get(Statement, "20250513546856").eps == 81.66
    assert ingest_statements_for_code(db, _JQ([DROPPED_RAW]), "13320") == 0
    upsert_statements(db, [_statement_row(dict(DROPPED_RAW))])
    assert db.get(Statement, DROPPED) is None


def test_xbrl_merge_does_not_create_dropped(db) -> None:
    assert merge_into(db, {"disclosure_no": DROPPED}) == "skipped"
    db.commit()
    assert db.get(Statement, DROPPED) is None


def test_fix_tool_drop(db, capsys) -> None:
    other = {**DROPPED_RAW, "DiscNo": "20250513546856", "DiscDate": "2025-05-13"}
    db.add_all([
        Statement(disclosure_no=DROPPED, code="13320", disclosed_date=date(2025, 5, 21), raw_json=json.dumps(DROPPED_RAW)),
        Statement(disclosure_no="20250513546856", code="13320", disclosed_date=date(2025, 5, 13), raw_json=json.dumps(other)),
        TdnetPdfDocument(disclosure_no=DROPPED, code="13320", status="missing", created_at=datetime(2025, 5, 22)),
        EarningsEvent(code="13320", disclosed_date=date(2025, 5, 21)),
        EarningsEvent(code="13320", disclosed_date=date(2025, 5, 13)),
    ])
    db.commit()
    planned = plan(db)
    by_no = {p.disclosure_no: p for p in planned}
    assert by_no[DROPPED].status == "drop"
    assert by_no[DROPPED].line() == f"drop disclosure_no={DROPPED} code=13320"
    assert db.get(Statement, DROPPED) is not None
    assert plan(db, {}, frozenset({"nope"}))[0].status == "missing"
    assert write(db, planned) == 1
    db.expire_all()
    assert db.get(Statement, DROPPED) is None
    assert db.get(Statement, "20250513546856") is not None
    assert db.get(TdnetPdfDocument, DROPPED) is not None
    assert [e.disclosed_date for e in db.query(EarningsEvent)] == [date(2025, 5, 13)]
    assert {p.disclosure_no: p.status for p in plan(db)}[DROPPED] == "missing"
    main(["--write"])
    assert "drop=0" in capsys.readouterr().out


def test_fix_tool_drop_keeps_event_with_other_disclosure(db) -> None:
    db.add_all([
        Statement(disclosure_no=DROPPED, code="13320", disclosed_date=date(2025, 5, 21), raw_json="{}"),
        Statement(disclosure_no="20250521000001", code="13320", disclosed_date=date(2025, 5, 21), raw_json="{}"),
        EarningsEvent(code="13320", disclosed_date=date(2025, 5, 21)),
    ])
    db.commit()
    assert write(db, plan(db)) == 1
    assert db.query(EarningsEvent).count() == 1


GLOE_1Q = {
    "DiscDate": "2026-03-12", "DiscTime": "15:30", "Code": "95650", "DiscNo": "20260312580514",
    "DocType": "1QFinancialStatements_Consolidated_JP", "CurPerType": "1Q",
    "CurPerSt": "2025-11-01", "CurPerEn": "2026-06-30", "CurFYSt": "2025-11-01", "CurFYEn": "2026-06-30",
    "NxtFYSt": "", "Sales": "781000000",
}
GLOE_2Q = {
    "DiscDate": "2026-06-12", "DiscTime": "15:30", "Code": "95650", "DiscNo": "20260612569470",
    "DocType": "2QFinancialStatements_Consolidated_JP", "CurPerType": "2Q",
    "CurPerSt": "2025-11-01", "CurPerEn": "2026-04-30", "CurFYSt": "2025-11-01", "CurFYEn": "2026-10-31",
    "NxtFYSt": "", "Sales": "1544000000",
}


def test_dates_config(tmp_path: Path) -> None:
    path = tmp_path / "fixes.json"
    exact = {"disclosure_no": "3", "period_end": "2026-06-30", "dates": {"period_end": "2026-01-31"}}
    path.write_text(json.dumps({"fixes": [exact]}), encoding="utf-8")
    assert load_period_fixes(path) == {"3": date(2026, 6, 30)}
    assert load_period_dates(path) == {"3": {"period_end": date(2026, 1, 31)}}
    assert load_period_months(path) == {}
    for bad in ({**exact, "dates": {}}, {**exact, "dates": {"eps": "2026-01-31"}}, {**exact, "months": -6}):
        path.write_text(json.dumps({"fixes": [bad]}), encoding="utf-8")
        with pytest.raises(ValueError):
            load_period_fixes(path)
    dates = load_period_dates()
    assert dates["20260312580514"] == {"period_end": date(2026, 1, 31)}
    assert dates["20260612569470"] == {"fiscal_year_end": date(2026, 6, 30)}
    assert dates["20261105566577"] == {"fiscal_year_end": date(2027, 3, 31)}


def test_dates_fix_sets_only_listed_columns() -> None:
    q1, q2 = _statement_row(dict(GLOE_1Q)), _statement_row(dict(GLOE_2Q))
    assert [q1[c] for c in ("period_start", "period_end", "fiscal_year_start", "fiscal_year_end")] == [
        date(2025, 11, 1), date(2026, 1, 31), date(2025, 11, 1), date(2026, 6, 30)]
    assert [q2[c] for c in ("period_start", "period_end", "fiscal_year_start", "fiscal_year_end")] == [
        date(2025, 11, 1), date(2026, 4, 30), date(2025, 11, 1), date(2026, 6, 30)]
    assert json.loads(q1["raw_json"]) == GLOE_1Q


def test_dates_fix_waits_for_recorded_period_end(capsys) -> None:
    fixed = {**GLOE_1Q, "CurPerEn": "2026-01-31"}
    assert _statement_row(dict(fixed)) == _statement_row(dict(fixed), {})
    assert "period-fix-mismatch disclosure_no=20260312580514" in capsys.readouterr().out


def _quarter(no: str, code: str, kind: str, start: str, end: str, fy_end: str, sales: str) -> dict:
    return {
        "DiscNo": no, "Code": code, "DiscDate": f"{no[:4]}-{no[4:6]}-{no[6:8]}", "DiscTime": "15:30:00",
        "DocType": f"{kind}FinancialStatements_Consolidated_JP", "CurPerType": kind,
        "CurPerSt": start, "CurPerEn": end, "CurFYSt": start, "CurFYEn": fy_end, "Sales": sales,
    }


def test_changed_fiscal_year_gives_single_quarter_of_last_period() -> None:
    raws = [
        _quarter("20250813540717", "43310", "1Q", "2025-04-01", "2025-06-30", "2026-03-31", "11100000000"),
        _quarter("20251112597878", "43310", "2Q", "2025-04-01", "2025-09-30", "2026-03-31", "21306000000"),
        _quarter("20260213561967", "43310", "FY", "2025-04-01", "2025-12-31", "2025-12-31", "35709000000"),
    ]
    q1, q2, fy = [Statement(**_statement_row(r)) for r in raws]
    assert q1.fiscal_year_end == q2.fiscal_year_end == date(2025, 12, 31)
    assert single_from([q1, q2, fy], fy, 45)["net_sales"] == 14403000000


CHIYODA_2Q = {
    "DiscDate": "2021-11-11", "DiscTime": "15:00", "Code": "52900", "DiscNo": "20211102423288",
    "DocType": "2QFinancialStatements_Consolidated_JP", "CurPerType": "3Q",
    "CurPerSt": "2020-04-01", "CurPerEn": "2020-12-31", "CurFYSt": "2020-04-01", "CurFYEn": "2021-03-31",
    "Sales": "16318000000", "FSales": "39000000000",
}
FLASH_1Q = {
    "DiscDate": "2026-04-22", "DiscTime": "15:31:00", "Code": "71770", "DiscNo": "20260422508217",
    "DocType": "EarnForecastRevision", "CurPerType": "FY",
    "CurPerSt": "2026-01-01", "CurPerEn": "2026-12-31", "CurFYSt": "2026-01-01", "CurFYEn": "2026-12-31",
    "FDivAnn": "54.76", "FSales": "16234000000", "FNP": "4205000000",
}
PERIOD_FIELDS = ("type_of_period", "period_start", "period_end", "fiscal_year_start", "fiscal_year_end")


def test_type_config(tmp_path: Path) -> None:
    path = tmp_path / "fixes.json"
    item = {"disclosure_no": "4", "period_end": "2021-06-30", "type_of_period": "3Q",
            "dates": {"period_end": "2021-09-30"}}
    path.write_text(json.dumps({"fixes": [item]}), encoding="utf-8")
    assert load_period_types(path) == {"4": "3Q"}
    for bad in ({**item, "type_of_period": "5Q"}, {k: v for k, v in item.items() if k != "dates"}):
        path.write_text(json.dumps({"fixes": [bad]}), encoding="utf-8")
        with pytest.raises(ValueError):
            load_period_types(path)


def test_type_fix_sets_quarter_and_dates() -> None:
    row = _statement_row(dict(CHIYODA_2Q))
    assert [row[c] for c in PERIOD_FIELDS] == [
        "2Q", date(2021, 4, 1), date(2021, 9, 30), date(2021, 4, 1), date(2022, 3, 31)]
    assert json.loads(row["raw_json"]) == CHIYODA_2Q


def test_type_fix_waits_for_recorded_period_end() -> None:
    fixed = {**CHIYODA_2Q, "CurPerType": "2Q", "CurPerSt": "2021-04-01", "CurPerEn": "2021-09-30",
             "CurFYSt": "2021-04-01", "CurFYEn": "2022-03-31"}
    assert _statement_row(dict(fixed)) == _statement_row(dict(fixed), {})


def test_quarter_flash_keeps_dividend_but_is_not_full_year_forecast() -> None:
    points = forecast_points([Statement(**_statement_row(dict(FLASH_1Q)))])
    assert latest_forecast(points, "net_sales").value is None
    assert latest_forecast(points, "profit").value is None
    assert latest_forecast(points, DIVIDEND_ITEM).value == 54.76


def test_fix_tool_type(db) -> None:
    db.add(Statement(**_statement_row(dict(CHIYODA_2Q), {})))
    db.commit()
    planned = {p.disclosure_no: p for p in plan(db)}
    assert planned["20211102423288"].line().endswith("type_of_period=3Q->2Q")
    write(db, list(planned.values()))
    db.expire_all()
    st = db.get(Statement, "20211102423288")
    assert (st.type_of_period, st.period_end) == ("2Q", date(2021, 9, 30))
    assert {p.disclosure_no: p.status for p in plan(db)}["20211102423288"] == "unchanged"


def test_fix_tool_dates(db) -> None:
    for raw in (GLOE_1Q, GLOE_2Q):
        row = _statement_row(dict(raw), {})
        db.add(Statement(**{k: row[k] for k in ("disclosure_no", "code", "disclosed_date", "period_start",
                                                "period_end", "fiscal_year_start", "fiscal_year_end",
                                                "raw_json")}))
    db.commit()
    by_no = {p.disclosure_no: p for p in plan(db)}
    assert by_no["20260312580514"].line() == (
        "changed disclosure_no=20260312580514 code=95650 period_end=2026-06-30->2026-01-31")
    assert by_no["20260612569470"].line() == (
        "changed disclosure_no=20260612569470 code=95650 fiscal_year_end=2026-10-31->2026-06-30")
    write(db, plan(db))
    db.expire_all()
    assert db.get(Statement, "20260312580514").period_end == date(2026, 1, 31)
    assert db.get(Statement, "20260612569470").fiscal_year_end == date(2026, 6, 30)
    assert {p.disclosure_no: p.status for p in plan(db) if p.code == "95650"} == {
        "20260312580514": "unchanged", "20260612569470": "unchanged"}
UNLISTED_1Q = {**GLOE_1Q, "DiscNo": "20260312999999"}
FORECAST_AHEAD = {
    "DiscDate": "2026-02-09", "Code": "95650", "DiscNo": "20260206549827", "DocType": "EarnForecastRevision",
    "CurPerType": "FY", "CurPerSt": "2025-11-01", "CurPerEn": "2026-06-30", "CurFYSt": "2025-11-01",
    "CurFYEn": "2026-06-30",
}


def test_future_candidate(db) -> None:
    reit = {**REIT_3281, "DiscNo": "R1"}
    items = [(_statement_row(dict(UNLISTED_1Q)), None), (_statement_row(dict(GLOE_1Q)), None),
             (_statement_row(reit), date(2026, 3, 1)),
             (_statement_row(dict(REIT_3281)), date(2026, 3, 1)), (_statement_row(dict(FORECAST_AHEAD)), None)]
    found = period_candidates(db, items)
    assert [(c.rule, c.disclosure_no) for c in found] == [("future", "20260312999999"), ("future", "R1")]
    assert "period_end=2026-06-30 disclosed=2026-03-12 fy_end=2026-06-30" in found[0].line()
    for c in found:
        assert any(re.search(p.regex, c.line()) for p in ALERT_PATTERNS if p.source == "batch")


def test_future_rows_warn_every_day_until_listed(db, capsys) -> None:
    upsert_statements(db, [_statement_row(dict(UNLISTED_1Q)), _statement_row(dict(GLOE_1Q)),
                           _statement_row(dict(FORECAST_AHEAD)), _statement_row(dict(REIT_3281))])
    for _ in range(2):
        ingest_statements_for_date(db, _JQ([]), "2026-11-26", warn=True)
        out = capsys.readouterr().out
        assert out.count("period-candidate") == 1 and "rule=future code=95650 disclosure_no=20260312999999" in out
    ingest_statements_for_date(db, _JQ([dict(UNLISTED_1Q)]), "2026-03-12", warn=True)
    assert capsys.readouterr().out.count("period-candidate") == 1
    ingest_statements_for_date(db, _JQ([]), "2026-11-26")
    assert "period-candidate" not in capsys.readouterr().out
    assert [c.disclosure_no for c in scan_candidates(db)] == ["20260312999999"]
    listed = {"20260312999999": date(2026, 6, 30)}
    assert scan_candidates(db, fixes=listed) == []
