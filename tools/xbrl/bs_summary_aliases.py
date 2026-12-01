#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sqlalchemy import bindparam, text
from sqlalchemy.orm import sessionmaker

from app.db import sqlite_readonly_engine
from app.xbrl import three_statements as fst
from app.xbrl.fs_summary import PICK, LAYOUTS, items

MERGED = "A"
SAME_LABEL = "B"
SECTION_NAMES = {
    "current_assets": ("流動資産",),
    "noncurrent_assets": ("固定資産", "非流動資産"),
    "current_liabilities": ("流動負債",),
    "noncurrent_liabilities": ("固定負債", "非流動負債"),
}
COLUMNS = ("tier", "code", "consolidated", "item", "key", "as", "label", "heads", "periods")


def item_of() -> dict[str, str]:
    lines = {line.code for layout in LAYOUTS["BS"].values() for line in layout if line.kind == PICK and line.role == "item"}
    return {e.key: code for code, elements in items("BS").items() if code in lines for e in elements}


def section_of() -> dict[str, str]:
    return {line.code: line.heads[-1][0] for line in LAYOUTS["BS"]["general"] if line.heads}


def _in_section(item: str, heads: list[str], sections: Mapping[str, str]) -> bool:
    names = SECTION_NAMES.get(sections.get(item, ""))
    if names is None:
        return False
    return any(_name(h).startswith(n) for h in heads for n in names)


def _name(label: str) -> str:
    return "".join(unicodedata.normalize("NFKC", label).split())


def candidates(code: str, consolidated: bool, table: Mapping[str, Any], listed: Mapping[str, str],
               labels: Mapping[str, str], sections: Mapping[str, str]) -> Iterable[dict[str, Any]]:
    for view in [table, *(table.get("earlier") or [])]:
        for row in view.get("rows") or []:
            keys = [row["key"], *(row.get("merged_keys") or [])]
            own = [k for k in keys if k.startswith("ext:")]
            if not own:
                continue
            std = sorted({k for k in keys if k in listed})
            heads = [h["name"] for h in row.get("heads") or []]
            periods = sum(1 for c in row["cells"] if c is not None and c.get("value") is not None)
            base = {"code": code, "consolidated": int(consolidated), "label": row["label"],
                    "heads": " > ".join(heads), "periods": periods}
            if std:
                if len({listed[k] for k in std}) != 1 or not _in_section(listed[std[0]], heads, sections):
                    continue
                named = [k for k in std if labels.get(k) == _name(row["label"])]
                target = named[0] if named else std[0]
                for key in own:
                    yield {**base, "tier": MERGED, "item": listed[target], "key": key, "as": target}
            else:
                same = sorted(k for k, name in labels.items() if name == _name(row["label"]))
                if len(same) == 1 and _in_section(listed[same[0]], heads, sections):
                    for key in own:
                        yield {**base, "tier": SAME_LABEL, "item": listed[same[0]], "key": key, "as": same[0]}


def standard_labels(session, keys: Iterable[str]) -> dict[str, str]:
    db = session()
    try:
        rows = db.execute(text(
            "SELECT local_name, label_ja, COUNT(*) FROM xbrl_elements WHERE is_custom = 0 AND local_name IN :keys "
            "AND label_ja IS NOT NULL GROUP BY local_name, label_ja"
        ).bindparams(bindparam("keys", expanding=True)), {"keys": sorted(keys)}).all()
    finally:
        db.close()
    best: dict[str, tuple[int, str]] = {}
    for key, label, n in rows:
        if key not in best or n > best[key][0]:
            best[key] = (n, _name(label))
    names = Counter(name for _, name in best.values())
    return {key: name for key, (_, name) in best.items() if names[name] == 1}


def _codes(session) -> list[str]:
    db = session()
    try:
        return [row[0] for row in db.execute(text(
            "SELECT DISTINCT code FROM xbrl_filings WHERE parse_status = 'parsed' "
            "AND source IN ('edinet', 'tdnet', 'tdnet_pdf') AND doc_type IN ('annual', 'semiannual', 'quarterly') "
            "AND fiscal_year_end IS NOT NULL ORDER BY code"
        ))]
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("codes", nargs="*")
    args = parser.parse_args(argv)
    engine = sqlite_readonly_engine(args.db)
    session = sessionmaker(bind=engine, autoflush=False, future=True)
    listed = item_of()
    labels = standard_labels(session, listed)
    sections = section_of()
    stat: Counter = Counter()
    with open(args.out, "w", encoding="utf-8", newline="") as fh:
        out = csv.DictWriter(fh, fieldnames=COLUMNS, delimiter="\t", extrasaction="ignore")
        out.writeheader()
        targets = args.codes or _codes(session)
        for n, code in enumerate(targets, 1):
            if n % 200 == 0:
                print(f"{n}/{len(targets)} {dict(stat)}", file=sys.stderr, flush=True)
            db = session()
            try:
                for consolidated in (True, False):
                    table = fst.statement_table(db, code, statement="BS", periods=fst.MAX_PERIODS,
                                                consolidated=consolidated)
                    seen: set[tuple[str, str]] = set()
                    for row in candidates(code, consolidated, table, listed, labels, sections):
                        if (row["key"], row["as"]) in seen:
                            continue
                        seen.add((row["key"], row["as"]))
                        stat[row["tier"]] += 1
                        out.writerow(row)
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
