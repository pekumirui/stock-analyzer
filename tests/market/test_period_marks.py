from __future__ import annotations

import json
import subprocess
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import product
from pathlib import Path

import pytest

from app.config import EARNINGS_PARAMS as EP
from app.db import SessionLocal
from app.models import Statement
from tests.xbrl.test_three_statements import Seeder, x

ROOT = Path(__file__).resolve().parents[2]
TOL = EP["fy_match_tol_days"]
FIRST_END = 2021 * 12 + 2
STANDARDS = ("JP", "IFRS", "US")
XBRL_STANDARD = {"JP": "JPGAAP", "IFRS": "IFRS", "US": "USGAAP", "REIT": "JPGAAP"}
EXPECTED_MARK = {"JP": "", "IFRS": "I", "US": "S", "REIT": ""}
FOREIGN_UNKNOWN = "外"
FOREIGN_KINDS = (("IFRS", "all"), ("IFRS", "last"), ("JP", "all"), ("IFRS", "none"))
IRREGULAR = "変"
LABELS = ("1Q", "2Q", "3Q", "FY")
XBRL_PERIOD = {"1Q": "Q1", "2Q": "Q2", "3Q": "Q3", "FY": "FY"}


@dataclass(frozen=True)
class Period:
    code: str
    label: str
    fy_end: date
    start: int
    end: int
    single_start: int | None
    standard: str
    doc: str
    xbrl: bool

    @property
    def period_end(self) -> date:
        return _day(self.end)

    @property
    def disclosed(self) -> date:
        return self.period_end + timedelta(days=40)


@dataclass(frozen=True)
class Case:
    code: str
    years: tuple[int, ...]
    reit: bool
    switch: tuple[str, str, str] | None
    foreign: tuple[str, str] | None = None


def _day(month: int) -> date:
    y, m = divmod(month, 12)
    return date(y, m + 1, monthrange(y, m + 1)[1])


def _labels(length: int, reit: bool) -> list[tuple[str, int]]:
    if reit:
        return [("FY", length)]
    return [*[(f"{n}Q", 3 * n) for n in (1, 2, 3) if 3 * n < length], ("FY", length)]


def _standard(case: Case, year: int, label: str) -> str:
    if case.reit:
        return "REIT"
    if case.foreign is not None:
        return case.foreign[0]
    if case.switch is None:
        return "JP"
    before, after, at = case.switch
    last = len(case.years) - 1
    return after if year == last and LABELS.index(label) >= LABELS.index(at) else before


def _periods(case: Case) -> list[Period]:
    out: list[Period] = []
    end = FIRST_END - case.years[0]
    for year, length in enumerate(case.years):
        start, end = end + 1, end + length
        done: dict[str, int] = {}
        for label, months in _labels(length, case.reit):
            prev = {"1Q": None, "2Q": "1Q", "3Q": "2Q", "FY": "3Q"}[label]
            single = start if prev is None else start + done[prev] if prev in done else None
            done[label] = months
            std = _standard(case, year, label)
            coverage = case.foreign[1] if case.foreign else "all"
            xbrl = coverage == "all" or coverage == "last" and year == len(case.years) - 1
            doc = "Foreign" if case.foreign else std
            out.append(Period(case.code, label, _day(end), start, start + months - 1, single, std, doc, xbrl))
    return out


def _cases() -> list[Case]:
    switches = [None, *[(a, b, at) for a, b in product(STANDARDS, STANDARDS) if a != b for at in LABELS]]
    regular = [((12, length, 12, 12), False, sw) for length in range(1, 13) for sw in switches]
    reit = [((6, length, 6, 6, 6, 6), True, None) for length in range(1, 7)]
    cases = [Case(f"9{n:03d}0", years, is_reit, sw) for n, (years, is_reit, sw) in enumerate(regular + reit)]
    foreign = [Case(f"8{n:03d}0", years, False, None, kind)
               for n, (years, kind) in enumerate(product(((12, 12, 12, 12), (12, 9, 12, 12)), FOREIGN_KINDS))]
    return cases + foreign


