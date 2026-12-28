from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from app.point_in_time import JST
from app.research import explore, expression
from app.research.explore import (ANGLES, SCHEMA, SYSTEM, Angle, Ask, Done, Entry, Idea, Judge, Limits, Step, Unread, Verdict, available_angles,
                                  next_step, prompt_for, proposals_of, read_answer, verdict_from, verdict_of)
from app.research.expression import ITEMS
from app.research.ledger import Ledger
from app.research.panel import BENCHMARKS, KNOWN, SCALE_CODES, Benchmarks, Known, Outcomes, Panel, load
from app.research.referee import design, referee_digest
from app.research.spec import SPECS, EvaluationSpec
from tools.research.calibrate_referee import DEFAULT_PANEL
from tools.research.proposer import VENDORS, NotIsolated, Question, Vendor
from tools.research.run_baseline import Shelf

ANGLES_A_RUN = 10
MAX_TRIALS = 24
WORKERS = 3
BUDGET_USD = 1.0
NOISE_SEED = 977
NOISE_CODES = 160
NOISE_TAIL = timedelta(days=60)
SESSIONS_A_QUARTER = 62


def noise_panel(spec: EvaluationSpec, codes: int = NOISE_CODES) -> Panel:
    rng, stage = np.random.default_rng(NOISE_SEED), spec.stage("design")
    sessions = tuple(d for n in range((stage.last + NOISE_TAIL - stage.first).days) if (d := stage.first + timedelta(days=n)).weekday() < 5)
    shape = (len(sessions), codes)
    quarter = (np.arange(len(sessions))[:, None] + rng.integers(0, SESSIONS_A_QUARTER, codes)) // SESSIONS_A_QUARTER
    by_quarter = (quarter.max() + 1, codes)

    def held(values: np.ndarray) -> np.ndarray:
        return np.take_along_axis(values, quarter, axis=0)

    def amount() -> np.ndarray:
        growth = rng.normal(0, 0.05, by_quarter) * (rng.random(by_quarter) < 0.5)
        return held(np.exp(rng.normal(20, 1, codes) + np.cumsum(growth, axis=0)))

    moves = rng.normal(0, 0.02, shape)
    price = 1000 * np.cumprod(1 + np.vstack([np.zeros(codes), moves[:-1]]), axis=0)
    volume = np.exp(rng.normal(12, 1, codes) + rng.normal(0, 0.5, shape))
    ones = np.ones(shape)
    known = {i.name: held(rng.normal(0, 1e8, by_quarter)) if i.name.endswith("_change") else amount() for i in KNOWN}
    known |= {i.name: np.where(rng.random(shape) < 0.01, rng.normal(0, 1e8, shape), 0) for i in KNOWN if i.name.startswith("revision_")}
    known |= {i.name: ones for i in KNOWN if i.name.startswith("in_")}
    known |= dict.fromkeys((f"{prefix}{name}" for prefix in ("", "index_") for name in ("open", "high", "low", "close")), price)
    known |= {"volume": volume, "index_volume": volume, "turnover": price * volume, "market_cap": price * np.exp(rng.normal(17, 1, codes)),
              "adj_factor": ones, "sector33": ones * (np.arange(codes) % 5 + 1), "scale": ones * SCALE_CODES["TOPIX Small 2"],
              "short_reported": held(np.where(rng.random(by_quarter) < 0.3, rng.uniform(0.005, 0.05, by_quarter), 0))}
    outcomes = {"return_open": moves, "dividend": 0 * ones, "buyable": ones, "sellable": ones, "delisted": 0 * ones}
    index = 1000 * np.cumprod(1 + np.append(0, moves[:-1].mean(axis=1)))
    return Panel(sessions, tuple(f"{n:04}0" for n in range(codes)), Known({k: v.astype(np.float32) for k, v in known.items()}),
                 Outcomes({k: v.astype(np.float32) for k, v in outcomes.items()}), {spec.name: spec.version},
                 Benchmarks({i.name: index for i in BENCHMARKS}))


@dataclass(frozen=True)
class Plan:
    real: bool
    spec: EvaluationSpec
    angles: tuple[Angle, ...]
    limits: Limits
    max_trials: int
    vendor: str
    model: str
    budget_usd: float


