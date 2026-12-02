import cProfile
import gzip
import hashlib
import io
import os
import pstats
import statistics
import sys
import time
from datetime import date

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from sqlalchemy import event, text

from app.api.holders import holders_page
from app.db import SessionLocal, engine
from tools.perf import holders_old as old_mod

TODAY = date(2026, 12, 2)
WARM = int(os.environ.get("WARM", "10"))
PROFILE = os.environ.get("PROFILE", "1") == "1"


def old_handler(db, code):
    return jsonable_encoder(old_mod.holder_page(db, code, today=TODAY))


def new_handler(db, code):
    return holders_page(code, TODAY.isoformat(), db)


def render(fn, db, code):
    t0 = time.perf_counter()
    data = fn(db, code)
    t1 = time.perf_counter()
    t2 = t1
    body = data.body if isinstance(data, Response) else JSONResponse(data).body
    t3 = time.perf_counter()
    gz = gzip.compress(body, compresslevel=9)
    t4 = time.perf_counter()
    return body, len(gz), (t1 - t0, t2 - t1, t3 - t2, t4 - t3)


def once(fn, code):
    t0 = time.perf_counter()
    db = SessionLocal()
    db.execute(text("SELECT 1")).all()
    t1 = time.perf_counter()
    try:
        body, gz, parts = render(fn, db, code)
    finally:
        db.close()
    return body, gz, (t1 - t0, *parts)


def fmt(xs):
    xs = [x * 1000 for x in xs]
    return f"min={min(xs):.1f} med={statistics.median(xs):.1f} max={max(xs):.1f}ms"


stmts = []


@event.listens_for(engine, "before_cursor_execute")
def _before(conn, cursor, statement, params, context, executemany):
    stmts.append((statement, params))


def stages():
    import gc

    from app import holders as mod

    spent = {}

    def wrap(name):
        orig = getattr(mod, name)

        def inner(*a, **k):
            t0 = time.perf_counter()
            try:
                return orig(*a, **k)
            finally:
                spent.setdefault(name, []).append(time.perf_counter() - t0)
        setattr(mod, name, inner)
        return orig

    names = [n for n in ("_holder_rows", "_latest_prices", "_adj_asof") if hasattr(mod, n)]
    origs = {n: wrap(n) for n in names}
    tot = []
    gcs = []
    for _ in range(15):
        before = [s["collections"] for s in gc.get_stats()]
        db = SessionLocal()
        t0 = time.perf_counter()
        holders_page("E03810", TODAY.isoformat(), db)
        tot.append(time.perf_counter() - t0)
        db.close()
        gcs.append(tuple(s["collections"] - b for s, b in zip(gc.get_stats(), before)))
    for n, o in origs.items():
        setattr(mod, n, o)
    print(f"\n== stages new E03810 n=15 handler {fmt(tot)} gc_collections/run={gcs}")
    for n in names:
        print(f"    {n:15s} {fmt(spent[n])}")
    gc.disable()
    tot = []
    for _ in range(15):
        db = SessionLocal()
        t0 = time.perf_counter()
        holders_page("E03810", TODAY.isoformat(), db)
        tot.append(time.perf_counter() - t0)
        db.close()
    gc.enable()
    print(f"    handler with gc disabled {fmt(tot)}")
    print(f"    objects tracked by gc: {len(gc.get_objects())}")
    gc.collect()
    t0 = time.perf_counter()
    gc.collect()
    print(f"    one full gc.collect: {(time.perf_counter() - t0) * 1000:.1f}ms")
    gc.freeze()
    tot = []
    for _ in range(15):
        db = SessionLocal()
        t0 = time.perf_counter()
        holders_page("E03810", TODAY.isoformat(), db)
        tot.append(time.perf_counter() - t0)
        db.close()
    gc.unfreeze()
    print(f"    handler after gc.freeze() {fmt(tot)}")


