from __future__ import annotations

import json
import subprocess
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import product
from pathlib import Path

import pytest

from app.db import SessionLocal
from app.models import DailyPrice, Statement
from tests.xbrl.test_three_statements import Seeder, x

ROOT = Path(__file__).resolve().parents[2]
M = 1_000_000
FIRST_END = 2021 * 12 + 2
STANDARDS = ("JP", "IFRS", "US")
XBRL_STANDARD = {"JP": "JPGAAP", "IFRS": "IFRS", "US": "USGAAP", "REIT": "JPGAAP"}
FOREIGN_UNKNOWN = "外"
STANDARD_MARK = {"JPGAAP": "", "IFRS": "I", "USGAAP": "S", "FOREIGN": FOREIGN_UNKNOWN}
SCALE = {"JP": 1, "IFRS": 2, "US": 3, "REIT": 1}
FOREIGN_KINDS = (("IFRS", "all"), ("IFRS", "last"), ("JP", "all"), ("IFRS", "none"))
MISDOC_COVERAGE = ("all", "gap", "none")
IRREGULAR = "変"
LABELS = ("1Q", "2Q", "3Q", "FY")
PREV_LABEL = {"1Q": None, "2Q": "1Q", "3Q": "2Q", "FY": "3Q"}
XBRL_PERIOD = {"1Q": "Q1", "2Q": "Q2", "3Q": "Q3", "FY": "FY"}
QUARTER_GAP_DAYS = (60, 120)
SHORT_YEAR_GAP_DAYS = (80, 100)
METRICS = ("net_sales", "operating_profit", "ordinary_profit", "profit", "eps")


@dataclass(frozen=True)
class Period:
    code: str
    year: int
    label: str
    fy_end: date
    start: int
    end: int
    standard: str
    doc: str
    xbrl: bool

    @property
    def no(self) -> str:
        return f"{self.code}-{self.end}-{self.label}"

    @property
    def wrong(self) -> bool:
        return self.doc not in (self.standard, "Foreign")

    @property
    def period_end(self) -> date:
        return _day(self.end)

    @property
    def disclosed(self) -> date:
        return self.period_end + timedelta(days=40)

    @property
    def cum(self) -> float:
        return float(10 * SCALE[self.standard] * (self.end - self.start + 1))


@dataclass(frozen=True)
class Case:
    code: str
    years: tuple[int, ...]
    odd: frozenset[int]
    reit: bool = False
    switch: tuple[str, str, str] | None = None
    foreign: tuple[str, str] | None = None
    base: str = "JP"
    misdoc: tuple[str, str] | None = None
    coverage: str = "all"
    own: bool = False

    @property
    def switch_year(self) -> int:
        return len(self.years) - 2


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
        return case.base
    before, after, at = case.switch
    if year != case.switch_year:
        return before if year < case.switch_year else after
    return after if LABELS.index(label) >= LABELS.index(at) else before


def _periods(case: Case) -> list[Period]:
    out: list[Period] = []
    end = FIRST_END - case.years[0]
    for year, length in enumerate(case.years):
        start, end = end + 1, end + length
        for label, months in _labels(length, case.reit):
            std = _standard(case, year, label)
            wrong = case.misdoc is not None and (year, label) == (case.switch_year, case.misdoc[0])
            coverage = case.foreign[1] if case.foreign else case.coverage
            xbrl = {"all": True, "last": year == len(case.years) - 1, "gap": not wrong, "none": False}[coverage]
            doc = "Foreign" if case.foreign else case.misdoc[1] if wrong else std
            out.append(Period(case.code, year, label, _day(end), start, start + months - 1, std, doc, xbrl))
    return out


def _odd(year: int, length: int, usual: int) -> frozenset[int]:
    return frozenset() if length == usual else frozenset({year})


