from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from itertools import product

import pytest

from app.api.earnings import solo_revision_rows
from app.config import EARNINGS_PARAMS as EP
from app.db import SessionLocal, init_db
from app.market.forecast_range import CURRENT_KEYS, NEXT_KEYS, half_keys
from app.market.revisions import revision_histories, statement_points
from app.models import PtsSnapshot, Statement, Stock
from app.revisions import revision_rows

M = 1_000_000
PL = ("net_sales", "operating_profit", "ordinary_profit", "profit")
ITEMS = (*PL, "eps")
FY25, FY26 = date(2025, 3, 31), date(2026, 3, 31)
START = date(2025, 5, 12)
FIRST = date(2025, 8, 4)


def _forecast(op: float, sales: float = 1000.0) -> dict:
    return {"net_sales": sales * M, "operating_profit": op * M, "ordinary_profit": (op + 1) * M,
            "profit": (op - 20) * M, "eps": op / 10}


def _doc(no: str, code: str, day: date, period: str, doc: str, fy_end: date = FY26, *, clock: str = "15:30:00",
         actual: dict | None = None, full: dict | None = None, half: dict | None = None, nx: dict | None = None,
         nx_half: dict | None = None, withdrawn: tuple | None = None, raw: dict | None = None,
         ranges: dict | None = None) -> Statement:
    s = Statement(disclosure_no=no, code=code, disclosed_date=day, disclosed_time=clock, type_of_period=period,
                  type_of_document=doc, fiscal_year_end=fy_end, is_revision="ForecastRevision" in doc,
                  withdrawn_forecasts=withdrawn, forecast_ranges=ranges, **(actual or {}))
    raw = dict(raw or {})
    for values, prefix, keys in ((full, "fy_", CURRENT_KEYS), (half, "f2_", half_keys(CURRENT_KEYS)),
                                 (nx, None, NEXT_KEYS), (nx_half, None, half_keys(NEXT_KEYS))):
        for k, v in (values or {}).items():
            raw[keys[k]] = v
            if prefix:
                setattr(s, prefix + k, v)
    s.raw_json = json.dumps(raw)
    return s


def _report(no: str, code: str, day: date, period: str, **kw) -> Statement:
    return _doc(no, code, day, period, f"{period}FinancialStatements_Consolidated_JP", **kw)


def _revision(no: str, code: str, day: date, period: str = "FY", **kw) -> Statement:
    return _doc(no, code, day, period, "EarnForecastRevision", **kw)


def _annual(code: str, full: dict | None, half: dict | None) -> Statement:
    return _report(f"{code}-a", code, START, "FY", fy_end=FY25, actual=_forecast(90.0, 900.0), nx=full, nx_half=half)


KINDS = ("report", "blank_report", "same", "changed", "op_only", "half", "withdrawn", "flash", "dividend")
FULL0, HALF0 = _forecast(100.0), _forecast(50.0, 500.0)


def _event(kind: str, code: str, n: int, day: date, quarter: int) -> Statement:
    no, clock = f"{code}-{n}", f"1{n}:00:00"
    moved = _forecast(100.0 + 10 * n * (-1) ** n, 1000.0 + n)
    if kind in ("report", "blank_report"):
        q = f"{quarter}Q"
        return _report(no, code, day, q, clock=clock, actual=_forecast(20.0 * quarter, 240.0 * quarter),
                       full=moved if kind == "report" else None)
    if kind == "same":
        return _revision(no, code, day, clock=clock, full=FULL0)
    if kind == "changed":
        return _revision(no, code, day, "2Q", clock=clock, full=moved, half=_forecast(50.0 + n, 500.0))
    if kind == "op_only":
        return _revision(no, code, day, clock=clock, full={"operating_profit": moved["operating_profit"]})
    if kind == "half":
        return _revision(no, code, day, "2Q", clock=clock, half=_forecast(50.0 - n, 500.0))
    if kind == "withdrawn":
        return _revision(no, code, day, clock=clock, withdrawn=ITEMS)
    if kind == "flash":
        return _revision(no, code, day, "1Q", clock=clock, full=_forecast(7.0, 70.0))
    return _revision(no, code, day, clock=clock, raw={"FDivAnn": 30})


