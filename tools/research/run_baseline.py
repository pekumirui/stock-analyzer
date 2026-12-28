from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import date
from functools import cached_property, lru_cache, partial
from math import isfinite, nan
from pathlib import Path
from time import perf_counter
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from app.research import baseline, portfolio, scoring
from app.research import panel as panel_module
from app.research.baseline import (B0, B0_WITH_TEXT, BUNDLES, QUESTIONS, REVISION, SHARES, TEXT, TEXT_ITEM, TEXT_VERSION, VALUE, Family,
                                   Styles, score)
from app.research.increment import FIRST, STYLE
from app.research.ledger import Ledger
from app.research.panel import Known, Panel, attach_events, load
from app.research.portfolio import CORE, SESSIONS_A_YEAR, Market, Picks, Record, Style, Tilt, simulate
from app.research.referee import Proposal, design, referee_digest
from app.research.spec import COMBINED, COMBINED_PARTS, SPEC, SPECS, EvaluationSpec
from tools.research.calibrate_referee import DEFAULT_PANEL, persistent_noise, rng_for

DEFAULT_ANSWERS = Path.home() / "kab877" / "features_all.db"
DEFAULT_DOCUMENTS = Path.home() / "kab877" / "all.jsonl"
LAST = date(2026, 12, 25)
TEXT_FIRST = date(2021, 7, 1)
SEED = 968
SEEDS = 10
NOISE_KEPT_AFTER_HORIZON = 0.9
NORMAL_95 = 1.96
UNIVERSES = (*COMBINED_PARTS, COMBINED)
CAPITALS = (10_000_000, 30_000_000, 100_000_000)
SPANS = {"2018〜2022": (2018, 2022), "2023〜2024": (2023, 2024), "2025〜2026": (2025, 2026), "2018〜2020": (2018, 2020)}
WHOLE = "全体"
AFTERWARDS = "本文は後から採点した値で、当時は手に入らなかった"


@dataclass(frozen=True)
class Shape:
    key: str
    name: str
    style: Style


@dataclass(frozen=True)
class Turn:
    key: str
    name: str
    tranches: int


@dataclass(frozen=True)
class Cell:
    universe: str
    capital: int
    shape: Shape
    turn: Turn

    @property
    def key(self) -> str:
        return f"{self.universe}-{self.capital}-{self.shape.key}-{self.turn.key}"


TILT_5 = Shape("tilt5", "全銘柄を傾ける ±5%（業種 ±3%）", Tilt(0.05, 0.03))
TILT_1 = Shape("tilt1", "全銘柄を傾ける ±1%（業種 ±1%）", Tilt(0.01, 0.01))
TILT_HALF = Shape("tilt0.5", "全銘柄を傾ける ±0.5%", Tilt(0.005))
CORE_20, CORE_30, CORE_50 = (Shape(f"core{s.names}", f"芯 50% + {s.names} 銘柄", s) for s in (Picks(20, 0.5, 3), Picks(30, 0.5, 3), STYLE))
PICKS_20, PICKS_30 = (Shape(f"picks{n}", f"個別だけ {n} 銘柄", Picks(n, 1.0, 3)) for n in (20, 30))
SHAPES = (TILT_5, CORE_20, CORE_30, CORE_50, PICKS_20, PICKS_30)
RECOMMENDED = {
    ("TOPIX500", 10_000_000): CORE_20, ("TOPIX500", 30_000_000): TILT_5, ("TOPIX500", 100_000_000): TILT_1,
    (COMBINED, 10_000_000): CORE_30, (COMBINED, 30_000_000): CORE_50, (COMBINED, 100_000_000): TILT_HALF,
}
STEADY = Turn("quarter", "5 営業日ごとに 4 分の 1", SPEC.tranches)
MONTHLY = Turn("monthly", "月 1 回", 1)
PRIMARY = Cell("TOPIX500", 30_000_000, TILT_5, STEADY)
CELLS = tuple(Cell(universe, capital, shape, turn) for universe in UNIVERSES for capital in CAPITALS
              for shape in dict.fromkeys((*SHAPES, RECOMMENDED.get((universe, capital), TILT_5))) for turn in (STEADY, MONTHLY))
VARIANTS = {"B0": B0, **{f"{gone.name}を外す": tuple(f for f in B0 if f != gone) for gone in B0},
            **{f"{f.name}だけ": (f,) for f in (REVISION, SHARES, VALUE)}}

Numbers = Mapping[str, float | None]
ByPeriod = Mapping[str, Numbers]


