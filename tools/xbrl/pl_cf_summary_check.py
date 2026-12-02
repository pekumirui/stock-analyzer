#!/usr/bin/env python3
from __future__ import annotations

import argparse
import contextlib
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence, TextIO

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.db import sqlite_readonly_engine
from app.xbrl import three_statements as fst
from app.xbrl.fs_chart import element_priorities
from app.xbrl.fs_summary import LAYOUTS, PICK, items

STATEMENTS = ("PL", "CF")
BASES = (("auto", None), ("separate", False))
ELEMENT_COLUMNS = ("statement", "key", "label", "codes", "periods", "item", "std_item")
GAP_COLUMNS = (
    "code", "basis", "statement", "which", "kind", "period_end", "period_type", "source", "row", "unlisted",
)
JQ_COLUMNS = ("code", "statement", "period_end", "period_type", "source", "row", "ours", "jquants", "diff")
JQ_FIELDS = {
    "net_sales": "Sales", "operating_income": "OP", "ordinary_income": "OdP", "net_income": "NP", "eps": "EPS",
    "operating_cf": "CFO", "investing_cf": "CFI", "financing_cf": "CFF", "cash_end": "CashEq",
}
JQ_TOLERANCE = 1e6
EPS_TOLERANCE = 0.006


def _standard(key: str) -> bool:
    return not key.startswith(("ext:", "pdf:"))


def listed(statement: str) -> dict[str, str]:
    return {e.key: code for code, elements in items(statement).items() for e in elements}


def std_items() -> dict[str, str]:
    return {key: std for std, keys in element_priorities().items() for key in keys}