def _sequences() -> dict[str, list[tuple[str, date]]]:
    out = {}
    for i, (kinds, gaps) in enumerate(product(product(KINDS, repeat=3), product((0, 1), repeat=2))):
        days = [FIRST, FIRST + timedelta(days=gaps[0]), FIRST + timedelta(days=sum(gaps))]
        out[f"{1000 + i}0"] = list(zip(kinds, days))
    return out


@pytest.fixture(scope="module")
def sequences(_fresh_db_per_file) -> dict[str, list[Statement]]:
    init_db()
    out = {}
    for code, events in _sequences().items():
        docs, quarter = [_annual(code, FULL0, HALF0)], 0
        for n, (kind, day) in enumerate(events, 1):
            quarter += kind.endswith("report")
            docs.append(_event(kind, code, n, day, quarter))
        out[code] = docs
    with SessionLocal(expire_on_commit=False) as db:
        db.add_all([d for docs in out.values() for d in docs])
        db.commit()
    return out


def _direction(cur: float | None, prev: float | None) -> tuple[str, float | None]:
    if cur is None or prev is None or cur == prev:
        return "revised", None
    pct = round((cur - prev) / prev * 100, 1)
    return ("up" if pct > 0 else "down"), pct


def _share(actual: float, base: float | None) -> float | None:
    return round(actual / base * 100, 1) if base else None


def _expected(events: list[tuple[str, date]], docs: list[Statement]) -> dict[date, list[dict]]:
    state: dict = dict(FULL0)
    before: dict | None = dict(FULL0)
    half_op = HALF0["operating_profit"]
    actual_op = None
    out: dict[date, list[dict]] = {}
    reported = {day for kind, day in events if kind.endswith("report")}
    for (kind, day), s in zip(events, docs[1:]):
        row = None
        if kind.endswith("report"):
            state = {k: getattr(s, "fy_" + k) for k in ITEMS}
            before = dict(state) if kind == "report" else before
            actual_op = s.operating_profit
        elif kind in ("same", "changed", "op_only"):
            state.update({k: v for k in ITEMS if (v := getattr(s, "fy_" + k)) is not None})
            prev = before["operating_profit"] if before else None
            mark, pct = _direction(state["operating_profit"], prev)
            row = {"scope": "fy", "mark": mark, "op_pct": pct, "op": state["operating_profit"],
                   "progress": None if actual_op is None else (_share(actual_op, state["operating_profit"]), _share(actual_op, prev))}
            before = dict(state)
        elif kind == "half":
            cur = s.f2_operating_profit
            mark, pct = _direction(cur, half_op)
            row = {"scope": "h", "mark": mark, "op_pct": pct, "op": cur, "progress": None}
        elif kind == "withdrawn":
            state, before = dict.fromkeys(ITEMS), None
            row = {"scope": "fy", "mark": "withdrawn", "op_pct": None, "op": None, "progress": None}
        if kind in ("half", "changed"):
            half_op = s.f2_operating_profit
        if row and day not in reported:
            out.setdefault(day, []).append({"no": s.disclosure_no, **row})
    return out


def _seen(r: dict) -> dict:
    p = r["progress"]
    side = lambda which: (p[which] or {}).get("operating_profit")
    return {"no": r["disclosure_no"], "scope": r["scope"], "mark": r["mark"], "op_pct": r["op_pct"],
            "op": r["values"]["operating_profit"], "progress": p and (side("cur"), side("prev"))}


def _days() -> list[date]:
    return [FIRST + timedelta(days=i) for i in range(3)]


def _reported(sequences: dict[str, list[Statement]], day: date) -> set[str]:
    return {code for code, docs in sequences.items()
            if any("FinancialStatements" in d.type_of_document and d.disclosed_date == day for d in docs)}


def test_every_short_sequence_lists_only_the_solo_revisions_with_their_change(sequences) -> None:
    events = _sequences()
    with SessionLocal() as db:
        for day in _days():
            got: dict[str, list[dict]] = {}
            for r in solo_revision_rows(db, day, _reported(sequences, day)):
                got.setdefault(r["code"], []).append(_seen(r))
            want = {code: rows for code, docs in sequences.items()
                    if (rows := _expected(events[code], docs).get(day))}
            assert got.keys() == want.keys()
            for code, rows in want.items():
                assert got[code] == rows, (events[code], day)


