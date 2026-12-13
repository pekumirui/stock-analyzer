from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
from types import ModuleType

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import XbrlFiling, XbrlFinancial
from app.xbrl import statements as new

ROOT = Path(__file__).resolve().parents[2]
BASE = "7b3f58d7"
OLD_PATH = Path(__file__).with_name("check_range_forecast_old.py")
RANGES = "forecast_ranges"


def load_old() -> ModuleType:
    spec = importlib.util.spec_from_file_location("kab811_old_statements", OLD_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_only(path: str) -> Session:
    return Session(create_engine(f"sqlite:///file:{path}?mode=ro&uri=true"))


def filing_chunks(db: Session, size: int):
    kinds = [*new.FINANCIAL_DOC_TYPES, *new.REVISION_DOC_TYPES]
    last = 0
    while True:
        chunk = (db.query(XbrlFiling)
                 .filter(XbrlFiling.source == "tdnet", XbrlFiling.parse_status == "parsed",
                         XbrlFiling.doc_type.in_(kinds), XbrlFiling.id > last)
                 .order_by(XbrlFiling.id).limit(size).all())
        if not chunk:
            return
        yield chunk
        last = chunk[-1].id


def ranged_ids(db: Session, ids: list[int]) -> set[int]:
    return {i for (i,) in db.query(XbrlFinancial.filing_id).filter(
        XbrlFinancial.filing_id.in_(ids), XbrlFinancial.range_side != "point").distinct()}


def build(module: ModuleType, db: Session, filing, facts: dict) -> dict | None:
    standalone = (filing.doc_type in module.REVISION_DOC_TYPES
                  and module.is_standalone_company(db, filing.code, filing.submitted_at.date()))
    row = module.statement_row(filing, facts.get(filing.id, []), standalone_company=standalone)
    if row is None:
        return None
    raw = json.loads(row.pop("raw_json"))
    return {**row, **{"raw." + k: v for k, v in raw.items()}}


def diff(old: dict | None, now: dict | None) -> dict:
    if old is None or now is None:
        return {} if old is None and now is None else {"row": (old is not None, now is not None)}
    keys = (set(old) | set(now)) - {RANGES}
    return {k: (old.get(k), now.get(k)) for k in sorted(keys) if old.get(k) != now.get(k)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(
        f"KAB-811 の前（{BASE} の app/xbrl/statements.py を写した {OLD_PATH.name}）と今の statement_row を、"
        "短信 XBRL の全 filing で比べる。レンジの無い filing で変わった数（b）は 0 のはず"))
    ap.add_argument("--db", default=os.environ.get("PROD_RO_DB") or str(ROOT / "stock.db"))
    ap.add_argument("--chunk", type=int, default=500)
    ap.add_argument("--limit", type=int, default=300, help="変わった filing を何件まで書き出すか")
    args = ap.parse_args(argv)
    old = load_old()
    db = read_only(args.db)
    seen = ranged = changed_a = changed_b = shown = 0
    for chunk in filing_chunks(db, args.chunk):
        ids = [f.id for f in chunk]
        old_facts, new_facts = old._facts_by_filing(db, ids), new._facts_by_filing(db, ids)
        with_range = ranged_ids(db, ids)
        for f in chunk:
            seen += 1
            has_range = f.id in with_range
            ranged += has_range
            changes = diff(build(old, db, f, old_facts), b := build(new, db, f, new_facts))
            ranges = (b or {}).get(RANGES)
            if not (changes or ranges):
                continue
            changed_a += has_range
            changed_b += not has_range
            if shown < args.limit:
                shown += 1
                print(f"[{'a' if has_range else 'b'}] {f.code} {f.doc_id} {f.doc_type} {f.period_type} "
                      f"{f.submitted_at:%Y-%m-%d}")
                for k, (x, y) in changes.items():
                    print(f"    {k}: {x!r} -> {y!r}")
                if ranges:
                    print(f"    {RANGES}: {json.dumps(ranges, ensure_ascii=False)}")
        db.expunge_all()
    print(f"check_range_forecast base={BASE} db={args.db} filings={seen} with_range={ranged} "
          f"changed_with_range(a)={changed_a} changed_without_range(b)={changed_b}")
    return 1 if changed_b else 0


if __name__ == "__main__":
    raise SystemExit(main())
