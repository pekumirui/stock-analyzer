#!/usr/bin/env python3
from __future__ import annotations

import argparse
import contextlib
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, TextIO

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.db import sqlite_readonly_engine
from app.xbrl import three_statements as fst
from app.xbrl.fs_summary import LAYOUTS, REST, column_values, summary_kind

OTHER_COLUMNS = (
    "code", "basis", "which", "kind", "period_end", "period_type", "source", "row", "value", "total", "share", "negative",
)
EQUITY_COLUMNS = (
    "code", "period_end", "period_type", "source", "equity", "net_assets", "jq_eq", "jq_ta", "jq_eqar", "ratio", "ratio_diff",
)
RATIO_TOLERANCE = 0.0015
PDF_COLUMNS = ("code", "consolidated", "period_end", "kind", "row", "pdf", "xbrl", "diff")
SHARE_STEPS = (0.1, 0.25, 0.5, 0.75, 1.0)
TOLERANCE = 0.5e6
CHECKED = "-"
NEGATIVE_FLOOR = 5e6
NEGATIVE_SHARE = 1e-4


def other_rows(code: str, basis: str, table: dict[str, Any]) -> Iterable[dict[str, Any]]:
    for which, view in enumerate([table, *(table.get("earlier") or [])]):
        kind = view.get("summary")
        if not kind:
            continue
        rows = {r["key"]: r for r in view.get("rows") or []}
        lines = {line.code: line for line in LAYOUTS["BS"][kind]}
        for key, row in rows.items():
            line = lines.get(key)
            if line is None or line.kind != REST or line.rest_of not in rows:
                continue
            for n, period in enumerate(view.get("periods") or []):
                cell, whole = row["cells"][n], rows[line.rest_of]["cells"][n]
                if cell is None or whole is None:
                    continue
                value, total = float(cell["value"]), float(whole["value"])
                yield {
                    "code": code, "basis": basis, "which": which, "kind": kind, "period_end": period["period_end"],
                    "period_type": period["period_type"], "source": period["source"], "row": key, "value": value,
                    "total": total, "share": "" if not total else round(value / total, 4),
                    "negative": int(value < -max(NEGATIVE_FLOOR, NEGATIVE_SHARE * abs(total))),
                }


def _num(body: dict[str, Any], key: str) -> float | None:
    raw = str(body.get(key) or "").strip()
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


def jquants_equity(db: Session, code: str) -> dict[str, dict[str, float | None]]:
    out: dict[str, tuple[str, dict[str, float | None]]] = {}
    for end, disclosed, raw in db.execute(text(
        "SELECT period_end, disclosed_date, raw_json FROM statements WHERE code = :c AND raw_json IS NOT NULL"
    ), {"c": code}):
        try:
            body = json.loads(raw)
        except (TypeError, ValueError):
            continue
        got = {"Eq": _num(body, "Eq"), "TA": _num(body, "TA"), "EqAR": _num(body, "EqAR")}
        if not end or got["EqAR"] is None or not got["TA"] or "NonConsolidated" in str(body.get("DocType") or ""):
            continue
        key = str(end)[:10]
        if key not in out or str(disclosed) >= out[key][0]:
            out[key] = (str(disclosed), got)
    return {k: v for k, (_, v) in out.items()}


def equity_rows(db: Session, code: str, table: dict[str, Any]) -> Iterable[dict[str, Any]]:
    if table.get("consolidated") is not True:
        return
    theirs = jquants_equity(db, code)
    rows = {r["key"]: r for r in table.get("rows") or []}
    if "equity" not in rows:
        return
    for n, period in enumerate(table.get("periods") or []):
        jq = theirs.get(period["period_end"])
        cell = rows["equity"]["cells"][n]
        if cell is None or jq is None:
            continue
        net = rows.get("net_assets", {}).get("cells", [None] * (n + 1))[n]
        ours = float(cell["value"])
        ratio = ours / float(jq["TA"] or 1)
        yield {
            "code": code, "period_end": period["period_end"], "period_type": period["period_type"],
            "source": period["source"], "equity": ours, "net_assets": None if net is None else net["value"],
            "jq_eq": jq["Eq"], "jq_ta": jq["TA"], "jq_eqar": jq["EqAR"], "ratio": round(ratio, 4),
            "ratio_diff": round(ratio - float(jq["EqAR"] or 0), 4),
        }


