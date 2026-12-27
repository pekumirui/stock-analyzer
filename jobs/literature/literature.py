from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from functools import partial
from itertools import groupby
from math import inf
from pathlib import Path
from typing import TypeVar

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import anthropic
import httpx
from sqlalchemy.engine import Engine

from app import config
from app.lake.decisions import ipv4_client
from app.literature import additions, arxiv, batch, citations, jalc, jstage, openalex, store
from app.literature.db import IdKind, Lane, State, lane, open_engine
from app.literature.embed import Embedder
from app.literature.fetch import OutOfTime, figures, from_arxiv, from_openalex
from app.literature.judge import Judge
from app.literature.openalex import OpenAlex, Spent
from app.literature.related import relate
from app.literature.store import AwaitedFigures, Pending, Record
from app.literature.venues import Venue, chosen
from app.literature.web import GENTLE, Blocked, FetchError, Site, http_client

STEPS = ("add", "collect", "judge", "cite", "fetch", "pdf", "jstage", "figures", "convert", "relate")
ONLY_WHEN_NAMED = ("jstage", "convert")
MAX_ERRORS = 3
W = TypeVar("W", Pending, AwaitedFigures, jstage.Waiting)
NO_KEY = "OPENALEX_API_KEY が無いので"


FETCHED = {State.READY: "fetched", State.HAS_PDF: "pdf", State.NO_TEXT: "none", None: "changed"}


@dataclass(frozen=True)
class Sites:
    arxiv: Site
    jalc: Site
    jstage: Site
    openalex: OpenAlex | None

    @classmethod
    def over(cls, client: httpx.Client, **timing: Callable[..., float | None]) -> Sites:
        key = config.OPENALEX_API_KEY
        return cls(Site(client, **timing), Site(client, **timing), Site(client, **timing, pace=GENTLE),
                   OpenAlex(Site(client, **timing), key) if key else None)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="市場予想の論文の書誌を集め、関係があるかを判定し、引用・本文・関連する論文を literature.db に入れる（KAB-961）")
    ap.add_argument("--steps", default=",".join(s for s in STEPS if s not in ONLY_WHEN_NAMED), help="流す手順。カンマ区切りで add, collect, judge, cite, fetch（arXiv の本文）, pdf（OpenAlex の PDF）, jstage（J-STAGE の PDF）, figures（arXiv の図）, convert, relate。相手ごとのロックをほかの回が持っていれば、その手順だけ飛ばす。jstage は OpenAlex に無い論文だけを、1 日 25 本まで取る。convert は従量課金の Batch に PDF を送り、前の回の結果を受け取る。省略では、jstage と convert を流さない")
    ap.add_argument("--venues", default="", help="collect が読む場所。venues.json の key か取り方（arxiv, openalex, jalc）をカンマ区切りで。省略で全部")
    ap.add_argument("--limit", type=int, default=0, help="judge・fetch・pdf・jstage・figures・convert・relate がそれぞれ新しく扱う論文の数。0 で全部")
    ap.add_argument("--minutes", type=int, default=0, help="fetch・pdf・jstage・figures は、始めてからこの分数を過ぎたら残りを次の回に任せる。0 で終わるまで")
    ap.add_argument("--since", type=date.fromisoformat, help="collect がこの日（YYYY-MM-DD）以降に出た・直った論文を取る。省略すると arXiv は前回の続き、ほかは 2024 年以降を全部読み直す")
    args = ap.parse_args(argv)
    args.steps = _names(args.steps)
    if not args.steps or set(args.steps) - set(STEPS):
        ap.error(f"--steps は {', '.join(STEPS)} から選ぶ")
    try:
        args.venues = chosen(_names(args.venues))
    except ValueError as e:
        ap.error(str(e))
    if args.limit < 0 or args.minutes < 0:
        ap.error("--limit と --minutes は 0 以上")
    return args


def _names(value: str) -> list[str]:
    return [s.strip() for s in value.split(",") if s.strip()]


@contextmanager
def _alone(step: str, name: Lane, site: Site | None = None) -> Iterator[bool]:
    with lane(name) as held:
        if not held:
            print(f"busy {step} は飛ばす（{name.value} をほかの回が使っている）", flush=True)
        elif site:
            site.rest()
        yield held


def _add(engine: Engine, kind: IdKind, numbers: list[str], look_up: additions.LookUp) -> dict[str, int]:
    try:
        tally = additions.take(engine, kind, numbers, look_up)
    except Spent as e:
        print(f"add stopped {e}（残りは次の回）", flush=True)
    except (Blocked, FetchError) as e:
        print(f"add error {e}", flush=True)
        return {"errors": 1}
    else:
        return {"added": tally.added, "unknown": tally.unknown}
    return {}