def _year_before(p: Period, q: Period) -> bool:
    y = p.fy_end.year - 1
    target = date(y, p.fy_end.month, min(p.fy_end.day, monthrange(y, p.fy_end.month)[1]))
    return q.label == p.label and abs((q.fy_end - target).days) <= TOL


def _last_year_row(hist: list[Period], p: Period) -> Period | None:
    cands = [q for q in hist if _year_before(p, q)]
    if not cands:
        return None
    y = p.fy_end.year - 1
    target = date(y, p.fy_end.month, min(p.fy_end.day, monthrange(y, p.fy_end.month)[1]))
    return min(cands, key=lambda q: (abs((q.fy_end - target).days), -q.end))


def _irregular(hist: list[Period], p: Period, single: bool) -> bool:
    q = _last_year_row(hist, p)
    if q is None:
        return False
    if single:
        if p.single_start is None or q.single_start is None:
            return False
        return (q.single_start, q.end) != (p.single_start - 12, p.end - 12)
    return (q.start, q.end) != (p.start - 12, p.end - 12)


def _expected(hist: list[Period], p: Period, single: bool, summary: bool = True) -> str:
    unknown = summary and p.doc == "Foreign" and not any(q.xbrl for q in hist)
    std = FOREIGN_UNKNOWN if unknown else EXPECTED_MARK[p.standard]
    return std + (IRREGULAR if _irregular(hist, p, single) else "")


def _seed(cases: list[Case]) -> dict[str, list[Period]]:
    hists = {c.code: _periods(c) for c in cases}
    s = Seeder()
    fid = 50_000
    for code, hist in hists.items():
        s.stock(code, "印")
        for p in filter(lambda p: p.xbrl, hist):
            fid += 1
            s.filing(fid, "tdnet", XBRL_PERIOD[p.label], p.period_end.isoformat(),
                     f"{p.disclosed.isoformat()} 15:00:00", code=code, standard=XBRL_STANDARD[p.standard])
            s.facts(fid, p.period_end.isoformat(), [x("Assets", "i", 10), x("LiabilitiesAndNetAssets", "i", 10)])
    s.close()
    with SessionLocal() as db:
        for code, hist in hists.items():
            for p in hist:
                cum = float(10 * (p.end - p.start + 1))
                db.add(Statement(
                    disclosure_no=f"{code}-{p.end}-{p.label}", code=code, disclosed_date=p.disclosed,
                    disclosed_time="15:00", type_of_period=p.label,
                    type_of_document=f"{p.label}FinancialStatements_Consolidated_{p.doc}",
                    period_start=_day(p.start - 1) + timedelta(days=1), period_end=p.period_end,
                    fiscal_year_start=_day(p.start - 1) + timedelta(days=1), fiscal_year_end=p.fy_end,
                    net_sales=cum, operating_profit=cum, ordinary_profit=cum, profit=cum, eps=cum, is_revision=False,
                ))
        db.commit()
    return hists


CASES = _cases()
SWITCHED = {c.code for c in CASES if c.switch is not None}


@pytest.fixture(scope="module")
def client(_fresh_db_per_file):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def hists(_fresh_db_per_file) -> dict[str, list[Period]]:
    return _seed(CASES)


_NODE = r"""
const api = require(process.argv[1]);
const pairs = JSON.parse(process.argv[2]);
console.log(JSON.stringify(pairs.map(([s, irr]) => api.periodMarks(s, irr).replace(/<[^>]*>/g, ""))));
"""


def _marks(pairs: set[tuple[str | None, bool]]) -> dict[tuple[str | None, bool], str]:
    keys = sorted(pairs, key=repr)
    out = subprocess.run(["node", "-e", _NODE, str(ROOT / "static/js/api.js"), json.dumps(keys)],
                         check=True, capture_output=True, text=True)
    return dict(zip(keys, json.loads(out.stdout)))


