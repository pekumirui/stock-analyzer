from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import text

from app.research import referee
from app.research.explore import (ADVICE, ANGLES, NEAR_T, SCHEMA, SYSTEM, Ask, Done, Idea, Limits, Measured, Outcome, Scored, Unread, Verdict,
                                  available_angles, near, next_step, prompt_for, proposals_of, read_answer, verdict_of)
from app.research.expression import ITEMS
from app.research.ledger import Ledger
from app.research.panel import Known, save
from app.research.referee import GATES, DesignReport
from app.research.scoring import Strength, forward_returns
from app.research.spec import SMALL_SPEC, SPECS
from tools.research import explore as tool
from tools.research import proposer
from tools.research.explore import Plan, Run, noise_panel, render
from tools.research.proposer import NotIsolated, Question, Reply, Vendor, read_stream
from tools.research.run_baseline import Shelf

BY_KEY = {a.key: a for a in ANGLES}
QUARTER, TURNOVER, SECTOR = (BY_KEY[k] for k in ("quarter", "turnover", "sector"))
SKILL, WEAK, FAR, FAR_2 = "quarter_sales_change", "annual_dividend", "equity", "forecast_dividend"
BROKEN = "rank(no_such_item)"
SPARSE = "event(last(shares) > 0)"
HIDDEN = re.compile(r"20(?:1[7-9]|2[0-9])|design|validation|sealed|封印|B0|KAB|研究ループ|research\.md|コロナ|COVID|割安株"
                    r"|\+0\.027|\+0\.040|\+2\.8%|t 4\.6|t 4\.8", re.IGNORECASE)


def _planted():
    plain = noise_panel(SMALL_SPEC, codes=80)
    ahead = forward_returns(plain, SMALL_SPEC, range(len(plain.sessions) - 21))
    hint = np.zeros((len(plain.sessions), len(plain.codes)))
    hint[:len(ahead)] = ahead / np.nanstd(ahead)
    rng = np.random.default_rng(5)
    noise = {name: rng.standard_normal(hint.shape) for name in (SKILL, WEAK, FAR, FAR_2)}
    strength = {SKILL: 0.5, WEAK: 0.02, FAR: 0.0, FAR_2: 0.0}
    planted = {name: (strength[name] * hint + noise[name]).astype(np.float32) for name in noise}
    return replace(plain, known=Known({**plain.known, **planted}))


PANEL = _planted()


def _answer(formula: str, **changed) -> dict:
    return {"name": f"案 {formula}", "family": "系統", "reason": "理由", "source": "出典", "direction": 1, "hold": None, "formula": formula, **changed}


def _reply(answer: dict | None, problem: str | None = None) -> Reply:
    return Reply(answer, problem, "raw", "fake-1", {"output_tokens": 1}, 0.25, 1.0)


class Proposer:
    def __init__(self, script: dict[str, list]) -> None:
        self.script = {key: list(said) for key, said in script.items()}
        self.prompts: dict[str, list[str]] = {key: [] for key in script}
        self.checked = 0

    def ask(self, question: Question) -> Reply:
        key = next(k for k in self.script if f"# あなたの担当\n\n{BY_KEY[k].name}。" in question.prompt)
        self.prompts[key].append(question.prompt)
        said = self.script[key].pop(0)
        return said if isinstance(said, Reply) else _reply(_answer(said, hold=60 if said == SPARSE else None))

    def check(self, question: Question) -> None:
        self.checked += 1

    @property
    def vendor(self) -> Vendor:
        return Vendor(self.ask, self.check)


def _run(out: Path, proposer: Proposer, max_trials: int = 24, limits: Limits = Limits(), model: str = "fake") -> Run:
    angles = tuple(BY_KEY[k] for k in proposer.prompts)
    plan = Plan(False, SMALL_SPEC, angles, limits, max_trials, "fake", model, 1.0)
    return Run(plan, PANEL, Ledger(out / "ledger.db"), proposer.vendor, out)


def _outcome(run: Run, key: str) -> Outcome | None:
    step = run.step(BY_KEY[key])
    return step.outcome if isinstance(step, Done) else None


def _verdicts(run: Run, key: str) -> list[Verdict]:
    return [k.entry for k in run.kept(BY_KEY[key]) if isinstance(k.entry, Verdict)]


