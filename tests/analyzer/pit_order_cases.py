from __future__ import annotations

import itertools
import json
import sqlite3
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Iterator

from sqlalchemy import insert

from app.db import engine as stock_engine
from app.models import Statement, XbrlFiling, XbrlFinancial, XbrlStdItem

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "analyzer" / "agent_forecast"))
import pit

MAX_LEN = 2
PERIODS = {
    "A": ("2024-04-01", "2024-06-30", "Q1"),
    "B": ("2024-04-01", "2024-09-30", "Q2"),
    "C": ("2025-04-01", "2025-06-30", "Q1"),
}
ORIGINAL, AMENDMENT, REPORT, REPORT_AMENDMENT, REVISION = "original", "amendment", "report", "report_amendment", "revision"
CLOCKS = (time(15, 0), None)
END_OF_DAY = time(23, 59, 59)
FIRST_DAY = date(2025, 8, 1)
NOTHING_YET = datetime(2025, 7, 31, 12, 0)
ONE_MINUTE = timedelta(minutes=1)
TARGET_TYPE, TARGET_START, TARGET_END = "Q2", date(2025, 4, 1), date(2025, 9, 30)
FORECAST_YEAR_END = date(2026, 3, 31)
ANNOUNCED = datetime(2025, 11, 10, 15, 0)
ANNOUNCED_SALES = 999.0
CREATED = datetime(2026, 1, 1)
MASK = "X"


@dataclass(frozen=True)
class Doc:
    kind: str
    period: str
    clock: time | None
    slot: int

    @property
    def day(self) -> date:
        return FIRST_DAY + timedelta(days=self.slot)

    @property
    def submitted(self) -> datetime:
        return datetime.combine(self.day, self.clock or time())

    @property
    def readable(self) -> datetime:
        return datetime.combine(self.day, self.clock or END_OF_DAY)

    @property
    def tanshin(self) -> bool:
        return self.kind in (ORIGINAL, AMENDMENT)

    @property
    def amendment(self) -> bool:
        return self.kind in (AMENDMENT, REPORT_AMENDMENT)


def doc_id(code: str, i: int) -> str:
    return f"{code}-{i:02d}"


def sales(i: int) -> float:
    return 100.0 + i


def shapes() -> list[Doc]:
    filings = [Doc(k, p, c, 0) for p in PERIODS for k in (ORIGINAL, AMENDMENT, REPORT, REPORT_AMENDMENT) for c in CLOCKS]
    return filings + [Doc(REVISION, "-", c, 0) for c in CLOCKS]


def slot_runs(n: int) -> Iterator[tuple[int, ...]]:
    for steps in itertools.product((0, 1), repeat=n - 1):
        yield tuple(itertools.accumulate(steps, initial=0))


def valid(seq: tuple[Doc, ...]) -> bool:
    for i, d in enumerate(seq):
        originals = [s for s in seq[:i] if s.kind == ORIGINAL and s.period == d.period]
        if d.kind == AMENDMENT and not originals:
            return False
        if d.kind == ORIGINAL and originals:
            return False
    return True


def sequences(max_len: int = MAX_LEN) -> Iterator[tuple[Doc, ...]]:
    for n in range(1, max_len + 1):
        for picked in itertools.product(shapes(), repeat=n):
            for slots in slot_runs(n):
                seq = tuple(Doc(s.kind, s.period, s.clock, slot) for s, slot in zip(picked, slots))
                if valid(seq):
                    yield seq


def version(seq: tuple[Doc, ...], i: int) -> tuple:
    d = seq[i]
    return d.readable, d.tanshin, d.amendment, doc_id(MASK, i)


def as_ofs(seq: tuple[Doc, ...]) -> list[datetime]:
    return sorted({NOTHING_YET, *(t for d in seq for t in (d.readable, d.readable - ONE_MINUTE))})


def readable_by(seq: tuple[Doc, ...], at: datetime) -> frozenset[int]:
    return frozenset(i for i, d in enumerate(seq) if d.readable <= at)


