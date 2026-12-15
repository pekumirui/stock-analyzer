from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace
from typing import Iterator

from app.market.analytics import find_statement
from app.xbrl import three_statements as fst
from app.xbrl.gross_profit import _pick

ITEMS = ("a", "b")
FULL = frozenset(ITEMS)
PARTS = (frozenset({"a"}), frozenset({"b"}))
VALUES = ("v1", "v2")
FULL_ROWS, BIG_ROWS, SMALL_ROWS = 10, 8, 2
NUMBER = {"v1": 1_000_000_000.0, "v2": 2_000_000_000.0}
XBRL_KEY = {"a": "NetSales", "b": "OperatingIncome"}
PLAIN_LABELS = {"a": "項目甲", "b": "項目乙"}
STANDARD_LABELS = {"a": "売上高", "b": "営業利益"}
ROW_KEY = {"a": "net_sales", "b": "operating_profit"}
SOURCE = {"edinet": "edinet", "tdnet": "tdnet", "pdf": "tdnet_pdf", "tanshin": "tdnet"}
PERIOD_END = date(2025, 3, 31)


@dataclass(frozen=True)
class Doc:
    src: str
    has: frozenset[str]
    rows: int
    val: str | None
    slot: int


@dataclass(frozen=True)
class Allow:
    partial_xbrl: bool = False
    pdf_after_xbrl: bool = False
    big_partial_pdf: bool = False
    orphan_partial: bool = False
    partial_row: bool = False
    same_day: bool = False


def shapes(view: str, slots: int) -> list[Doc]:
    if view == "three":
        out = [Doc(src, FULL, FULL_ROWS, v, 0) for src in ("edinet", "tdnet", "pdf") for v in VALUES]
        out += [Doc(src, part, SMALL_ROWS, v, 0) for src in ("edinet", "tdnet") for part in PARTS for v in VALUES]
        out += [Doc("pdf", part, rows, v, 0) for part in PARTS for rows in (BIG_ROWS, SMALL_ROWS) for v in VALUES]
        return out
    days = range(1, slots + 1)
    if view == "row":
        return [Doc("row", has, 0, v, d) for d in days for has in (FULL, *PARTS) for v in VALUES]
    return ([Doc("tanshin", frozenset({"a"}), 0, v, d) for d in days for v in VALUES]
            + [Doc("tanshin", frozenset(), 0, None, d) for d in days]
            + [Doc("edinet", frozenset({"a"}), 0, v, d) for d in days for v in VALUES])


def lineage(seq: list[Doc], d: Doc) -> list[Doc]:
    return [s for s in seq if (s.src == "edinet") == (d.src == "edinet")]


def can_append(view: str, seq: list[Doc], d: Doc, allow: Allow) -> bool:
    if view == "three":
        if d.src != "pdf" and d.has != FULL and not allow.partial_xbrl:
            return False
        if d.src == "pdf" and any(s.src == "tdnet" for s in seq) and not allow.pdf_after_xbrl:
            return False
        if d.rows == BIG_ROWS and not allow.big_partial_pdf:
            return False
        orphan = d.has != FULL and not any(s.has == FULL for s in lineage(seq, d))
        return allow.orphan_partial or not orphan
    if seq and seq[-1].slot > d.slot:
        return False
    if any(s.slot == d.slot and s.src == d.src for s in seq) and not allow.same_day:
        return False
    return not (d.src == "row" and d.has != FULL and not allow.partial_row)


def sequences(view: str, max_len: int, allow: Allow) -> Iterator[list[Doc]]:
    docs = shapes(view, max_len)

    def walk(seq: list[Doc]):
        if seq:
            yield seq
        if len(seq) == max_len:
            return
        for d in docs:
            if can_append(view, seq, d, allow):
                seq.append(d)
                yield from walk(seq)
                seq.pop()

    yield from walk([])


def last_stated(docs: list[Doc], k: str) -> str | None:
    stating = [d for d in docs if k in d.has]
    return stating[-1].val if stating else None


def three_spec(seq: list[Doc], k: str) -> str | None:
    annual = last_stated([d for d in seq if d.src == "edinet"], k)
    return annual if annual is not None else last_stated([d for d in seq if d.src in ("tdnet", "pdf")], k)


def row_fold(seq: list[Doc]) -> dict[str, str | None]:
    state: dict[str, str | None] = {k: None for k in ITEMS}
    for d in seq:
        same = all(state[j] in (None, d.val) for j in d.has)
        state = {k: d.val if k in d.has else state[k] if same else None for k in ITEMS}
    return state


