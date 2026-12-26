from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy.engine import Engine

from app import config
from app.lake.decisions import ipv4_client
from app.literature import arxiv, store
from app.literature.db import State, job_lock, open_engine
from app.literature.fetch import fetch
from app.literature.judge import Judge
from app.literature.venues import venues
from app.literature.web import Blocked, FetchError, Site, http_client

STEPS = ("collect", "judge", "fetch")
COLLECTORS = {"arxiv": arxiv.collect}
MAX_ERRORS = 3


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="市場予想の論文の書誌を集め、関係があるかを判定し、本文を literature.db に入れる（KAB-961）")
    ap.add_argument("--steps", default=",".join(STEPS), help="流す手順。カンマ区切りで collect, judge, fetch")
    ap.add_argument("--limit", type=int, default=0, help="judge と fetch がそれぞれ扱う論文の数。0 で全部")
    ap.add_argument("--since", type=date.fromisoformat, help="collect がこの日（YYYY-MM-DD）以降に出た・直った論文を取る。省略で前回の続き")
    args = ap.parse_args(argv)
    args.steps = [s.strip() for s in args.steps.split(",") if s.strip()]
    if not args.steps or set(args.steps) - set(STEPS):
        ap.error(f"--steps は {', '.join(STEPS)} から選ぶ")
    if args.limit < 0:
        ap.error("--limit must be >= 0")
    return args


def run_collect(engine: Engine, site: Site, args: argparse.Namespace) -> dict[str, int]:
    out = {"new": 0, "renewed": 0, "errors": 0}
    since = args.since or arxiv.default_since(engine)
    for venue in venues().values():
        try:
            records = COLLECTORS[venue.via](site, venue, since)
        except (Blocked, FetchError, arxiv.TooDeep) as e:
            print(f"collect error venue={venue.key} {e}", flush=True)
            out["errors"] += 1
            continue
        for record in records:
            added = store.put_record(engine, record)
            out["new"] += added.created
            out["renewed"] += added.renewed
        print(f"collect {venue.key} since={since} seen={len(records)}", flush=True)
    return out


def run_judge(engine: Engine, args: argparse.Namespace, judge: Judge | None) -> dict[str, int]:
    if not config.GEMINI_API_KEY:
        print("GEMINI_API_KEY が無いので judge は何もしない", flush=True)
        return {}
    tally = (judge or Judge(ipv4_client(), config.GEMINI_API_KEY)).run(engine, args.limit)
    if tally.stopped:
        print(f"judge stopped={tally.stopped}（残りは次の回）", flush=True)
    return {"judged": tally.judged, "rejected_by_api": tally.rejected, "errors": tally.errors}


def run_fetch(engine: Engine, site: Site, args: argparse.Namespace) -> dict[str, int]:
    out = {"fetched": 0, "pdf": 0, "none": 0, "errors": 0}
    names = {State.READY: "fetched", State.HAS_PDF: "pdf", State.NO_TEXT: "none"}
    in_a_row = 0
    for work in store.awaiting_text(engine, args.limit):
        try:
            state = fetch(engine, site, work)
        except Blocked as e:
            print(f"fetch stopped {e}（残りは次の回）", flush=True)
            out["errors"] += 1
            break
        except FetchError as e:
            store.record_failure(engine, work.work_id, str(e), give_up=State.NO_TEXT)
            print(f"fetch error work_id={work.work_id} {e}", flush=True)
            out["errors"] += 1
            in_a_row += 1
            if in_a_row >= MAX_ERRORS:
                print("fetch stopped 続けて取れない（残りは次の回）", flush=True)
                break
            continue
        in_a_row = 0
        out[names[state]] += 1
        print(f"fetch {state.value} work_id={work.work_id} arxiv={work.arxiv}v{work.arxiv_version}", flush=True)
    return out


def main(argv: list[str] | None = None, *, site: Site | None = None, judge: Judge | None = None) -> int:
    args = parse_args(argv)
    with job_lock() as held:
        if not held:
            print("busy literature はほかの回が動いている。何もせずに終わる", flush=True)
            return 0
        engine = open_engine()
        site = site or Site(http_client())
        done: dict[str, int] = {}
        runs = {
            "collect": lambda: run_collect(engine, site, args),
            "judge": lambda: run_judge(engine, args, judge),
            "fetch": lambda: run_fetch(engine, site, args),
        }
        for step in STEPS:
            if step in args.steps:
                for name, n in runs[step]().items():
                    done[name] = done.get(name, 0) + n
        done = {"errors": 0} | done
        summary = " ".join(f"{k}={v}" for k, v in done.items())
        states = " ".join(f"{s.value}={n}" for s, n in store.counts(engine).items())
        print(f"literature done {summary} | {states}", flush=True)
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