@dataclass(frozen=True)
class Kept:
    entry: Entry | None
    problem: str | None = None
    cost_usd: float = 0.0


class Run:
    def __init__(self, plan: Plan, panel: Panel, ledger: Ledger, vendor: Vendor, out: Path) -> None:
        self.plan, self.panel, self.ledger, self.vendor = plan, panel, ledger, vendor
        self.shelf = Shelf(out / "steps")
        now = self._settings()
        before = self.shelf.once("settings", lambda: now)
        if changed := sorted(k for k in now if before.get(k) != now[k]):
            raise SystemExit(f"{out} には条件の違う続きがある（{changed}）。別の --out を使う")
        self.trials_before: int = self.shelf.once("trials_before", ledger.trials)

    def _settings(self) -> dict[str, Any]:
        plan = self.plan
        code = b"".join(Path(m.__file__).read_bytes() for m in (explore, expression))
        return {"real": plan.real, "spec": plan.spec.name, "fingerprint": plan.spec.fingerprint(), "panel": self.panel.digest,
                "angles": [a.key for a in plan.angles], **asdict(plan.limits), "max_trials": plan.max_trials, "vendor": plan.vendor,
                "model": plan.model, "referee": referee_digest(), "code": hashlib.sha256(code).hexdigest()}

    def kept(self, angle: Angle) -> list[Kept]:
        out = []
        for path in sorted(self.shelf.folder.glob(f"{angle.key}-[0-9][0-9]-*.json")):
            saved = json.loads(path.read_text(encoding="utf-8"))
            if path.stem.endswith("-verdict"):
                out.append(Kept(verdict_from(saved)))
            else:
                out.append(Kept(None if saved["problem"] else read_answer(saved["answer"]), saved["problem"], saved["cost_usd"]))
        return out

    def _log(self, angle: Angle) -> list[Entry]:
        return [k.entry for k in self.kept(angle) if k.entry is not None]

    @property
    def counted(self) -> int:
        trials = {e.trial for angle in self.plan.angles for e in self._log(angle) if isinstance(e, Verdict) and e.trial}
        return sum(trial > self.trials_before for trial in trials)

    def step(self, angle: Angle) -> Step:
        return next_step(self._log(angle), self.plan.limits, self.plan.max_trials - self.counted)

    def _once(self, angle: Angle, kind: str, make: Any) -> dict[str, Any]:
        return self.shelf.once(f"{angle.key}-{len(self.kept(angle)) + 1:02}-{kind}", make)

    def _judge(self, angle: Angle) -> None:
        proposal = proposals_of(angle, [e for e in self._log(angle) if isinstance(e, Idea)], self.plan.spec)[-1]
        self._once(angle, "verdict", lambda: asdict(verdict_of(design(self.ledger, self.panel, proposal, self.plan.spec), self.plan.spec)))

    def _question(self, angle: Angle, step: Ask) -> Question:
        return Question(SYSTEM, prompt_for(self.plan.spec, angle, step), SCHEMA, self.plan.model, self.plan.budget_usd)

    def _answered(self, question: Question) -> dict[str, Any]:
        asked_at, reply = datetime.now(JST), self.vendor.ask(question)
        return {"asked_at": asked_at.isoformat(), "finished_at": datetime.now(JST).isoformat(), "system": question.system, "prompt": question.prompt,
                "prompt_sha256": hashlib.sha256(f"{question.system}\n\n{question.prompt}".encode()).hexdigest(), **asdict(reply)}

    def _ask(self, angle: Angle) -> str | None:
        while isinstance(step := self.step(angle), Ask):
            question = self._question(angle, step)
            if problem := self._once(angle, "reply", lambda question=question: self._answered(question))["problem"]:
                return problem
        return None

    def go(self, workers: int) -> dict[str, str]:
        stuck: dict[str, str] = {}
        isolated = False
        while True:
            for angle in self.plan.angles:
                if isinstance(self.step(angle), Judge):
                    self._judge(angle)
            asking = [a for a in self.plan.angles if a.key not in stuck and isinstance(self.step(a), Ask)]
            if not asking:
                return stuck
            if not isolated:
                self.vendor.refuse_unless_isolated(self._question(asking[0], Ask((), ())))
                isolated = True
            asking = asking[:self.plan.max_trials - self.counted]
            with ThreadPoolExecutor(workers) as pool:
                stuck |= {a.key: problem for a, problem in zip(asking, pool.map(self._ask, asking)) if problem}


