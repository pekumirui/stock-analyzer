import hashlib
import os
import sys
import time

sys.path.insert(0, os.getcwd())

from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient

from app.api import router
from app.api.stock import stock_financials
from app.db import SessionLocal

try:
    from app.xbrl import table_cache
except ImportError:
    table_cache = None

CASES = [(c, s) for c in ("72030", "67580", "99360") for s in ("BS", "PL", "CF")]
N = 9
code_id = hashlib.sha256(open("app/api/stock.py", "rb").read() + open("app/xbrl/three_statements.py", "rb").read())
print("code", code_id.hexdigest()[:12], "cache", table_cache is not None, flush=True)


def body(code, st):
    with SessionLocal() as db:
        out = stock_financials(code, statement=st, periods=8, consolidated="auto", db=db)
    return out.body if isinstance(out, Response) else JSONResponse(jsonable_encoder(out)).body


def clear():
    if table_cache is not None:
        table_cache.clear()


def stats(ts):
    ts = sorted(ts)
    return f"median={ts[len(ts) // 2]:.2f}ms min={ts[0]:.2f} max={ts[-1]:.2f} n={len(ts)}"


app = FastAPI()
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.include_router(router)
client = TestClient(app)


def http(code, st):
    r = client.get(f"/api/stock/{code}/financials", params={"statement": st}, headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200, r.status_code
    return r


for code, st in CASES:
    clear()
    b = body(code, st)
    again = body(code, st)
    r = http(code, st)
    same = b == again == r.content
    miss, hit, web_miss, web_hit = [], [], [], []
    for _ in range(N):
        clear()
        t = time.perf_counter()
        body(code, st)
        miss.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter()
        body(code, st)
        hit.append((time.perf_counter() - t) * 1000)
        clear()
        t = time.perf_counter()
        http(code, st)
        web_miss.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter()
        http(code, st)
        web_hit.append((time.perf_counter() - t) * 1000)
    print(f"{code} {st} bytes={len(b)} sha={hashlib.sha256(b).hexdigest()} same={same} "
          f"gzip={r.headers.get('content-encoding')} ctype={r.headers.get('content-type')}", flush=True)
    print(f"  handler first {stats(miss)}", flush=True)
    print(f"  handler again {stats(hit)}", flush=True)
    print(f"  http    first {stats(web_miss)}", flush=True)
    print(f"  http    again {stats(web_hit)}", flush=True)