def main():
    if os.environ.get("STAGES_ONLY", "1") == "1":
        stages()
    with engine.connect() as c:
        top = c.execute(text(
            "SELECT edinet_code, COUNT(*) n FROM large_holdings WHERE edinet_code IS NOT NULL "
            "GROUP BY edinet_code ORDER BY n DESC LIMIT 5"
        )).all()
        print("top filers by rows:", top)
        print("large_holdings rows:", c.execute(text("SELECT COUNT(*) FROM large_holdings")).scalar())
        print("large_holding_reports rows:", c.execute(text("SELECT COUNT(*) FROM large_holding_reports")).scalar())
        print("max file_date:", c.execute(text("SELECT MAX(file_date) FROM large_holding_reports")).scalar())
        small = c.execute(text(
            "SELECT edinet_code FROM large_holdings WHERE edinet_code IS NOT NULL "
            "GROUP BY edinet_code HAVING COUNT(*) BETWEEN 5 AND 20 ORDER BY edinet_code LIMIT 1"
        )).scalar()
    other = [r[0] for r in top if r[0] != "E03810"]
    filers = ["E03810", other[0], small]
    impls = [("old", old_handler), ("new", new_handler)]
    if os.environ.get("ONLY_OLD") == "1":
        impls = impls[:1]
    for code in filers:
        hashes = {}
        for label, fn in impls:
            stmts.clear()
            body, gz, parts = once(fn, code)
            nq = len(stmts)
            first = parts
            runs = [once(fn, code)[2] for _ in range(WARM)]
            hashes[label] = hashlib.sha256(body).hexdigest()
            tot = [sum(p) for p in runs]
            print(f"\n== {code} {label} bytes={len(body)} gzip9={gz} sha256={hashes[label][:16]} queries={nq}")
            print(f"  first call total={sum(first)*1000:.1f}ms parts(conn,handler,-,dumps,gzip)="
                  + ",".join(f"{p*1000:.1f}" for p in first))
            print(f"  warm n={WARM} total {fmt(tot)}")
            for i, name in enumerate(["conn", "handler", "-", "dumps", "gzip"]):
                print(f"    {name:7s} {fmt([p[i] for p in runs])}")
        if len(hashes) == 2:
            print(f"  IDENTICAL={hashes['old'] == hashes['new']}")
        if code == "E03810":
            for lvl in (1, 4, 6, 9):
                ts = []
                for _ in range(5):
                    t0 = time.perf_counter()
                    n = len(gzip.compress(body, compresslevel=lvl))
                    ts.append(time.perf_counter() - t0)
                print(f"  gzip level={lvl} bytes={n} {fmt(ts)}")
    if PROFILE:
        for label, fn in impls:
            stmts.clear()
            pr = cProfile.Profile()
            db = SessionLocal()
            pr.enable()
            render(fn, db, "E03810")
            pr.disable()
            db.close()
            s = io.StringIO()
            pstats.Stats(pr, stream=s).sort_stats("cumulative").print_stats(30)
            print(f"\n== cProfile {label} E03810 (cumulative)\n" + s.getvalue())
            s = io.StringIO()
            pstats.Stats(pr, stream=s).sort_stats("tottime").print_stats(20)
            print(f"\n== cProfile {label} E03810 (tottime)\n" + s.getvalue())
            with engine.connect() as c:
                for st, params in stmts:
                    t0 = time.perf_counter()
                    plan = c.exec_driver_sql("EXPLAIN QUERY PLAN " + st, params).all()
                    print("\nSQL:", st[:400].replace("\n", " "), "...")
                    for row in plan[:12]:
                        print("   ", row)
                    t0 = time.perf_counter()
                    n = len(c.exec_driver_sql(st, params).all())
                    print(f"   rows={n} exec={1000*(time.perf_counter()-t0):.1f}ms")
                    if "UNION ALL" in st:
                        break


if __name__ == "__main__":
    sys.exit(main())