def _cases() -> list[Case]:
    switches = [None, *[(a, b, at) for a, b in product(STANDARDS, STANDARDS) if a != b for at in LABELS]]
    cases = [Case(f"9{n:03d}0", (12, length, 12, 12), _odd(1, length, 12), switch=sw)
             for n, (length, sw) in enumerate(product(range(1, 13), switches))]
    cases += [Case(f"5{n:03d}0", (12, length, 12, 12), _odd(1, length, 12)) for n, length in enumerate(range(13, 16))]
    cases += [Case(f"7{n:03d}0", (length, 12, 12, 12), _odd(0, length, 12)) for n, length in enumerate(range(1, 12))]
    cases += [Case(f"7{n:03d}0", (12, 12, 12, length), _odd(3, length, 12))
              for n, length in enumerate(range(1, 12), 20)]
    cases += [Case(f"6{n:03d}0", (6, length, 6, 6, 6, 6), _odd(1, length, 6), reit=True)
              for n, length in enumerate(range(1, 7))]
    cases += [Case("60100", (6, 6, 6, 12, 12, 12), frozenset(), reit=True)]
    cases += [Case(f"8{n:03d}0", years, _odd(1, years[1], 12), foreign=kind)
              for n, (years, kind) in enumerate(product(((12, 12, 12, 12), (12, 9, 12, 12)), FOREIGN_KINDS))]
    misdocs = [(base, (label, doc), coverage) for base, doc in product(STANDARDS, STANDARDS) if base != doc
               for label in LABELS for coverage in MISDOC_COVERAGE]
    misdocs += [(base, (label, "Foreign"), "gap") for base in ("JP", "IFRS") for label in LABELS]
    cases += [Case(f"4{n:03d}0", (12, 12, 12, 12), frozenset(), base=base, misdoc=misdoc, coverage=coverage)
              for n, (base, misdoc, coverage) in enumerate(misdocs)]
    cases += [Case(f"4{n:03d}0", (12, 12, 12, 12), frozenset(), base=base, misdoc=(label, doc), own=True)
              for n, ((base, doc), label) in enumerate(product((("JP", "IFRS"), ("IFRS", "JP")), LABELS), 500)]
    return cases


def _seed(cases: list[Case]) -> dict[str, list[Period]]:
    hists = {c.code: _periods(c) for c in cases}
    s = Seeder()
    fid = 50_000
    for code, hist in hists.items():
        s.stock(code, "印")
        own = BY_CODE[code].own
        for p in filter(lambda p: p.xbrl, hist):
            fid += 1
            s.filing(fid, "tdnet", XBRL_PERIOD[p.label], p.period_end.isoformat(),
                     f"{p.disclosed.isoformat()} 15:00:00", code=code, standard=XBRL_STANDARD[p.standard],
                     doc_id=p.no if own else None)
            s.facts(fid, p.period_end.isoformat(), [x("Assets", "i", 10), x("LiabilitiesAndNetAssets", "i", 10)])
            s.facts(fid, p.period_end.isoformat(), [x("NetSales", "d", p.cum)],
                    start=(_day(p.start - 1) + timedelta(days=1)).isoformat())
        for p in filter(lambda p: own and p.wrong, hist):
            fid += 1
            s.filing(fid, "edinet", XBRL_PERIOD[p.label], p.period_end.isoformat(),
                     f"{(p.disclosed + timedelta(days=5)).isoformat()} 15:00:00", code=code,
                     standard=XBRL_STANDARD[p.doc])
    s.close()
    with SessionLocal() as db:
        for code, hist in hists.items():
            for p in hist:
                db.add(Statement(
                    disclosure_no=p.no, code=code, disclosed_date=p.disclosed,
                    disclosed_time="15:00", type_of_period=p.label,
                    type_of_document=f"{p.label}FinancialStatements_Consolidated_{p.doc}",
                    period_start=_day(p.start - 1) + timedelta(days=1), period_end=p.period_end,
                    fiscal_year_start=_day(p.start - 1) + timedelta(days=1), fiscal_year_end=p.fy_end,
                    net_sales=p.cum, operating_profit=p.cum, ordinary_profit=p.cum, profit=p.cum, eps=p.cum,
                    is_revision=False,
                ))
                for day in (p.disclosed, p.disclosed + timedelta(days=1)):
                    db.add(DailyPrice(code=code, date=day, close=100.0, adj_close=100.0, adj_factor=1.0))
        db.commit()
    return hists


CASES = _cases()
BY_CODE = {c.code: c for c in CASES}
SWITCHED = {c.code for c in CASES if c.switch is not None}
MISDOC = {c.code for c in CASES if c.misdoc is not None}


def _xbrl_standard(hist: list[Period], p: Period) -> str:
    return XBRL_STANDARD[p.standard]


def _summary_standard(hist: list[Period], p: Period) -> str:
    if p.xbrl:
        return XBRL_STANDARD[p.standard]
    if p.doc != "Foreign":
        return XBRL_STANDARD[p.doc]
    filed = [q for q in hist if q.xbrl]
    if not filed:
        return "FOREIGN"
    return XBRL_STANDARD[min(filed, key=lambda q: abs((q.period_end - p.period_end).days)).standard]


def _expected(hist: list[Period], p: Period, summary: bool = True) -> str:
    std = (_summary_standard if summary else _xbrl_standard)(hist, p)
    return STANDARD_MARK[std] + (IRREGULAR if p.year in BY_CODE[p.code].odd else "")


def _prev_quarter(hist: list[Period], p: Period) -> Period | None:
    return next((q for q in hist if q.year == p.year and q.label == PREV_LABEL[p.label]), None)


