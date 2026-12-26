from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import uuid4

import anthropic
from anthropic.types.messages import MessageBatch
from anthropic.types.messages.batch_create_params import Request
from sqlalchemy.engine import Engine

from app.literature import convert, store
from app.literature.convert import Answer, ConversionFailed, Part, Result, Source
from app.literature.db import JST, State

MAX_PART_BYTES = 22 * 1024 * 1024
MAX_BATCH_BYTES = 64 * 1024 * 1024
KEY_CHARS = 32
UNSENT = "unsent"
CLOCK_SLACK = timedelta(minutes=5)
NAME = re.compile(r"w\d+-([0-9a-f]{32})-(\d+)-(\d+)")


@dataclass
class Tally:
    converted: int = 0
    review: int = 0
    failed: int = 0
    again: int = 0
    waiting: int = 0
    sent: int = 0
    errors: int = 0
    stopped: str = ""
    tokens: dict[str, int] = field(default_factory=lambda: {"in": 0, "out": 0})


@dataclass
class Received:
    answers: list[Answer] = field(default_factory=list)
    invalid: str = ""
    again: str = ""


def _name(work_id: int, sha256: str, part: Part) -> str:
    return f"w{work_id}-{sha256[:KEY_CHARS]}-{part.first}-{part.last}"


def _fitting(source: Source, part: Part) -> Iterator[tuple[Part, bytes]]:
    data = convert.part_pdf(source, part)
    if len(data) <= MAX_PART_BYTES:
        yield part, data
    elif part.first == part.last:
        raise ConversionFailed(f"p.{part.first} だけで {len(data)} バイトあり、Batch に載らない")
    else:
        middle = (part.first + part.last) // 2
        yield from _fitting(source, Part(part.first, middle))
        yield from _fitting(source, Part(middle + 1, part.last))


def _requests(work_id: int, data: bytes) -> list[Request]:
    source, sha256 = convert.read_pdf(data), convert.digest(data)
    return [
        Request(custom_id=_name(work_id, sha256, part), params={
            "model": convert.MODEL,
            "max_tokens": convert.MAX_OUTPUT_TOKENS,
            "output_config": {"effort": convert.EFFORT},
            "system": convert.SYSTEM,
            "messages": [{"role": "user", "content": [
                {"type": "document", "source": {
                    "type": "base64", "media_type": "application/pdf", "data": base64.standard_b64encode(cut).decode("ascii")}},
                {"type": "text", "text": convert.request_text(source, part, with_text=False)},
            ]}],
        })
        for plan in convert.plan(source) for part, cut in _fitting(source, plan)
    ]


def _bytes(requests: list[Request]) -> int:
    return sum(len(r["params"]["messages"][0]["content"][0]["source"]["data"]) for r in requests)


def _groups(engine: Engine, limit: int, tally: Tally) -> Iterator[tuple[list[int], list[Request]]]:
    work_ids: list[int] = []
    requests: list[Request] = []
    for work in store.awaiting_conversion(engine, limit):
        waiting = store.waiting_pdf(engine, work.work_id)
        try:
            if waiting is None:
                raise ConversionFailed("original.pdf が無い")
            more = _requests(work.work_id, waiting.data)
        except ConversionFailed as e:
            store.record_failure(engine, work.work_id, str(e), give_up=State.HAS_PDF, unchanged_since=work.updated_at)
            print(f"convert failed work_id={work.work_id} {e}", flush=True)
            tally.failed += 1
            continue
        if requests and _bytes(requests) + _bytes(more) > MAX_BATCH_BYTES:
            yield work_ids, requests
            work_ids, requests = [], []
        work_ids.append(work.work_id)
        requests += more
    if requests:
        yield work_ids, requests


def send(engine: Engine, client: anthropic.Anthropic, tally: Tally, limit: int = 0) -> None:
    for work_ids, requests in _groups(engine, limit, tally):
        intent = f"{UNSENT}-{len(requests)}-{uuid4().hex}"
        store.batch_sent(engine, intent, work_ids)
        try:
            batch = client.with_options(max_retries=0).messages.batches.create(requests=requests)
        except anthropic.APIStatusError as e:
            if e.status_code < 500:
                store.batch_unsent(engine, intent)
            tally.stopped = f"{e.status_code} {e.message[:200]}"
        except anthropic.APIConnectionError as e:
            tally.stopped = type(e).__name__
        else:
            store.batch_named(engine, intent, batch.id)
            tally.sent += len(work_ids)
            print(f"convert sent batch={batch.id} works={len(work_ids)} parts={len(requests)}", flush=True)
            continue
        tally.errors += 1
        return


