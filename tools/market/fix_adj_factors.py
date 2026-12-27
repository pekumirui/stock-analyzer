from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.market.adj_factor_fixes import AdjFactorFix, default_adj_factor_fixes
from app.market.adjust import readjust
from app.models import DailyPrice


@dataclass(frozen=True)
class Planned:
    code: str
    day: date
    status: str
    before: float | None
    after: float | None

    def line(self) -> str:
        before = "-" if self.before is None else f"{self.before:.16g}"
        after = "-" if self.after is None else f"{self.after:.16g}"
        return (
            f"{self.status} code={self.code} date={self.day.isoformat()} "
            f"adj_factor={before}->{after}"
        )


def plan(
    db: Session, fixes: dict[tuple[str, date], AdjFactorFix] | None = None,
) -> list[Planned]:
    table = default_adj_factor_fixes() if fixes is None else fixes
    out: list[Planned] = []
    for (code, day), fix in table.items():
        row = db.get(DailyPrice, (code, day))
        if row is None:
            out.append(Planned(code, day, "missing", None, None))
            continue
        before = row.adj_factor
        if before == fix.correct:
            out.append(Planned(code, day, "unchanged", before, before))
        elif before == fix.recorded:
            out.append(Planned(code, day, "changed", before, fix.correct))
        else:
            out.append(Planned(code, day, "mismatch", before, before))
            print(
                f"WARNING jquants prices adj-factor-mismatch code={code} date={day.isoformat()} "
                f"recorded={fix.recorded:.16g} got={'-' if before is None else f'{before:.16g}'}",
                flush=True,
            )
    return out


def write(db: Session, planned: list[Planned]) -> tuple[int, int]:
    n = 0
    codes: set[str] = set()
    for p in planned:
        if p.status != "changed" or p.after is None:
            continue
        row = db.get(DailyPrice, (p.code, p.day))
        row.adj_factor = p.after
        n += 1
        codes.add(p.code)
    if n:
        db.commit()
    adjusted = readjust(db, sorted(codes)) if codes else 0
    return n, adjusted


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="変わる行を DB に書き、その銘柄の調整後株価を作り直す")
    args = ap.parse_args(argv)
    db = SessionLocal()
    try:
        planned = plan(db)
        for p in planned:
            print(p.line(), flush=True)
        counts = {s: sum(1 for p in planned if p.status == s)
                  for s in ("changed", "unchanged", "missing", "mismatch")}
        written, adjusted = write(db, planned) if args.write else (0, 0)
        parts = " ".join(f"{k}={v}" for k, v in counts.items())
        print(
            f"adj_factor_fixes listed={len(planned)} {parts} written={written} readjusted={adjusted}",
            flush=True,
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
