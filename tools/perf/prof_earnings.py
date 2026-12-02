import cProfile
import hashlib
import io
import pstats
import statistics
import sys
import time
from collections import defaultdict

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.api.earnings import router
from app.db import engine

TODAY = "2026-12-02"
DATES = ["2026-11-13", "2026-11-12", "2026-08-07", TODAY]
RUNS = 5

app = FastAPI()
app.include_router(router)
app.add_middleware(GZipMiddleware, minimum_size=1024)
client = TestClient(app)

stmt_time: dict[str, float] = defaultdict(float)
stmt_count: dict[str, int] = defaultdict(int)


@event.listens_for(engine, "before_cursor_execute")
def _before(conn, cursor, statement, params, context, executemany):
    conn.info.setdefault("t0", []).append(time.perf_counter())


@event.listens_for(engine, "after_cursor_execute")
def _after(conn, cursor, statement, params, context, executemany):
    t0 = conn.info["t0"].pop()
    key = " ".join(statement.split())[:160]
    stmt_time[key] += time.perf_counter() - t0
    stmt_count[key] += 1


def call(day: str) -> tuple[float, bytes]:
    t0 = time.perf_counter()
    r = client.get("/earnings", params={"date": day, "today": TODAY}, headers={"Accept-Encoding": "gzip"})
    dt = time.perf_counter() - t0
    assert r.status_code == 200, (r.status_code, r.text[:300])
    assert r.headers.get("content-encoding") == "gzip" or len(r.content) < 1024
    return dt, r.content


def main() -> None:
    for day in DATES:
        times = []
        for i in range(RUNS):
            dt, body = call(day)
            times.append(dt)
        print(f"{day} bytes={len(body)} sha256={hashlib.sha256(body).hexdigest()} "
              f"first={times[0]*1000:.1f}ms median_rest={statistics.median(times[1:])*1000:.1f}ms "
              f"min={min(times)*1000:.1f} max={max(times[1:])*1000:.1f} runs={[round(t*1000,1) for t in times]}",
              flush=True)
    stmt_time.clear()
    stmt_count.clear()
    prof = cProfile.Profile()
    prof.enable()
    dt, _ = call(DATES[0])
    prof.disable()
    print(f"profiled {DATES[0]} {dt*1000:.1f}ms")
    total_sql = sum(stmt_time.values())
    print(f"sql statements={sum(stmt_count.values())} distinct={len(stmt_count)} sql_time={total_sql*1000:.1f}ms")
    for k, v in sorted(stmt_time.items(), key=lambda kv: -kv[1])[:15]:
        print(f"  {v*1000:8.1f}ms n={stmt_count[k]:5d} {k}")
    s = io.StringIO()
    pstats.Stats(prof, stream=s).sort_stats("cumulative").print_stats(12)
    print(s.getvalue())
    s = io.StringIO()
    pstats.Stats(prof, stream=s).sort_stats("tottime").print_stats(25)
    print(s.getvalue())
    s = io.StringIO()
    st = pstats.Stats(prof, stream=s).sort_stats("cumulative")
    st.print_stats("/tmp/src/app/", 60)
    st.print_callers("_instance|encoders.py.*jsonable_encoder|fetchall")
    print(s.getvalue())


main()
