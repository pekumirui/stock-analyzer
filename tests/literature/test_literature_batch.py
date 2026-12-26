from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import anthropic
import httpx2
import pytest

from app import config
from app.literature import batch, convert, store
from app.literature.db import IdKind, State
from deploy.alert_patterns import should_page
from jobs.literature import literature

from tests.literature.paper_pdf import make_pdf, paragraph


def _page(n: int) -> list[str]:
    return [line for k in range(4) for line in paragraph(n, k)]


@dataclass
class Claude:
    texts: dict[int, str] = field(default_factory=dict)
    batches: dict[str, list[dict]] = field(default_factory=dict)
    ended: bool = False
    refuse: tuple[int, str] | None = None
    drop_answer: bool = False
    outcome: dict = field(default_factory=dict)
    made: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def _batch(self, name: str) -> dict:
        n = len(self.batches[name])
        counts = dict.fromkeys(("processing", "succeeded", "errored", "canceled", "expired"), 0) | {
            "succeeded" if self.ended else "processing": n}
        return {"id": name, "type": "message_batch", "processing_status": "ended" if self.ended else "in_progress",
                "request_counts": counts, "created_at": self.made.isoformat(), "expires_at": (self.made + timedelta(days=1)).isoformat(),
                "ended_at": None, "archived_at": None, "cancel_initiated_at": None,
                "results_url": f"https://api.anthropic.com/v1/messages/batches/{name}/results"}

    def _result(self, request: dict) -> dict:
        work_id = int(re.match(r"w(\d+)-", request["custom_id"])[1])
        return {"custom_id": request["custom_id"], "result": self.outcome or {"type": "succeeded", "message": {
            "id": "m", "type": "message", "role": "assistant", "model": convert.MODEL, "stop_reason": "end_turn", "stop_sequence": None,
            "content": [{"type": "text", "text": self.texts[work_id]}], "usage": {"input_tokens": 1000, "output_tokens": 500}}}}

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path.removeprefix("/v1/messages/batches")
        if request.method == "POST":
            if self.refuse:
                return httpx2.Response(self.refuse[0], json={"type": "error", "error": {"type": "invalid_request_error", "message": self.refuse[1]}})
            name = f"msgbatch_{len(self.batches) + 1}"
            self.batches[name] = json.loads(request.content)["requests"]
            if self.drop_answer:
                raise httpx2.ReadError("切れた")
            return httpx2.Response(200, json=self._batch(name))
        if not path:
            return httpx2.Response(200, json={"data": [self._batch(n) for n in reversed(self.batches)], "has_more": False,
                                              "first_id": None, "last_id": None})
        name = path.split("/")[1]
        if name not in self.batches:
            return httpx2.Response(404, json={"type": "error", "error": {"type": "not_found_error", "message": "gone"}})
        if path.endswith("/results"):
            return httpx2.Response(200, text="\n".join(json.dumps(self._result(r)) for r in reversed(self.batches[name])))
        return httpx2.Response(200, json=self._batch(name))

    def run(self, *args: str) -> int:
        client = anthropic.Anthropic(api_key="k", max_retries=0, http_client=httpx2.Client(transport=httpx2.MockTransport(self.answer)))
        return literature.main(["--steps", "convert", *args], claude=client)


@pytest.fixture
def claude(world, engine, monkeypatch) -> Claude:
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "k")
    made = Claude()
    for n in (1, 2):
        record = store.Record({IdKind.DOI: f"10.1/{n}"}, f"A long enough title about returns {n}", ("A Sato",), "We forecast.", f"2026-01-0{n}", "arxiv")
        work_id = store.put_record(engine, record).work_id
        store.save_judgement(engine, work_id, 0.9, {}, question_set="q", model="m")
        store.attach_pdf(engine, work_id, make_pdf([_page(n)]))
        made.texts[work_id] = "# T\n\n## 1 A\n\n" + "\n\n".join(_page(n))
    return made


def _state(engine, work_id: int) -> State:
    return store.work(engine, work_id).work.state


def _sent(claude: Claude) -> list[list[int]]:
    return [[int(r["custom_id"].split("-")[0][1:]) for r in requests] for requests in claude.batches.values()]


