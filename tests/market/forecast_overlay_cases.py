from __future__ import annotations

import itertools
import json
from dataclasses import dataclass
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Iterator

from app.market.forecasts import forecast_points, latest_forecast
from app.market.withdrawals import withdrawn_items
from app.models import DIVIDEND_ITEM

PERF = "operating_profit"
DIV = DIVIDEND_ITEM
YEARS = (1, 2)
QUARTERS = (2, 4)
VALUES = ("v1", "v2")
WITHDRAW = "withdraw"
UNTOUCHED = "untouched"
NUMBER = {"v1": 100.0, "v2": 200.0}
QUARTER_FLASH_NUMBER = 7.0
NO_KEY = (0, 0)


@dataclass(frozen=True)
class Disclosure:
    kind: str
    form: str
    year: int
    q: int
    intent: str
    marked: bool
    slot: int

    @property
    def is_report(self) -> bool:
        return self.kind == "report"

    @property
    def key(self) -> tuple[int, int]:
        return self.year, self.q

    @property
    def target(self) -> int:
        return self.year + 1 if self.is_report and self.q == 4 else self.year


@dataclass(frozen=True)
class Allow:
    older_report: bool = True
    blank_correction: bool = True
    correction_after_revision: bool = True
    stale_revision: bool = True
    unmarked_withdrawal: bool = False


@dataclass(frozen=True)
class Expected:
    target: int = 0
    value: str | None = None
    seen: tuple[int, int] = NO_KEY


def disclosure_shapes(item: str, slots: int) -> list[Disclosure]:
    out = []
    for slot in range(1, slots + 1):
        for year, q in itertools.product(YEARS, QUARTERS):
            for intent in (*VALUES, WITHDRAW):
                out.append(Disclosure("report", "original", year, q, intent, False, slot))
            for form in ("restate", "blank"):
                out.append(Disclosure("report", form, year, q, UNTOUCHED, False, slot))
        for kind in ("revision", "flash"):
            for year in YEARS:
                if kind == "flash" and item == PERF:
                    out.append(Disclosure(kind, "-", year, 0, UNTOUCHED, False, slot))
                    continue
                for intent in (*VALUES, WITHDRAW, UNTOUCHED):
                    for marked in (False, True):
                        if not marked or intent == WITHDRAW:
                            out.append(Disclosure(kind, "-", year, 0, intent, marked, slot))
    return out


def spec_intent(state: Expected, d: Disclosure, item: str) -> str:
    if d.is_report:
        return d.intent if d.form == "original" and not d.key < state.seen else UNTOUCHED
    if d.kind == "flash" and item == PERF:
        return UNTOUCHED
    return d.intent


def apply_intent(intent: str, value: str | None) -> str | None:
    if intent in VALUES:
        return intent
    if intent == WITHDRAW:
        return None
    return value


def spec_step(state: Expected, d: Disclosure, item: str) -> Expected:
    intent = spec_intent(state, d, item)
    seen = max(d.key, state.seen) if d.is_report else state.seen
    if d.target > state.target:
        return Expected(d.target, apply_intent(intent, None), seen)
    if d.target == state.target:
        return Expected(d.target, apply_intent(intent, state.value), seen)
    return Expected(state.target, state.value, seen)


def touches(state: Expected, d: Disclosure, item: str) -> bool:
    return spec_intent(state, d, item) != UNTOUCHED


def stale_together(a: Disclosure, b: Disclosure) -> bool:
    return ((a.is_report and not b.is_report and a.target > b.year)
            or (b.is_report and not a.is_report and b.target > a.year))


def can_append(seq: list[Disclosure], states: list[Expected], d: Disclosure, item: str, allow: Allow) -> bool:
    state = states[-1]
    if seq and seq[-1].slot > d.slot:
        return False
    same_slot = [s for s in seq if s.slot == d.slot]
    for s in same_slot:
        if s.is_report and d.is_report:
            return False
        if s.target == d.target and UNTOUCHED not in (s.intent, d.intent) and s.intent != d.intent:
            return False
        if stale_together(s, d) and not allow.stale_revision:
            return False
    if d.is_report:
        if d.key < state.seen and not allow.older_report:
            return False
        originals = [j for j, s in enumerate(seq) if s.is_report and s.form == "original" and s.key == d.key]
        if d.form == "original":
            return not originals
        if d.form == "blank" and not allow.blank_correction:
            return False
        if not originals:
            return False
        j = originals[0]
        if seq[j].slot >= d.slot:
            return False
        touched_since = any(not s.is_report and s.target == d.target and touches(states[k], s, item)
                            for k, s in enumerate(seq) if k > j)
        return allow.correction_after_revision or not touched_since
    if state.target == 0 or d.year > state.target:
        return False
    if d.year < state.target and not allow.stale_revision:
        return False
    if d.intent == WITHDRAW and not d.marked and not allow.unmarked_withdrawal:
        return False
    restated_together = any(s.form == "restate" and s.target == d.target for s in same_slot)
    return allow.correction_after_revision or not (touches(state, d, item) and restated_together)