def test_a_passing_idea_stops_and_is_listed_with_its_formula(tmp_path: Path) -> None:
    fake = Proposer({"quarter": [SKILL], "turnover": [FAR]})
    run = _run(tmp_path, fake)
    assert run.go(1) == {}
    assert _outcome(run, "quarter") is Outcome.PASSED and _outcome(run, "turnover") is Outcome.FAR
    assert run.counted == run.ledger.trials() == 2 and fake.checked == 1
    listed = render(run, {}).split("を通った案\n")[-1]
    assert f"`{SKILL}`" in listed and FAR not in listed


def test_a_near_idea_is_revised_twice_with_only_its_own_results(tmp_path: Path) -> None:
    fake = Proposer({"quarter": [WEAK, SPARSE, f"rank({WEAK}) + rank({FAR_2})"], "turnover": [FAR]})
    run = _run(tmp_path, fake)
    run.go(2)
    first, second, third = _verdicts(run, "quarter")
    assert NEAR_T <= first.primary.t < first.line and [gate for gate, _ in second.failures] == ["coverage"]
    assert third.trial and _outcome(run, "quarter") is (Outcome.USED_UP if near(third) else Outcome.FAR)
    start, revision, last = fake.prompts["quarter"]
    assert "# あなたの前の案と結果" not in start
    assert f"- 式: {WEAK}" in revision and f"t {first.primary.t:.2f}" in revision and "1 年目" in revision and "6 年目" in revision
    assert f"- 式: {WEAK}" in last and f"- 式: {SPARSE}" in last and ADVICE["coverage"] in last
    other = _verdicts(run, "turnover")[0]
    assert not any(FAR in p.split("# あなたの担当")[1] or f"{other.primary.mean:+.4f}" in p for p in (revision, last))
    assert run.ledger.trials() == 3


def test_revisions_run_out(tmp_path: Path) -> None:
    run = _run(tmp_path, Proposer({"quarter": [SPARSE] * 3}))
    run.go(1)
    assert _outcome(run, "quarter") is Outcome.USED_UP and len(_verdicts(run, "quarter")) == 3 and run.ledger.trials() == 0


def test_a_copy_of_its_own_idea_is_named_as_its_own(tmp_path: Path) -> None:
    fake = Proposer({"quarter": [WEAK, f"{WEAK} + 0.01 * {FAR}", SPARSE]})
    run = _run(tmp_path, fake)
    run.go(1)
    assert [gate for gate, _ in _verdicts(run, "quarter")[1].failures] == ["similarity"]
    assert "似ている相手はあなたの前の案" in fake.prompts["quarter"][2]


def test_an_unreadable_formula_goes_back_with_the_reason_and_costs_no_trial(tmp_path: Path) -> None:
    fake = Proposer({"quarter": [BROKEN, SKILL], "turnover": [BROKEN] * 3})
    run = _run(tmp_path, fake)
    run.go(1)
    assert _outcome(run, "quarter") is Outcome.PASSED and _outcome(run, "turnover") is Outcome.UNREADABLE
    assert "no_such_item」という項目は無い" in fake.prompts["quarter"][1] and BROKEN not in fake.prompts["quarter"][0]
    assert len(fake.prompts["turnover"]) == 3 and run.ledger.trials() == 1


def test_the_cap_stops_scoring_and_asking(tmp_path: Path) -> None:
    fake = Proposer({"quarter": [WEAK, SPARSE], "turnover": [FAR], "sector": [FAR_2]})
    run = _run(tmp_path, fake, max_trials=1)
    run.go(3)
    assert run.ledger.trials() == run.counted == 1
    assert {_outcome(run, k) for k in fake.prompts} == {Outcome.CAPPED} and not fake.prompts["turnover"] and not fake.prompts["sector"]


def test_trials_already_in_the_ledger_do_not_use_up_the_cap(tmp_path: Path) -> None:
    run = _run(tmp_path / "one", Proposer({"quarter": [FAR]}))
    run.go(1)
    fake = Proposer({"turnover": [FAR_2]})
    again = Run(replace(run.plan, angles=(TURNOVER,), max_trials=1), PANEL, run.ledger, fake.vendor, tmp_path / "two")
    again.go(1)
    assert _outcome(again, "turnover") is Outcome.FAR and again.counted == 1 and again.ledger.trials() == 2


