from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.market.raw_fixes import FieldFix, apply_raw_fix, default_raw_fixes, open_raw_candidates
from app.models import Statement
from app.xbrl.statements import is_xbrl_raw


@dataclass(frozen=True)
class Planned:
    disclosure_no: str
    code: str | None
    field: str
    status: str
    before: str
    after: str

    def line(self) -> str:
        return (
            f"{self.status} disclosure_no={self.disclosure_no} code={self.code or '-'} "
            f"field={self.field} {self.before}->{self.after}"
        )


def plan(db: Session, fixes: dict[str, dict[str, FieldFix]] | None = None) -> list[Planned]:
    table = default_raw_fixes() if fixes is None else fixes
    out: list[Planned] = []
    for no, fields in table.items():
        st = db.get(Statement, no)
        if st is None:
            for field, fix in fields.items():
                out.append(Planned(no, None, field, "missing", "-", fix.correct))
            continue
        if not st.raw_json or is_xbrl_raw(st.raw_json):
            for field, fix in fields.items():
                got = "-"
                if st.raw_json:
                    try:
                        got = str(json.loads(st.raw_json).get(field) or "-")
                    except (TypeError, ValueError):
                        got = "-"
                out.append(Planned(no, st.code, field, "xbrl-raw", got, got))
            continue
        raw = json.loads(st.raw_json)
        row = apply_raw_fix({"disclosure_no": no, "code": st.code, "raw_json": st.raw_json}, table)
        after_raw = json.loads(row["raw_json"])
        for field, fix in fields.items():
            before = "" if raw.get(field) is None else str(raw.get(field))
            after = "" if after_raw.get(field) is None else str(after_raw.get(field))
            if before == fix.correct:
                status = "unchanged"
            elif before != fix.recorded:
                status = "mismatch"
            elif after == fix.correct:
                status = "changed"
            else:
                status = "mismatch"
            out.append(Planned(no, st.code, field, status, before or "-", after or "-"))
    return out


def write(db: Session, planned: list[Planned], fixes: dict[str, dict[str, FieldFix]] | None = None) -> int:
    table = default_raw_fixes() if fixes is None else fixes
    changed_nos = {p.disclosure_no for p in planned if p.status == "changed"}
    n = 0
    for no in sorted(changed_nos):
        st = db.get(Statement, no)
        if st is None:
            continue
        row = apply_raw_fix({"disclosure_no": no, "code": st.code, "raw_json": st.raw_json}, table)
        if row["raw_json"] != st.raw_json:
            st.raw_json = row["raw_json"]
            n += 1
    db.commit()
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="recorded と一致した行だけ raw_json を書く")
    ap.add_argument("--candidates", action="store_true", help="DB 全体から異常候補を出す（書かない）")
    args = ap.parse_args(argv)
    db = SessionLocal()
    try:
        if args.candidates:
            found = open_raw_candidates(db)
            for c in found:
                print(c.line().removeprefix("WARNING "), flush=True)
            print(f"statement_raw_candidates n={len(found)}", flush=True)
            return 0
        planned = plan(db)
        for p in planned:
            print(p.line(), flush=True)
        counts = {s: sum(1 for p in planned if p.status == s)
                  for s in ("changed", "unchanged", "missing", "xbrl-raw", "mismatch")}
        written = write(db, planned) if args.write else 0
        parts = " ".join(f"{k.replace('-', '_')}={v}" for k, v in counts.items())
        print(f"statement_raw_fixes listed={len(planned)} {parts} written={written}", flush=True)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