def text_events(answers: Path, documents: Path) -> Iterator[tuple[str, str, float]]:
    asked = ", ".join("?" * len(QUESTIONS))
    with closing(sqlite3.connect(f"file:{answers}?mode=ro", uri=True)) as db:
        rows = db.execute(f"SELECT doc_id, qid, prob FROM answers WHERE version = ? AND qid IN ({asked})",
                          (TEXT_VERSION, *QUESTIONS))
        found: dict[str, dict[str, float]] = {}
        for doc_id, question, probability in rows:
            found.setdefault(doc_id, {})[question] = probability
    with documents.open(encoding="utf-8") as lines:
        for line in lines:
            document = json.loads(line)
            given = found.get(document.get("doc_id"), {})
            if len(given) == len(QUESTIONS):
                yield document["code"], document["available_at"], sum(QUESTIONS[q] * p for q, p in given.items())


def with_text(panel: Panel, answers: Path, documents: Path) -> Panel:
    return attach_events(panel, TEXT_ITEM, text_events(answers, documents))


def random_scores(panel: Panel, *seed: object) -> np.ndarray:
    out = np.empty((len(panel.sessions), len(panel.codes)), np.float32)
    kept = NOISE_KEPT_AFTER_HORIZON ** (1 / SPEC.horizon_sessions)
    for row, values in enumerate(persistent_noise(range(len(out)), out[0].shape, kept, rng_for(SEED, *seed))):
        out[row] = values
    return out


@dataclass(frozen=True)
class Material:
    real: bool
    plain: Panel
    texted: Panel
    families: Mapping[Family, Family]

    def panel(self, families: Sequence[Family]) -> Panel:
        return self.texted if TEXT in families else self.plain

    def score(self, families: Sequence[Family], universe: str) -> np.ndarray:
        return score(self.panel(families).known, [self.families[f] for f in families], universe)

    def proposal(self, name: str, spec: EvaluationSpec) -> Proposal:
        ours = [self.families[f] for f in BUNDLES[name]]
        return Proposal(name if self.real else f"乱数（{name}の代わり）", "基準", "、".join(f"{f.name}: {f.formula}" for f in ours),
                        "、".join(dict.fromkeys(f.source for f in ours)), 1,
                        partial(score, families=ours, universe=spec.primary_universe))


def real_material(panel: Panel, answers: Path, documents: Path) -> Material:
    return Material(True, panel, with_text(panel, answers, documents), {f: f for f in B0_WITH_TEXT})


def _drawn(item: str) -> Callable[[Known], Sequence[np.ndarray]]:
    return lambda known: (known[item],)


def random_material(panel: Panel) -> Material:
    items = {f: f"random_{i}" for i, f in enumerate(B0_WITH_TEXT)}
    drawn = replace(panel, known=Known({**panel.known, **{item: random_scores(panel, item) for item in items.values()}}))
    return Material(False, drawn, drawn, {f: Family(f"乱数（{f.name}の代わり）", "乱数", 1, "乱数", _drawn(item))
                                          for f, item in items.items()})


def _clean(found: Any) -> Any:
    if isinstance(found, Mapping):
        return {k: _clean(v) for k, v in found.items()}
    if isinstance(found, (list, tuple)):
        return [_clean(v) for v in found]
    return None if isinstance(found, float) and not isfinite(found) else found


def periods(first: date, last: date) -> dict[str, tuple[date, date]]:
    spans = {**SPANS, **{str(y): (y, y) for y in range(first.year, last.year + 1)}}
    dates = {name: (date(a, 1, 1), date(b, 12, 31)) for name, (a, b) in spans.items()}
    return {WHOLE: (first, last), **{name: (a, b) for name, (a, b) in dates.items() if a <= last and first <= b}}


def numbers(record: Record) -> dict[str, float]:
    found = asdict(record.summary())
    del found["excess_by_year"], found["hard_years_excess"]
    half = NORMAL_95 * abs(float(record.excess.mean()) * SESSIONS_A_YEAR / found["t"]) if found["t"] else nan
    return {**found, "low": found["yearly_excess"] - half, "high": found["yearly_excess"] + half}


def by_period(record: Record) -> dict[str, dict[str, float]]:
    return {name: numbers(record.between(*span)) for name, span in periods(record.days[0], record.days[-1]).items()}


