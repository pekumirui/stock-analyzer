import cProfile
import hashlib
import io
import json
import os
import pstats
import sys
import time

sys.path.insert(0, os.getcwd())

from app.api.stock import stock_financials
from app.db import SessionLocal
from app.xbrl.three_statements import DEFAULT_PERIODS

CASES = [("72030", s) for s in ("BS", "PL", "CF")] + [(c, s) for c in ("67580", "99360") for s in ("BS", "PL", "CF")]
N = int(os.environ.get("N", "7"))


def call(code, st):
    with SessionLocal() as db:
        return stock_financials(code, statement=st, periods=DEFAULT_PERIODS, consolidated="auto", db=db)


def blob(out):
    return json.dumps(out, ensure_ascii=False, default=str, separators=(",", ":")).encode()


for code, st in CASES:
    out = call(code, st)
    b = blob(out)
    ts = []
    for _ in range(N):
        t = time.perf_counter()
        call(code, st)
        ts.append((time.perf_counter() - t) * 1000)
    ts.sort()
    print(f"{code} {st} bytes={len(b)} sha={hashlib.sha256(b).hexdigest()[:16]} "
          f"median={ts[len(ts) // 2]:.2f}ms min={ts[0]:.2f} max={ts[-1]:.2f} n={N}", flush=True)

if os.environ.get("PROF", "1") == "1":
    pr = cProfile.Profile()
    pr.enable()
    call("72030", "BS")
    pr.disable()
    for key, n in (("cumulative", 50), ("tottime", 25)):
        s = io.StringIO()
        pstats.Stats(pr, stream=s).sort_stats(key).print_stats(n)
        print(s.getvalue())


def med(fn, n=7):
    ts = []
    for _ in range(n):
        with SessionLocal() as db:
            t = time.perf_counter()
            fn(db)
            ts.append((time.perf_counter() - t) * 1000)
    ts.sort()
    return f"median={ts[len(ts) // 2]:.2f}ms min={ts[0]:.2f} max={ts[-1]:.2f}"


if os.environ.get("PHASES", "1") == "1":
    from sqlalchemy import text

    import app.xbrl.three_statements as ts_mod
    from app.market.analytics import company_irregular_years
    from app.models import Stock

    with SessionLocal() as db:
        both = ts_mod.load_both(db, "72030")
        fids = sorted(f.id for f in both[True])
    print("filings", len(fids))
    print("noop session+get", med(lambda db: db.get(Stock, "72030")))
    print("irregular", med(lambda db: company_irregular_years(db, "72030")))
    print("load_both", med(lambda db: ts_mod.load_both(db, "72030")))
    print("single_entity", med(lambda db: ts_mod._single_entity(db, fids)))
    print("layouts", med(lambda db: ts_mod._layouts(db, fids, {})))
    print("facts current", med(lambda db: ts_mod._facts_by_filing(db, fids, set(), current=True)))
    print("facts earlier", med(lambda db: ts_mod._facts_by_filing(db, fids, set(), current=False)))
    sql = ("SELECT f.filing_id, f.id, e.namespace_key, e.local_name, e.label_ja, e.is_custom, "
           "c.period_type, c.is_consolidated, c.has_dimensions, c.dimensions_json, f.unit, f.value_num, "
           "c.start_date, c.end_date FROM xbrl_facts f JOIN xbrl_contexts c ON c.id = f.context_id "
           "JOIN xbrl_elements e ON e.id = f.element_id WHERE f.filing_id IN (%s) AND f.value_num IS NOT NULL "
           "ORDER BY f.filing_id, f.id") % ",".join(map(str, fids))
    count = {}

    def raw(db):
        count["rows"] = len(db.connection().exec_driver_sql(sql).fetchall())

    print("raw facts sql all periods", med(raw), count)
    for st in ("BS", "PL", "CF"):
        print("statement_runs", st, med(lambda db, st=st: ts_mod.statement_runs(db, "72030", statement=st)))
    with SessionLocal() as db:
        for row in db.execute(text("EXPLAIN QUERY PLAN " + sql)):
            print("plan", tuple(row))

if os.environ.get("HIT", "1") == "1":
    import gzip

    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse
    from sqlalchemy import text

    from app.market.analytics import company_irregular_years
    from app.models import Stock

    with SessionLocal() as db:
        out = call("72030", "BS")
    body = JSONResponse(jsonable_encoder(out)).body

    def tmed(fn, n=50):
        ts = []
        for _ in range(n):
            t = time.perf_counter()
            fn()
            ts.append((time.perf_counter() - t) * 1000)
        ts.sort()
        return f"median={ts[len(ts) // 2]:.3f}ms min={ts[0]:.3f} max={ts[-1]:.3f} n={n}"

    print("serialize jsonable+render", tmed(lambda: JSONResponse(jsonable_encoder(out)).body), len(body))
    print("gzip9", tmed(lambda: gzip.compress(body, 9)), len(gzip.compress(body, 9)))
    fp_code = text(
        "SELECT count(*), max(id), max(parsed_at), group_concat(coalesce(presentation_status, '-') || parse_status) "
        "FROM xbrl_filings WHERE code = :code"
    )
    fp_roles = text(
        "SELECT count(*), max(generated_at) FROM xbrl_presentation_roles "
        "WHERE filing_id IN (SELECT id FROM xbrl_filings WHERE code = :code)"
    )
    fp_global = text("SELECT version FROM data_versions WHERE name = 'monthly_list'")
    cache = {}

    def hit(fp):
        def run(db):
            stock = db.get(Stock, "72030")
            key = ("72030", "BS", fp(db))
            cached = cache.get(key)
            if cached is None:
                cache[key] = cached = body
            return stock, cached
        return run

    def code_fp(db):
        return tuple(db.execute(fp_code, {"code": "72030"}).one()) + tuple(db.execute(fp_roles, {"code": "72030"}).one())

    print("fp per-code filings", med(lambda db: db.execute(fp_code, {"code": "72030"}).one(), 30))
    print("fp per-code roles", med(lambda db: db.execute(fp_roles, {"code": "72030"}).one(), 30))
    print("fp global data_versions", med(lambda db: db.execute(fp_global).scalar(), 30))
    print("hit global (session+get+version+lookup)", med(hit(lambda db: db.execute(fp_global).scalar()), 30))
    print("hit per-code fp", med(hit(code_fp), 30))
    print("hit + irregular", med(lambda db: (hit(lambda d: d.execute(fp_global).scalar())(db),
                                            company_irregular_years(db, "72030")), 30))