def test_a_failed_call_is_kept_and_asked_again_on_the_next_run(tmp_path: Path) -> None:
    run = _run(tmp_path, Proposer({"quarter": [_reply(None, "道具が使える状態だった: Bash")], "turnover": [FAR]}))
    stuck = run.go(1)
    assert stuck == {"quarter": "道具が使える状態だった: Bash"} and _outcome(run, "quarter") is None
    assert "途中（道具が使える状態だった: Bash）" in render(run, stuck)
    again = _run(tmp_path, Proposer({"quarter": [SKILL], "turnover": []}))
    assert again.go(1) == {} and _outcome(again, "quarter") is Outcome.PASSED
    assert sum(k.cost_usd for k in again.kept(QUARTER)) == 0.5


class Killed(BaseException):
    pass


SCRIPT = {"quarter": [WEAK, SPARSE, BROKEN, FAR_2], "turnover": [FAR]}


def _kill_at(nth: int, saved: bool) -> Callable[[Shelf, str, str], None]:
    write, seen = Shelf.write, [0]

    def dying(shelf: Shelf, name: str, body: str) -> None:
        seen[0] += 1
        if seen[0] == nth and not saved:
            raise Killed
        write(shelf, name, body)
        if seen[0] == nth:
            raise Killed
    return dying


def _summary(run: Run) -> list[tuple]:
    return [(v.passed, [gate for gate, _ in v.failures], v.primary) for a in run.plan.angles for v in _verdicts(run, a.key)]


def test_a_run_killed_at_any_step_ends_the_same_without_asking_or_counting_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    whole = _run(tmp_path / "whole", Proposer(SCRIPT))
    whole.go(1)
    writes = len(list(whole.shelf.folder.glob("*.json")))
    assert writes == 2 + 5 + 4 and whole.ledger.trials() == 3
    for nth in range(1, writes + 1):
        for saved in (False, True):
            out = tmp_path / f"{nth}-{saved}"
            fake = Proposer(SCRIPT)
            with monkeypatch.context() as patched, pytest.raises(Killed):
                patched.setattr(Shelf, "write", _kill_at(nth, saved))
                _run(out, fake).go(1)
            kept = {key: sum(path.name.endswith("reply.json") for path in out.glob(f"steps/{key}-*.json")) for key in SCRIPT}
            rest = Proposer({key: said[kept[key]:] for key, said in SCRIPT.items()})
            run = _run(out, rest)
            run.go(1)
            assert _summary(run) == _summary(whole) and run.ledger.trials() == run.counted == 3
            assert not any(rest.script.values())


