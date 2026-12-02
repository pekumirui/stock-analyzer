#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.db import sqlite_readonly_engine
from app.xbrl import three_statements as fst
from app.xbrl.fs_summary import LAYOUTS, PICK, WHOLE, column_values, items, summary_kind

XBRL_EXT = "xbrl_ext"
PDF_OTHER_KEY = "pdf_other_key"
PDF_NO_ROW = "pdf_no_row"
PDF_SUM_ROW = "pdf_sum_row"
XBRL_NO_ROW = "xbrl_no_row"
ROUNDING = "rounding"
TOTAL_PRINTED_DIFFERS = "total_printed_differs"
TOTAL_OTHER_ROW = "total_other_row"
TOTAL_NO_ROW = "total_no_row"
TOTAL_XBRL_NO_ROW = "total_xbrl_no_row"
TOTAL_UNEXPLAINED = "total_unexplained"
TOTAL_TAILS = ("合計", "計")
MISMATCH_COLUMNS = (
    "code", "consolidated", "period_end", "item", "xbrl", "pdf", "class", "value", "pdf_label", "pdf_key", "truth_key",
    "truth_label",
)
FIX_COLUMNS = ("code", "consolidated", "doc_id", "period_end", "item", "row", "value", "wrong_key", "key", "seen_in")
UNIT_SLACK = 5
SECTION_TOTALS = ("current_assets", "noncurrent_assets", "total_assets", "current_liabilities", "noncurrent_liabilities",
                  "total_liabilities", "net_assets")
GENERIC_ROWS = frozenset({"その他", "貸倒引当金"})


def _unit(value: float) -> float:
    v = abs(value)
    return 1e6 if v % 1e6 == 0 else 1e3 if v % 1e3 == 0 else 1.0


def _close(a: float, b: float, unit: float) -> bool:
    return abs(a - b) <= UNIT_SLACK * unit + 1


def _keys_with(values: dict[str, float], value: float, unit: float) -> list[str]:
    return [k for k, v in values.items() if _close(v, value, unit)]


def _pdf_label(column: fst.Column, value: float, unit: float) -> str:
    for fact in column.primary.by_statement.get("BS", ()):
        if _close(fact.value, value, unit):
            return fact.local
    return ""


def _name(label: str) -> str:
    return "".join(unicodedata.normalize("NFKC", label.split("#")[0]).split())


def _same(a: str, b: str) -> bool:
    x, y = _name(a), _name(b)
    for tail in TOTAL_TAILS:
        x, y = x.removesuffix(tail), y.removesuffix(tail)
    return bool(x) and x == y


def _xbrl_label(column: fst.Column, key: str) -> str:
    return next((f.label for f in column.primary.by_statement.get("BS", ()) if f.key == key), "")


def _whole(item: str, ifrs: bool) -> str:
    return next((e.key for e in items("BS").get(item, ()) if WHOLE in e.parts and e.key.endswith("IFRS") == ifrs), "")


def _listed(item: str) -> set[str]:
    return {e.key for e in items("BS").get(item, ())}


