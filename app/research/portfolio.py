from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from functools import cached_property
from math import inf, nan, sqrt
from typing import Literal, Protocol

import numpy as np

from app.research.panel import Panel
from app.research.spec import SPEC, EvaluationSpec

SESSIONS_A_YEAR = 245
TRAILING_SESSIONS = 20
MIN_RETURNS = 5
HOLD_BAND_LOTS = 0.25
KEEP_RANK_MULTIPLE = 2
HARD_YEARS = (2018, 2020)
ROW_SLACK = 1e-9

Fill = Literal["open", "close"]


@dataclass(frozen=True)
class Core:
    yearly_expense: float
    daily_turnover: float


CORE = Core(yearly_expense=0.0008, daily_turnover=2_700_000_000)


@dataclass(frozen=True)
class View:
    score: np.ndarray
    member: np.ndarray
    index_weight: np.ndarray
    sector: np.ndarray
    lot_weight: np.ndarray
    tranches: np.ndarray


class Style(Protocol):
    @property
    def uses_core(self) -> bool: ...

    def tranche(self, view: View, number: int) -> np.ndarray: ...


def centred_ranks(values: np.ndarray, among: np.ndarray | None = None) -> np.ndarray:
    out, known = np.full(len(values), nan), np.isfinite(values)
    placed = np.sort(values[known if among is None else known & among])
    if len(placed):
        below, upto = (np.searchsorted(placed, values[known], side) for side in ("left", "right"))
        out[known] = (below + upto) / 2 / len(placed) - 0.5
    return out


def mean_ranks(parts: Sequence[np.ndarray], member: np.ndarray) -> np.ndarray:
    out = np.full(member.shape, nan)
    for row in range(len(out)) if parts else ():
        ranks = np.stack([centred_ranks(p[row], member[row]) for p in parts])
        known = np.isfinite(ranks)
        out[row] = np.where(known.any(axis=0), np.nan_to_num(ranks).sum(axis=0) / np.maximum(known.sum(axis=0), 1), nan)
    return out


def spread_to(totals: np.ndarray, wish: np.ndarray, low: np.ndarray, high: np.ndarray, group: np.ndarray) -> np.ndarray:
    def add(values: np.ndarray) -> np.ndarray:
        return np.bincount(group, values, len(totals))

    totals = np.clip(totals, add(low), add(high))
    under, over = np.full(len(totals), (wish - high).min()), np.full(len(totals), (wish - low).max())
    for _ in range(36):
        shift = (under + over) / 2
        heavy = add(np.clip(wish - shift[group], low, high)) > totals
        under, over = np.where(heavy, shift, under), np.where(heavy, over, shift)
    return np.clip(wish - over[group], low, high)


@dataclass(frozen=True)
class Tilt:
    max_active: float
    max_sector_active: float | None = None

    uses_core = False

    def weights(self, view: View) -> np.ndarray:
        rank = np.nan_to_num(centred_ranks(np.where(view.member, view.score, nan)))
        base = view.index_weight
        low = np.maximum(base - self.max_active, 0) * view.member
        high = (base + self.max_active) * view.member
        wish = base + 2 * self.max_active * rank
        together = np.zeros(len(base), dtype=int)
        out = spread_to(np.ones(1), wish, low, high, together)
        if self.max_sector_active is None:
            return out
        sector = np.nan_to_num(view.sector).astype(int)
        ours, index, floor, roof = (np.bincount(sector, v) for v in (out, base, low, high))
        sums = spread_to(np.ones(1), ours, np.maximum(index - self.max_sector_active, floor),
                         np.minimum(index + self.max_sector_active, roof), np.zeros(len(ours), dtype=int))
        return spread_to(sums, wish, low, high, sector)

    def tranche(self, view: View, number: int) -> np.ndarray:
        return self.weights(view) / len(view.tranches)