class Desk:
    def __init__(self, material: Material, universe: str) -> None:
        self.material = material
        self.universe = universe

    @cached_property
    def market(self) -> Market:
        return Market(self.material.plain, self.universe)

    @cached_property
    def styles(self) -> Styles:
        return Styles(self.market, self.material.score((VALUE,), self.universe))

    @cached_property
    def b0(self) -> np.ndarray:
        return self.material.score(B0, self.universe)

    @cached_property
    def b0_with_text(self) -> np.ndarray:
        return self.material.score(B0_WITH_TEXT, self.universe)

    def run(self, cell: Cell, scores: np.ndarray, first: date | None = None, cost_multiplier: float = 1.0) -> Record:
        return simulate(self.market, scores, cell.shape.style, cell.capital, first=first or FIRST, last=LAST,
                        spec=replace(SPEC, tranches=cell.turn.tranches), cost_multiplier=cost_multiplier)

    def cell(self, cell: Cell) -> dict[str, Any]:
        ours = self.run(cell, self.b0)
        records = {"B0": ours, "費用 2 倍": self.run(cell, self.b0, cost_multiplier=SPEC.gates.cost_multiplier),
                   "B0（本文の期間）": self.run(cell, self.b0, TEXT_FIRST), "B0＋本文": self.run(cell, self.b0_with_text, TEXT_FIRST)}
        if isinstance(cell.shape.style, Tilt):
            records["点数ゼロ"] = self.run(cell, np.zeros_like(self.b0))
        return {"runs": {name: by_period(record) for name, record in records.items()},
                "random": [by_period(self.run(cell, random_scores(self.market.panel, "draw", n))) for n in range(SEEDS)],
                "explained": asdict(self.styles.explain(ours))}

    def variants(self, cell: Cell) -> dict[str, Any]:
        return {name: by_period(self.run(cell, self.material.score(families, self.universe))) for name, families in VARIANTS.items()}


def referee(material: Material, ledger: Ledger, spec: EvaluationSpec, name: str) -> dict[str, Any]:
    report = asdict(design(ledger, material.panel(BUNDLES[name]), material.proposal(name, spec), spec))
    del report["daily_ic"]
    return report


def settings(material: Material) -> dict[str, Any]:
    code = b"".join(Path(m.__file__).read_bytes() for m in (baseline, panel_module, portfolio, scoring))
    return {"real": material.real, "panel": material.plain.digest, "texted": material.texted.digest,
            "specs": {name: spec.fingerprint() for name, spec in SPECS.items()}, "code": hashlib.sha256(code).hexdigest(),
            "referee": referee_digest(), "first": str(FIRST), "last": str(LAST), "seeds": SEEDS, "kept": NOISE_KEPT_AFTER_HORIZON}


class Shelf:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def once(self, key: str, make: Callable[[], Any]) -> Any:
        path = self.folder / f"{key}.json"
        if not path.exists():
            started = perf_counter()
            self.write(path.name, json.dumps(_clean(make()), ensure_ascii=False, allow_nan=False))
            print(f"{key}: {perf_counter() - started:.0f} 秒", flush=True)
        return json.loads(path.read_text(encoding="utf-8"))

    def write(self, name: str, text: str) -> None:
        part = self.folder / f"{name}.part"
        part.write_text(text, encoding="utf-8")
        os.replace(part, self.folder / name)


def run(material: Material, ledger: Ledger, out: Path) -> dict[str, Any]:
    shelf, now = Shelf(out / "parts"), settings(material)
    before = shelf.once("settings", lambda: now)
    if changed := sorted(k for k in now if before.get(k) != now[k]):
        raise SystemExit(f"{out} には条件の違う結果がある（{changed}）。別の --out を使う")
    desk = lru_cache(maxsize=1)(partial(Desk, material))
    cells = {PRIMARY.key: shelf.once(PRIMARY.key, lambda: desk(PRIMARY.universe).cell(PRIMARY))}
    variants = shelf.once("variants", lambda: desk(PRIMARY.universe).variants(PRIMARY))
    judged = {spec.name: {name: shelf.once(f"referee-{spec.name}-{n}", partial(referee, material, ledger, spec, name))
                          for n, name in enumerate(BUNDLES)} for spec in SPECS.values()}
    for cell in CELLS:
        cells[cell.key] = shelf.once(cell.key, lambda cell=cell: desk(cell.universe).cell(cell))
    return {"settings": now, "primary": PRIMARY.key, "referee": judged, "variants": variants, "cells": cells}


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value:+.1%}"


def _plain(value: float | None, form: str) -> str:
    return "—" if value is None else format(value, form)


def _table(head: Sequence[str], rows: Sequence[Sequence[str]]) -> Iterator[str]:
    yield f"| {' | '.join(head)} |"
    yield "|" + "---|" * len(head)
    yield from (f"| {' | '.join(row)} |" for row in rows)
    yield ""