def expected_cumulative(seq: tuple[Doc, ...], at: datetime) -> list[dict]:
    out = []
    for period, (start, end, _) in sorted(PERIODS.items(), key=lambda kv: (kv[1][1], kv[1][0])):
        seen = sorted((i for i in readable_by(seq, at) if seq[i].period == period), key=lambda i: version(seq, i))
        if not seen:
            continue
        out.append({
            "consolidated": False,
            "docs": [{"doc_id": doc_id(MASK, i), "source": "tdnet_pdf" if seq[i].tanshin else "edinet",
                      "submitted_at": f"{seq[i].submitted:%Y-%m-%d %H:%M}", "amendment": seq[i].amendment}
                     for i in seen],
            "period_start": start, "period_end": end, "values": {"net_sales": sales(seen[-1])},
        })
    return out


@dataclass
class Case:
    seq: tuple[Doc, ...]
    orders: dict[tuple[int, ...], str] = field(default_factory=dict)
    cuts: dict[frozenset[int], str] = field(default_factory=dict)


@dataclass
class Rows:
    filings: list[dict] = field(default_factory=list)
    financials: list[dict] = field(default_factory=list)
    statements: list[dict] = field(default_factory=list)
    filing_ids: Iterator[int] = field(default_factory=lambda: itertools.count(1))

    def filing(self, code: str, doc: str, source: str, period_type: str, end: str, at: datetime, amendment: bool,
               start: str, value: float) -> None:
        fid = next(self.filing_ids)
        self.filings.append({
            "id": fid, "code": code, "source": source, "doc_id": doc, "doc_type": "quarterly", "period_type": period_type,
            "fiscal_year_end": date.fromisoformat(end), "submitted_at": at, "is_amendment": amendment,
            "raw_path": f"{source}:{doc}", "parse_status": "parsed", "created_at": CREATED,
        })
        self.financials.append({
            "code": code, "filing_id": fid, "std_item_id": 1, "is_consolidated": False, "period_type": period_type,
            "period_start": date.fromisoformat(start), "period_end": date.fromisoformat(end), "value": value * 1_000_000,
            "unit": "JPY", "value_kind": "actual", "range_side": "point", "target_period": period_type,
            "generated_at": CREATED,
        })

    def add(self, code: str, seq: tuple[Doc, ...], order: tuple[int, ...]) -> None:
        for i in order:
            d = seq[i]
            if d.kind == REVISION:
                self.statements.append({
                    "disclosure_no": f"{code}-{i:02d}", "code": code, "disclosed_date": d.day,
                    "disclosed_time": f"{d.clock:%H:%M:%S}" if d.clock else None, "type_of_period": "FY",
                    "type_of_document": "EarnForecastRevision", "fiscal_year_end": FORECAST_YEAR_END,
                    "f2_net_sales": sales(i) * 1_000_000, "raw_json": "{}", "is_revision": True,
                })
                continue
            start, end, period_type = PERIODS[d.period]
            self.filing(code, doc_id(code, i), "tdnet_pdf" if d.tanshin else "edinet", period_type, end, d.submitted,
                        d.amendment, start, sales(i))
        self.filing(code, f"{code}-ann", "tdnet_pdf", TARGET_TYPE, TARGET_END.isoformat(), ANNOUNCED, False,
                    TARGET_START.isoformat(), ANNOUNCED_SALES)


def codes() -> Iterator[str]:
    for letters in itertools.product("ABCDEFGHJKLMNPQRSTUVWYZ", repeat=4):
        yield "".join(letters) + "0"


def plan(seqs: Iterator[tuple[Doc, ...]]) -> tuple[list[Case], Rows]:
    rows, names, cases = Rows(), codes(), []
    for seq in seqs:
        case = Case(seq)
        for order in itertools.permutations(range(len(seq))):
            case.orders[order] = next(names)
            rows.add(case.orders[order], seq, order)
        everything = frozenset(range(len(seq)))
        for at in as_ofs(seq):
            keep = readable_by(seq, at)
            if keep != everything and keep not in case.cuts:
                case.cuts[keep] = next(names)
                rows.add(case.cuts[keep], seq, tuple(sorted(keep)))
        cases.append(case)
    return cases, rows