@dataclass(frozen=True)
class Picks:
    names: int
    share: float = 1.0
    max_per_sector: int | None = None

    @property
    def uses_core(self) -> bool:
        return self.share < 1

    def tranche(self, view: View, number: int) -> np.ndarray:
        count, slot = len(view.tranches), self.share / self.names
        seats = self.names // count + (number < self.names % count)
        score = np.where(view.member, view.score, nan)
        order = np.argsort(-score, kind="stable")[:np.isfinite(score).sum()]
        rank = np.full(len(score), len(score))
        rank[order] = np.arange(len(order))
        elsewhere = np.delete(view.tranches, number, axis=0).any(axis=0)
        fits = ~elsewhere & (view.lot_weight <= 2 * slot)
        stays = fits & (view.tranches[number] > 0) & (rank < KEEP_RANK_MULTIPLE * self.names)
        in_sector: dict[float, int] = {}
        for s in view.sector[elsewhere]:
            in_sector[s] = in_sector.get(s, 0) + 1
        out, taken = np.zeros(len(score)), 0
        for j in (*order[stays[order]], *order[(fits & ~stays)[order]]):
            if taken == seats:
                break
            s = view.sector[j]
            if self.max_per_sector is not None and in_sector.get(s, 0) >= self.max_per_sector:
                continue
            in_sector[s] = in_sector.get(s, 0) + 1
            out[j], taken = slot, taken + 1
        return out


def whole_lots(wish: np.ndarray, lot_price: np.ndarray, held_lots: np.ndarray, sigma: np.ndarray,
               spend_all: bool) -> np.ndarray:
    exact = wish / lot_price
    lots = np.floor(exact + ROW_SLACK)
    part = np.maximum(exact - lots, 0) + HOLD_BAND_LOTS * (held_lots > lots)
    if not spend_all:
        return lots + (part >= 0.5)
    left = wish.sum() - (lots * lot_price).sum()
    order = np.argsort(sigma ** 2 * lot_price * (1 - 2 * part), kind="stable")
    open_ = wish > 0
    while (fits := order[open_[order] & (lot_price[order] <= left)]).size:
        spent = np.cumsum(lot_price[fits])
        take = fits[spent <= left]
        lots[take] += 1
        open_[take] = False
        left -= lot_price[take].sum()
    return lots


def filled(values: np.ndarray) -> np.ndarray:
    seen = np.maximum.accumulate(np.where(np.isnan(values), -1, np.arange(len(values)).reshape(-1, *[1] * (values.ndim - 1))))
    out = np.take_along_axis(values, np.maximum(seen, 0), axis=0)
    return np.where(seen < 0, nan, out)


def over_past(values: np.ndarray, sessions: int) -> np.ndarray:
    run = np.cumsum(values, axis=0, dtype=float)
    run[sessions:] -= run[:-sessions].copy()
    return run