def _last_quarter_before(hist: list[Period], p: Period) -> Period | None:
    q = _prev_quarter(hist, p)
    if q is not None or p.label != "FY":
        return q
    q = max((q for q in hist if q.year == p.year and q.label != "FY"), key=lambda q: q.label, default=None)
    return q if q is not None and SHORT_YEAR_GAP_DAYS[0] <= (p.period_end - q.period_end).days <= SHORT_YEAR_GAP_DAYS[1] else None


def _mixed(hist: list[Period], p: Period | None, standard=_summary_standard) -> bool:
    q = None if p is None else _last_quarter_before(hist, p)
    return q is not None and standard(hist, q) != standard(hist, p)


def _single(hist: list[Period], p: Period) -> float | None:
    if p.label == "1Q":
        return p.cum
    q = _last_quarter_before(hist, p)
    return None if q is None or _mixed(hist, p) else p.cum - q.cum


def _blanked_by_a_believed_document(case: Case) -> set[tuple[str, int, str]]:
    if case.misdoc is None or case.own or case.coverage == "all" or case.misdoc[1] == "Foreign":
        return set()
    at = LABELS.index(case.misdoc[0])
    return {(case.code, case.switch_year, label) for label in LABELS[max(at, 1):at + 2]}


def _year_ago(hist: list[Period], p: Period) -> Period | None:
    return next((q for q in hist if q.year == p.year - 1 and q.label == p.label), None)


def _quarter_before(hist: list[Period], p: Period) -> Period | None:
    if p.label != "1Q":
        return _last_quarter_before(hist, p)
    return next((q for q in hist if q.year == p.year - 1 and q.label == "FY"), None)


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


@pytest.fixture(scope="module")
def details(client, hists) -> dict[tuple[str, str], dict]:
    out = {}
    for code, hist in hists.items():
        for cur in hist[-1:] if code in SWITCHED | MISDOC else hist[-4:]:
            out[(code, cur.label)] = client.get(
                f"/api/earnings/detail/{code}", params={"disclosure_no": f"{code}-{cur.end}-{cur.label}"}).json()
    return out


@pytest.fixture(scope="module")
def statements(client, hists) -> dict[str, tuple[dict[str, Period], list[dict]]]:
    out = {}
    for code, hist in filter(lambda item: not BY_CODE[item[0]].own, hists.items()):
        at = {p.period_end.isoformat(): p for p in hist if p.xbrl}
        d = client.get(f"/api/stock/{code}/financials", params={"statement": "PL", "periods": 20}).json()
        tables = [d, *d["earlier"]]
        assert sorted(q["period_end"] for t in tables for q in t["periods"]) == sorted(at), code
        out[code] = at, tables
    return out


@pytest.fixture(scope="module")
def shown(hists, details, statements) -> list[tuple]:
    out = []
    for (code, label), d in details.items():
        at = {p.disclosed.isoformat(): p for p in hists[code]}
        for table in ("cumulative", "quarterly"):
            for r in d[table]:
                if r["kind"].startswith("forecast"):
                    assert (r["accounting_standard"], r["irregular"]) == (None, False), (code, r)
                    continue
                p = at[r["disclosed_date"]]
                out.append(((code, label, table, p.label, p.fy_end.isoformat()),
                            (r["accounting_standard"], r["irregular"]), _expected(hists[code], p)))
    for code, (at, tables) in statements.items():
        out += [((code, "PL", at[q["period_end"]].label, at[q["period_end"]].fy_end.isoformat()),
                 (q["accounting_standard"], q["irregular"]), _expected(hists[code], at[q["period_end"]], False))
                for t in tables for q in t["periods"]]
    return out


def test_every_period_label_gets_the_standard_and_irregular_marks(shown) -> None:
    marks = _marks({got for _, got, _ in shown})
    bad = [(where, marks[got], want) for where, got, want in shown if marks[got] != want]
    assert bad[:20] == []


def test_the_cases_cover_every_mark_on_both_screens(shown) -> None:
    for screen in ("cumulative", "quarterly", "PL"):
        assert {want for where, _, want in shown if screen in where} >= {"", "I", "S", IRREGULAR, "I変", "S変"}
    assert {want for where, _, want in shown if where[0].startswith("8") and "PL" not in where} == {
        "", "I", FOREIGN_UNKNOWN, IRREGULAR, "I変", FOREIGN_UNKNOWN + IRREGULAR}


def test_a_foreign_company_takes_the_standard_of_its_nearest_xbrl(shown) -> None:
    by_kind = {}
    for case in CASES:
        if case.foreign is not None:
            by_kind.setdefault(case.foreign, set()).update(
                got[0] for where, got, _ in shown if where[0] == case.code and "PL" not in where)
    assert by_kind == {("IFRS", "all"): {"IFRS"}, ("IFRS", "last"): {"IFRS"}, ("JP", "all"): {"JPGAAP"},
                       ("IFRS", "none"): {"FOREIGN"}}