@dataclass(frozen=True)
class Row:
    name: str
    idea: Idea
    verdict: Verdict | None
    cost_usd: float


def _rows(angle: Angle, kept: Sequence[Kept], spec: EvaluationSpec) -> list[Row]:
    ideas: list[tuple[Idea, float]] = []
    cost = 0.0
    for k in kept:
        cost += k.cost_usd
        if isinstance(k.entry, Idea):
            ideas.append((k.entry, cost))
            cost = 0.0
    verdicts = [k.entry for k in kept if isinstance(k.entry, Verdict)]
    proposals = proposals_of(angle, [idea for idea, _ in ideas], spec)
    return [Row(p.name, idea, verdicts[n] if n < len(verdicts) else None, spent) for n, (p, (idea, spent)) in enumerate(zip(proposals, ideas))]


def _plain(value: float | None, form: str) -> str:
    return "—" if value is None else format(value, form)


def _result(v: Verdict | None) -> str:
    return "未採点" if v is None else "**通った**" if v.passed else "、".join(gate for gate, _ in v.failures)


def _one_line(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def _table(rows: Sequence[Row]) -> Iterator[str]:
    yield "| 案 | 落ちた門 | t | 合格線 | 似ている試行 | 試行 | 費用 |"
    yield "|---|---|---|---|---|---|---|"
    for row in rows:
        v = row.verdict
        t, line, like, trial = ("—",) * 4 if v is None else (
            _plain(v.primary and v.primary.t, ".2f"), _plain(v.line, ".2f"),
            f"{v.nearest_trial}（{_plain(v.similarity, '.2f')}）" if v.nearest_trial else "—", _plain(v.trial, "d"))
        yield f"| {_one_line(row.name)} | {_result(v)} | {t} | {line} | {like} | {trial} | ${row.cost_usd:.3f} |"


def _detail(row: Row) -> Iterator[str]:
    idea, v = row.idea, row.verdict
    yield from (f"#### {row.name}", "", f"- 式: `{idea.formula}`", f"- 向き: {idea.direction}、保有: {f'{idea.hold} 営業日' if idea.hold else '順位型'}",
                f"- 系統: {idea.family}", f"- 理由: {idea.reason}", f"- 出典: {idea.source}")
    if v:
        yield from (f"- 落ちた門 {gate}: {why}" for gate, why in v.failures)
        for label, m in (("主の銘柄群", v.primary), *(("2 つ目の銘柄群", m) for m in v.others)):
            if m:
                yield f"- {label}: 平均 {_plain(m.mean, '+.4f')}、t {_plain(m.t, '.2f')}（{m.days} 回）。年ごと {' / '.join(_plain(y, '+.4f') for y in m.by_year)}"
    yield ""


def render(run: Run, stuck: Mapping[str, str]) -> str:
    plan = run.plan
    kept = {a: run.kept(a) for a in plan.angles}
    rows = {a: _rows(a, k, plan.spec) for a, k in kept.items()}
    every = [row for found in rows.values() for row in found]
    passed = [row for row in every if row.verdict and row.verdict.passed]
    calls = [k for found in kept.values() for k in found if not isinstance(k.entry, Verdict)]
    lines = [f"# LLM に出させた案: {plan.spec.name}", ""]
    if not plan.real:
        lines += ["（通し試験。行列はでたらめな値で、台帳も捨てるもの。どの数字も本物の成績ではない）", ""]
    lines += [(f"担当 {len(plan.angles)}、案 {len(every)}、数えた試行 {run.counted}（上限 {plan.max_trials}）、`design` を通った案 {len(passed)}。"
               f"LLM の呼び出し {len(calls)} 回、費用 ${sum(k.cost_usd for k in calls):.3f}（{plan.vendor}、{plan.model}）。"
               f"台帳の試行は {run.trials_before} 回から {run.ledger.trials()} 回になった。"), "", "## 一覧", "", *_table(every), "", "## 担当ごと", ""]
    for angle in plan.angles:
        step = run.step(angle)
        ending = step.outcome.value if isinstance(step, Done) else f"途中（{_one_line(stuck.get(angle.key, '同じ命令で続きから流れる'))}）"
        lines += [f"### {angle.name}: {ending}", ""]
        for row in rows[angle]:
            lines += _detail(row)
        said = [f"- 読めなかった式: `{_one_line(k.entry.said)}` {_one_line(k.entry.problem)}" for k in kept[angle] if isinstance(k.entry, Unread)]
        failed = [f"- 失敗した呼び出し: {_one_line(k.problem)}" for k in kept[angle] if k.problem]
        lines += [*said, *failed, *([""] if said or failed else [])]
    lines += ["## `design` を通った案", ""]
    lines += [f"- {row.name}（試行 {row.verdict.trial}、t {_plain(row.verdict.primary.t, '.2f')}）: `{row.idea.formula}`" for row in passed] or ["無し。"]
    return "\n".join(lines) + "\n"


def _angles(ap: argparse.ArgumentParser, wanted: Sequence[str] | None, count: int) -> tuple[Angle, ...]:
    ready = available_angles()
    if not wanted:
        if not 1 <= count <= len(ready):
            ap.error(f"--angles は 1〜{len(ready)}")
        return ready[:count]
    if missing := sorted(set(wanted) - {a.key for a in ready}):
        ap.error(f"項目の無い担当: {', '.join(missing)}")
    return tuple(a for a in ready if a.key in wanted)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="LLM に案を式で出させ、design で採点し、惜しい案だけを直させる。--real を付けなければ、でたらめな行列と捨てる台帳で流れる")
    ap.add_argument("--real", action="store_true", help="本物の行列と台帳で流す。--ledger が要る")
    ap.add_argument("--spec", choices=tuple(SPECS), default="small")
    ap.add_argument("--ledger", type=Path, help="採点の台帳。--real のときだけ")
    ap.add_argument("--panel", type=Path, help=f"行列。--real のときだけ。既定 {DEFAULT_PANEL}")
    ap.add_argument("--out", type=Path, required=True, help="結果の置き場。同じ場所で流し直すと、続きから流れる")
    ap.add_argument("--vendor", choices=tuple(VENDORS), default="claude")
    ap.add_argument("--model", default="opus")
    ap.add_argument("--angles", type=int, default=ANGLES_A_RUN, help="担当の数。一覧の上から取る")
    ap.add_argument("--angle", action="append", choices=tuple(a.key for a in ANGLES), help="担当を名前で選ぶ。繰り返せる")
    ap.add_argument("--revisions", type=int, default=Limits.revisions, help="惜しい案を直させる回数")
    ap.add_argument("--max-trials", type=int, default=MAX_TRIALS, help="この 1 回で数える試行の上限")
    ap.add_argument("--budget-usd", type=float, default=BUDGET_USD, help="LLM の呼び出し 1 回の費用の上限")
    ap.add_argument("--workers", type=int, default=WORKERS, help="LLM を同時に呼ぶ数")
    args = ap.parse_args(argv)
    if args.real != bool(args.ledger):
        ap.error("--real と --ledger は一緒に付ける")
    if args.panel and not args.real:
        ap.error("--panel は --real のときだけ使える")
    spec = SPECS[args.spec]
    plan = Plan(args.real, spec, _angles(ap, args.angle, args.angles), Limits(args.revisions), args.max_trials, args.vendor, args.model,
                args.budget_usd)
    panel = load(args.panel or DEFAULT_PANEL) if args.real else noise_panel(spec)
    if missing := sorted(set(ITEMS) - set(panel.known)):
        raise SystemExit(f"行列に無い項目がある（{', '.join(missing)}）。export_panel.py で作り直す")
    run = Run(plan, panel, Ledger(args.ledger or args.out / "noise_ledger.db"), VENDORS[args.vendor], args.out)
    try:
        stuck = run.go(args.workers)
    except NotIsolated as error:
        raise SystemExit(str(error)) from None
    report = render(run, stuck)
    Shelf(args.out).write("report.md", report)
    print(report, args.out / "report.md", sep="\n")
    return 1 if stuck else 0


if __name__ == "__main__":
    raise SystemExit(main())
