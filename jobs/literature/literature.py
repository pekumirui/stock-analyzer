from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import anthropic
import httpx
from sqlalchemy.engine import Engine

from app import config
from app.lake.decisions import ipv4_client
from app.literature import additions, arxiv, batch, citations, jalc, openalex, store
from app.literature.db import IdKind, State, job_lock, open_engine
from app.literature.embed import Embedder
from app.literature.fetch import from_arxiv, from_openalex
from app.literature.judge import Judge
from app.literature.openalex import OpenAlex, Spent
from app.literature.related import relate
from app.literature.store import Pending
from app.literature.venues import chosen
from app.literature.web import Blocked, FetchError, Site, http_client

STEPS = ("add", "collect", "judge", "cite", "fetch", "convert", "relate")
DAILY_STEPS = ("add", "collect", "judge", "cite", "fetch", "relate")
MAX_ERRORS = 3
NO_KEY = "OPENALEX_API_KEY が無いので"


@dataclass(frozen=True)
class Sites:
    arxiv: Site
    jalc: Site
    openalex: OpenAlex | None

    @classmethod
    def over(cls, client: httpx.Client, **timing: Callable[..., float | None]) -> Sites:
        key = config.OPENALEX_API_KEY
        return cls(Site(client, **timing), Site(client, **timing), OpenAlex(Site(client, **timing), key) if key else None)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="市場予想の論文の書誌を集め、関係があるかを判定し、引用・本文・関連する論文を literature.db に入れる（KAB-961）")
    ap.add_argument("--steps", default=",".join(DAILY_STEPS), help="流す手順。カンマ区切りで add, collect, judge, cite, fetch, convert, relate。convert は従量課金の Batch に PDF を送り、前の回の結果を受け取る。省略では流さない")
    ap.add_argument("--venues", default="", help="collect が読む場所。venues.json の key か取り方（arxiv, openalex, jalc）をカンマ区切りで。省略で全部")
    ap.add_argument("--limit", type=int, default=0, help="judge・fetch・convert・relate がそれぞれ新しく扱う論文の数。0 で全部")
    ap.add_argument("--since", type=date.fromisoformat, help="collect がこの日（YYYY-MM-DD）以降に出た・直った論文を取る。省略すると arXiv は前回の続き、ほかは 2024 年以降を全部読み直す")
    args = ap.parse_args(argv)
    args.steps = _names(args.steps)
    if not args.steps or set(args.steps) - set(STEPS):
        ap.error(f"--steps は {', '.join(STEPS)} から選ぶ")
    try:
        args.venues = chosen(_names(args.venues))
    except ValueError as e:
        ap.error(str(e))
    if args.limit < 0:
        ap.error("--limit must be >= 0")
    return args


def _names(value: str) -> list[str]:
    return [s.strip() for s in value.split(",") if s.strip()]


def run_add(engine: Engine, sites: Sites) -> dict[str, int]:
    out = Counter(added=0, unknown=0, errors=0)
    look_ups = {IdKind.ARXIV: partial(arxiv.by_numbers, sites.arxiv)}
    if sites.openalex:
        look_ups[IdKind.DOI] = partial(openalex.by_dois, sites.openalex)
    for kind, numbers in additions.waiting(engine).items():
        if kind not in look_ups:
            print(f"add skip {NO_KEY} {kind.value} {len(numbers)} 本を足さない", flush=True)
            continue
        try:
            tally = additions.take(engine, kind, numbers, look_ups[kind])
        except Spent as e:
            print(f"add stopped {e}（残りは次の回）", flush=True)
        except (Blocked, FetchError) as e:
            print(f"add error {e}", flush=True)
            out["errors"] += 1
        else:
            out.update(added=tally.added, unknown=tally.unknown)
    return dict(out)


def run_collect(engine: Engine, sites: Sites, args: argparse.Namespace) -> dict[str, int]:
    out = {"new": 0, "renewed": 0, "errors": 0}
    readers = {"arxiv": partial(arxiv.collect, sites.arxiv), "jalc": partial(jalc.collect, sites.jalc)}
    if sites.openalex:
        readers["openalex"] = partial(openalex.collect, sites.openalex)
    arxiv_since = arxiv.default_since(engine)
    for venue in args.venues:
        if not venue.ids:
            continue
        if venue.via not in readers:
            print(f"collect skip venue={venue.key} {NO_KEY}読まない", flush=True)
            continue
        since = args.since or (arxiv_since if venue.via == "arxiv" else date.fromisoformat(venue.since))
        try:
            records = readers[venue.via](venue, since)
        except Spent as e:
            print(f"collect stopped venue={venue.key} {e}（残りは次の回）", flush=True)
            continue
        except (Blocked, FetchError, arxiv.TooDeep) as e:
            print(f"collect error venue={venue.key} {e}", flush=True)
            out["errors"] += 1
            continue
        added = [store.put_record(engine, record) for record in records]
        new = sum(a.created for a in added)
        out["new"] += new
        out["renewed"] += sum(a.renewed for a in added)
        print(f"collect {venue.key} since={since} seen={len(records)} new={new}", flush=True)
    return out


def run_judge(engine: Engine, args: argparse.Namespace, judge: Judge | None) -> dict[str, int]:
    if not config.GEMINI_API_KEY:
        print("GEMINI_API_KEY が無いので judge は何もしない", flush=True)
        return {}
    tally = (judge or Judge(ipv4_client(), config.GEMINI_API_KEY)).run(engine, args.limit)
    if tally.stopped:
        print(f"judge stopped={tally.stopped}（残りは次の回）", flush=True)
    return {"judged": tally.judged, "rejected_by_api": tally.rejected, "errors": tally.errors}