def run_add(engine: Engine, sites: Sites) -> dict[str, int]:
    out = Counter(added=0, unknown=0, errors=0)
    look_ups = {IdKind.ARXIV: (Lane.ARXIV, sites.arxiv, partial(arxiv.by_numbers, sites.arxiv))}
    if sites.openalex:
        look_ups[IdKind.DOI] = (Lane.OPENALEX, sites.openalex.site, partial(openalex.by_dois, sites.openalex))
    for kind, numbers in additions.waiting(engine).items():
        if kind not in look_ups:
            print(f"add skip {NO_KEY} {kind.value} {len(numbers)} 本を足さない", flush=True)
            continue
        name, site, look_up = look_ups[kind]
        with _alone("add", name, site) as held:
            if held:
                out.update(_add(engine, kind, numbers, look_up))
    return dict(out)


def _collect(engine: Engine, read: Callable[[Venue, date], list[Record]], venue: Venue, since: date, out: Counter[str]) -> None:
    try:
        records = read(venue, since)
    except Spent as e:
        print(f"collect stopped venue={venue.key} {e}（残りは次の回）", flush=True)
        return
    except (Blocked, FetchError, arxiv.TooDeep) as e:
        print(f"collect error venue={venue.key} {e}", flush=True)
        out["errors"] += 1
        return
    added = [store.put_record(engine, record) for record in records]
    new = sum(a.created for a in added)
    out.update(new=new, renewed=sum(a.renewed for a in added))
    print(f"collect {venue.key} since={since} seen={len(records)} new={new}", flush=True)


def run_collect(engine: Engine, sites: Sites, args: argparse.Namespace) -> dict[str, int]:
    out = Counter(new=0, renewed=0, errors=0)
    readers = {Lane.ARXIV: (sites.arxiv, partial(arxiv.collect, sites.arxiv)), Lane.JALC: (sites.jalc, partial(jalc.collect, sites.jalc))}
    if sites.openalex:
        readers[Lane.OPENALEX] = (sites.openalex.site, partial(openalex.collect, sites.openalex))
    for via, together in groupby((v for v in args.venues if v.ids), key=lambda v: Lane(v.via)):
        if via not in readers:
            print(f"collect skip {', '.join(v.key for v in together)} {NO_KEY}読まない", flush=True)
            continue
        site, read = readers[via]
        with _alone("collect", via, site) as held:
            newest = arxiv.default_since(engine)
            for venue in together if held else ():
                since = args.since or (newest if via is Lane.ARXIV else date.fromisoformat(venue.since))
                _collect(engine, read, venue, since, out)
    return dict(out)


def run_judge(engine: Engine, args: argparse.Namespace, judge: Judge | None) -> dict[str, int]:
    if listed := store.settle_borderline(engine):
        print(f"judge listed={listed} 今の基準で borderline から載せた", flush=True)
    if not config.GEMINI_API_KEY:
        print("GEMINI_API_KEY が無いので judge は何もしない", flush=True)
        return {}
    tally = (judge or Judge(ipv4_client(), config.GEMINI_API_KEY)).run(engine, args.limit)
    if tally.stopped:
        print(f"judge stopped={tally.stopped}（残りは次の回）", flush=True)
    return {"judged": tally.judged, "rejected_by_api": tally.rejected, "errors": tally.errors}


def run_cite(engine: Engine, api: OpenAlex) -> dict[str, int]:
    try:
        tally = citations.link(engine, api)
    except Spent as e:
        print(f"cite stopped {e}（残りは次の回）", flush=True)
        return {}
    except (Blocked, FetchError) as e:
        print(f"cite error {e}", flush=True)
        return {"errors": 1}
    return {"cited": tally.cited, "not_in_openalex": tally.unknown, "classics": tally.classics}


def _each(step: str, works: Iterable[W], fetch: Callable[[W], str], failed: Callable[[W, str], object],
          out_of_time: Callable[[], bool]) -> Counter[str]:
    out = Counter(errors=0)
    in_a_row = 0
    for work in works:
        try:
            if out_of_time():
                raise OutOfTime
            got = fetch(work)
        except OutOfTime:
            print(f"{step} stopped 決めた時間を使った（残りは次の回）", flush=True)
            break
        except Spent as e:
            print(f"{step} stopped {e}（残りは次の回）", flush=True)
            break
        except Blocked as e:
            print(f"{step} stopped {e}（残りは次の回）", flush=True)
            out["errors"] += 1
            break
        except FetchError as e:
            failed(work, str(e))
            print(f"{step} error work_id={work.work_id} {e}", flush=True)
            out["errors"] += 1
            in_a_row += 1
            if in_a_row >= MAX_ERRORS:
                print(f"{step} stopped 続けて取れない（残りは次の回）", flush=True)
                break
            continue
        in_a_row = 0
        out[got] += 1
        print(f"{step} {got} work_id={work.work_id}", flush=True)
    return out


