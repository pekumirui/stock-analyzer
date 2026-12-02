import cProfile
import gc
import gzip
import hashlib
import io
import pstats
import statistics
import time
from datetime import date

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from sqlalchemy import event, text

from app import holders as new_mod
from app.api.holders import holders_page
from app.db import SessionLocal, engine
from tools.perf import holders_old as old_mod

TODAY = date(2026, 12, 2)
N = 15


def old_handler(db, code):
    return jsonable_encoder(old_mod.holder_page(db, code, today=TODAY))


def new_handler(db, code):
    return holders_page(code, TODAY.isoformat(), db)


def request(fn, code):
    t0 = time.perf_counter()
    db = SessionLocal()
    try:
        data = fn(db, code)
        body = data.body if isinstance(data, Response) else JSONResponse(data).body
    finally:
        db.close()
    t1 = time.perf_counter()
    gz = gzip.compress(body, compresslevel=9)
    t2 = time.perf_counter()
    return body, len(gz), t1 - t0, t2 - t1


def fmt(xs):
    xs = [x * 1000 for x in xs]
    return f"min={min(xs):.1f} med={statistics.median(xs):.1f} max={max(xs):.1f}ms"


def ab(code, n):
    res = {"old": [], "new": []}
    bodies = {}
    gzs = {}
    for i in range(n):
        order = (("old", old_handler), ("new", new_handler)) if i % 2 == 0 else (("new", new_handler), ("old", old_handler))
        for label, fn in order:
            body, gz, t_app, t_gz = request(fn, code)
            res[label].append((t_app, t_gz))
            bodies.setdefault(label, set()).add(hashlib.sha256(body).hexdigest())
            gzs[label] = (len(body), gz)
    return res, bodies, gzs


def report(title, code, n):
    res, bodies, gzs = ab(code, n)
    print(f"\n== {title} {code} interleaved n={n} per side")
    for label in ("old", "new"):
        app_t = [a for a, _ in res[label]]
        tot = [a + g for a, g in res[label]]
        print(f"  {label}: bytes={gzs[label][0]} gzip9={gzs[label][1]} sha256={sorted(bodies[label])}")
        print(f"       app(conn+handler+dumps) {fmt(app_t)} | +gzip9 total {fmt(tot)}")
    same = bodies["old"] == bodies["new"] and len(bodies["old"]) == 1
    print(f"  IDENTICAL={same}")
    return same


def stage_breakdown():
    spent = {}

    def wrap(name):
        orig = getattr(new_mod, name)

        def inner(*a, **k):
            t0 = time.perf_counter()
            try:
                return orig(*a, **k)
            finally:
                spent.setdefault(name, []).append(time.perf_counter() - t0)
        setattr(new_mod, name, inner)
        return orig

    names = ("_holder_rows", "_latest_prices", "_adj_asof")
    origs = {n: wrap(n) for n in names}
    tot = []
    for _ in range(N):
        tot.append(request(new_handler, "E03810")[2])
    for n, o in origs.items():
        setattr(new_mod, n, o)
    print(f"\n== new E03810 stages n={N} app {fmt(tot)}")
    for n in names:
        print(f"    {n:15s} {fmt(spent[n])}")


def plans():
    stmts = []

    def before(conn, cursor, statement, params, context, executemany):
        stmts.append((statement, params))

    event.listen(engine, "before_cursor_execute", before)
    request(new_handler, "E03810")
    event.remove(engine, "before_cursor_execute", before)
    print(f"\n== new E03810 statements={len(stmts)}")
    with engine.connect() as c:
        for st, params in stmts:
            print("SQL:", " ".join(st.split())[:200])
            for row in c.exec_driver_sql("EXPLAIN QUERY PLAN " + st, params).all():
                print("   ", row)


def profile():
    pr = cProfile.Profile()
    pr.enable()
    request(new_handler, "E03810")
    pr.disable()
    s = io.StringIO()
    pstats.Stats(pr, stream=s).sort_stats("tottime").print_stats(20)
    print("\n== cProfile new E03810 (tottime)\n" + s.getvalue())


def main():
    with engine.connect() as c:
        top = c.execute(text(
            "SELECT edinet_code, COUNT(*) n FROM large_holdings WHERE edinet_code IS NOT NULL "
            "GROUP BY edinet_code ORDER BY n DESC LIMIT 5"
        )).all()
        small = c.execute(text(
            "SELECT edinet_code FROM large_holdings WHERE edinet_code IS NOT NULL "
            "GROUP BY edinet_code HAVING COUNT(*) BETWEEN 5 AND 20 ORDER BY edinet_code LIMIT 1"
        )).scalar()
        print("top filers by rows:", top)
        print("max file_date:", c.execute(text("SELECT MAX(file_date) FROM large_holding_reports")).scalar())
    other = [r[0] for r in top if r[0] != "E03810"]
    for label, fn in (("old", old_handler), ("new", new_handler)):
        _body, _gz, t_app, _t = request(fn, "E03810")
        print(f"first call in process {label}: app {t_app * 1000:.1f}ms")
    ok = True
    for code in ["E03810", other[0], other[1], small]:
        ok &= report("gc default", code, N if code == "E03810" else 5)
    gc.collect()
    gc.freeze()
    print(f"\ngc.freeze() froze {gc.get_freeze_count()} objects")
    report("gc frozen", "E03810", N)
    stage_breakdown()
    gc.unfreeze()
    plans()
    profile()
    print(f"\nALL_IDENTICAL={ok}")


if __name__ == "__main__":
    main()