NUMBERS_HEAD = ("超過", "95% の幅", "追跡誤差", "IR", "t", "最大の負け幅", "費用", "回転", "1 回の注文", "保有数")
RIVALS_HEAD = ("費用 2 倍の超過", "点数ゼロの超過", "でたらめの超過（平均 ± ばらつき）", "B0 − でたらめ", "でたらめに勝った数", "でたらめの IR")
EXPLAINED_HEAD = ("割安で説明", "小型で説明", "残り", "残りの t")


def _numbers(n: Numbers) -> list[str]:
    return [_percent(n["yearly_excess"]), f"{_percent(n['low'])} 〜 {_percent(n['high'])}", _plain(n["tracking_error"], ".1%"),
            _plain(n["information_ratio"], ".2f"), _plain(n["t"], ".2f"), _percent(n["worst_relative_drawdown"]),
            _plain(n["yearly_cost"], ".2%"), _plain(n["yearly_turnover"], ".0%"), _plain(n["orders_a_turn"], ".0f"),
            _plain(n["names"], ".0f")]


def _excess(by: ByPeriod | None, period: str) -> str:
    return "—" if by is None else _percent(by[period]["yearly_excess"])


def _ahead(found: Mapping[str, Any], period: str) -> float:
    return found["runs"]["B0"][period]["yearly_excess"] - float(np.mean([r[period]["yearly_excess"] for r in found["random"]]))


def _rivals(found: Mapping[str, Any], period: str) -> list[str]:
    runs = found["runs"]
    random = [r[period]["yearly_excess"] for r in found["random"]]
    return [_excess(runs["費用 2 倍"], period), _excess(runs.get("点数ゼロ"), period),
            f"{np.mean(random):+.1%} ± {np.std(random, ddof=1):.1%}", _percent(_ahead(found, period)),
            f"{sum(runs['B0'][period]['yearly_excess'] > r for r in random)}/{len(random)}",
            f"{np.mean([r[period]['information_ratio'] for r in found['random']]):.2f}"]


def _explained(e: Numbers) -> list[str]:
    return [*(_percent(e[k]) for k in ("value_part", "size_part", "rest")), _plain(e["rest_t"], ".2f")]


def _from_text(period: str) -> str:
    return period if period == WHOLE or int(period[:4]) > TEXT_FIRST.year else f"{period} のうち {TEXT_FIRST} から"


def _show_primary(found: Mapping[str, Any], variants: Mapping[str, ByPeriod]) -> Iterator[str]:
    runs = found["runs"]
    yield from (f"## 主な組み合わせ: {PRIMARY.universe}、{PRIMARY.capital:,} 円、{PRIMARY.shape.name}、{PRIMARY.turn.name}、B0", "",
                "結果を見る前に決めた 1 つ。これより下は、すべて参考。", "")
    yield from _table(("期間", *NUMBERS_HEAD, *RIVALS_HEAD), [[p, *_numbers(n), *_rivals(found, p)] for p, n in runs["B0"].items()])
    yield from ("B0 の超過のうち、割安（上位 3 割 − 下位 3 割）と小型（小さい 3 割 − 大きい 3 割）の動きで説明できる分", "")
    yield from _table(EXPLAINED_HEAD, [_explained(found["explained"])])
    yield from (f"### 参考: 本文を足す（{TEXT_FIRST} から）", "", f"※ {AFTERWARDS}。", "")
    yield from _table(("期間", "点数", *NUMBERS_HEAD), [
        [_from_text(period), name, *_numbers(runs[key][period])] for period in runs["B0＋本文"]
        for name, key in (("B0", "B0（本文の期間）"), ("B0＋本文 ※", "B0＋本文"))])
    yield from ("### 参考: 系統を外したとき、1 つだけのとき", "")
    parts = [p for p in runs["B0"] if p != WHOLE]
    yield from _table(("点数", *NUMBERS_HEAD, *parts), [
        [name, *_numbers(by[WHOLE]), *(_excess(by, p) for p in parts)] for name, by in variants.items()])


def _show_referee(judged: Mapping[str, Mapping[str, Any]]) -> Iterator[str]:
    yield from ("## 参考: 採点機（`design`）", "", f"※ {AFTERWARDS}。", "")
    for spec in SPECS.values():
        rows = []
        for name, r in judged[spec.name].items():
            found = [(r["strengths"] or {}).get(u.name) for u in spec.universes]
            rows.append([f"{name}{' ※' if TEXT in BUNDLES[name] else ''}", "合格" if r["passed"] else "不合格",
                         *(f"{_plain(s['mean'], '+.4f')}（t {_plain(s['t'], '.2f')}）" if s else "計算しない" for s in found),
                         _plain(r["line"], ".2f"), _plain(r["trial"], "d"), _plain(r["coverage"], ".0%"),
                         "、".join(f"{gate}: {why}" for gate, why in r["failures"]) or "—"])
        yield from (f"### {spec.name}", "")
        yield from _table(("案", "合否", *(f"IC {u.name}" for u in spec.universes), "合格線", "試行", "値のある割合", "落ちた門と理由"), rows)


