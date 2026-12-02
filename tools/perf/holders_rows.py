import statistics
import time
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.dialects import sqlite

from app import holders as m
from app.db import SessionLocal
from app.models import LargeHolding, LargeHoldingReport

CODE = "E03810"


def stmt():
    return (
        select(*m._HOLDER_COLS)
        .join_from(LargeHolding, LargeHoldingReport, LargeHoldingReport.doc_id == LargeHolding.doc_id)
        .where(*m._ok_report(), LargeHolding.edinet_code == CODE)
    )


def core_iter(db):
    return [(m._HolderSide._make(r[:7]), m._ReportSide._make(r[7:])) for r in db.connection().execute(stmt())]


def core_all(db):
    return [(m._HolderSide._make(r[:7]), m._ReportSide._make(r[7:])) for r in db.connection().execute(stmt()).all()]


COMPILED = stmt().compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True})
RAW_SQL = str(COMPILED)


def _d(s):
    return date.fromisoformat(s) if s else None


def _dt(s):
    return datetime.fromisoformat(s) if s else None


def raw(db):
    cur = db.connection().connection.dbapi_connection.execute(RAW_SQL)
    out = []
    for r in cur.fetchall():
        out.append((
            m._HolderSide._make(r[:7]),
            m._ReportSide(r[7], r[8], r[9], r[10], _d(r[11]), _d(r[12]), _dt(r[13]), r[14]),
        ))
    return out


def raw_only(db):
    return db.connection().connection.dbapi_connection.execute(RAW_SQL).fetchall()


def fmt(xs):
    xs = [x * 1000 for x in xs]
    return f"min={min(xs):.1f} med={statistics.median(xs):.1f} max={max(xs):.1f}ms"


def main():
    print(RAW_SQL)
    fns = [core_iter, core_all, raw, raw_only]
    res = {f.__name__: [] for f in fns}
    outs = {}
    for i in range(12):
        for f in fns if i % 2 == 0 else reversed(fns):
            db = SessionLocal()
            t0 = time.perf_counter()
            o = f(db)
            res[f.__name__].append(time.perf_counter() - t0)
            outs[f.__name__] = o
            db.close()
    for k, v in res.items():
        print(f"{k:10s} rows={len(outs[k])} {fmt(v)}")
    print("raw == core:", outs["raw"] == outs["core_all"])


if __name__ == "__main__":
    main()