def test_the_last_trial_under_the_cap_is_not_lost_when_scoring_crashes_after_counting(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patched, pytest.raises(ZeroDivisionError):
        patched.setattr(referee, "strength", lambda *a: 1 / 0)
        _run(tmp_path, Proposer({"quarter": [SKILL], "turnover": [FAR]}), max_trials=1).go(1)
    run = _run(tmp_path, Proposer({"quarter": [], "turnover": []}), max_trials=1)
    run.go(1)
    assert _outcome(run, "quarter") is Outcome.PASSED and _outcome(run, "turnover") is Outcome.CAPPED
    assert run.ledger.trials() == run.counted == 1


def test_a_changed_plan_does_not_continue_an_old_run(tmp_path: Path) -> None:
    _run(tmp_path, Proposer({"quarter": []}))
    with pytest.raises(SystemExit, match="model"):
        _run(tmp_path, Proposer({"quarter": []}), model="other")


def test_every_call_leaves_its_prompt_and_cost(tmp_path: Path) -> None:
    fake = Proposer({"quarter": [SKILL]})
    _run(tmp_path, fake).go(1)
    saved = json.loads((tmp_path / "steps" / "quarter-01-reply.json").read_text(encoding="utf-8"))
    assert saved["prompt"] == fake.prompts["quarter"][0] and len(saved["prompt_sha256"]) == 64
    assert {"raw", "model", "tokens", "cost_usd", "seconds", "asked_at", "finished_at", "system"} <= set(saved)


def test_the_ledger_keeps_the_formula_and_the_parent(tmp_path: Path) -> None:
    run = _run(tmp_path, Proposer({"quarter": [f"{WEAK} * 1", SPARSE, SKILL]}))
    run.go(1)
    with run.ledger.engine.connect() as conn:
        rows = conn.execute(text("SELECT name, source, parent FROM research_attempts ORDER BY attempt_id")).all()
    assert rows[0].source.splitlines()[0] == f"式: {WEAK} * 1" and rows[0].parent is None
    assert [r.parent for r in rows[1:]] == [r.name for r in rows[:-1]]


def _measured(t: float | None) -> Measured:
    return Measured(0.01, t, 73, (0.01,) * 6)


@pytest.mark.parametrize(("trial", "t", "gates", "expected"), [
    (None, None, ("coverage",), True), (None, None, ("similarity",), True),
    (None, None, ("look_ahead",), False), (None, None, ("fixed_positions",), False),
    (1, 1.5, ("ic",), True), (1, 1.49, ("ic",), False), (1, 2.9, ("ic", "same_sign"), True), (1, 3.5, ("same_sign",), True),
    (1, -4.0, ("ic", "same_sign"), False), (1, None, ("ic",), False), (1, 4.0, ("look_ahead_every_day",), False), (1, 4.0, (), False)])
def test_near(trial: int | None, t: float | None, gates: tuple[str, ...], expected: bool) -> None:
    assert near(Verdict(trial, not gates, tuple((g, "") for g in gates), 3.0, None, None, trial and _measured(t), ())) is expected


def test_every_gate_says_whether_it_can_be_fixed() -> None:
    assert {g.name for g in GATES} <= set(ADVICE)


def _history(spec) -> tuple[Scored, ...]:
    days = [str(date(2017, 1, 10) + timedelta(days=20 * n)) for n in range(108)]
    strengths = {u.name: Strength(0.0123, 0.05, 2.1, 108) for u in spec.universes}
    report = DesignReport("他の案の名前", 7, False, (("ic", "IC の t 2.10 < 3.00（試行 7 回）"),), 0.9, 3, 0.2, 7, 3.0, strengths,
                          {u.name: dict.fromkeys(days, 0.0123) for u in spec.universes})
    refused = DesignReport("別", None, False, (("similarity", "試行 3 との順位相関 0.800 の絶対値が 0.7 以上"),), 0.9, 3, 0.8)
    idea = read_answer(_answer(FAR, hold=20))
    return tuple(Scored(idea, verdict_of(r, spec)) for r in (report, refused))


@pytest.mark.parametrize("spec", SPECS.values(), ids=lambda s: s.name)
def test_prompts_never_show_the_period_other_results_or_the_date(spec) -> None:
    history = _history(spec)
    asks = (Ask((), ()), Ask(history[:1], ()), Ask(history, (Unread(BROKEN, "という項目は無い"),)))
    for angle in ANGLES:
        for ask in asks:
            prompt = f"{SYSTEM}\n{json.dumps(SCHEMA, ensure_ascii=False)}\n{prompt_for(spec, angle, ask)}"
            assert not HIDDEN.findall(prompt)
            assert str(date.today()) not in prompt and "他の案の名前" not in prompt
    revised = prompt_for(spec, QUARTER, asks[2])
    assert "6 年目 +0.0123" in revised and "7 年目" not in revised and "似ている相手はほかの案" in revised


def test_an_angle_without_its_items_is_left_out() -> None:
    assert BY_KEY["margin"] not in available_angles([n for n in ITEMS if not n.startswith("margin_")])
    assert BY_KEY["margin"] in available_angles([*ITEMS, "margin_long"])


@pytest.mark.parametrize("changed", [{"direction": 0}, {"hold": 30}, {"reason": " "}, {"formula": f"{FAR} > 1"}])
def test_an_answer_outside_the_rules_is_unreadable(changed: dict) -> None:
    assert isinstance(read_answer({**_answer(FAR), **changed}), Unread)
    assert isinstance(read_answer(_answer(FAR)), Idea)


def test_an_answer_with_a_missing_item_is_unreadable() -> None:
    answer = _answer(FAR)
    del answer["hold"]
    assert "hold" in read_answer(answer).problem


def test_the_formula_is_scored_among_the_primary_universe() -> None:
    proposal, = proposals_of(SECTOR, [read_answer(_answer(f"rank({FAR})"))], SMALL_SPEC)
    assert proposal.score.universe == SMALL_SPEC.primary_universe


def test_nothing_is_asked_when_there_is_no_room() -> None:
    assert next_step([], Limits(), 0) == Done(Outcome.CAPPED)


def _stream(tools: list[str], *used: str, **result) -> str:
    return "\n".join(json.dumps(e) for e in (
        {"type": "system", "subtype": "init", "tools": tools, "mcp_servers": []},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name} for name in used]}},
        {"type": "result", "subtype": "success", "is_error": False, "structured_output": {"a": 1}, "total_cost_usd": 0.5,
         "usage": {"input_tokens": 3}, "modelUsage": {"m": {}}, **result}))