def _show_cells(cells: Mapping[str, Any]) -> Iterator[str]:
    yield from ("## 参考: 損益", "", ("◎ は `docs/research.md` で資金ごとに勧めた形。点数ゼロは、上位を選ぶ形では持つ銘柄が決まらないので出さない。"
                f"※ {AFTERWARDS}。"), "")
    for universe, capital in dict.fromkeys((c.universe, c.capital) for c in CELLS):
        ours = {f"{'◎ ' if c.shape == RECOMMENDED.get((universe, capital)) else ''}{c.shape.name}、{c.turn.name}": cells[c.key]
                for c in CELLS if (c.universe, c.capital) == (universe, capital)}
        yield from (f"### {universe}、{capital:,} 円", "")
        yield from _table(("形", *NUMBERS_HEAD, *RIVALS_HEAD, *EXPLAINED_HEAD), [
            [name, *_numbers(f["runs"]["B0"][WHOLE]), *_rivals(f, WHOLE), *_explained(f["explained"])] for name, f in ours.items()])
        spans = [p for p in periods(FIRST, LAST) if p != WHOLE]
        yield from ("期間ごとの超過。かっこは、でたらめの平均との差", "")
        yield from _table(("形", *spans), [
            [name, *(f"{_excess(f['runs']['B0'], p)}（{_percent(_ahead(f, p))}）" for p in spans)] for name, f in ours.items()])
        yield from (f"本文を足したとき（{TEXT_FIRST} から）", "")
        yield from _table(("形", "B0 の超過", "B0 の IR", "B0 の t", "B0＋本文 ※ の超過", "IR", "t"), [
            [name, *(cell for key in ("B0（本文の期間）", "B0＋本文") for n in [f["runs"][key][WHOLE]]
                     for cell in (_percent(n["yearly_excess"]), _plain(n["information_ratio"], ".2f"), _plain(n["t"], ".2f")))]
            for name, f in ours.items()])


def render(report: Mapping[str, Any]) -> str:
    s = report["settings"]
    text = "\n".join([
        "# 基準 B0 の成績", "", (f"{s['first']}〜{s['last']}。超過は、配当込みTOPIX に対する費用後の年率。95% の幅は、Newey-West の標準誤差の ±{NORMAL_95} 倍。"
        f"でたらめな点数は {s['seeds']} 通りで、{SPEC.horizon_sessions} 営業日後の自分との相関が {s['kept']}。"
        f"芯は配当込みTOPIX から年 {CORE.yearly_expense:.2%} を引いたもの。行列 {s['panel'][:12]}。"), "",
        *_show_primary(report["cells"][report["primary"]], report["variants"]), *_show_referee(report["referee"]),
        *_show_cells(report["cells"])])
    if s["real"]:
        return text
    for name in ("B0", *(f.name for f in B0_WITH_TEXT)):
        text = text.replace(name, f"乱数の{name}")
    return f"（通し試験。本物の点数は使っていない）\n\n{text}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="基準 B0 の採点と損益を 1 回で出す。--real を付けなければ、乱数を B0 の代わりにして流れる")
    ap.add_argument("--real", action="store_true", help="本物の B0 で流す。--ledger が要る")
    ap.add_argument("--ledger", type=Path, help="採点の台帳。--real のときだけ。乱数は --out の中の台帳に書く")
    ap.add_argument("--panel", type=Path, default=DEFAULT_PANEL)
    ap.add_argument("--answers", type=Path, default=DEFAULT_ANSWERS)
    ap.add_argument("--documents", type=Path, default=DEFAULT_DOCUMENTS)
    ap.add_argument("--out", type=Path, required=True, help="結果の置き場。同じ場所で流し直すと、終わった分を飛ばす")
    args = ap.parse_args(argv)
    if args.real != bool(args.ledger):
        ap.error("--real と --ledger は一緒に付ける")
    panel = load(args.panel)
    material = real_material(panel, args.answers, args.documents) if args.real else random_material(panel)
    top = Shelf(args.out)
    report = run(material, Ledger(args.ledger or args.out / "random_ledger.db"), args.out)
    top.write("report.json", json.dumps(report, ensure_ascii=False, allow_nan=False, indent=1))
    top.write("report.md", render(report))
    print(args.out / "report.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
