import os
import sys
import time

sys.path.insert(0, os.getcwd())

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import Response
from fastapi.testclient import TestClient

from app.api import router
from app.api.stock import stock_financials
from app.db import FINANCIAL_TABLE_VERSION, SessionLocal, data_version
from app.market.analytics import company_irregular_years
from app.models import Stock

N = 41


def stats(fn):
    ts = []
    for _ in range(N):
        t = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t) * 1000)
    ts.sort()
    return f"median={ts[len(ts) // 2]:.3f}ms min={ts[0]:.3f} max={ts[-1]:.3f} n={N}"


with SessionLocal() as db:
    body = stock_financials("72030", statement="BS", periods=8, consolidated="auto", db=db).body

app = FastAPI()
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.include_router(router)


@app.get("/floor")
def floor():
    return Response(body, media_type="application/json")


client = TestClient(app)
gz = {"Accept-Encoding": "gzip"}


def session_only():
    with SessionLocal() as db:
        db.get(Stock, "72030")


def session_version():
    with SessionLocal() as db:
        db.get(Stock, "72030")
        data_version(db, FINANCIAL_TABLE_VERSION)


def session_version_irregular():
    with SessionLocal() as db:
        db.get(Stock, "72030")
        data_version(db, FINANCIAL_TABLE_VERSION)
        company_irregular_years(db, "72030")


def handler_hit():
    with SessionLocal() as db:
        stock_financials("72030", statement="BS", periods=8, consolidated="auto", db=db)


print("session+get", stats(session_only))
print("session+get+version", stats(session_version))
print("session+get+version+irregular", stats(session_version_irregular))
print("handler hit", stats(handler_hit))
print("testclient floor (same bytes, gzip)", stats(lambda: client.get("/floor", headers=gz)))
print("testclient financials hit", stats(lambda: client.get("/api/stock/72030/financials", headers=gz)))