def _summary_shown(c, hists: dict[str, list[Period]]) -> list[tuple]:
    shown = []
    for code, hist in hists.items():
        at = {p.disclosed.isoformat(): p for p in hist}
        for cur in hist[-1:] if code in SWITCHED else hist[-4:]:
            d = c.get(f"/api/earnings/detail/{code}",
                      params={"disclosure_no": f"{code}-{cur.end}-{cur.label}"}).json()
            for table, single in (("cumulative", False), ("quarterly", True)):
                for r in d[table]:
                    if r["kind"].startswith("forecast"):
                        assert (r["accounting_standard"], r["irregular"]) == (None, False), (code, r)
                        continue
                    p = at[r["disclosed_date"]]
                    shown.append(((code, cur.label, table, p.label, p.fy_end.isoformat()),
                                  (r["accounting_standard"], r["irregular"]), _expected(hist, p, single)))
    return shown


def _statements_shown(c, hists: dict[str, list[Period]]) -> list[tuple]:
    shown = []
    for code, hist in hists.items():
        at = {p.period_end.isoformat(): p for p in hist if p.xbrl}
        d = c.get(f"/api/stock/{code}/financials", params={"statement": "BS", "periods": 20}).json()
        periods = [q for t in (d, *d["earlier"]) for q in t["periods"]]
        assert sorted(q["period_end"] for q in periods) == sorted(at), code
        shown += [((code, "BS", at[q["period_end"]].label, q["period_end"]),
                   (q["accounting_standard"], q["irregular"]), _expected(hist, at[q["period_end"]], False, False))
                  for q in periods]
    return shown


@pytest.fixture(scope="module")
def shown(client, hists) -> list[tuple]:
    return _summary_shown(client, hists) + _statements_shown(client, hists)


def test_every_period_label_gets_the_standard_and_irregular_marks(shown) -> None:
    marks = _marks({got for _, got, _ in shown})
    bad = [(where, marks[got], want) for where, got, want in shown if marks[got] != want]
    assert bad[:20] == []


def test_the_cases_cover_every_mark_on_both_screens(shown) -> None:
    for screen in ("cumulative", "quarterly", "BS"):
        assert {want for where, _, want in shown if screen in where} >= {"", "I", "S", IRREGULAR, "I変", "S変"}
    assert {want for where, _, want in shown if where[0].startswith("8") and "BS" not in where} == {
        "", "I", FOREIGN_UNKNOWN, IRREGULAR, "I変", FOREIGN_UNKNOWN + IRREGULAR}


def test_a_foreign_company_takes_the_standard_of_its_nearest_xbrl(shown) -> None:
    by_kind = {}
    for case in CASES:
        if case.foreign is not None:
            by_kind.setdefault(case.foreign, set()).update(
                got[0] for where, got, _ in shown if where[0] == case.code and "BS" not in where)
    assert by_kind == {("IFRS", "all"): {"IFRS"}, ("IFRS", "last"): {"IFRS"}, ("JP", "all"): {"JPGAAP"},
                       ("IFRS", "none"): {"FOREIGN"}}


def test_a_reit_with_half_year_periods_has_no_irregular_mark(shown) -> None:
    reit = next(case for case in CASES if case.reit and set(case.years) == {6})
    got = {got for where, got, _ in shown if where[0] == reit.code}
    assert got == {("JPGAAP", False)}


def test_a_change_from_march_to_december_marks_the_next_year() -> None:
    case = next(c for c in CASES if c.years == (12, 9, 12, 12) and c.switch is None)
    hist = _periods(case)
    marked = {(p.fy_end.isoformat(), p.label) for p in hist if _irregular(hist, p, False)}
    assert marked == {("2022-12-31", "1Q"), ("2022-12-31", "2Q"), ("2022-12-31", "FY")}
