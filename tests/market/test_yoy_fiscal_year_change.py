from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import product

from app.config import EARNINGS_PARAMS as EP
from app.market.analytics import cumulative_rows, quarter_summary, quarterly_rows
from app.models import Statement

TOL = EP["fy_match_tol_days"]
LENGTHS = range(1, 13)
CLOSING_DAYS = (31, 20)
FIRST_END = (2021 * 12 + 2, 31)


@dataclass(frozen=True)
class Period:
    label: str
    fy_end: date
    start_month: int
    end_month: int
    single_start_month: int | None
    cum: float
    single: float | None
    statement: Statement


def _day(month: int, closing: int) -> date:
    y, m = divmod(month, 12)
    return date(y, m + 1, min(closing, monthrange(y, m + 1)[1]))


def _labels(length: int) -> list[tuple[str, int]]:
    quarters = [(f"{n}Q", 3 * n) for n in (1, 2, 3) if 3 * n < length]
    return [*quarters, ("FY", length)]


def _history(years: tuple[tuple[int, int], ...]) -> list[Period]:
    out: list[Period] = []
    end_month, closing = FIRST_END
    prev_end = _day(end_month, closing)
    for i, (length, closing) in enumerate(((12, 31), *years)):
        start_month, start = end_month + 1, prev_end + timedelta(days=1)
        end_month = start_month + length - 1
        fy_end = _day(end_month, closing)
        rate = 10 + 7 * i
        done: dict[str, int] = {}
        for label, months in _labels(length):
            q_end = _day(start_month + months - 1, closing)
            cum = float(rate * months)
            prev_label = {"1Q": None, "2Q": "1Q", "3Q": "2Q", "FY": "3Q"}[label]
            if label == "FY" and "3Q" not in done:
                prev_label = next((q for q in ("2Q", "1Q") if q in done and months - done[q] == 3), "3Q")
            if prev_label is None:
                single_start, single = start_month, cum
            elif prev_label in done:
                single_start, single = start_month + done[prev_label], cum - rate * done[prev_label]
            else:
                single_start, single = None, None
            done[label] = months
            st = Statement(
                disclosure_no=f"{i}-{label}", code="99990", disclosed_date=q_end + timedelta(days=40),
                disclosed_time="15:00", type_of_period=label,
                type_of_document="FYFinancialStatements_Consolidated_JP" if label == "FY"
                else f"{label}FinancialStatements_Consolidated_JP",
                period_start=start, period_end=q_end, fiscal_year_start=start, fiscal_year_end=fy_end,
                net_sales=cum, operating_profit=cum, ordinary_profit=cum, profit=cum, eps=cum,
                is_revision=False,
            )
            out.append(Period(label, fy_end, start_month, start_month + months - 1,
                              single_start, cum, single, st))
        prev_end = fy_end
    return out


def _pct(cur: float | None, prev: float | None) -> float | None:
    if cur is None or prev is None:
        return None
    return round((cur / prev - 1) * 100, 1)


def _ok(hist: list[Period], p: Period, got: float | None, single: bool) -> bool:
    if single and p.single_start_month is None:
        return got is None
    span = (p.single_start_month, p.end_month) if single else (p.start_month, p.end_month)
    same = [q for q in hist if q.label == p.label
            and ((q.single_start_month, q.end_month) if single else (q.start_month, q.end_month))
            == (span[0] - 12, span[1] - 12)]
    if got is None:
        return not same
    return got in {_pct(p.single if single else p.cum, q.single if single else q.cum) for q in same}


def _growth(g: dict | None) -> float | None:
    return None if g is None else g["net_sales"]["pct"]


def _mismatches(years: tuple[tuple[int, int], ...]) -> list[tuple]:
    hist = _history(years)
    stmts = [p.statement for p in hist]
    by_disclosed = {p.statement.disclosed_date: p for p in hist}
    by_key = {(p.fy_end, p.label): p for p in hist}
    bad = []
    for p in hist[-4:]:
        s = p.statement
        got = quarter_summary(None, s, stmts)
        checks = [("yoy", p, _growth(got["yoy"]), False), ("yoy_single", p, _growth(got["yoy_single"]), True)]
        checks += [("cumulative", by_key[(date.fromisoformat(r["fiscal_year_end"]), r["period"])], _growth(r["growth"]), False)
                   for r in cumulative_rows(stmts, s, EP["cum_history_years"], TOL)
                   if r["kind"] in ("actual", "actual_current")]
        bad += [(years, s.disclosure_no, name, q.statement.disclosure_no, value)
                for name, q, value, single in checks if not _ok(hist, q, value, single)]
    bad += [(years, "quarterly", by_disclosed[date.fromisoformat(r["disclosed_date"])].statement.disclosure_no,
             _growth(r["growth"]))
            for r in quarterly_rows(stmts, stmts[-1], EP["single_history_quarters"], TOL)
            if not _ok(hist, by_disclosed[date.fromisoformat(r["disclosed_date"])], _growth(r["growth"]), True)]
    return bad


def _all_years():
    year = list(product(LENGTHS, CLOSING_DAYS))
    return product(product(LENGTHS, CLOSING_DAYS[:1]), year, year)


def test_yoy_compares_only_the_same_span_a_year_earlier() -> None:
    assert [m for years in _all_years() for m in _mismatches(years)][:20] == []


