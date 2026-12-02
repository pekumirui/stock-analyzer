import argparse
import json
import os
import statistics
import subprocess
import sys

BASE = "https://kabukpi.com"

TARGETS = [
    "/api/chart/72030",
    "/api/earnings?date=2026-11-13",
    "/api/earnings-performance/72030",
    "/api/earnings/calendar?month=2026-11",
    "/api/earnings/detail/72030",
    "/api/holders/activity",
    "/api/holders/search?q=%E9%87%8E%E6%9D%91",
    "/api/holders/E03810",
    "/api/pts",
    "/api/ranking/earnings-perf",
    "/api/screener",
    "/api/stock/filings/170857/documents/0",
    "/api/stock/pdf/20260730503849",
    "/api/stock/72030/decks",
    "/api/stock/72030/filings",
    "/api/stock/72030/financials",
    "/api/stock/72030/holders",
    "/api/stock/72030/overview",
    "/api/stocks/search?q=%E3%83%88%E3%83%A8%E3%82%BF",
    "/api/supply/companies",
    "/api/supply/countries/crude",
    "/api/supply/graph",
    "/api/supply/monthly/crude",
    "/api/topix",
    "/api/v1/tables",
    "/api/v1/tables/publications",
    "/api/v1/tables/99360",
    "/api/v1/tables/99360/2026",
]


def attack(path: str, rate: int, n: int, timeout: str) -> list[dict]:
    target = (
        f"GET {BASE}{path}\n"
        f"CF-Access-Client-Id: {os.environ['CF_ACCESS_CLIENT_ID']}\n"
        f"CF-Access-Client-Secret: {os.environ['CF_ACCESS_CLIENT_SECRET']}\n"
    )
    duration = f"{max(1, round(n / rate * 1000))}ms"
    hits = subprocess.run(
        ["vegeta", "attack", f"-rate={rate}", f"-duration={duration}", f"-timeout={timeout}", "-max-workers=1"],
        input=target.encode(), capture_output=True, check=True,
    ).stdout
    lines = subprocess.run(["vegeta", "encode", "--to=json"], input=hits, capture_output=True, check=True).stdout
    return [json.loads(x) for x in lines.splitlines()]


def summarize(path: str, results: list[dict]) -> dict:
    results.sort(key=lambda r: r["seq"])
    ms = [r["latency"] / 1e6 for r in results]
    warm = sorted(ms[1:]) or ms
    return {
        "path": path,
        "n": len(ms),
        "first_ms": round(ms[0]),
        "p50_ms": round(statistics.median(warm)),
        "max_ms": round(max(warm)),
        "bytes": results[-1]["bytes_in"],
        "codes": sorted({r["code"] for r in results}),
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--rate", type=int, default=2)
    p.add_argument("-n", type=int, default=6)
    p.add_argument("--timeout", default="60s")
    p.add_argument("--only", nargs="*")
    a = p.parse_args()
    for path in [t for t in TARGETS if not a.only or any(o in t for o in a.only)]:
        print(json.dumps(summarize(path, attack(path, a.rate, a.n, a.timeout)), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    sys.exit(main())