def test_every_listed_change_is_the_one_in_the_revision_history(sequences) -> None:
    compared = 0
    with SessionLocal() as db:
        for day in _days():
            rows = [r for r in solo_revision_rows(db, day, _reported(sequences, day)) if r["scope"] == "fy"]
            hist = revision_histories(db, sorted({r["code"] for r in rows}), day)
            history = {code: revision_rows(statement_points(h), EP["revision_history_years"]) for code, h in hist.items()}
            for r in rows:
                same_day = [h for h in history[r["code"]] if h["disclosed_date"] == day.isoformat()]
                if r["growth"] and all(r["growth"][k]["state"] in ("flat", "na") for k in PL):
                    assert not any(h["values"] == r["values"] and h["growth"] == r["growth"] for h in same_day)
                    continue
                assert any(h["values"] == r["values"] and h["growth"] == r["growth"]
                           and (h["kind"] == "forecast_withdrawn") == (r["mark"] == "withdrawn") for h in same_day), r
                compared += 1
    assert compared > 1000


ESTIE, EMPTY, REIT, RANGE = "658A0", "72030", "89510", "336A0"
DAY = date(2026, 12, 23)
DEC = date(2026, 12, 31)


def _estie(actual_op: float = 183.0) -> list[Statement]:
    q3 = {"net_sales": 2804 * M, "operating_profit": actual_op * M, "ordinary_profit": 191 * M, "profit": -83 * M,
          "eps": -10.38}
    before = {"net_sales": 3880 * M, "operating_profit": 250 * M, "ordinary_profit": 241 * M, "profit": -32 * M,
              "eps": -3.26}
    after = {"net_sales": 3880 * M, "operating_profit": 325 * M, "ordinary_profit": 313 * M, "profit": 350 * M,
             "eps": 35.21}
    return [_report("e-3q", ESTIE, date(2026, 11, 13), "3Q", fy_end=DEC, actual=q3, full=before),
            _revision("e-rev", ESTIE, DAY, fy_end=DEC, full=after)]


@pytest.fixture
def board(c):
    with SessionLocal() as db:
        for t in (Statement, Stock, PtsSnapshot):
            db.query(t).filter(t.code.in_((ESTIE, EMPTY, REIT, RANGE))).delete()
        db.add_all([Stock(code=ESTIE, name="ｅｓｔｉｅ", sector33="情報･通信業", product_category="011"),
                    Stock(code=EMPTY, name="トヨタ", sector33="輸送用機器", product_category="011"),
                    Stock(code=REIT, name="リート", product_category="013")])
        db.commit()

    def get(*docs: Statement, day: date = DAY, today: date = date(2026, 12, 24)) -> dict:
        with SessionLocal() as db:
            db.add_all(docs)
            db.commit()
        r = c.get("/api/earnings", params={"date": day.isoformat(), "today": today.isoformat()})
        assert r.status_code == 200, r.text
        return r.json()

    return get


def test_solo_revision_row_of_the_day_api(board) -> None:
    body = board(*_estie())
    assert body["actuals"] == [] and body["kind"] == "actual"
    (row,) = body["revisions"]
    assert {k: row[k] for k in ("scope", "mark", "op_pct", "code", "name", "fy_label", "sector33", "pts")} == {
        "scope": "fy", "mark": "up", "op_pct": 30.0, "code": ESTIE, "name": "ｅｓｔｉｅ", "fy_label": "FY26.12",
        "sector33": "情報･通信業", "pts": None}
    assert {k: row["growth"][k] for k in PL} == {
        "net_sales": {"pct": 0.0, "state": "flat"}, "operating_profit": {"pct": 30.0, "state": "up"},
        "ordinary_profit": {"pct": 29.9, "state": "up"}, "profit": {"pct": None, "state": "turn_profit"}}
    assert row["progress"]["cur"]["operating_profit"] == 56.3
    assert row["progress"]["prev"]["operating_profit"] == 73.2
    assert "bounds" not in row


def test_revision_row_carries_the_pts_of_the_day(board) -> None:
    with SessionLocal() as db:
        db.add(PtsSnapshot(fetched_at=datetime(2026, 12, 23, 23, 30), ranking="night_up", code=ESTIE, session_date=DAY,
                           as_of="23:30", rank=1, name="x", market="東Ｇ", base_close=619.0, pts_price=661.0,
                           pts_chg_pct=6.8, volume=1))
        db.commit()
    assert board(*_estie())["revisions"][0]["pts"] == {"price": 661.0, "chg_pct": 6.8, "base_close": 619.0,
                                                       "as_of": "23:30"}