def sequences(item: str, max_len: int, allow: Allow) -> Iterator[tuple[list[Disclosure], Expected]]:
    shapes = disclosure_shapes(item, max_len)

    def walk(seq: list[Disclosure], states: list[Expected]):
        if seq:
            yield seq, states[-1]
        if len(seq) == max_len:
            return
        for d in shapes:
            if can_append(seq, states, d, item, allow):
                seq.append(d)
                states.append(spec_step(states[-1], d, item))
                yield from walk(seq, states)
                seq.pop()
                states.pop()

    yield from walk([], [Expected()])


def fiscal_year_end(year: int) -> date:
    return date(2024 + year, 3, 31)


def stated_number(seq: list[Disclosure], i: int, item: str) -> float | None:
    d = seq[i]
    if d.form == "restate":
        original = next(s for s in seq if s.is_report and s.form == "original" and s.key == d.key)
        return NUMBER.get(original.intent)
    if d.kind == "flash" and item == PERF:
        return QUARTER_FLASH_NUMBER
    return NUMBER.get(d.intent)


def statement_row(seq: list[Disclosure], i: int, item: str, no: int) -> SimpleNamespace:
    d = seq[i]
    value = stated_number(seq, i, item)
    full_year = d.is_report and d.q == 4
    raw: dict[str, str] = {}
    fy = {"fy_net_sales": None, "fy_operating_profit": None, "fy_ordinary_profit": None,
          "fy_profit": None, "fy_eps": None}
    if d.is_report:
        period = "FY" if full_year else "2Q"
        document = f"{period}FinancialStatements_Consolidated_JP"
    elif d.kind == "flash":
        period, document = "1Q", "EarnForecastRevision"
    else:
        period, document = "FY", "EarnForecastRevision" if item == PERF else "DividendForecastRevision"
    if value is not None:
        if item == DIV:
            raw["NxFDivAnn" if full_year else "FDivAnn"] = str(value)
        elif full_year:
            raw["NxFOP"] = str(value)
        else:
            fy["fy_operating_profit"] = value
    return SimpleNamespace(
        disclosure_no=f"2025{no:04d}",
        code="99990",
        disclosed_date=date(2025, 1, 1) + timedelta(days=d.slot),
        disclosed_time="15:00:00",
        type_of_period=period,
        type_of_document=document,
        fiscal_year_end=fiscal_year_end(d.year),
        withdrawn_forecasts=item if d.marked else None,
        raw_json=json.dumps(raw),
        **fy,
    )


def no_list(s) -> frozenset[str]:
    return withdrawn_items(s, {})


def code_value(seq: list[Disclosure], item: str, numbering: list[int] | None = None) -> float | None:
    order = numbering or list(range(len(seq)))
    rows = [statement_row(seq, i, item, order[i]) for i in range(len(seq))]
    return latest_forecast(forecast_points(rows, no_list), item).value


def same_slot_numberings(seq: list[Disclosure]) -> Iterator[list[int]]:
    groups = [list(g) for _, g in itertools.groupby(range(len(seq)), key=lambda i: seq[i].slot)]
    for perms in itertools.product(*(itertools.permutations(g) for g in groups)):
        numbering = [0] * len(seq)
        for group, perm in zip(groups, perms):
            for position, i in zip(group, perm):
                numbering[i] = position
        yield numbering


def expected_number(state: Expected) -> float | None:
    return None if state.value is None else NUMBER[state.value]


def describe(seq: list[Disclosure]) -> str:
    return " → ".join(f"[{d.slot}] {d.kind}/{d.form} 年度{d.year} q{d.q} {d.intent}{' 印' if d.marked else ''}"
                      for d in seq)


def mismatches(item: str, max_len: int, allow: Allow, limit: int = 5) -> list[str]:
    out = []
    for seq, state in sequences(item, max_len, allow):
        want = expected_number(state)
        got = code_value(seq, item)
        if got != want:
            out.append(f"一致しない: {describe(seq)} / コード {got} / 正解 {want}")
        elif any(seq[i].slot == seq[i + 1].slot for i in range(len(seq) - 1)):
            for numbering in same_slot_numberings(seq):
                if code_value(seq, item, numbering) != got:
                    out.append(f"同じ時刻の並べ方で変わる: {describe(seq)} / 並べ方 {numbering}")
                    break
        if len(out) >= limit:
            break
    return out


def count(item: str, max_len: int, allow: Allow) -> int:
    return sum(1 for _ in sequences(item, max_len, allow))
