from __future__ import annotations

import json
import os
import shlex
import signal
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from app.literature import convert, store
from app.literature.db import IdKind, Lane, State, lane
from tools.literature import bulk_convert, gate

from tests.literature.paper_pdf import make_pdf, paragraph

FAKE = Path(__file__).with_name("fake_claude.py")


def _page(n: int) -> list[str]:
    return [f"## {n} Chapter", *(line for k in range(4) for line in paragraph(n, k))]


@dataclass
class Desk:
    folder: Path
    gate: str

    def orders(self, *orders: dict) -> None:
        (self.folder / "orders.json").write_text(json.dumps(orders))

    def asked(self) -> list[str]:
        path = self.folder / "asked"
        return path.read_text().split() if path.is_file() else []

    def run(self, *args: str) -> int:
        return bulk_convert.main(["--gate", self.gate, "--claude", shlex.join([sys.executable, str(FAKE), str(self.folder)]),
                                  "--work", str(self.folder / "work"), "--jobs", "1", *args])


@pytest.fixture
def gate_here(monkeypatch) -> None:
    def ask(self, *command: str, stdin: bytes = b"") -> bytes:
        self.check()
        return gate.answer(command, lambda: stdin)

    monkeypatch.setattr(bulk_convert.Run, "ask_gate", ask)


@pytest.fixture
def desk(world, tmp_path, monkeypatch) -> Desk:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-be-used")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[2]))
    monkeypatch.setattr(bulk_convert, "GATE_WAITS", (0, 0))
    before = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    folder = tmp_path / "desk"
    folder.mkdir()
    yield Desk(folder, shlex.join([sys.executable, "-m", "tools.literature.gate"]))
    for s, handler in before.items():
        signal.signal(s, handler)


def _add(engine, n: int, pages: int) -> int:
    record = store.Record({IdKind.DOI: f"10.1/{n}"}, f"A long enough title about returns {n}", ("A Sato",), "We forecast.", f"2026-01-0{n}", "arxiv")
    work_id = store.put_record(engine, record).work_id
    store.save_judgement(engine, work_id, 0.9, {}, question_set="q", model="m")
    store.attach_pdf(engine, work_id, make_pdf([_page(n * 100 + k) for k in range(pages)]))
    return work_id


def _states(engine, *work_ids: int) -> list[State]:
    return [store.work(engine, n).work.state for n in work_ids]


def test_waiting_papers_are_converted_newest_first(desk, engine, capsys) -> None:
    old, new = _add(engine, 1, 2), _add(engine, 2, 20)
    with lane(Lane.CONVERT) as daily_job_is_running:
        assert daily_job_is_running
        assert desk.run() == 0
    assert desk.asked() == ["1-10", "11-20", "1-2"]
    assert _states(engine, old, new) == [State.READY, State.READY]
    assert [h.title for h in store.work(engine, new).toc][1:] == [f"{200 + k} Chapter" for k in range(20)]
    out = capsys.readouterr().out
    assert "成功=2 要確認=0 失敗=0" in out and "5 時間枠" in out and list((desk.folder / "work").glob("*-*")) == []
    assert desk.run() == 0 and len(desk.asked()) == 3


@pytest.mark.usefixtures("gate_here")
def test_dry_run_only_counts(desk, engine, capsys) -> None:
    _add(engine, 1, 2)
    assert desk.run("--dry-run") == 0
    assert "1 本 2 ページ" in capsys.readouterr().out and desk.asked() == []


@pytest.mark.usefixtures("gate_here")
@pytest.mark.parametrize("installed", [False, True])
def test_japanese_papers_wait_until_their_pages_can_be_drawn(desk, engine, monkeypatch, tmp_path, capsys, installed) -> None:
    monkeypatch.setattr(bulk_convert, "POPPLER_JAPANESE", tmp_path if installed else tmp_path / "none")
    english, japanese = _add(engine, 1, 2), _add(engine, 2, 2)
    record = store.Record({IdKind.DOI: "10.1/2"}, "株式リターンの予測", ("佐藤 花",), "We forecast.", "2026-01-02", "arxiv")
    store.put_record(engine, record)
    assert desk.run() == 0
    assert _states(engine, english, japanese) == [State.READY, State.READY if installed else State.HAS_PDF]
    assert ("poppler-data" in capsys.readouterr().out) is not installed