def test_same_day_report_hides_the_revision_unless_it_is_a_duplicate(board) -> None:
    q3, rev = _estie()
    again = _report("e-again", ESTIE, DAY, "3Q", fy_end=DEC,
                    actual={k: getattr(q3, k) for k in ITEMS})
    body = board(q3, rev, again)
    assert body["actuals"] == [] and [r["disclosure_no"] for r in body["revisions"]] == ["e-rev"]
    fixed = _report("e-fixed", ESTIE, DAY, "3Q", fy_end=DEC, actual=_forecast(1.0))
    body = board(fixed)
    assert [r["disclosure_no"] for r in body["actuals"]] == ["e-fixed"] and body["revisions"] == []


def test_excluded_products_are_not_listed(board) -> None:
    assert board(_revision("r-rev", REIT, DAY, full=_forecast(5.0)))["revisions"] == []


def test_two_revisions_on_a_day_are_two_rows_each_against_the_one_before(board) -> None:
    second = _revision("e-rev2", ESTIE, DAY, fy_end=DEC, clock="16:00:00", full=_forecast(260.0))
    rows = board(*_estie(), second)["revisions"]
    assert [(r["disclosure_no"], r["mark"], r["op_pct"]) for r in rows] == [("e-rev", "up", 30.0),
                                                                           ("e-rev2", "down", -20.0)]


def test_range_forecast_gives_bounds_and_the_midpoint_change(board) -> None:
    before = _report("g-1q", RANGE, date(2026, 8, 5), "1Q", fy_end=DEC, actual=_forecast(4.0), full=_forecast(36.0))
    after = {**_forecast(26.0), "profit": 20 * M}
    rows = board(before, _revision("g-rev", RANGE, DAY, fy_end=DEC, full=after,
                                   ranges={"FNP": [19.0 * M, 21.0 * M]}))["revisions"]
    assert rows[0]["bounds"] == {"profit": [19.0 * M, 21.0 * M]}
    assert rows[0]["growth"]["profit"] == {"pct": 25.0, "state": "up"}


@pytest.mark.parametrize("period, fy_end", [("FY", date(2025, 12, 31)), ("3Q", date(2025, 12, 31))])
def test_progress_needs_a_quarter_of_the_revised_year(board, period, fy_end) -> None:
    old = _report("o", ESTIE, date(2026, 2, 13), period, fy_end=fy_end, actual=_forecast(100.0), nx=_forecast(250.0))
    (row,) = board(old, _estie()[1])["revisions"]
    assert row["progress"] is None


def test_calendar_and_kind_count_reports_only(c, board) -> None:
    query = {"month": "2026-12", "today": "2026-12-24"}
    q1 = _report("t-1q", EMPTY, date(2026, 12, 22), "1Q", actual=_forecast(3.0))
    board(q1)
    before = c.get("/api/earnings/calendar", params=query).json()
    assert before == {"2026-12-22": {"kind": "actual", "n": 1}}
    today = board(*_estie(), today=DAY)
    assert today["kind"] == "scheduled" and len(today["revisions"]) == 1
    assert c.get("/api/earnings/calendar", params=query).json() == before


def test_detail_opens_the_latest_report_with_the_history_up_to_the_revision(c, board) -> None:
    listed = board(*_estie(), _revision("e-later", ESTIE, date(2026, 12, 24), fy_end=DEC, full=_forecast(400.0)))
    by_day = c.get(f"/api/earnings/detail/{ESTIE}", params={"date": DAY.isoformat(), "history": "all"}).json()
    assert (by_day["disclosure_no"], by_day["disclosed_date"]) == ("e-3q", "2026-11-13")
    assert [r["disclosed_date"] for r in by_day["revisions"]] == ["2026-11-13", "2026-12-23"]
    assert by_day["revisions"][-1]["growth"] == listed["revisions"][0]["growth"]
    by_no = c.get(f"/api/earnings/detail/{ESTIE}", params={"disclosure_no": "e-rev", "history": "all"}).json()
    assert by_no == by_day