def seed(rows: Rows) -> Path:
    with stock_engine.begin() as conn:
        conn.execute(insert(XbrlStdItem).values(id=1, code="net_sales", statement="PL", label_ja="売上高",
                                                display_order=1, sign="natural", is_required=False))
        conn.execute(insert(XbrlFiling), rows.filings)
        conn.execute(insert(XbrlFinancial), rows.financials)
        conn.execute(insert(Statement), rows.statements)
    return Path(stock_engine.url.database)


def outputs(con: sqlite3.Connection, code: str, at: datetime) -> str:
    target = pit.Target(code, TARGET_TYPE, TARGET_END, at)
    cum = pit.cumulative(con, code, at)
    sums = pit.summaries(con, code, at)
    out = {"cumulative": cum, "summaries": sums, "answer": pit.answer(con, target, cum, sums),
           "forecast_revision": pit.forecast_revision(con, target)}
    return json.dumps(out, ensure_ascii=False, sort_keys=True).replace(code, MASK)


def describe(seq: tuple[Doc, ...]) -> str:
    return " → ".join(f"[{d.slot}日目 {f'{d.clock:%H:%M}' if d.clock else '日付だけ'}] {d.kind}{d.period}#{i}"
                      for i, d in enumerate(seq))


@dataclass
class Findings:
    count: Counter = field(default_factory=Counter)
    examples: dict[str, list[str]] = field(default_factory=dict)

    def add(self, prop: str, text: str, limit: int = 3) -> None:
        self.count[prop] += 1
        found = self.examples.setdefault(prop, [])
        if len(found) < limit:
            found.append(text)


CUT = "P1 締切で読めない書類を消すと出力が変わる"
ORDER = "P2 入れた順で出力が変わる"
LATEST = "P2 累計が最後に読めた版でない"


def check(db: Path, cases: list[Case]) -> Findings:
    found = Findings()
    con = pit.connect(db)
    for case in cases:
        seq, (first, *others) = case.seq, list(case.orders.items())
        everything = frozenset(range(len(seq)))
        for at in as_ofs(seq):
            head = f"{describe(seq)} / 締切 {at:%Y-%m-%d %H:%M:%S}"
            got = outputs(con, first[1], at)
            keep = readable_by(seq, at)
            if keep != everything and got != outputs(con, case.cuts[keep], at):
                found.add(CUT, head)
            for order, code in others:
                if got != outputs(con, code, at):
                    found.add(ORDER, f"{head} / 入れた順 {list(order)}")
            cum = json.loads(got)["cumulative"]
            want = expected_cumulative(seq, at)
            if cum != want:
                found.add(LATEST, f"{head} / コード {[c['values'] for c in cum]} / 正解 {[c['values'] for c in want]}")
    con.close()
    return found


def run(max_len: int = MAX_LEN) -> Findings:
    cases, rows = plan(sequences(max_len))
    return check(seed(rows), cases)


def same_time_versions(seq: tuple[Doc, ...]) -> bool:
    return any(a.period == b.period != "-" and a.readable == b.readable for a, b in itertools.combinations(seq, 2))


def date_only_amendment(seq: tuple[Doc, ...]) -> bool:
    return any(a.kind == ORIGINAL and b.kind == AMENDMENT and b.clock is None and a.period == b.period
               and a.day == b.day and a.clock is not None for a, b in itertools.combinations(seq, 2))


def past_period_after_revision(seq: tuple[Doc, ...]) -> bool:
    return any(a.kind == REVISION and b.kind == ORIGINAL and a.readable < b.readable for a, b in itertools.permutations(seq, 2))


def tanshin_against_report_amendment(seq: tuple[Doc, ...]) -> bool:
    return any(a.kind == ORIGINAL and b.kind == REPORT_AMENDMENT and a.period == b.period and a.readable == b.readable
               for a, b in itertools.permutations(seq, 2))


BROKE_BEFORE = (same_time_versions, date_only_amendment, past_period_after_revision, tanshin_against_report_amendment)