@pytest.mark.usefixtures("gate_here")
def test_the_limit_stops_the_run_and_the_next_run_goes_on_from_there(desk, engine, capsys) -> None:
    work_id = _add(engine, 1, 20)
    desk.orders({}, {"limited_until": time.time() + 3 * 3600})
    assert desk.run("--max-wait-hours", "0") == 1
    assert "同じコマンドで続きから" in capsys.readouterr().out
    assert _states(engine, work_id) == [State.HAS_PDF] and store.work(engine, work_id).work.fail_reason is None
    assert desk.run() == 0
    assert desk.asked() == ["1-10", "11-20", "11-20"] and _states(engine, work_id) == [State.READY]


@pytest.mark.usefixtures("gate_here")
def test_a_near_reset_is_waited_for(desk, engine, monkeypatch, capsys) -> None:
    monkeypatch.setattr(bulk_convert, "RESET_SLACK_SEC", 0)
    work_id = _add(engine, 1, 2)
    resets_at = time.time() + 2
    desk.orders({"limited_until": resets_at})
    assert desk.run() == 0
    assert time.time() >= resets_at and _states(engine, work_id) == [State.READY] and "まで待つ" in capsys.readouterr().out


@pytest.mark.parametrize("order", [
    {"error": 429, "text": "You've hit your session limit · resets 3pm"}, {"used": 0.95},
])
@pytest.mark.usefixtures("gate_here")
def test_a_refused_call_or_a_nearly_used_plan_counts_as_the_limit(desk, engine, order, capsys) -> None:
    _add(engine, 1, 2)
    _add(engine, 2, 2)
    desk.orders(order)
    assert desk.run("--max-wait-hours", "0") == 1
    assert len(desk.asked()) == 1 and "契約枠の上限" in capsys.readouterr().out


@pytest.mark.usefixtures("gate_here")
def test_ctrl_c_stops_at_once_and_keeps_what_was_written(desk, engine) -> None:
    work_id = _add(engine, 1, 20)
    desk.orders({}, {"hang": True})

    def press() -> None:
        while len(desk.asked()) < 2:
            time.sleep(0.05)
        os.kill(os.getpid(), signal.SIGINT)

    presser = threading.Thread(target=press)
    presser.start()
    started = time.monotonic()
    assert desk.run() == 1
    presser.join()
    assert time.monotonic() - started < 25 and _states(engine, work_id) == [State.HAS_PDF]
    assert desk.run() == 0
    assert desk.asked() == ["1-10", "11-20", "11-20"] and _states(engine, work_id) == [State.READY]


@pytest.mark.usefixtures("gate_here")
def test_a_bad_part_is_recorded_and_only_that_part_is_written_again(desk, engine, capsys) -> None:
    work_id = _add(engine, 1, 20)
    desk.orders({}, {"stop": "refusal", "text": ""})
    assert desk.run() == 0
    assert "失敗=1" in capsys.readouterr().out and "拒否" in store.work(engine, work_id).work.fail_reason
    assert desk.run() == 0
    assert desk.asked() == ["1-10", "11-20", "11-20"] and _states(engine, work_id) == [State.READY]


@pytest.mark.usefixtures("gate_here")
def test_trouble_at_the_api_does_not_blame_the_papers_and_ends_the_run(desk, engine) -> None:
    ids = [_add(engine, n, 1) for n in range(1, 6)]
    desk.orders(*[{"error": 529}] * 5)
    assert desk.run() == 1
    assert len(desk.asked()) == 3 and all(store.work(engine, n).work.fail_reason is None for n in ids)


@pytest.mark.usefixtures("gate_here")
def test_it_refuses_to_run_on_an_api_key(desk, engine, capsys) -> None:
    _add(engine, 1, 1)
    desk.orders({"key": "ANTHROPIC_API_KEY"})
    assert desk.run() == 1
    assert "契約枠でなく" in capsys.readouterr().out