def _noted(engine: Engine, give_up: State) -> Callable[[Pending | AwaitedFigures, str], object]:
    return lambda work, reason: store.record_failure(engine, work.work_id, reason, give_up=give_up, unchanged_since=work.updated_at)


def run_fetch(engine: Engine, sites: Sites, args: argparse.Namespace, out_of_time: Callable[[], bool]) -> dict[str, int]:
    return _each("fetch", store.awaiting_text(engine, args.limit),
                 lambda work: FETCHED[from_arxiv(engine, sites.arxiv, work)], _noted(engine, State.NO_TEXT), out_of_time)


def _stored_pdfs(api: OpenAlex, works: list[Pending]) -> dict[int, str]:
    owner = {number: work.work_id for work in works for number in work.openalex}
    having = (openalex.short_id(w["id"]) for w in api.works_by("openalex", owner, also=",has_content.pdf:true", fields="id"))
    return {owner[number]: number for number in having if number in owner}


def run_pdf(engine: Engine, api: OpenAlex, args: argparse.Namespace, out_of_time: Callable[[], bool]) -> dict[str, int]:
    works = store.awaiting_text(engine, args.limit, on_arxiv=False)
    try:
        stored = _stored_pdfs(api, works)
    except Spent as e:
        print(f"pdf stopped {e}（残りは次の回）", flush=True)
        return {}
    except (Blocked, FetchError) as e:
        print(f"pdf stopped {e}（残りは次の回）", flush=True)
        return {"errors": 1}
    return _each("pdf", works, lambda work: FETCHED[from_openalex(engine, api, work, stored.get(work.work_id))],
                 _noted(engine, State.NO_TEXT), out_of_time)


def run_jstage(engine: Engine, site: Site, args: argparse.Namespace, out_of_time: Callable[[], bool]) -> dict[str, int]:
    shelf = jstage.Shelf(site)
    return _each("jstage", jstage.waiting(engine, args.limit), lambda work: FETCHED[jstage.take(engine, shelf, work)],
                 lambda work, reason: None, out_of_time)


def run_figures(engine: Engine, sites: Sites, args: argparse.Namespace, out_of_time: Callable[[], bool]) -> dict[str, int]:
    texts = Counter()

    def texts_first() -> Iterator[AwaitedFigures]:
        for work_id in store.awaiting_figures(engine, args.limit):
            if "fetch" in args.steps and store.awaiting_text(engine, 1):
                texts.update(run_fetch(engine, sites, args, out_of_time))
            if found := store.awaited(engine, work_id):
                yield found

    out = _each("figures", texts_first(), lambda work: "changed" if figures(engine, sites.arxiv, work, out_of_time) is None else "drawn",
                _noted(engine, State.READY), out_of_time)
    return out + texts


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
    engine = open_engine()
    sites = sites or Sites.over(http_client())
    api, clock = sites.openalex, sites.arxiv.clock
    until = clock() + args.minutes * 60 if args.minutes else inf

    def out_of_time() -> bool:
        return clock() >= until

    steps: dict[str, tuple[Lane, Site | None, Callable[[], dict[str, int]]]] = {
        "judge": (Lane.JUDGE, None, lambda: run_judge(engine, args, judge)),
        "fetch": (Lane.ARXIV, sites.arxiv, lambda: run_fetch(engine, sites, args, out_of_time)),
        "jstage": (Lane.JSTAGE, sites.jstage, lambda: run_jstage(engine, sites.jstage, args, out_of_time)),
        "figures": (Lane.ARXIV, sites.arxiv, lambda: run_figures(engine, sites, args, out_of_time)),
        "convert": (Lane.CONVERT, None, lambda: run_convert(engine, args, claude)),
        "relate": (Lane.RELATE, None, lambda: run_relate(engine, args, embedder)),
    }
    if api:
        steps["cite"] = (Lane.OPENALEX, api.site, lambda: run_cite(engine, api))
        steps["pdf"] = (Lane.OPENALEX, api.site, lambda: run_pdf(engine, api, args, out_of_time))
    done = Counter(errors=0)
    for step in (s for s in STEPS if s in args.steps):
        if step == "add":
            done.update(run_add(engine, sites))
        elif step == "collect":
            done.update(run_collect(engine, sites, args))
        elif step not in steps:
            print(f"{NO_KEY} {step} は何もしない", flush=True)
        else:
            name, site, run = steps[step]
            with _alone(step, name, site) as held:
                done.update(run() if held else {})
    summary = " ".join(f"{k}={v}" for k, v in done.items())
    states = " ".join(f"{s.value}={n}" for s, n in store.counts(engine).items())
    print(f"literature done steps={','.join(args.steps)} {summary} | {states}", flush=True)
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