def test_a_change_from_march_to_december_hides_the_yoy_of_the_next_year() -> None:
    hist = _history(((9, 31), (12, 31)))
    stmts = [p.statement for p in hist]
    q1 = next(p.statement for p in hist if p.statement.disclosure_no == "2-1Q")
    got = quarter_summary(None, q1, stmts)
    assert (q1.period_start, q1.period_end) == (date(2023, 1, 1), date(2023, 3, 31))
    assert got["yoy"] is None and got["yoy_single"] is None
    fy = next(p.statement for p in hist if p.statement.disclosure_no == "2-FY")
    assert quarter_summary(None, fy, stmts)["yoy"] is None


def test_a_shortened_year_is_compared_with_the_same_months_a_year_earlier() -> None:
    hist = _history(((12, 31), (9, 31)))
    stmts = [p.statement for p in hist]
    q1 = next(p.statement for p in hist if p.statement.disclosure_no == "2-1Q")
    got = quarter_summary(None, q1, stmts)
    assert (q1.period_start, q1.fiscal_year_end) == (date(2023, 4, 1), date(2023, 12, 31))
    assert _growth(got["yoy"]) == _growth(got["yoy_single"]) == _pct(24 * 3, 17 * 3)


def test_first_quarter_of_a_shortened_year_follows_the_full_year_before_it() -> None:
    hist = _history(((12, 31), (9, 31)))
    stmts = [p.statement for p in hist]
    q1 = next(p for p in hist if p.statement.disclosure_no == "2-1Q")
    q4 = next(p for p in hist if p.statement.disclosure_no == "1-FY")
    assert q1.statement.period_start == q4.statement.period_end + timedelta(days=1)
    assert _growth(quarter_summary(None, q1.statement, stmts)["qoq"]) == _pct(q1.single, q4.single)


def test_quarter_after_a_change_decided_mid_year_subtracts_the_quarter_before() -> None:
    hist = _history(((12, 31), (12, 31)))
    stmts = [p.statement for p in hist]
    q1, q2 = (next(p for p in hist if p.statement.disclosure_no == no) for no in ("2-1Q", "2-2Q"))
    q2.statement.fiscal_year_end = date(2023, 12, 31)
    got = quarter_summary(None, q2.statement, stmts)
    assert got["single"]["net_sales"] == q2.cum - q1.cum == q2.single
    assert _growth(got["qoq"]) == _pct(q2.single, q1.single)


def test_a_lengthened_year_does_not_show_half_a_year_as_one_quarter() -> None:
    hist = _history(((12, 31), (12, 31)))
    stmts = [p.statement for p in hist]
    fy = next(p.statement for p in hist if p.statement.disclosure_no == "2-FY")
    fy.period_end = fy.fiscal_year_end = date(2024, 6, 30)
    assert quarter_summary(None, fy, stmts)["single"] is None


def test_a_twelve_month_fourth_quarter_report_is_compared_with_the_full_year_before() -> None:
    hist = _history(((12, 31), (12, 31)))
    stmts = [p.statement for p in hist]
    q4 = next(p for p in hist if p.statement.disclosure_no == "2-FY")
    before = next(p for p in hist if p.statement.disclosure_no == "1-FY")
    q4.statement.type_of_period, q4.statement.fiscal_year_end = "4Q", date(2024, 6, 30)
    assert _growth(quarter_summary(None, q4.statement, stmts)["yoy"]) == _pct(q4.cum, before.cum)


def test_a_regular_year_keeps_its_yoy() -> None:
    hist = _history(((12, 31), (12, 31)))
    stmts = [p.statement for p in hist]
    q1 = next(p.statement for p in hist if p.statement.disclosure_no == "2-1Q")
    got = quarter_summary(None, q1, stmts)
    assert _growth(got["yoy"]) == _pct(24 * 3, 17 * 3)
    assert _growth(got["yoy_single"]) == _pct(24 * 3, 17 * 3)


def test_a_quarter_row_of_a_short_year_is_labelled_by_its_own_quarter_end() -> None:
    from app.market.analytics import period_label

    hist = _history(((6, 31), (12, 31)))
    stmts = [p.statement for p in hist]
    by_label = {period_label(s.fiscal_year_end, s.type_of_period, True): s for s in stmts}
    rows = quarterly_rows(stmts, stmts[-1], 12, TOL)
    assert rows
    for r in rows:
        end = by_label[r["label"]].period_end
        assert r["range"] == f"{end.year % 100:02d}.{end.month:02d}", r
    short_q1 = next(s for s in stmts if s.disclosure_no == "1-1Q")
    assert next(r["range"] for r in rows if r["label"] == period_label(short_q1.fiscal_year_end, "1Q", True)) == \
        f"{short_q1.period_end.year % 100:02d}.{short_q1.period_end.month:02d}"


def test_quarter_rows_keep_going_back_across_a_changed_year_end() -> None:
    from app.market.analytics import period_label

    hist = _history(((6, 31), (12, 31)))
    stmts = [p.statement for p in hist]
    rows = quarterly_rows(stmts, stmts[-1], 12, TOL)
    want = [period_label(s.fiscal_year_end, s.type_of_period, True) for s in stmts]
    assert [r["label"] for r in rows] == want[-len(rows):]
    assert len(rows) == len(stmts)


def test_the_first_consolidated_quarter_shows_consolidated_minus_non_consolidated() -> None:
    hist = _history(((12, 31),))
    stmts = [p.statement for p in hist]
    for s in stmts[:7]:
        s.type_of_document = s.type_of_document.replace("_Consolidated_", "_NonConsolidated_")
    rows = quarterly_rows(stmts, stmts[-1], 12, TOL)
    assert [r["consolidated"] for r in rows] == [False] * 7 + [True]
    assert rows[-1]["values"]["net_sales"] == stmts[7].net_sales - stmts[6].net_sales