def classify(item: str, full: fst.Column, hidden: fst.Column, x: Any, p: Any) -> list[dict[str, Any]]:
    if x is None and p is None:
        return []
    unit = _unit(p.value) if p is not None else 1e6
    if x is not None and p is not None and _close(x.value, p.value, unit):
        return []
    xkeys = set(x.keys) if x is not None else set()
    pkeys = set(p.keys) if p is not None else set()
    listed = _listed(item)
    if len(xkeys) >= 2 and not pkeys:
        summed = [k for k in _keys_with(hidden.values, x.value, unit) if k.startswith("pdf:")]
        if summed:
            ifrs = any(k.endswith("IFRS") for k in full.values)
            return [{"class": PDF_SUM_ROW, "value": x.value, "pdf_label": _pdf_label(hidden, x.value, unit),
                     "pdf_key": summed[0], "truth_key": _whole(item, ifrs), "truth_label": ""}]
    out: list[dict[str, Any]] = []
    for key in sorted(xkeys - pkeys):
        value = full.values[key]
        found = [k for k in _keys_with(hidden.values, value, unit) if k not in listed]
        if found:
            out.append({"class": PDF_OTHER_KEY, "value": value, "pdf_label": _pdf_label(hidden, value, unit),
                        "pdf_key": found[0], "truth_key": key, "truth_label": _xbrl_label(full, key)})
        else:
            out.append({"class": PDF_NO_ROW, "value": value, "truth_key": key})
    for key in sorted(pkeys - xkeys):
        value = hidden.values[key]
        found = _keys_with(full.values, value, unit)
        cls = XBRL_EXT if any(k.startswith("ext:") for k in found) else PDF_OTHER_KEY if found else XBRL_NO_ROW
        truth = found[0] if found else ""
        out.append({"class": cls, "value": value, "pdf_label": _pdf_label(hidden, value, unit), "pdf_key": key,
                    "truth_key": truth, "truth_label": _xbrl_label(full, truth) if truth else ""})
    return out or [{"class": ROUNDING, "value": (x.value if x else 0) - (p.value if p else 0)}]


def classify_total(full: fst.Column, hidden: fst.Column, x: Any, p: Any) -> list[dict[str, Any]]:
    if x is None and p is None:
        return []
    if x is None:
        return [{"class": TOTAL_XBRL_NO_ROW, "value": p.value, "pdf_key": p.keys[0]}]
    unit = _unit(p.value) if p is not None else 1e6
    if p is not None and _close(x.value, p.value, unit):
        return []
    key, label = x.keys[0], _xbrl_label(full, x.keys[0])
    printed = [f for f in hidden.primary.by_statement.get("BS", ()) if _close(f.value, x.value, unit) and _same(f.local, label)]
    if printed:
        found = [k for k in _keys_with(hidden.values, x.value, unit) if k != key]
        return [{"class": TOTAL_OTHER_ROW, "value": x.value, "pdf_label": printed[0].local,
                 "pdf_key": found[0] if found else f"pdf:{printed[0].local}", "truth_key": key, "truth_label": label}]
    if p is None:
        return [{"class": TOTAL_NO_ROW, "value": x.value, "truth_key": key, "truth_label": label}]
    row = _pdf_label(hidden, p.value, unit)
    cls = TOTAL_PRINTED_DIFFERS if _same(row, label) else TOTAL_UNEXPLAINED
    return [{"class": cls, "value": p.value - x.value, "pdf_label": row, "pdf_key": p.keys[0], "truth_key": key,
             "truth_label": label}]


def mismatches(code: str, consolidated: bool, filings: Sequence[fst.Filing]) -> Iterable[dict[str, Any]]:
    pairs = fst._pairs(filings)
    learned_all = [fst.learn_pair(p, x) for p, x in pairs]
    full = {c.period_end: c for c in fst.build_columns(filings, learned_all, "BS")}
    for pdf, _xbrl in pairs:
        end = pdf.period_end
        if end not in full or full[end].primary.is_pdf:
            continue
        view = [f for f in filings if f.period_end != end or f.is_pdf]
        learned = [one for (p, _), one in zip(pairs, learned_all) if p.period_end != end]
        hidden = next((c for c in fst.build_columns(view, learned, "BS") if c.period_end == end), None)
        if hidden is None or not hidden.primary.is_pdf:
            continue
        kind = summary_kind("BS", [full[end]])
        lines = LAYOUTS["BS"][kind]
        xv, pv = column_values(full[end], "BS", kind), column_values(hidden, "BS", kind)
        totals = {k: classify_total(full[end], hidden, xv.get(k), pv.get(k)) for k in SECTION_TOTALS}
        split = any(totals.values())
        for line in lines:
            if line.kind != PICK or (line.role == "item") == split:
                continue
            got = totals.get(line.code, []) if split else classify(
                line.code, full[end], hidden, xv.get(line.code), pv.get(line.code),
            )
            for found in got:
                x, p = xv.get(line.code), pv.get(line.code)
                yield {"code": code, "consolidated": int(consolidated), "period_end": end.isoformat(), "item": line.code,
                       "xbrl": "" if x is None else x.value, "pdf": "" if p is None else p.value, **found}