def gross_spec(seq: list[Doc], i: int) -> str | None:
    stated = last_stated([d for d in seq[: i + 1] if d.src == "tanshin"], "a")
    if stated is not None:
        return stated
    annual = [d for d in seq if d.src == "edinet"]
    return annual[0].val if annual else None


def _filing(i: int, d: Doc, labels: dict[str, str]) -> fst.Filing:
    f = fst.Filing(id=i + 1, doc_id=f"D{i}", source=SOURCE[d.src], period_type="FY", period_end=PERIOD_END,
                   submitted=f"2025-05-{10 + i:02d}", standard="JPGAAP")
    value = NUMBER[d.val]
    if d.src == "pdf":
        facts = [fst.Fact(id=100 * i + n, key=f"pdf:{labels[k]}", local=labels[k], label="", instant=False,
                          unit="JPY", value=value) for n, k in enumerate(sorted(d.has))]
        facts += [fst.Fact(id=100 * i + 50 + n, key=f"pdf:その他{n}", local=f"その他{n}", label="", instant=False,
                           unit="JPY", value=float(n + 1)) for n in range(d.rows - len(d.has))]
    else:
        facts = [fst.Fact(id=100 * i + n, key=XBRL_KEY[k], local=XBRL_KEY[k], label="", instant=False,
                          unit="JPY", value=value) for n, k in enumerate(sorted(d.has))]
    f.by_statement = {"PL": facts}
    f.seq = list(facts)
    return f


def three_code(seq: list[Doc], labels: dict[str, str] = PLAIN_LABELS) -> dict[str, float | None]:
    columns = fst.build_columns([_filing(i, d, labels) for i, d in enumerate(seq)], [], "PL")
    values = columns[0].values if columns else {}
    return {k: values.get(XBRL_KEY[k], values.get(f"pdf:{labels[k]}")) for k in ITEMS}


def _day(slot: int) -> date:
    return date(2025, 5, 1) + timedelta(days=slot)


def _no(i: int) -> str:
    return f"2025050100{i:04d}"


def row_code(seq: list[Doc]) -> dict[str, float | None]:
    rows = []
    for i, d in enumerate(seq):
        metrics = {k: None for k in ("net_sales", "gross_profit", "operating_profit", "ordinary_profit", "profit",
                                     "eps")}
        metrics.update({ROW_KEY[k]: NUMBER[d.val] for k in d.has})
        rows.append(SimpleNamespace(disclosure_no=_no(i), disclosed_date=_day(d.slot), disclosed_time="15:00:00",
                                    fiscal_year_end=PERIOD_END, type_of_period="FY",
                                    type_of_document="FYFinancialStatements_Consolidated_JP", is_revision=False,
                                    **metrics))
    best = find_statement(rows, PERIOD_END, "FY", 0)
    return {k: None if best is None else getattr(best, ROW_KEY[k]) for k in ITEMS}


def gross_code(seq: list[Doc], i: int) -> float | None:
    cands = [SimpleNamespace(source=SOURCE[d.src], disclosure_no=_no(j), value=NUMBER[d.val],
                             submitted_at=datetime.combine(_day(d.slot), time(15)) + timedelta(minutes=j))
             for j, d in enumerate(seq) if "a" in d.has]
    picked = _pick(cands, SimpleNamespace(disclosure_no=_no(i), disclosed_date=_day(seq[i].slot)))
    return None if picked is None else picked.value


def number(v: str | None) -> float | None:
    return None if v is None else NUMBER[v]


def describe(seq: list[Doc]) -> str:
    return " → ".join(f"{d.src}{'[' + str(d.slot) + ']' if d.slot else ''} {''.join(sorted(d.has)) or '-'}"
                      f"{'/' + str(d.rows) if d.rows else ''} {d.val or ''}" for d in seq)


def mismatches(view: str, max_len: int, allow: Allow, limit: int = 5) -> list[str]:
    out = []
    for seq in sequences(view, max_len, allow):
        if view == "three":
            got, want = three_code(seq), {k: number(three_spec(seq, k)) for k in ITEMS}
        elif view == "row":
            got, want = row_code(seq), {k: number(v) for k, v in row_fold(seq).items()}
        else:
            idx = [i for i, d in enumerate(seq) if d.src == "tanshin"]
            got = {i: gross_code(seq, i) for i in idx}
            want = {i: number(gross_spec(seq, i)) for i in idx}
        if got != want:
            out.append(f"一致しない: {describe(seq)} / コード {got} / 正解 {want}")
            if len(out) >= limit:
                break
    return out


def count(view: str, max_len: int, allow: Allow) -> int:
    return sum(1 for _ in sequences(view, max_len, allow))