@pytest.mark.usefixtures("gate_here")
def test_a_paper_that_changed_meanwhile_is_left_alone(desk, engine, monkeypatch) -> None:
    work_id = _add(engine, 1, 1)
    keep = bulk_convert.Run.answers

    def slow(self, *args):
        out = keep(self, *args)
        store.attach_pdf(engine, work_id, make_pdf([_page(9)]))
        return out

    monkeypatch.setattr(bulk_convert.Run, "answers", slow)
    assert desk.run() == 0
    assert _states(engine, work_id) == [State.HAS_PDF] and convert.digest(store.waiting_pdf(engine, work_id).data) == convert.digest(make_pdf([_page(9)]))


def test_a_flaky_connection_is_tried_again(desk, engine, tmp_path) -> None:
    work_id = _add(engine, 1, 1)
    flaky = tmp_path / "flaky.sh"
    flaky.write_text(f'#!/bin/sh\nif [ ! -e {tmp_path}/$1 ]; then touch {tmp_path}/$1; echo lost >&2; exit 255; fi\nexec {desk.gate} "$@"\n')
    desk.gate = f"sh {flaky}"
    assert desk.run() == 0
    assert _states(engine, work_id) == [State.READY] and desk.asked() == ["1-1"]


@pytest.mark.usefixtures("gate_here")
def test_only_one_run_at_a_time(desk, engine, capsys) -> None:
    with bulk_convert._only_one(desk.folder / "work") as alone:
        assert alone and desk.run() == 1
    assert "ほかの bulk_convert" in capsys.readouterr().out


@pytest.mark.usefixtures("gate_here")
def test_the_parts_of_one_long_paper_are_written_side_by_side(desk, engine) -> None:
    work_id = _add(engine, 1, 40)
    desk.orders({"beside": 3}, {"beside": 3}, {"beside": 3})
    assert desk.run("--jobs", "3") == 0
    assert sorted(desk.asked()) == ["1-14", "15-28", "29-40"] and _states(engine, work_id) == [State.READY]
    assert [h.title for h in store.work(engine, work_id).toc][1:] == [f"{100 + k} Chapter" for k in range(40)]


@pytest.mark.usefixtures("gate_here")
def test_a_bad_part_beside_a_good_one_keeps_the_good_one(desk, engine) -> None:
    work_id = _add(engine, 1, 20)
    desk.orders({"beside": 2, "stop": "refusal", "text": ""}, {"beside": 2})
    assert desk.run("--jobs", "2") == 0
    assert "拒否" in store.work(engine, work_id).work.fail_reason
    first = desk.asked()
    assert desk.run() == 0
    assert desk.asked()[2:] == first[:1] and _states(engine, work_id) == [State.READY]


@pytest.mark.usefixtures("gate_here")
def test_follow_takes_what_arrives_later_until_ctrl_c(desk, engine, monkeypatch, capsys) -> None:
    monkeypatch.setattr(bulk_convert, "LOOK_AGAIN_SEC", 0.1)
    early, late = _add(engine, 1, 1), []

    def arrive() -> None:
        until = time.monotonic() + 40
        while _states(engine, early) != [State.READY] and time.monotonic() < until:
            time.sleep(0.05)
        late.append(_add(engine, 2, 2))
        while _states(engine, *late) != [State.READY] and time.monotonic() < until:
            time.sleep(0.05)
        os.kill(os.getpid(), signal.SIGINT)

    other = threading.Thread(target=arrive)
    other.start()
    assert desk.run("--follow") == 1
    other.join()
    assert _states(engine, early, *late) == [State.READY] * 2 and desk.asked() == ["1-1", "1-2"]
    assert "成功=2" in capsys.readouterr().out


@pytest.mark.usefixtures("gate_here")
def test_an_unexpected_failure_ends_the_run_without_starting_the_rest(desk, engine, monkeypatch) -> None:
    for n in range(1, 5):
        _add(engine, n, 1)
    started = []

    def fall(self, work):
        self.check()
        started.append(work)
        time.sleep(0.3)
        raise RuntimeError("bug")

    monkeypatch.setattr(bulk_convert.Run, "convert", fall)
    with pytest.raises(RuntimeError):
        desk.run()
    assert len(started) <= 2
