from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.market.ingest import _statement_row
from app.models import Statement
from app.xbrl.statements import META_COLUMNS, SOURCE_XBRL, is_xbrl_raw


def plan(db: Session) -> list[tuple[Statement, dict]]:
    out = []
    for st in db.query(Statement).filter(Statement.source == SOURCE_XBRL).order_by(Statement.disclosure_no):
        if not st.raw_json or is_xbrl_raw(st.raw_json):
            continue
        want = _statement_row(json.loads(st.raw_json))
        diff = {c: (getattr(st, c), want[c]) for c in META_COLUMNS if getattr(st, c) != want[c]}
        if diff:
            out.append((st, diff))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="J-Quants の値を DB に書く")
    args = ap.parse_args(argv)
    db = SessionLocal()
    try:
        planned = plan(db)
        for st, diff in planned:
            cols = " ".join(f"{c}={old}->{new}" for c, (old, new) in diff.items())
            print(f"disclosure_no={st.disclosure_no} code={st.code} {cols}", flush=True)
            if args.write:
                for c, (_, new) in diff.items():
                    setattr(st, c, new)
        db.commit()
        print(f"statement_meta changed={len(planned)} written={len(planned) if args.write else 0}", flush=True)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