def run_cite(engine: Engine, sites: Sites) -> dict[str, int]:
    if not sites.openalex:
        print(f"{NO_KEY} cite は何もしない", flush=True)
        return {}
    try:
        tally = citations.link(engine, sites.openalex)
    except Spent as e:
        print(f"cite stopped {e}（残りは次の回）", flush=True)
        return {}
    except (Blocked, FetchError) as e:
        print(f"cite error {e}", flush=True)
        return {"errors": 1}
    return {"cited": tally.cited, "not_in_openalex": tally.unknown, "classics": tally.classics}


def _fetch_from(name: str, engine: Engine, works: list[Pending], fetch: Callable[[Pending], State], out: Counter[str]) -> None:
    in_a_row = 0
    for work in works:
        try:
            state = fetch(work)
        except Spent as e:
            print(f"fetch stopped {e}（残りは次の回）", flush=True)
            return
        except Blocked as e:
            print(f"fetch stopped {e}（残りは次の回）", flush=True)
            out["errors"] += 1
            return
        except FetchError as e:
            store.record_failure(engine, work.work_id, str(e), give_up=State.NO_TEXT)
            print(f"fetch error work_id={work.work_id} {e}", flush=True)
            out["errors"] += 1
            in_a_row += 1
            if in_a_row >= MAX_ERRORS:
                print(f"fetch stopped {name} から続けて取れない（残りは次の回）", flush=True)
                return
            continue
        in_a_row = 0
        out[{State.READY: "fetched", State.HAS_PDF: "pdf", State.NO_TEXT: "none"}[state]] += 1
        print(f"fetch {state.value} work_id={work.work_id} from={name}", flush=True)


def _stored_pdfs(api: OpenAlex, works: list[Pending]) -> dict[int, str]:
    owner = {number: work.work_id for work in works for number in work.openalex}
    having = (openalex.short_id(w["id"]) for w in api.works_by("openalex", owner, also=",has_content.pdf:true", fields="id"))
    return {owner[number]: number for number in having if number in owner}


def run_fetch(engine: Engine, sites: Sites, args: argparse.Namespace) -> dict[str, int]:
    out = Counter(fetched=0, pdf=0, none=0, errors=0)
    works = store.awaiting_text(engine, args.limit)
    _fetch_from("arxiv", engine, [w for w in works if w.arxiv], partial(from_arxiv, engine, sites.arxiv), out)
    others = [w for w in works if not w.arxiv]
    api = sites.openalex
    if others and api is None:
        print(f"{NO_KEY} arXiv に無い {len(others)} 本の本文は取らない", flush=True)
    elif others:
        try:
            stored = _stored_pdfs(api, others)
        except Spent as e:
            print(f"fetch stopped {e}（残りは次の回）", flush=True)
        except (Blocked, FetchError) as e:
            print(f"fetch stopped {e}（残りは次の回）", flush=True)
            out["errors"] += 1
        else:
            _fetch_from("openalex", engine, others, lambda w: from_openalex(engine, api, w, stored.get(w.work_id)), out)
    return dict(out)


def run_convert(engine: Engine, args: argparse.Namespace, claude: anthropic.Anthropic | None) -> dict[str, int]:
    if not config.ANTHROPIC_API_KEY:
        print("ANTHROPIC_API_KEY が無いので convert は何もしない", flush=True)
        return {}
    tally = batch.run(engine, claude or anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY), args.limit)
    if tally.stopped:
        print(f"convert stopped={tally.stopped}（残りは次の回）", flush=True)
    return {"converted": tally.converted, "review": tally.review, "unconverted": tally.failed, "again": tally.again,
            "batch_waiting": tally.waiting, "batch_sent": tally.sent, "tokens_in": tally.tokens["in"],
            "tokens_out": tally.tokens["out"], "errors": tally.errors}


def run_relate(engine: Engine, args: argparse.Namespace, embedder: Embedder | None) -> dict[str, int]:
    if not config.GEMINI_API_KEY:
        print("GEMINI_API_KEY が無いので relate は新しい論文を読まない", flush=True)
    elif embedder is None:
        embedder = Embedder(ipv4_client(), config.GEMINI_API_KEY)
    tally = relate(engine, embedder if config.GEMINI_API_KEY else None, args.limit)
    if tally.stopped:
        print(f"relate stopped={tally.stopped}（残りは次の回）", flush=True)
    return {"embedded": tally.embedded, "relinked": tally.changed, "errors": tally.errors}


def main(argv: list[str] | None = None, *, sites: Sites | None = None, judge: Judge | None = None,
         claude: anthropic.Anthropic | None = None, embedder: Embedder | None = None) -> int:
    args = parse_args(argv)
    with job_lock() as held:
        if not held:
            print("busy literature はほかの回が動いている。何もせずに終わる", flush=True)
            return 0
        engine = open_engine()
        sites = sites or Sites.over(http_client())
        done = Counter(errors=0)
        runs = {
            "add": lambda: run_add(engine, sites),
            "collect": lambda: run_collect(engine, sites, args),
            "judge": lambda: run_judge(engine, args, judge),
            "cite": lambda: run_cite(engine, sites),
            "fetch": lambda: run_fetch(engine, sites, args),
            "convert": lambda: run_convert(engine, args, claude),
            "relate": lambda: run_relate(engine, args, embedder),
        }
        for step in STEPS:
            if step in args.steps:
                done.update(runs[step]())
        summary = " ".join(f"{k}={v}" for k, v in done.items())
        states = " ".join(f"{s.value}={n}" for s, n in store.counts(engine).items())
        print(f"literature done {summary} | {states}", flush=True)
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