def fixes(code: str, consolidated: bool, found: Sequence[dict[str, Any]], matches: Sequence[fst.PdfMatch]) -> Iterable[dict[str, Any]]:
    wrong: dict[tuple[str, str], tuple[str, str, list[str]]] = {}
    for row in found:
        label = _name(row.get("pdf_label") or "")
        named = row["class"] in (PDF_OTHER_KEY, TOTAL_OTHER_ROW) and _same(label, row.get("truth_label") or "")
        summed = row["class"] == PDF_SUM_ROW
        if not (named or summed) or not label or label in GENERIC_ROWS or row["truth_key"] not in _listed(row["item"]):
            continue
        key = (label, _name(row["pdf_key"]) if row["pdf_key"].startswith("pdf:") else row["pdf_key"])
        _item, truth, seen = wrong.setdefault(key, (row["item"], row["truth_key"], []))
        if truth != row["truth_key"]:
            wrong[key] = (row["item"], "", seen)
        seen.append(row["period_end"])
    for m in matches:
        if m.statement != "BS" or m.consolidated != consolidated:
            continue
        got = m.mapped.key if m.mapped is not None else f"pdf:{m.fact.local}"
        hit = wrong.get((_name(m.fact.local), _name(got) if got.startswith("pdf:") else got))
        if hit is None or not hit[1]:
            continue
        item, truth, seen = hit
        yield {"code": code, "consolidated": int(consolidated), "doc_id": m.filing.doc_id,
               "period_end": m.filing.period_end.isoformat(), "item": item, "row": m.fact.local, "value": m.fact.value,
               "wrong_key": got, "key": truth, "seen_in": ",".join(seen)}


def _codes(session) -> list[str]:
    db = session()
    try:
        return [row[0] for row in db.execute(text(
            "SELECT DISTINCT code FROM xbrl_filings WHERE parse_status = 'parsed' AND source = 'tdnet_pdf' "
            "AND doc_type IN ('annual', 'semiannual', 'quarterly') AND fiscal_year_end IS NOT NULL ORDER BY code"
        ))]
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--out", required=True, help="個別の項目が違う行の TSV")
    parser.add_argument("--fixes", required=True, help="PDF だけの期で同じ行が同じ誤った要素に当たっている候補の TSV")
    parser.add_argument("codes", nargs="*")
    args = parser.parse_args(argv)
    engine = sqlite_readonly_engine(args.db)
    session = sessionmaker(bind=engine, autoflush=False, future=True)
    stat: Counter = Counter()
    with open(args.out, "w", encoding="utf-8", newline="") as out_fh, \
            open(args.fixes, "w", encoding="utf-8", newline="") as fix_fh:
        out = csv.DictWriter(out_fh, fieldnames=MISMATCH_COLUMNS, delimiter="\t", extrasaction="ignore")
        fix = csv.DictWriter(fix_fh, fieldnames=FIX_COLUMNS, delimiter="\t", extrasaction="ignore")
        out.writeheader()
        fix.writeheader()
        targets = args.codes or _codes(session)
        for n, code in enumerate(targets, 1):
            if n % 200 == 0:
                print(f"{n}/{len(targets)} {dict(stat)}", file=sys.stderr, flush=True)
            db = session()
            try:
                both = fst.load_both(db, code)
                matches = fst.pdf_only_matches(db, code)
                for consolidated, filings in both.items():
                    found = list(mismatches(code, consolidated, filings))
                    for row in found:
                        stat[row["class"]] += 1
                        out.writerow(row)
                    for row in fixes(code, consolidated, found, matches):
                        stat["fix"] += 1
                        fix.writerow(row)
            except Exception as exc:
                stat["errors"] += 1
                print(f"error {code} {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            finally:
                db.close()
    engine.dispose()
    for key in sorted(stat):
        print(f"stat\t{key}\t{stat[key]}")
    return 1 if stat["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