def _views(table: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [table, *(table.get("earlier") or [])]


def element_views(found: fst.StatementRuns) -> list[dict[str, Any]]:
    return [
        {"rows": [
            {"key": key, "label": found.labels.get(key, key), "cells": [c.values.get(key) for c in visible]}
            for key in dict.fromkeys(k for c in visible for k in c.values)
        ]}
        for _, visible in reversed(found.runs)
    ]


def gaps(code: str, basis: str, statement: str, summary: Mapping[str, Any], full: Sequence[Mapping[str, Any]],
         known: Mapping[str, str]) -> Iterable[dict[str, Any]]:
    for which, (view, whole) in enumerate(zip(_views(summary), full)):
        kind = view.get("summary")
        if not kind:
            continue
        rows = {r["key"]: r for r in view.get("rows") or []}
        for n, period in enumerate(view.get("periods") or []):
            unlisted = [
                f"{r['key']}={r['label']}" for r in whole.get("rows") or []
                if r["cells"][n] is not None and not r["key"].startswith("pdf:") and r["key"] not in known
            ]
            for line in LAYOUTS[statement][kind]:
                if line.kind != PICK:
                    continue
                row = rows.get(line.code)
                if row is not None and row["cells"][n] is not None:
                    continue
                yield {
                    "code": code, "basis": basis, "statement": statement, "which": which, "kind": kind,
                    "period_end": period["period_end"], "period_type": period["period_type"], "source": period["source"],
                    "row": line.code, "unlisted": " | ".join(unlisted),
                }


def _num(body: Mapping[str, Any], key: str) -> float | None:
    raw = str(body.get(key) or "").strip()
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


def jquants(db: Session, code: str) -> dict[str, dict[str, float | None]]:
    out: dict[str, tuple[str, dict[str, float | None]]] = {}
    for end, disclosed, raw in db.execute(text(
        "SELECT period_end, disclosed_date, raw_json FROM statements WHERE code = :c AND raw_json IS NOT NULL"
    ), {"c": code}):
        try:
            body = json.loads(raw)
        except (TypeError, ValueError):
            continue
        doc = str(body.get("DocType") or "")
        if not end or "FinancialStatements" not in doc or "NonConsolidated" in doc:
            continue
        key = str(end)[:10]
        if key not in out or str(disclosed) >= out[key][0]:
            out[key] = (str(disclosed), {row: _num(body, field) for row, field in JQ_FIELDS.items()})
    return {k: v for k, (_, v) in out.items()}


def jq_rows(db: Session, code: str, statement: str, table: Mapping[str, Any]) -> Iterable[dict[str, Any]]:
    theirs = jquants(db, code)
    for view in _views(table):
        if view.get("consolidated") is not True:
            continue
        rows = {r["key"]: r for r in view.get("rows") or []}
        for n, period in enumerate(view.get("periods") or []):
            jq = theirs.get(period["period_end"])
            if jq is None:
                continue
            for key, row in rows.items():
                cell, want = row["cells"][n], jq.get(key)
                if key not in JQ_FIELDS or cell is None or want is None:
                    continue
                ours = float(cell["value"])
                yield {
                    "code": code, "statement": statement, "period_end": period["period_end"],
                    "period_type": period["period_type"], "source": period["source"], "row": key, "ours": ours,
                    "jquants": want, "diff": ours - want,
                }


def _off(row: Mapping[str, Any]) -> bool:
    return abs(row["diff"]) > (EPS_TOLERANCE if row["row"] == "eps" else JQ_TOLERANCE)


def _codes(session) -> list[str]:
    db = session()
    try:
        return [row[0] for row in db.execute(text(
            "SELECT DISTINCT code FROM xbrl_filings WHERE parse_status = 'parsed' "
            "AND source IN ('edinet', 'tdnet', 'tdnet_pdf') "
            "AND doc_type IN ('annual', 'semiannual', 'quarterly') "
            "AND fiscal_year_end IS NOT NULL ORDER BY code"
        ))]
    finally:
        db.close()


def _writer(stack: contextlib.ExitStack, path: str | None, columns: tuple[str, ...]) -> csv.DictWriter | None:
    if not path:
        return None
    fh: TextIO = stack.enter_context(open(path, "w", encoding="utf-8", newline=""))  # noqa: SIM115
    out = csv.DictWriter(fh, fieldnames=columns, delimiter="\t", extrasaction="ignore")
    out.writeheader()
    return out


def _count_elements(seen: dict[tuple[str, str], dict[str, Any]], code: str, statement: str,
                    full: Sequence[Mapping[str, Any]]) -> None:
    for view in full:
        for row in view.get("rows") or []:
            if not _standard(row["key"]):
                continue
            filled = sum(1 for c in row["cells"] if c is not None)
            if not filled:
                continue
            got = seen.setdefault((statement, row["key"]), {"labels": Counter(), "codes": set(), "periods": 0})
            got["labels"][row["label"]] += filled
            got["codes"].add(code)
            got["periods"] += filled


def _elements(out: csv.DictWriter, seen: Mapping[tuple[str, str], Mapping[str, Any]]) -> None:
    known = {s: listed(s) for s in STATEMENTS}
    std = std_items()
    for (statement, key), got in sorted(seen.items(), key=lambda kv: (kv[0][0], -len(kv[1]["codes"]), kv[0][1])):
        out.writerow({
            "statement": statement, "key": key, "label": got["labels"].most_common(1)[0][0],
            "codes": len(got["codes"]), "periods": got["periods"], "item": known[statement].get(key, ""),
            "std_item": std.get(key, ""),
        })


def scan(args: argparse.Namespace) -> int:
    engine = sqlite_readonly_engine(args.db)
    session = sessionmaker(bind=engine, autoflush=False, future=True)
    targets = args.codes or _codes(session)
    known = {s: listed(s) for s in STATEMENTS}
    stat: Counter = Counter()
    empty: Counter = Counter()
    empty_codes: dict[tuple[str, str, str, str], set[str]] = defaultdict(set)
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    with contextlib.ExitStack() as stack:
        gap_out = _writer(stack, args.gaps, GAP_COLUMNS)
        jq_out = _writer(stack, args.jquants, JQ_COLUMNS)
        element_out = _writer(stack, args.elements, ELEMENT_COLUMNS)
        for n, code in enumerate(targets, 1):
            if n % 200 == 0:
                print(f"{n}/{len(targets)} {dict(stat)}", file=sys.stderr, flush=True)
            db = session()
            try:
                for statement in args.statements:
                    for basis, consolidated in BASES:
                        kw = {"statement": statement, "periods": args.periods, "consolidated": consolidated}
                        summary = fst.financial_table(db, code, **kw)
                        full = element_views(fst.statement_runs(db, code, **kw))
                        for view in _views(summary):
                            if view.get("summary"):
                                stat[f"{statement}_{basis}_{view['summary']}_periods"] += len(view.get("periods") or [])
                        for gap in gaps(code, basis, statement, summary, full, known[statement]):
                            where = (statement, gap["kind"], gap["row"], basis)
                            empty[where] += 1
                            empty_codes[where].add(code)
                            if gap_out is not None:
                                gap_out.writerow(gap)
                        if basis == "auto":
                            _count_elements(seen, code, statement, full)
                            for row in jq_rows(db, code, statement, summary):
                                stat[f"jq_{statement}_checked"] += 1
                                if _off(row):
                                    stat[f"jq_{statement}_off"] += 1
                                    if jq_out is not None:
                                        jq_out.writerow(row)
            except Exception as exc:
                stat["errors"] += 1
                print(f"error {code} {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            finally:
                db.close()
        if element_out is not None:
            _elements(element_out, seen)
    engine.dispose()
    for key in sorted(stat):
        print(f"stat\t{key}\t{stat[key]}")
    for where in sorted(empty):
        print("empty\t" + "\t".join(where) + f"\tperiods={empty[where]}\tcodes={len(empty_codes[where])}")
    return 1 if stat["errors"] else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--statements", nargs="+", choices=STATEMENTS, default=list(STATEMENTS))
    parser.add_argument("--elements", help="全科目の表に出る標準の要素と、それを載せた主要項目・std_item の TSV")
    parser.add_argument("--gaps", help="主要項目の行が空の期と、その期にあって一覧に無い標準の要素の TSV")
    parser.add_argument("--jquants", help="連結の表の売上高・利益・EPS・CF が J-Quants の値と違う期の TSV")
    parser.add_argument("--periods", type=int, default=fst.MAX_PERIODS)
    parser.add_argument("codes", nargs="*")
    return scan(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