def pdf_rows(code: str, both: dict[bool, list[Any]]) -> Iterable[dict[str, Any]]:
    for consolidated, filings in both.items():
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
            yield {"code": code, "consolidated": int(consolidated), "period_end": end.isoformat(), "kind": kind,
                   "row": CHECKED}
            xbrl_values = column_values(full[end], "BS", kind)
            pdf_values = column_values(hidden, "BS", kind)
            for line in LAYOUTS["BS"][kind]:
                a, b = pdf_values.get(line.code), xbrl_values.get(line.code)
                if a is None and b is None:
                    continue
                av, bv = None if a is None else a.value, None if b is None else b.value
                if av is not None and bv is not None and abs(av - bv) <= TOLERANCE:
                    continue
                yield {
                    "code": code, "consolidated": int(consolidated), "period_end": end.isoformat(), "kind": kind,
                    "row": line.code, "pdf": av, "xbrl": bv, "diff": "" if av is None or bv is None else av - bv,
                }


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


def _report(shares: dict[str, list[float]], negatives: Counter, stat: Counter) -> None:
    for key in sorted(stat):
        print(f"stat\t{key}\t{stat[key]}")
    for row in sorted(shares):
        got = shares[row]
        counts = "\t".join(f">{step}:{sum(1 for s in got if abs(s) > step)}" for step in SHARE_STEPS)
        print(f"share\t{row}\tn={len(got)}\t{counts}\tnegative={negatives[row]}")


def scan(args: argparse.Namespace) -> int:
    engine = sqlite_readonly_engine(args.db)
    session = sessionmaker(bind=engine, autoflush=False, future=True)
    targets = args.codes or _codes(session)
    shares: dict[str, list[float]] = defaultdict(list)
    negatives: Counter = Counter()
    stat: Counter = Counter()
    with contextlib.ExitStack() as stack:
        others = _writer(stack, args.others, OTHER_COLUMNS)
        equity = _writer(stack, args.equity, EQUITY_COLUMNS)
        pdf = _writer(stack, args.pdf, PDF_COLUMNS)
        for n, code in enumerate(targets, 1):
            if n % 200 == 0:
                print(f"{n}/{len(targets)} {dict(stat)}", file=sys.stderr, flush=True)
            db = session()
            try:
                bases = (("auto", None), ("separate", False)) if others is not None or equity is not None or pdf is None else ()
                for basis, consolidated in bases:
                    table = fst.financial_table(db, code, statement="BS", periods=args.periods, consolidated=consolidated)
                    stat[f"kind_{basis}_{table.get('summary')}"] += 1
                    for row in other_rows(code, basis, table):
                        shares[row["row"]].append(row["share"] or 0.0)
                        negatives[row["row"]] += row["negative"]
                        if others is not None:
                            others.writerow(row)
                    if basis == "auto" and equity is not None:
                        for row in equity_rows(db, code, table):
                            stat["equity_checked"] += 1
                            stat["equity_off"] += int(abs(row["ratio_diff"]) > RATIO_TOLERANCE)
                            equity.writerow(row)
                if pdf is not None:
                    for row in pdf_rows(code, fst.load_both(db, code)):
                        if row["row"] == CHECKED:
                            stat["pdf_checked"] += 1
                            continue
                        stat["pdf_off"] += 1
                        pdf.writerow(row)
            except Exception as exc:
                stat["errors"] += 1
                print(f"error {code} {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            finally:
                db.close()
    engine.dispose()
    _report(shares, negatives, stat)
    return 1 if stat["errors"] else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--others", help="各「その他」の値と区分の合計に占める割合の TSV")
    parser.add_argument("--equity", help="自己資本と J-Quants の Eq の突き合わせの TSV（連結の表）")
    parser.add_argument("--pdf", help="同じ期末に短信 PDF と XBRL がある期で、PDF から作った値と XBRL から作った値が違う行の TSV")
    parser.add_argument("--periods", type=int, default=fst.MAX_PERIODS)
    parser.add_argument("codes", nargs="*")
    return scan(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