def test_a_reit_keeps_half_year_periods_unmarked_even_after_moving_to_a_year(shown) -> None:
    for code in ("60050", "60100"):
        assert {got for where, got, _ in shown if where[0] == code} == {("JPGAAP", False)}, code


def test_a_change_from_march_to_december_marks_the_short_year_and_not_the_next(shown) -> None:
    case = next(c for c in CASES if c.years == (12, 9, 12, 12) and c.switch is None)
    marked = {(where[-2], where[-1]) for where, got, _ in shown if where[0] == case.code and got[1]}
    assert marked == {(label, "2021-12-31") for label in ("1Q", "2Q", "FY")}


def test_an_irregular_first_year_without_a_prior_year_row_is_marked(shown) -> None:
    case = next(c for c in CASES if c.years == (9, 12, 12, 12))
    assert {where[-1] for where, got, _ in shown if where[0] == case.code and got[1]} == {"2021-03-31"}


def test_a_switch_quarter_shows_no_three_month_value_on_the_summary(hists, details) -> None:
    bad, blanked = [], set()
    for (code, label), d in details.items():
        hist = hists[code]
        at = {p.disclosed.isoformat(): p for p in hist}
        for r in d["quarterly"]:
            p = at[r["disclosed_date"]]
            got, want = r["values"]["operating_profit"], _single(hist, p)
            if got != want:
                bad.append((code, label, p.year, p.label, got, want))
            if want is None and p.label != "1Q":
                blanked.add((code, p.year, p.label))
            depends = _mixed(hist, p) or _mixed(hist, _year_ago(hist, p))
            if depends and r["growth"] and any(r["growth"][k]["state"] != "na" for k in METRICS):
                bad.append((code, label, p.year, p.label, "yoy", r["growth"]))
    assert bad[:20] == []
    switched = {(c.code, c.switch_year, c.switch[2]) for c in CASES if c.switch and c.switch[2] != "1Q"}
    assert blanked == switched.union(*map(_blanked_by_a_believed_document, CASES))


def test_a_switch_quarter_and_the_quarter_after_it_show_no_qoq_on_the_list(client, hists) -> None:
    days = sorted({p.disclosed for code in SWITCHED | MISDOC for p in hists[code] if p.year >= BY_CODE[code].switch_year})
    bad, checked = [], 0
    for day in days:
        rows = client.get("/api/earnings", params={"date": day.isoformat(), "today": day.isoformat()}).json()
        for r in rows.get("actuals") or []:
            if r["code"] not in SWITCHED | MISDOC:
                continue
            hist = hists[r["code"]]
            p = next(q for q in hist if q.disclosed == day)
            checked += 1
            single = (r["single"] or {}).get("operating_profit")
            if single != _single(hist, p):
                bad.append((r["code"], p.year, p.label, single, _single(hist, p)))
            depends = _mixed(hist, p) or _mixed(hist, _quarter_before(hist, p))
            if depends and r["qoq"] and any(r["qoq"][k]["state"] != "na" for k in METRICS):
                bad.append((r["code"], p.year, p.label, "qoq", r["qoq"]))
    assert checked > 1000
    assert bad[:20] == []


def test_a_switch_quarter_shows_no_three_month_value_on_the_statements(hists, statements) -> None:
    bad = []
    for code, (at, tables) in statements.items():
        hist = hists[code]
        for t in filter(lambda t: t["periods"], tables):
            sales = next(r for r in t["rows"] if r["key"] == "net_sales")
            for q, cell in zip(t["periods"], sales["cells"]):
                p = at[q["period_end"]]
                prev = _last_quarter_before(hist, p)
                near = prev is not None and prev.xbrl and (
                    QUARTER_GAP_DAYS[0] <= (p.period_end - prev.period_end).days <= QUARTER_GAP_DAYS[1])
                mixed = near and _mixed(hist, p, _xbrl_standard)
                if p.label == "1Q":
                    want = p.cum * M
                else:
                    want = (p.cum - prev.cum) * M if near and not mixed else None
                if (cell["quarter"], q["mixed_quarter"]) != (want, mixed):
                    bad.append((code, p.year, p.label, cell["quarter"], want, q["mixed_quarter"]))
    assert bad[:20] == []


def test_the_chart_quarter_operating_profit_skips_only_a_quarter_whose_standard_changed(client, hists) -> None:
    bad, checked = [], 0
    for code in sorted(SWITCHED | MISDOC):
        fund = client.get(f"/api/chart/{code}").json()["fund"]
        steps = list(zip(fund["t"], fund["op_q"]))
        for p in hists[code]:
            day = (p.disclosed + timedelta(days=1)).isoformat()
            got = [q for t, q in steps if t <= day][-1]
            checked += 1
            if got != _single(hists[code], p):
                bad.append((code, p.year, p.label, got, _single(hists[code], p)))
    assert checked > 1000
    assert bad[:20] == []