def _trailing(values: np.ndarray, seen: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return over_past(np.where(seen, values, 0), TRAILING_SESSIONS), over_past(seen, TRAILING_SESSIONS)


class Market:
    def __init__(self, panel: Panel, universe: str = SPEC.primary_universe) -> None:
        member = panel.known[f"in_{universe}"] == 1
        self.panel = panel
        self.universe = universe
        self.sessions = panel.sessions
        self.columns = np.flatnonzero(member.any(axis=0))
        self.sector, self.open, self.close, self.cap = (
            self._known(name) for name in ("sector33", "open", "close", "market_cap"))
        factor = np.nan_to_num(self._known("adj_factor"), nan=1.0)
        self.factor = factor
        self.shares_after = np.where(factor < 1, np.round(1 / factor.astype(float), 3), 1 / np.round(factor.astype(float), 3))
        self.dividend, self.buyable, self.sellable, self.delisted = (
            np.nan_to_num(panel.outcomes[name][:, self.columns]) for name in ("dividend", "buyable", "sellable", "delisted"))
        self.last = self.close.astype(float)
        for i in range(1, len(self.last)):
            missing = np.isnan(self.last[i])
            self.last[i, missing] = self.last[i - 1, missing] * factor[i, missing]
        self.member = member[:, self.columns] & ~np.isnan(self.last)
        self.last[np.isnan(self.last)] = 1.0
        self.cap = np.nan_to_num(filled(self.cap)) * self.member
        listed = ~np.isnan(self._known("scale"))
        index = filled(self._known("index_close"))
        with np.errstate(invalid="ignore"):
            change = np.vstack([np.full(index.shape[1], nan), index[1:] / index[:-1] - 1])
        change[1:][~(listed[1:] & listed[:-1])] = nan
        self.growth = np.where(listed, 1 + np.nan_to_num(change), 0)
        turnover, days = _trailing(np.nan_to_num(self._known("turnover")), listed)
        self.turnover = turnover / np.maximum(days, 1)
        self.sigma = self._sigma(change)
        levels = {name: filled(panel.benchmarks[name]) for name in panel.benchmarks}
        total, price, opened = levels["topix_tr"], levels["topix"], levels["topix_open"]
        paid = np.append(0, total[1:] / total[:-1] - price[1:] / price[:-1])
        self.total = total
        self.total_open = np.append(total[0], total[:-1] * (opened[1:] / price[:-1] + paid[1:]))
        self.core_sigma = self._sigma(np.append(nan, price[1:] / price[:-1] - 1)[:, None])[:, 0]

    def _known(self, name: str) -> np.ndarray:
        return self.panel.known[name][:, self.columns]

    @staticmethod
    def _sigma(change: np.ndarray) -> np.ndarray:
        seen = ~np.isnan(change)
        first, n = _trailing(change, seen)
        second, _ = _trailing(np.square(change), seen)
        enough = n >= MIN_RETURNS
        n = np.maximum(n, 2)
        out = np.where(enough, np.sqrt(np.maximum(second - first ** 2 / n, 0) / (n - 1)), nan)
        middle = [np.median(row[~np.isnan(row)]) if (~np.isnan(row)).any() else 0.0 for row in out]
        return np.where(enough, out, np.array(middle)[:, None])

    def index_weight(self, row: int) -> np.ndarray:
        return self.cap[row] / self.cap[row].sum()

    def rows(self, first: date, last: date) -> tuple[int, int]:
        return bisect_left(self.sessions, first), bisect_right(self.sessions, last)


@dataclass(frozen=True)
class Costs:
    half_spread: np.ndarray
    impact: np.ndarray
    thinnest: np.ndarray

    @classmethod
    def of(cls, turnover: np.ndarray, sigma: np.ndarray, spec: EvaluationSpec, multiplier: float) -> Costs:
        turnover = np.asarray(turnover, dtype=float)
        tiers = sorted(spec.cost_tiers, key=lambda t: t.min_daily_turnover)
        at = np.searchsorted([t.min_daily_turnover for t in tiers], turnover, side="right") - 1
        half = np.array([t.half_spread_bps for t in tiers])[at] / 1e4
        with np.errstate(divide="ignore", invalid="ignore"):
            impact = np.where(turnover > 0, spec.impact_coefficient * sigma / np.sqrt(turnover), inf)
        return cls(half * multiplier, impact * multiplier, at == 0)

    def split(self, value: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        value = np.abs(value)
        return value * self.half_spread, value ** 1.5 * np.where(value > 0, self.impact, 0)

    def yen(self, value: np.ndarray) -> np.ndarray:
        spread, impact = self.split(value)
        return spread + impact


DAILY = ("gain", "dividend", "spread", "impact", "core_cost", "core_expense", "traded", "expired_value", "expired_orders",
         "cut_value", "orders", "thinnest_traded", "thinnest_cost", "names", "cash", "core")
TRADING_COSTS = ("spread", "impact", "core_cost")


class Account:
    def __init__(self, market: Market, capital: float, spec: EvaluationSpec, cost_multiplier: float) -> None:
        self.market = market
        self.spec = spec
        self.cost_multiplier = cost_multiplier
        self.cash = float(capital)
        self.shares = np.zeros(len(market.columns))
        self.stock_value = 0.0
        self.core_value = 0.0
        self.core_level = nan
        self.today = dict.fromkeys(DAILY, 0.0)

    @property
    def nav(self) -> float:
        return self.cash + self.stock_value + self.core_value

    def _revalue(self, price: np.ndarray, core_level: float) -> None:
        stock = float(self.shares @ price)
        core = self.core_value * core_level / self.core_level
        self.today["gain"] += stock - self.stock_value + core - self.core_value
        self.stock_value, self.core_value, self.core_level = stock, core, core_level

    def start(self, row: int) -> None:
        self.core_level = self.market.total[row]

    def open_day(self, row: int) -> None:
        self.today = dict.fromkeys(DAILY, 0.0)
        m = self.market
        paid = float(self.shares @ m.dividend[row])
        self.today["dividend"] = paid
        self.cash += paid
        if (m.factor[row][self.shares > 0] != 1).any():
            unit = min(self.spec.lot_shares, 1)
            exact = self.shares * m.shares_after[row]
            self.shares = np.floor(exact / unit + 1e-6) * unit
            rest = float((exact - self.shares) @ (m.last[row - 1] * m.factor[row]))
            self.cash += rest
            self.stock_value -= rest

    def trade(self, row: int, target: np.ndarray, uses_core: bool, fill: Fill) -> None:
        m, lot = self.market, self.spec.lot_shares
        ordered_at = m.last[row - 1] * m.factor[row]
        costs = Costs.of(m.turnover[row - 1], m.sigma[row - 1], self.spec, self.cost_multiplier)
        core_costs = Costs.of(np.array(CORE.daily_turnover), m.core_sigma[row - 1], self.spec, self.cost_multiplier)
        wanted_change = target * self.nav - self.shares * ordered_at
        reserve = float(np.where(np.isfinite(costs.impact), costs.yen(wanted_change), 0).sum())
        if uses_core:
            reserve += float(core_costs.yen(wanted_change.sum()))
        budget = max(self.nav - reserve, 0)
        wanted = whole_lots(target * budget, ordered_at * lot, self.shares / lot, m.sigma[row - 1], not uses_core) * lot
        orders = np.where(wanted > self.shares, np.floor((wanted - self.shares) / lot + 1e-6) * lot, wanted - self.shares)
        core_order = budget - float(wanted @ ordered_at) - self.core_value if uses_core else 0.0

        if fill == "open":
            price, core_level = np.where(np.isnan(m.open[row]), ordered_at, m.open[row]), m.total_open[row]
        else:
            price, core_level = m.last[row], m.total[row]
        core_order *= core_level / self.core_level
        self._revalue(price, core_level)
        can = np.isfinite(costs.impact) & np.where(orders < 0, m.sellable[row] > 0, m.buyable[row] > 0)
        value = orders * price
        self.today["expired_value"] = float(np.abs(value[~can]).sum())
        self.today["expired_orders"] = float((~can & (orders != 0)).sum())
        self.today["orders"] = float((orders != 0).sum() + (core_order != 0))

        self._fill(np.where(can & (orders < 0), orders, 0), price, costs)
        if core_order < 0:
            self._trade_core(max(core_order, -self.core_value), core_costs)
        buys = np.where(can & (orders > 0), orders, 0)
        kept = self._within_cash(buys, price, costs)
        self.today["cut_value"] = float((buys - kept) @ price)
        self._fill(kept, price, costs)
        if core_order > 0:
            highest = self.cash - float(core_costs.yen(self.cash))
            self._trade_core(min(core_order, max(highest, 0)), core_costs)

    def _within_cash(self, buys: np.ndarray, price: np.ndarray, costs: Costs) -> np.ndarray:
        lot = self.spec.lot_shares
        order = np.flatnonzero(buys)
        spend = (buys * price + costs.yen(buys * price))[order]
        if spend.sum() <= self.cash:
            return buys
        biggest = np.argsort(-spend, kind="stable")
        order, spend = order[biggest], spend[biggest]
        total = np.cumsum(spend)
        out = np.where(np.isin(np.arange(len(buys)), order[total <= self.cash]), buys, 0)
        first = int((total <= self.cash).sum())
        left = self.cash - (total[first - 1] if first else 0)
        j = order[first]
        out[j] = np.floor(left / (spend[first] / buys[j]) / lot) * lot
        return out

    def _fill(self, orders: np.ndarray, price: np.ndarray, costs: Costs) -> None:
        value = orders * price
        by_stock = costs.split(value)
        spread, impact = (float(x.sum()) for x in by_stock)
        self.today["thinnest_traded"] += float(np.abs(value[costs.thinnest]).sum())
        self.today["thinnest_cost"] += float(sum(x[costs.thinnest].sum() for x in by_stock))
        self.shares = self.shares + orders
        self.stock_value += float(value.sum())
        self.cash -= float(value.sum()) + spread + impact
        self.today["spread"] += spread
        self.today["impact"] += impact
        self.today["traded"] += float(np.abs(value).sum())

    def _trade_core(self, value: float, costs: Costs) -> None:
        cost = float(costs.yen(np.array(value)))
        self.core_value += value
        self.cash -= value + cost
        self.today["core_cost"] += cost
        self.today["traded"] += abs(value)

    def close_day(self, row: int) -> None:
        m = self.market
        self._revalue(m.last[row], m.total[row])
        expense = self.core_value * CORE.yearly_expense / SESSIONS_A_YEAR
        self.core_value -= expense
        self.today["core_expense"] = expense
        gone = (m.delisted[row] > 0) & (self.shares > 0)
        if gone.any():
            proceeds = float(self.shares[gone] @ m.last[row][gone])
            self.cash += proceeds
            self.stock_value -= proceeds
            self.shares = np.where(gone, 0, self.shares)
        self.today["names"] = float((self.shares > 0).sum())
        self.today["cash"], self.today["core"] = self.cash, self.core_value


class Plan:
    def __init__(self, market: Market, scores: np.ndarray, style: Style, spec: EvaluationSpec) -> None:
        if spec.horizon_sessions % spec.tranches:
            raise ValueError("horizon_sessions が tranches で割り切れない")
        if spec.entry_lag_sessions != 1:
            raise ValueError("約定は翌営業日だけに対応する")
        self.market = market
        self.scores = scores[:, market.columns]
        self.style = style
        self.lot = spec.lot_shares
        self.every = spec.horizon_sessions // spec.tranches
        self.ideal = np.zeros((spec.tranches, len(market.columns)))

    def renew(self, row: int, number: int, nav: float) -> None:
        m = self.market
        view = View(self.scores[row], m.member[row], m.index_weight(row), m.sector[row],
                    m.last[row] * self.lot / nav, self.ideal)
        self.ideal[number] = self.style.tranche(view, number) * nav

    def target(self, nav: float) -> np.ndarray:
        total = self.ideal.sum(axis=0)
        return total / (max(total.sum(), nav) if self.style.uses_core else total.sum() or nav)


@dataclass(frozen=True)
class Summary:
    years: float
    yearly_return: float
    yearly_benchmark: float
    yearly_excess: float
    tracking_error: float
    information_ratio: float
    t: float
    worst_relative_drawdown: float
    excess_by_year: dict[int, float]
    hard_years_excess: float
    yearly_cost: float
    yearly_turnover: float
    break_even_bps: float
    names: float
    core_share: float
    cash_share: float
    expired_share: float
    orders_a_turn: float
    thinnest_traded_share: float
    thinnest_cost_share: float


def newey_west_t(values: np.ndarray, lags: int) -> float:
    gap = values - values.mean()
    variance = gap @ gap
    for k in range(1, min(lags, len(values) - 1) + 1):
        variance += 2 * (1 - k / (lags + 1)) * (gap[k:] @ gap[:-k])
    return float(values.mean() / sqrt(variance) * len(values)) if variance > 0 else 0.0


@dataclass(frozen=True)
class Record:
    days: tuple[date, ...]
    nav: np.ndarray
    benchmark: np.ndarray
    daily: dict[str, np.ndarray]
    codes: tuple[str, ...]
    shares: np.ndarray
    lags: int

    @cached_property
    def returns(self) -> np.ndarray:
        return self.nav[1:] / self.nav[:-1] - 1

    @cached_property
    def excess(self) -> np.ndarray:
        return self.returns - (self.benchmark[1:] / self.benchmark[:-1] - 1)

    @property
    def trading_cost(self) -> np.ndarray:
        return np.sum([self.daily[name] for name in TRADING_COSTS], axis=0)

    def between(self, first: date, last: date) -> Record:
        a, b = max(bisect_left(self.days, first) - 1, 0), bisect_right(self.days, last)
        return replace(self, days=self.days[a:b], nav=self.nav[a:b], benchmark=self.benchmark[a:b], shares=self.shares[a:b],
                       daily={name: np.append(0.0, values[a + 1:b]) for name, values in self.daily.items()})

    def _over(self, first: int, last: int) -> float:
        rows = [i for i, d in enumerate(self.days) if first <= d.year <= last]
        a, b = max(rows[0] - 1, 0), rows[-1]
        return float(self.nav[b] / self.nav[a] / (self.benchmark[b] / self.benchmark[a]) - 1)

    def summary(self) -> Summary:
        n, x = len(self.excess), self.excess
        years = n / SESSIONS_A_YEAR
        relative = self.nav / self.nav[0] / (self.benchmark / self.benchmark[0])
        before = self.nav[:-1]
        traded, cost = (float((v[1:] / before).mean()) * SESSIONS_A_YEAR for v in (self.daily["traded"], self.trading_cost))
        gross = float(x.mean()) * SESSIONS_A_YEAR + cost
        orders = self.daily["traded"].sum() + self.daily["expired_value"].sum()
        turns = int((self.daily["orders"] > 0).sum())
        bought_and_sold, paid = float(self.daily["traded"].sum()), float(self.trading_cost.sum())
        deviation = float(x.std())
        seen = sorted({d.year for d in self.days[1:]})
        return Summary(
            years=years,
            yearly_return=float((self.nav[-1] / self.nav[0]) ** (1 / years) - 1),
            yearly_benchmark=float((self.benchmark[-1] / self.benchmark[0]) ** (1 / years) - 1),
            yearly_excess=float(relative[-1] ** (1 / years) - 1),
            tracking_error=deviation * sqrt(SESSIONS_A_YEAR),
            information_ratio=float(x.mean()) / deviation * sqrt(SESSIONS_A_YEAR) if deviation else 0.0,
            t=newey_west_t(x, self.lags),
            worst_relative_drawdown=float((relative / np.maximum.accumulate(relative) - 1).min()),
            excess_by_year={y: self._over(y, y) for y in seen},
            hard_years_excess=self._over(*HARD_YEARS) if {*range(HARD_YEARS[0], HARD_YEARS[1] + 1)} <= {*seen} else nan,
            yearly_cost=cost,
            yearly_turnover=traded / 2,
            break_even_bps=gross / traded * 1e4 if traded else nan,
            names=float(self.daily["names"][1:].mean()),
            core_share=float((self.daily["core"] / self.nav)[1:].mean()),
            cash_share=float((self.daily["cash"] / self.nav)[1:].mean()),
            expired_share=float(self.daily["expired_value"].sum() / orders) if orders else 0.0,
            orders_a_turn=float(self.daily["orders"].sum() / turns) if turns else 0.0,
            thinnest_traded_share=float(self.daily["thinnest_traded"].sum() / bought_and_sold) if bought_and_sold else 0.0,
            thinnest_cost_share=float(self.daily["thinnest_cost"].sum() / paid) if paid else 0.0,
        )


def simulate(market: Market, scores: np.ndarray, style: Style, capital: float, *, first: date, last: date,
             spec: EvaluationSpec = SPEC, cost_multiplier: float = 1.0, fill: Fill = "open") -> Record:
    if scores.shape != (len(market.sessions), len(market.panel.codes)):
        raise ValueError("点数の形が行列と違う")
    start, stop = market.rows(first, last)
    account, plan = Account(market, capital, spec, cost_multiplier), Plan(market, scores, style, spec)
    account.start(start)
    for number in range(spec.tranches):
        plan.renew(start, number, capital)
    due: np.ndarray | None = plan.target(capital)
    nav, daily, shares = [account.nav], {name: [0.0] for name in DAILY}, [account.shares]
    for row in range(start + 1, stop):
        account.open_day(row)
        if due is not None:
            account.trade(row, due, style.uses_core, fill)
            due = None
        account.close_day(row)
        nav.append(account.nav)
        shares.append(account.shares)
        for name in DAILY:
            daily[name].append(account.today[name])
        plan.ideal *= market.growth[row]
        turn, rest = divmod(row - start, plan.every)
        if not rest:
            plan.renew(row, turn % spec.tranches, account.nav)
            due = plan.target(account.nav)
    first_fill = (market.total_open if fill == "open" else market.total)[start + 1]
    return Record(market.sessions[start:stop], np.array(nav), np.append(first_fill, market.total[start + 1:stop]),
                  {name: np.array(values) for name, values in daily.items()},
                  tuple(market.panel.codes[j] for j in market.columns), np.array(shares, dtype=np.float32), plan.every)


def combine(market: Market, parts: Sequence[np.ndarray]) -> np.ndarray:
    out = np.full((len(market.sessions), len(market.panel.codes)), nan)
    out[:, market.columns] = np.where(market.member, mean_ranks([p[:, market.columns] for p in parts], market.member), nan)
    return out


@dataclass(frozen=True)
class Increment:
    without: Record
    added: Record

    @property
    def difference(self) -> np.ndarray:
        return self.added.returns - self.without.returns

    @property
    def yearly_excess(self) -> float:
        return float(self.difference.mean()) * SESSIONS_A_YEAR

    @property
    def t(self) -> float:
        return newey_west_t(self.difference, self.added.lags)


def increment(market: Market, bundle: Sequence[np.ndarray], candidate: np.ndarray, style: Style, capital: float, *,
              first: date, last: date, spec: EvaluationSpec = SPEC, cost_multiplier: float = 1.0) -> Increment:
    if not bundle and isinstance(style, Picks) and not style.uses_core:
        raise ValueError("芯の無い組入れは、点数が無いと何も持てない")
    without, added = (simulate(market, combine(market, parts), style, capital, first=first, last=last, spec=spec,
                               cost_multiplier=cost_multiplier) for parts in (bundle, [*bundle, candidate]))
    return Increment(without, added)
