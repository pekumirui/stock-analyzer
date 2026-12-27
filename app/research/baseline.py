from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from dataclasses import dataclass
from math import nan
from pathlib import Path
from typing import Literal

import numpy as np

from app.research.panel import Known
from app.research.portfolio import SESSIONS_A_YEAR, Market, Record, centred_ranks, filled, mean_ranks, over_past
from app.research.scoring import WINDOW_SESSIONS

TEXT_ITEM = "text_answers"
TEXT_VERSION = "v1f8"
EDGE = 0.3
QUESTIONS = {
    "now-control-ahead_of_plan": 1,
    "now-control-behind_plan": -1,
    "ahead-outlook-kept_despite_strong": 1,
    "now-leading-orders_up": 1,
    "now-leading-backlog_up": 1,
    "now-leading-inventory_adjustment_done": 1,
}


@dataclass(frozen=True)
class Family:
    name: str
    formula: str
    direction: Literal[1, -1]
    source: str
    parts: Callable[[Known], Sequence[np.ndarray]]


def _ratio(above: np.ndarray, below: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore", divide="ignore"):
        return above / below


def _ago(values: np.ndarray, sessions: int) -> np.ndarray:
    out = np.full_like(values, nan)
    out[sessions:] = values[:-sessions]
    return out


def _value(known: Known) -> Sequence[np.ndarray]:
    cap = filled(known["market_cap"])
    return (_ratio(known["equity"], cap), _ratio(known["forecast_profit"], cap),
            _ratio(known["forecast_dividend"], filled(known["index_close"])))


def _revised(amounts: np.ndarray) -> np.ndarray:
    started = np.logical_or.accumulate(np.isfinite(amounts), axis=0)
    unknown = over_past(started & np.isnan(amounts), WINDOW_SESSIONS) > 0
    return np.where(started & ~unknown, over_past(np.nan_to_num(amounts), WINDOW_SESSIONS), nan)


def _revision(known: Known) -> Sequence[np.ndarray]:
    total = np.where(np.isnan(known["forecast_operating_profit"]),
                     _revised(known["revision_profit"]), _revised(known["revision_operating_profit"]))
    return (_ratio(total, filled(known["market_cap"])),)


def _share_growth(known: Known) -> Sequence[np.ndarray]:
    return (_ratio(known["shares"], _ago(known["shares"], SESSIONS_A_YEAR)) - 1,)


def _text(known: Known) -> Sequence[np.ndarray]:
    answers = known[TEXT_ITEM]
    live = over_past(np.isfinite(answers), WINDOW_SESSIONS) > 0
    return (np.where(live, filled(answers), nan),)


VALUE = Family(
    "割安と還元", "自己資本 ÷ 時価総額、会社予想の純利益 ÷ 時価総額、予想配当利回りの 3 つの順位の平均", 1,
    "KAB-963 の調査", _value)
REVISION = Family(
    "会社予想の修正", f"直近 {WINDOW_SESSIONS} 営業日の営業利益予想の修正額の合計 ÷ 時価総額。営業利益の予想が無い会社は純利益", 1,
    "KAB-963 の調査", _revision)
SHARES = Family(
    "株数の減少", f"株数 ÷ {SESSIONS_A_YEAR} 営業日前の株数 − 1", -1, "KAB-963 の調査", _share_growth)
TEXT = Family(
    "短信の本文", f"6 問の確率の符号つきの和。開示から {WINDOW_SESSIONS} 営業日", 1, "KAB-877", _text)
B0 = (VALUE, REVISION, SHARES)
B0_WITH_TEXT = (*B0, TEXT)
BUNDLES = {"B0": B0, "B0＋本文": B0_WITH_TEXT, **{f"{f.name}だけ": (f,) for f in B0_WITH_TEXT}}


def score(known: Known, families: Sequence[Family], universe: str) -> np.ndarray:
    member = known[f"in_{universe}"] == 1
    return mean_ranks([mean_ranks([f.direction * p for p in f.parts(known)], member) for f in families], member)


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


def edge_returns(market: Market, values: np.ndarray) -> np.ndarray:
    moves = market.panel.outcomes["return_close"][:, market.columns]
    out = np.zeros(len(values))
    for row in range(1, len(out)):
        ranks = centred_ranks(np.where(market.member[row - 1], values[row - 1], nan))
        known = np.isfinite(moves[row])
        top, bottom = (moves[row][known & side] for side in (ranks >= 0.5 - EDGE, ranks <= EDGE - 0.5))
        if len(top) and len(bottom):
            out[row] = top.mean(dtype=float) - bottom.mean(dtype=float)
    return out


@dataclass(frozen=True)
class Explained:
    value_beta: float
    size_beta: float
    value_part: float
    size_part: float
    rest: float
    rest_t: float


def explain(excess: np.ndarray, value: np.ndarray, size: np.ndarray, lags: int) -> Explained:
    x = np.column_stack([np.ones(len(excess)), value, size])
    inverse = np.linalg.pinv(x.T @ x)
    beta = inverse @ x.T @ excess
    moment = x * (excess - x @ beta)[:, None]
    spread = moment.T @ moment
    for k in range(1, min(lags, len(x) - 1) + 1):
        shared = moment[k:].T @ moment[:-k]
        spread += (1 - k / (lags + 1)) * (shared + shared.T)
    error = float(np.sqrt((inverse @ spread @ inverse)[0, 0]))
    return Explained(float(beta[1]), float(beta[2]), *(float(v) * SESSIONS_A_YEAR for v in (
        beta[1] * value.mean(), beta[2] * size.mean(), beta[0])), float(beta[0]) / error if error else nan)


class Styles:
    def __init__(self, market: Market, value_score: np.ndarray) -> None:
        self.market = market
        self.value = edge_returns(market, value_score[:, market.columns])
        self.size = edge_returns(market, -market.cap)

    def explain(self, record: Record) -> Explained:
        start, stop = self.market.rows(record.days[0], record.days[-1])
        held = slice(start, stop - 1)
        return explain(record.excess, self.value[held], self.size[held], record.lags)