def _requested(batch: MessageBatch) -> int:
    n = batch.request_counts
    return n.processing + n.succeeded + n.errored + n.canceled + n.expired


def _really_sent(engine: Engine, client: anthropic.Anthropic, opened: store.OpenBatch) -> str | None:
    known = store.batch_ids(engine)
    count = int(opened.batch_id.split("-")[1])
    since = opened.sent_at.replace(tzinfo=JST) - CLOCK_SLACK
    for batch in client.messages.batches.list(limit=100):
        if batch.created_at < since:
            return None
        if batch.id not in known and _requested(batch) == count:
            store.batch_named(engine, opened.batch_id, batch.id)
            return batch.id
    return None


def _received(client: anthropic.Anthropic, batch_id: str, tally: Tally) -> dict[str, Received]:
    out: dict[str, Received] = {}
    for line in client.messages.batches.results(batch_id):
        name = NAME.fullmatch(line.custom_id)
        if name is None:
            continue
        got, part = out.setdefault(name[1], Received()), Part(int(name[2]), int(name[3]))
        match line.result.type:
            case "succeeded":
                message = line.result.message
                text = "".join(block.text for block in message.content if block.type == "text")
                got.answers.append(Answer(part, text, message.stop_reason or ""))
                tally.tokens["in"] += message.usage.input_tokens
                tally.tokens["out"] += message.usage.output_tokens
            case "errored":
                error = line.result.error.error
                if error.type == "invalid_request_error" and "credit balance" not in error.message:
                    got.invalid = f"p.{part.first}-{part.last} {error.message}"
                else:
                    got.again = f"{error.type} {error.message}"
            case other:
                got.again = other
    return out


def _settle(engine: Engine, work_id: int, received: dict[str, Received], tally: Tally) -> bool:
    waiting = store.waiting_pdf(engine, work_id)
    sha256 = convert.digest(waiting.data) if waiting else ""
    got = received.get(sha256[:KEY_CHARS]) if waiting else None
    if got is None:
        outcome = convert.Outcome(Result.STALE, "PDF か状態が変わった")
    elif got.invalid:
        store.record_failure(engine, work_id, got.invalid, give_up=State.HAS_PDF, unchanged_since=waiting.updated_at)
        outcome = convert.Outcome(Result.FAILED, got.invalid)
    elif got.again:
        outcome = convert.Outcome(Result.STALE, got.again)
    else:
        outcome = convert.settle(engine, work_id, sha256, got.answers)
    tally.converted += outcome.result in (Result.SAVED, Result.REVIEW)
    tally.review += outcome.result is Result.REVIEW
    tally.failed += outcome.result is Result.FAILED
    tally.again += outcome.result is Result.STALE
    print(f"convert {outcome.result.value} work_id={work_id} {outcome.reason}".rstrip(), flush=True)
    return outcome.result in (Result.SAVED, Result.REVIEW)


def collect(engine: Engine, client: anthropic.Anthropic, tally: Tally) -> None:
    for opened in store.open_batches(engine):
        batch_id = opened.batch_id
        try:
            if batch_id.startswith(f"{UNSENT}-"):
                found = _really_sent(engine, client, opened)
                if found is None:
                    store.batch_unsent(engine, batch_id)
                    continue
                batch_id = found
            if client.messages.batches.retrieve(batch_id).processing_status != "ended":
                tally.waiting += len(opened.work_ids)
                continue
            received = _received(client, batch_id, tally)
        except anthropic.NotFoundError:
            print(f"convert batch={batch_id} が見つからない。送り直す", flush=True)
            received = {}
        for work_id in opened.work_ids:
            store.batch_received(engine, batch_id, work_id, saved=_settle(engine, work_id, received, tally))


def run(engine: Engine, client: anthropic.Anthropic, limit: int = 0) -> Tally:
    tally = Tally()
    try:
        collect(engine, client, tally)
        send(engine, client, tally, limit)
    except anthropic.APIError as e:
        tally.stopped = f"{type(e).__name__} {e.message[:200]}"
        tally.errors += 1
    return tally