def test_a_stream_with_any_other_tool_is_refused() -> None:
    clean = read_stream(_stream(["StructuredOutput"], "StructuredOutput"), None, 1.0)
    assert (clean.answer, clean.problem, clean.cost_usd, clean.model, clean.tokens) == ({"a": 1}, None, 0.5, "m", {"input_tokens": 3})
    for raw in (_stream(["StructuredOutput", "Read"], "StructuredOutput"), _stream(["StructuredOutput"], "Bash", "StructuredOutput")):
        refused = read_stream(raw, None, 1.0)
        assert refused.answer is None and "道具" in refused.problem and refused.cost_usd == 0.5


@pytest.mark.parametrize(("raw", "stopped"), [
    ("", None), ("not json", None), (_stream([], is_error=True), None), (_stream([], structured_output=None), None), (_stream([]), "900 秒")])
def test_a_stream_without_an_answer_is_a_failed_call(raw: str, stopped: str | None) -> None:
    found = read_stream(raw, stopped, 1.0)
    assert found.answer is None and found.problem


FAKE_CLAUDE = f"""#!{sys.executable}
import json, os, sys, urllib.request
argv = dict(zip(sys.argv[1:], sys.argv[2:]))
texts = [argv["--system-prompt"], *([] if os.environ.get("CLAUDE_CODE_DISABLE_CURRENT_DATE") and "%s" == "clean" else ["Today's date is"])]
body = {{"system": [{{"type": "text", "text": t}} for t in texts], "messages": [{{"role": "user", "content": argv["-p"]}}],
        "tools": [{{"name": "StructuredOutput"}}]}}
assert "CLAUDE_CODE_SESSION_ID" not in os.environ and argv["--tools"] == ""
request = urllib.request.Request(os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages", json.dumps(body).encode())
try:
    urllib.request.urlopen(request)
except Exception:
    pass
"""


@pytest.mark.parametrize("kind", ["clean", "leaks"])
def test_the_isolation_check_reads_what_is_really_sent(kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "claude").write_text(FAKE_CLAUDE % kind, encoding="utf-8")
    (tmp_path / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "outer")
    question = Question(SYSTEM, "問い", SCHEMA, "haiku", 0.1)
    if kind == "clean":
        proposer.refuse_unless_claude_is_isolated(question)
    else:
        with pytest.raises(NotIsolated, match="Today's date"):
            proposer.refuse_unless_claude_is_isolated(question)


def test_without_real_nothing_real_can_be_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for wrong in (["--ledger", "x.db"], ["--real"], ["--panel", "x"], ["--angles", "99"]):
        with pytest.raises(SystemExit):
            tool.main(["--out", str(tmp_path), *wrong])
    fake = Proposer({"quarter": ["quarter_sales_change / market_cap"]})
    monkeypatch.setitem(proposer.VENDORS, "claude", fake.vendor)
    monkeypatch.setattr(tool, "load", lambda path: pytest.fail("本物の行列を読んだ"))
    assert tool.main(["--out", str(tmp_path), "--angle", "quarter", "--revisions", "0"]) == 0
    assert "（通し試験" in (tmp_path / "report.md").read_text(encoding="utf-8") and (tmp_path / "noise_ledger.db").exists()
    assert "quarter-1" in capsys.readouterr().out


def test_real_uses_the_named_panel_and_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = ["--real", "--ledger", str(tmp_path / "real.db"), "--angle", "quarter"]
    small = noise_panel(SMALL_SPEC, codes=30)
    save(small, tmp_path / "panel")
    save(replace(small, known=Known({k: v for k, v in small.known.items() if k != "short_reported"})), tmp_path / "old")
    with pytest.raises(SystemExit, match="short_reported"):
        tool.main([*real, "--panel", str(tmp_path / "old"), "--out", str(tmp_path / "out")])
    monkeypatch.setitem(proposer.VENDORS, "claude", Proposer({"quarter": [FAR]}).vendor)
    assert tool.main([*real, "--panel", str(tmp_path / "panel"), "--out", str(tmp_path / "out"), "--revisions", "0"]) == 0
    assert "通し試験" not in (tmp_path / "out" / "report.md").read_text(encoding="utf-8")
    assert Ledger(tmp_path / "real.db").trials() == 1 and not (tmp_path / "out" / "noise_ledger.db").exists()