def test_papers_are_sent_once_and_received_by_a_later_run(claude, engine, capsys) -> None:
    claude.run()
    claude.run()
    assert _sent(claude) == [[2, 1]] and _state(engine, 1) is State.HAS_PDF
    claude.ended = True
    claude.run()
    claude.run()
    assert _sent(claude) == [[2, 1]]
    assert [_state(engine, n) for n in (1, 2)] == [State.READY, State.READY]
    assert not any(should_page("batch", line) for line in capsys.readouterr().out.splitlines())


def test_a_run_that_loses_the_reply_finds_its_batch_instead_of_sending_again(claude, engine) -> None:
    claude.drop_answer = True
    claude.run()
    claude.drop_answer, claude.ended = False, True
    claude.run()
    assert _sent(claude) == [[2, 1]] and _state(engine, 1) is State.READY


def test_a_run_that_died_before_sending_is_sent_by_the_next_one(claude, engine, monkeypatch) -> None:
    keep = anthropic.resources.messages.batches.Batches.create
    monkeypatch.setattr(anthropic.resources.messages.batches.Batches, "create", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("落ちた")))
    with pytest.raises(RuntimeError):
        claude.run()
    monkeypatch.setattr(anthropic.resources.messages.batches.Batches, "create", keep)
    claude.run()
    assert _sent(claude) == [[2, 1]] and [b.work_ids for b in store.open_batches(engine)] == [(1, 2)]


@pytest.mark.parametrize("refuse", [(400, "Your credit balance is too low"), (429, "rate limit")])
def test_no_credit_or_a_rate_limit_leaves_the_papers_for_the_next_run(claude, engine, capsys, refuse) -> None:
    claude.refuse = refuse
    claude.run()
    assert any(should_page("batch", line) for line in capsys.readouterr().out.splitlines())
    work = store.work(engine, 1).work
    assert (work.state, work.fail_reason) == (State.HAS_PDF, None) and store.open_batches(engine) == []
    claude.refuse = None
    claude.run()
    assert _sent(claude) == [[2, 1]]


@pytest.mark.parametrize("outcome", [
    {"type": "expired"}, {"type": "errored", "error": {"type": "error", "error": {"type": "api_error", "message": "x"}}},
    {"type": "errored", "error": {"type": "error", "error": {"type": "invalid_request_error", "message": "Your credit balance is too low"}}},
])
def test_a_result_that_never_ran_is_sent_again_without_blaming_the_paper(claude, engine, outcome) -> None:
    claude.run()
    claude.ended, claude.outcome = True, outcome
    claude.run()
    assert _sent(claude) == [[2, 1], [2, 1]] and store.work(engine, 1).work.fail_reason is None


def test_a_paper_the_api_cannot_read_leaves_the_reason(claude, engine) -> None:
    claude.run()
    claude.ended = True
    claude.outcome = {"type": "errored", "error": {"type": "error", "error": {"type": "invalid_request_error", "message": "PDF is encrypted"}}}
    claude.run("--limit", "1")
    assert "encrypted" in store.work(engine, 1).work.fail_reason


def test_a_batch_that_the_api_forgot_is_sent_again(claude, engine) -> None:
    claude.run()
    claude.batches = {"other": []}
    claude.run()
    assert _sent(claude) == [[], [2, 1]]


def test_a_paper_whose_pdf_was_replaced_after_sending_is_sent_again(claude, engine) -> None:
    claude.run()
    store.attach_pdf(engine, 1, make_pdf([_page(3)]))
    claude.ended = True
    claude.run()
    assert _state(engine, 1) is State.HAS_PDF and _state(engine, 2) is State.READY and _sent(claude) == [[2, 1], [1]]


def test_a_part_too_big_for_the_api_is_cut_further(claude, engine, monkeypatch) -> None:
    whole = make_pdf([_page(n) for n in range(1, 5)])
    store.attach_pdf(engine, 1, whole)
    monkeypatch.setattr(batch, "MAX_PART_BYTES", len(whole) - 1)
    claude.run()
    names = [r["custom_id"].split("-", 2)[2] for r in claude.batches["msgbatch_1"] if r["custom_id"].startswith("w1-")]
    assert names == ["1-2", "3-4"]


def test_the_daily_run_does_not_convert_unless_asked(claude, engine) -> None:
    assert "convert" not in literature.parse_args([]).steps


def test_without_a_key_nothing_is_sent(claude, engine, monkeypatch, capsys) -> None:
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    assert claude.run() == 0
    assert "ANTHROPIC_API_KEY が無い" in capsys.readouterr().out and claude.batches == {}
