from __future__ import annotations

import hashlib
import json
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator, Mapping, Sequence
from copy import copy
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from functools import cached_property
from itertools import groupby
from math import isnan, log, nan
from operator import attrgetter, itemgetter
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.config import EARNINGS_PARAMS
from app.market.adjust import RIGHTS_ISSUE
from app.market.analytics import (attach_restated, attach_standards, current_statement, disclosure_order, history_rows,
                                  is_actual, last_year_statement, metrics, no_open_days, previous_statement,
                                  report_order, same_period_last_year, single_from, single_last_year, standard_switched)
from app.market.forecasts import Sourced, forecast_points, latest_forecast, num, outstanding_shares, stated_value
from app.market.jquants_names import SECTOR33_NAMES
from app.market.margin import SHORT_REPORT_DAYS, SHORT_REPORT_MIN, ShortReports, balance_published_on
from app.market.market_index import SCALES
from app.market.reported import Newest, newest_full_year
from app.market.revisions import ANNUAL_REPORT_PERIODS, forecast_year, statement_points
from app.market.screen_metrics import RECORD_DATE_LAG_DAYS, annual_dividend
from app.models import (DIVIDEND_ITEM, DailyPrice, IndexBar, MarginBalance, ShortPosition, Statement, StockClassInterval,
                        Topix)
from app.paper_trade.calendar import trading_days
from app.paper_trade.corporate import last_cum_date
from app.paper_trade.market import DIVIDEND_KEYS
from app.point_in_time import readable_on
from app.research.spec import COMBINED, COMBINED_PARTS, SPEC, SPECS, UNIVERSE_NAMES, UNIVERSES, TurnoverFloor
from app.revisions import ACTUAL, WITHDRAWN, step_of

EPOCH = date(1970, 1, 1)
SCALE_CODES = {"-": 0, **{name: i for i, name in enumerate(SCALES, 1)}}
SECTOR_CODES = {name: int(code) for code, name in SECTOR33_NAMES.items()}
CODES_PER_CHUNK = 100
CALENDAR_AHEAD_DAYS = 31
OTHER_SHARE_BASIS = log(1.4)
SAME_AMOUNT = 0.01
REVISED_ITEMS = ("profit", "operating_profit")
RENAMED_SELLERS = {"JPモルガン証券株式会社": "JPM Securities Japan Co Ltd.", "J.P.Morgan Securities plc": "J.P. MORGAN SECURITIES PLC"}
QUARTER_CHANGES = {"quarter_operating_profit_change": "operating_profit", "quarter_sales_change": "net_sales"}
REPORTED_BALANCES = {"total_assets": "TA", "equity": "ShEq", "cash": "CashEq"}
ANNUAL_AMOUNTS = {"annual_profit": "NP", "annual_operating_cash_flow": "CFO"}
MARGIN_BALANCES = {"margin_long": "long_vol", "margin_short": "short_vol"}
MARGIN_BALANCE_SESSIONS = 10


@dataclass(frozen=True)
class Item:
    name: str
    meaning: str
    unit: str


BASE_SHARE = "上場の始点（最初の営業日か再上場の日）の 1 株"
KNOWN = (
    Item("open", "始値", "円"),
    Item("high", "高値", "円"),
    Item("low", "安値", "円"),
    Item("close", "終値", "円"),
    Item("volume", "出来高", "株"),
    Item("turnover", "売買代金", "円"),
    Item("market_cap", "自己株を除いた時価総額", "円"),
    Item("adj_factor", "その日が権利落ち日の分割・併合の係数。ふだんは 1", "倍"),
    Item("index_open", "分割を前向きにつないだ始値", f"円 / {BASE_SHARE}"),
    Item("index_high", "分割を前向きにつないだ高値", f"円 / {BASE_SHARE}"),
    Item("index_low", "分割を前向きにつないだ安値", f"円 / {BASE_SHARE}"),
    Item("index_close", "分割を前向きにつないだ終値", f"円 / {BASE_SHARE}"),
    Item("index_volume", "分割を前向きにつないだ出来高", BASE_SHARE),
    Item("scale", "規模区分: " + ", ".join(f"{code}={name}" for name, code in SCALE_CODES.items()), "番号"),
    Item("sector33", "業種33（app/market/jquants_names.py の SECTOR33_NAMES の番号）", "番号"),
    *(Item(f"in_{name}", f"その日に {name} に入っているか。銘柄一覧からは決められない日の銘柄は NaN", "0/1")
      for name in UNIVERSE_NAMES),
    Item("forecast_profit", "いま有効な会社予想の純利益", "円"),
    Item("forecast_operating_profit", "いま有効な会社予想の営業利益", "円"),
    Item("forecast_year_end", "いま有効な会社予想の対象の年度末", "1970-01-01 からの日数"),
    *(Item(f"revision_{item}", f"その日に読めた、同じ年度の会社予想の{name}の修正額。修正の無い日は 0、取り下げた日は NaN", "円")
      for item, name in zip(REVISED_ITEMS, ("純利益", "営業利益"))),
    Item("total_assets", "最新の決算短信の総資産", "円"),
    Item("equity", "最新の決算短信の自己資本", "円"),
    Item("cash", "決算短信に最後に書かれた期末の現金及び現金同等物。本決算と 2Q の短信にしか無いことが多く、次に書かれるまで前の値が続く", "円"),
    Item("annual_profit", "最新の本決算の純利益の実績。12 か月分（期の長さが変わった年はその期の分）で、四半期の短信では動かない", "円"),
    Item("annual_operating_cash_flow", "最新の本決算の営業キャッシュフローの実績。annual_profit と同じ期の分で、四半期の短信では動かない。"
                                       "その本決算に無ければ NaN", "円"),
    Item("operating_profit_change", "最新の決算短信の累計営業利益 − 前年同期。期間か会計基準が違って比べられないときは NaN", "円"),
    *(Item(name, f"最新の決算短信の 3 か月だけの{label} − 前年の同じ 3 か月。3 か月だけの値を作れないときと、"
                 "期間か会計基準が違って比べられないときは NaN", "円")
      for name, label in zip(QUARTER_CHANGES, ("営業利益", "売上高"))),
    Item("shares", "発行済株数 − 自己株。分割の影響を除いてあり、前年からの変化は発行と自社株買いだけ。どの株数での値か分からない間は NaN", BASE_SHARE),
    Item("forecast_dividend", "年間配当の会社予想。index_close で割ると利回り。どの株数での値か分からない間は NaN", f"円 / {BASE_SHARE}"),
    Item("annual_dividend", "最新の本決算の年間配当の実績。index_close で割ると利回り", f"円 / {BASE_SHARE}"),
    Item("short_reported", f"公表された空売り残高割合の合計。報告者ごとに最新の報告を取り、{SHORT_REPORT_MIN:.1%} 以上だけを足す。"
                           "公表日の翌営業日から入る。0 は報告が無いことで、空売りが無いことではない。"
                           f"公表のデータが {SHORT_REPORT_DAYS} 日分たまるまでは NaN", "発行済株数に対する比率"),
    *(Item(name, f"信用取引の{label}（一般信用と制度信用の合計）。公表日の翌営業日から入り、次の残高が読めるまで続く。"
                 f"申込日から {MARGIN_BALANCE_SESSIONS} 営業日を過ぎても次が無ければ NaN", BASE_SHARE)
      for name, label in zip(MARGIN_BALANCES, ("買い残", "売り残"))),
)
OUTCOMES = (
    Item("return_open", "その日の始値から翌営業日の始値までの配当込みリターン。上場の最後の日は終値まで", "比率"),
    Item("return_close", "その日の終値から翌営業日の終値までの配当込みリターン。上場の最後の日は 0", "比率"),
    Item("dividend", "その日が権利落ち日の配当（税引き前）", "円 / 権利付最終日の 1 株"),
    Item("buyable", "その日の始値で買えるか", "0/1"),
    Item("sellable", "その日の始値で売れるか", "0/1"),
    Item("delisted", "上場の最後の日。持ち分は終値で手放す", "0/1"),
)
BENCHMARKS = (
    Item("topix_tr", "配当込みTOPIX の終値。始値は公表されていない", "ポイント"),
    Item("topix", "TOPIX の終値", "ポイント"),
    Item("topix_open", "TOPIX の始値", "ポイント"),
)
OUTCOME_NAMES = frozenset(i.name for i in OUTCOMES)


class Columns(Mapping[str, np.ndarray]):
    def __init__(self, arrays: Mapping[str, np.ndarray]) -> None:
        self._arrays = {}
        for name, array in arrays.items():
            view = array.view()
            view.flags.writeable = False
            self._arrays[name] = view

    def __getitem__(self, name: str) -> np.ndarray:
        return self._arrays[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._arrays)

    def __len__(self) -> int:
        return len(self._arrays)


class Known(Columns):
    def __init__(self, arrays: Mapping[str, np.ndarray]) -> None:
        if mixed := sorted(OUTCOME_NAMES & set(arrays)):
            raise ValueError(f"成績の項目を known に入れない: {mixed}")
        super().__init__(arrays)


class Outcomes(Columns):
    def __init__(self, arrays: Mapping[str, np.ndarray]) -> None:
        if other := sorted(set(arrays) - OUTCOME_NAMES):
            raise ValueError(f"成績でない項目を outcomes に入れない: {other}")
        super().__init__(arrays)


class Benchmarks(Columns):
    pass


@dataclass(frozen=True, eq=False)
class Panel:
    sessions: tuple[date, ...]
    codes: tuple[str, ...]
    known: Known
    outcomes: Outcomes
    spec_versions: Mapping[str, int]
    benchmarks: Benchmarks = field(default_factory=lambda: Benchmarks({}))

    def __post_init__(self) -> None:
        if not isinstance(self.known, Known) or not isinstance(self.outcomes, Outcomes):
            raise TypeError("known は Known、outcomes は Outcomes で渡す")
        shape = (len(self.sessions), len(self.codes))
        if bad := sorted(k for part in (self.known, self.outcomes) for k, v in part.items() if v.shape != shape):
            raise ValueError(f"形が {shape} でない: {bad}")
        if bad := sorted(k for k, v in self.benchmarks.items() if v.shape != shape[:1]):
            raise ValueError(f"指数の長さが {shape[0]} 日でない: {bad}")

    @cached_property
    def digest(self) -> str:
        axes = [self.spec_versions, [str(d) for d in self.sessions], self.codes]
        h = hashlib.sha256(json.dumps(axes, sort_keys=True).encode())
        for part in (self.known, self.outcomes, self.benchmarks):
            for name in sorted(part):
                h.update(f"{type(part).__name__}.{name}.{part[name].dtype.str}".encode())
                h.update(np.ascontiguousarray(part[name]))
        return h.hexdigest()

    def head(self, days: int) -> Panel:
        known, outcomes, benchmarks = ({k: v[:days] for k, v in part.items()} for part in (self.known, self.outcomes, self.benchmarks))
        return replace(self, sessions=self.sessions[:days], known=Known(known), outcomes=Outcomes(outcomes),
                       benchmarks=Benchmarks(benchmarks))


class Spell(NamedTuple):
    first: int
    stop: int
    since: date
    ended: bool


@dataclass(frozen=True)
class Listing:
    code: str
    intervals: tuple
    spells: tuple[Spell, ...]


def _spells(intervals: Sequence, sessions: tuple[date, ...]) -> tuple[Spell, ...]:
    joined: list[tuple[date, date]] = []
    for i in intervals:
        if joined and joined[-1][1] == i.valid_from:
            joined[-1] = (joined[-1][0], i.valid_to)
        else:
            joined.append((i.valid_from, i.valid_to))
    out, since = [], date.min
    for start, end in joined:
        first, stop = bisect_left(sessions, start), bisect_left(sessions, end)
        if first < stop:
            out.append(Spell(first, stop, since, end <= sessions[-1]))
        since = end
    return tuple(out)


def _candidates(db: Session, sessions: tuple[date, ...]) -> list[Listing]:
    T = StockClassInterval
    rows = db.execute(select(T.code, T.valid_from, T.valid_to, T.scale_category, T.sector33, T.product_category, T.market)
                      .where(T.valid_from <= sessions[-1], T.code.endswith(SPEC.common_share_suffix))
                      .order_by(T.code, T.valid_from)).all()
    out = []
    for code, group in groupby(rows, key=attrgetter("code")):
        intervals = tuple(group)
        if any(i.product_category == SPEC.product_category and i.valid_to > sessions[0] for i in intervals):
            out.append(Listing(code, intervals, _spells(intervals, sessions)))
    return out


def _class_columns(listing: Listing, sessions: tuple[date, ...]) -> dict[str, np.ndarray]:
    out = {name: np.full(len(sessions), nan) for name in ("scale", "sector33")}
    out |= {u.name: np.zeros(len(sessions)) for u in UNIVERSES}
    for i in listing.intervals:
        rows = slice(bisect_left(sessions, i.valid_from), bisect_left(sessions, i.valid_to))
        common = i.product_category == SPEC.product_category
        out["scale"][rows] = SCALE_CODES[i.scale_category] if common else 0
        out["sector33"][rows] = SECTOR_CODES[i.sector33]
        for u in UNIVERSES:
            out[u.name][rows] = common and i.market not in u.excluded_markets
    return out


def _above_floor(turnover: np.ndarray, spells: Iterable[Spell], floor: TurnoverFloor) -> np.ndarray:
    out = np.zeros(len(turnover), dtype=bool)
    for spell in spells:
        cut = slice(spell.first, spell.stop)
        run = np.concatenate(([0.0], np.cumsum(np.nan_to_num(turnover[cut]))))
        listed = np.arange(1, len(run))
        days = np.minimum(listed, floor.sessions)
        long_enough = (listed >= floor.sessions) | (spell.first == 0)
        out[cut] = long_enough & ((run[listed] - run[listed - days]) / days >= floor.average_yen)
    return out


def _turnover(db: Session, codes: Sequence[str], row_of: Mapping[date, int]) -> np.ndarray:
    out = np.full((len(row_of), len(codes)), nan)
    column_of = {code: j for j, code in enumerate(codes)}
    for code, day, value in db.execute(select(DailyPrice.code, DailyPrice.date, DailyPrice.turnover)
                                       .where(DailyPrice.code.in_(codes), DailyPrice.date <= max(row_of))):
        out[row_of[day], column_of[code]] = nan if value is None else value
    return out


def _membership(scale: np.ndarray, allowed: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    out = {}
    for u in UNIVERSES:
        codes = [SCALE_CODES[c] for c in u.scale_categories]
        named = np.isin(scale, codes)
        labelled = np.all([(scale == c).any(axis=1) for c in codes], axis=0)
        undecided = ~labelled[:, None] & ~named & (scale > 0)
        inside = np.where(undecided, np.float32(nan), named != u.outside)
        out[f"in_{u.name}"] = np.where(allowed[u.name] == 1, inside, 0).astype(np.float32)
    out[f"in_{COMBINED}"] = np.maximum.reduce([out[f"in_{name}"] for name in COMBINED_PARTS])
    return out


def _roster(db: Session, sessions: tuple[date, ...],
            row_of: Mapping[date, int]) -> tuple[list[Listing], dict[str, np.ndarray]]:
    listings = _candidates(db, sessions)
    shape = len(sessions), len(listings)
    classes = {name: np.full(shape, nan, np.float32) for name in ("scale", "sector33")}
    allowed = {u.name: np.zeros(shape, dtype=bool) for u in UNIVERSES}
    for start in range(0, len(listings), CODES_PER_CHUNK):
        chunk = listings[start:start + CODES_PER_CHUNK]
        turnover = _turnover(db, [x.code for x in chunk], row_of)
        for j, listing in enumerate(chunk):
            columns = _class_columns(listing, sessions)
            for name, values in classes.items():
                values[:, start + j] = columns[name]
            above = {floor: _above_floor(turnover[:, j], listing.spells, floor)
                     for floor in {u.turnover_floor for u in UNIVERSES if u.turnover_floor}}
            for u in UNIVERSES:
                allowed[u.name][:, start + j] = (columns[u.name] == 1) & above.get(u.turnover_floor, True)
    inside = _membership(classes["scale"], allowed)
    ever = np.flatnonzero(np.any([(values == 1).any(axis=0) for values in inside.values()], axis=0))
    return [listings[j] for j in ever], {name: values[:, ever] for name, values in {**classes, **inside}.items()}


def _forward_fill(values: np.ndarray) -> np.ndarray:
    seen = np.maximum.accumulate(np.where(np.isnan(values), -1, np.arange(len(values))))
    return np.where(seen < 0, nan, values[seen])


def _previous(values: np.ndarray, first: float) -> np.ndarray:
    return np.concatenate(([first], values[:-1]))


PRICE_COLUMNS = ("open", "high", "low", "close", "volume", "turnover", "market_cap", "adj_factor")


def _price_columns(rows: Sequence, row_of: Mapping[date, int]) -> dict[str, np.ndarray]:
    out = {name: np.full(len(row_of), nan) for name in (*PRICE_COLUMNS, "share_factor")}
    at = [row_of[r.date] for r in rows]
    for name in PRICE_COLUMNS:
        out[name][at] = np.array([getattr(r, name) for r in rows], dtype=float)
    out["market_cap"] *= 1e6
    out["share_factor"][at] = np.array([1.0 if r.ex_rt == RIGHTS_ISSUE else r.adj_factor for r in rows], dtype=float)
    for name in ("adj_factor", "share_factor"):
        out[name][np.isnan(out[name])] = 1.0
    return out


def _held_by_one_base_share(factor: np.ndarray) -> np.ndarray:
    return 1 / np.cumprod(np.concatenate(([1.0], factor[1:])))


class Prices:
    def __init__(self, columns: Mapping[str, np.ndarray], spell: Spell, sessions: tuple[date, ...]) -> None:
        cut = slice(spell.first, spell.stop)
        self.sessions = sessions[cut]
        self.ended = spell.ended
        self.raw = {name: columns[name][cut] for name in PRICE_COLUMNS}
        self.per_base = _held_by_one_base_share(self.raw["adj_factor"])
        self.shares_per_base = _held_by_one_base_share(columns["share_factor"][cut])
        self.split_rows = [int(r) + 1 for r in np.flatnonzero(self.raw["adj_factor"][1:] != 1.0)]
        self.index = {name: self.raw[name] * self.per_base for name in ("open", "high", "low", "close")}
        self.shares = _forward_fill(self.raw["market_cap"] / self.raw["close"] / self.shares_per_base)
        issued = np.abs(np.diff(np.log(self.shares))) > OTHER_SHARE_BASIS / 2
        self.basis_rows = sorted({*self.split_rows, *(int(r) + 1 for r in np.flatnonzero(issued))})

    def known(self) -> dict[str, np.ndarray]:
        return {**self.raw, **{f"index_{name}": values for name, values in self.index.items()},
                "index_volume": self.raw["volume"] / self.shares_per_base}

    def splits(self, upto: int) -> list[tuple[date, float]]:
        return [(self.sessions[r], self.raw["adj_factor"][r]) for r in self.split_rows if r <= upto]

    def possible_bases(self, since: int, now: int) -> tuple[int, ...]:
        return (since, *(r for r in self.split_rows if since < r <= now))

    def basis(self, shares: float, since: int, now: int) -> int | None:
        held = self.shares[now]
        if shares <= 0 or isnan(held):
            return since
        gap, row = min((abs(log(shares / self.shares_per_base[r] / held)), r) for r in self.possible_bases(since, now))
        return row if gap < OTHER_SHARE_BASIS else None

    def outcomes(self, dividends: Mapping[int, float], one_price: Iterable[int]) -> dict[str, np.ndarray]:
        n = len(self.sessions)
        close = _forward_fill(self.index["close"])
        last_close = _previous(close, nan)
        opened = np.where(np.isnan(self.index["open"]), last_close, self.index["open"])
        dividend, stuck = np.zeros(n), np.zeros(n, dtype=bool)
        dividend[list(dividends)] = list(dividends.values())
        stuck[list(one_price)] = True
        received = dividend * _previous(self.per_base, 1.0)
        after = 0.0 if self.ended else nan
        return_open = np.append((opened[1:] + received[1:]) / opened[:-1] - 1, close[-1] / opened[-1] - 1 + after)
        return_close = np.append((close[1:] + received[1:]) / close[:-1] - 1, after)
        traded = (self.raw["volume"] > 0) & ~np.isnan(self.raw["open"])
        return {"return_open": return_open, "return_close": return_close, "dividend": dividend,
                "buyable": traded & (~stuck | (close < last_close)), "sellable": traded & (~stuck | (close > last_close)),
                "delisted": (np.arange(n) == n - 1) & self.ended}


def _split_apart(ratio: float) -> bool:
    larger = max(ratio, 1 / ratio)
    return round(larger) >= 2 and abs(larger / round(larger) - 1) < SAME_AMOUNT


def _newest_report(statements: list) -> Any | None:
    newest = max((s for s in statements if is_actual(s) and s.fiscal_year_end), key=report_order, default=None)
    return newest and current_statement(statements, newest)


class Book:
    def __init__(self, db: Session, prices: Prices, cutoffs: Sequence[datetime]) -> None:
        self.db = db
        self.prices = prices
        self.cutoffs = cutoffs
        self.statements: list[Any] = []
        self.row_of: dict[str, int] = {}
        self.points: dict[str, Any] = {}
        self.latest: dict[str, Any] = {}
        self.balances = {name: Newest(lambda raw, key=key: num(raw, key)) for name, key in REPORTED_BALANCES.items()}
        self.outstanding = Newest(outstanding_shares)
        self.dividend_no: str | None = None
        self.dividend: float | None = None
        self.dividend_before: float | None = None

    def add(self, row: int, fresh: Sequence) -> None:
        self.statements = sorted([*self.statements, *fresh], key=disclosure_order)
        points = forecast_points(self.statements)
        self.points = {p.statement.disclosure_no: p for p in points}
        self.latest = {item: latest_forecast(points, item) for item in (*REVISED_ITEMS, DIVIDEND_ITEM)}
        for s in fresh:
            self.row_of[s.disclosure_no] = row
            for newest in (*self.balances.values(), self.outstanding):
                newest.add(s, self.points[s.disclosure_no].raw)

    def per_share_items(self, row: int) -> dict[str, float | None]:
        return {"shares": self._shares(row), "forecast_dividend": self._forecast_dividend(row)}

    def items(self, row: int) -> dict[str, float | None]:
        profit, operating_profit = (self.latest[item] for item in REVISED_ITEMS)
        held = next((v for v in (profit, operating_profit) if v.value is not None), None)
        year_end = forecast_year(self.points[held.disclosure_no]) if held else None
        return {"forecast_profit": profit.value, "forecast_operating_profit": operating_profit.value,
                "forecast_year_end": (year_end - EPOCH).days if year_end else None,
                **{name: newest.found.value for name, newest in self.balances.items()},
                **{name: newest_full_year(self.statements, key).value for name, key in ANNUAL_AMOUNTS.items()},
                "operating_profit_change": self._operating_profit_change(row),
                **self._quarter_changes(row), "annual_dividend": self._annual_dividend(row)}

    def _shares(self, row: int) -> float | None:
        found = self.outstanding.found
        if found.value is None:
            return None
        s = self.points[found.disclosure_no].statement
        counted = (s.period_end or s.fiscal_year_end) - timedelta(days=RECORD_DATE_LAG_DAYS)
        basis = self.prices.basis(found.value, min(bisect_left(self.prices.sessions, counted), row), row)
        return None if basis is None else found.value / self.prices.shares_per_base[basis]

    def _forecast_dividend(self, row: int) -> float | None:
        found = self.latest[DIVIDEND_ITEM]
        if found.value is None:
            return None
        if found.disclosure_no != self.dividend_no:
            self.dividend_no, self.dividend_before = found.disclosure_no, self.dividend
        value = self._in_base_shares(found, row)
        if value is not None:
            self.dividend = value
        return value

    def _in_base_shares(self, dividend: Sourced, row: int) -> float | None:
        s, since = self.points[dividend.disclosure_no].statement, self.row_of[dividend.disclosure_no]
        profit, eps = stated_value(s, "profit"), stated_value(s, "eps")
        if profit and eps:
            basis = self.prices.basis(profit / eps, since, row)
            return None if basis is None else dividend.value * self.prices.per_base[basis]
        amounts = [dividend.value * self.prices.per_base[r] for r in self.prices.possible_bases(since, row)]
        before = self.dividend_before
        if not before or not dividend.value:
            return amounts[0]
        nearest = min(amounts, key=lambda amount: abs(log(amount / before)))
        return None if _split_apart(nearest / before) else nearest

    def _annual_dividend(self, row: int) -> float | None:
        reports = [s for s in self.statements
                   if is_actual(s) and s.type_of_period in ANNUAL_REPORT_PERIODS and s.fiscal_year_end]
        newest = max((s.fiscal_year_end for s in reports), default=None)
        paid = annual_dividend([s for s in reports if s.fiscal_year_end == newest], self.prices.splits(row))
        return None if paid is None else paid * self.prices.per_base[row]

    def _operating_profit_change(self, row: int) -> float | None:
        s = _newest_report(self.statements)
        if s is None:
            return None
        earlier = same_period_last_year(
            s, last_year_statement(self.statements, s, EARNINGS_PARAMS["fy_match_tol_days"]))
        if earlier is None:
            return None
        now = self.cutoffs[row]
        attach_standards(self.db, [s, earlier], as_of=now)
        if standard_switched(earlier, s):
            attach_restated(self.db, [earlier], now.date(), as_of=now)
            if getattr(earlier, "restated", None) is None:
                return None
        this_year, last_year = (metrics(x)["operating_profit"] for x in (s, earlier))
        return None if None in (this_year, last_year) else this_year - last_year

    def _quarter_changes(self, row: int) -> dict[str, float | None]:
        unknown = dict.fromkeys(QUARTER_CHANGES)
        statements = [copy(s) for s in self.statements]
        s, tolerance = _newest_report(statements), EARNINGS_PARAMS["fy_match_tol_days"]
        earlier = s and last_year_statement(statements, s, tolerance)
        if earlier is None:
            return unknown
        used = [s, earlier]
        if s.type_of_period != "1Q":
            used += [p for x in used if (p := previous_statement(statements, x, tolerance))]
        periods = {(x.fiscal_year_end, x.type_of_period) for x in used}
        rows, now = [x for x in statements if (x.fiscal_year_end, x.type_of_period) in periods], self.cutoffs[row]
        attach_standards(self.db, rows, as_of=now)
        attach_restated(self.db, [x for x in rows if standard_switched(x, s)], now.date(), as_of=now)
        if any(standard_switched(x, s) for x in used):
            return unknown
        this_year = single_from(statements, s, tolerance)
        last_year = single_last_year(statements, s, earlier, tolerance)
        if this_year is None or last_year is None:
            return unknown
        return {name: None if None in (this_year[key], last_year[key]) else this_year[key] - last_year[key]
                for name, key in QUARTER_CHANGES.items()}

    def revisions(self, fresh: Sequence) -> dict[str, float]:
        out = dict.fromkeys(REVISED_ITEMS, 0.0)
        points = statement_points(self.statements)
        numbers = {s.disclosure_no for s in fresh}
        for p in points:
            if p.kind == ACTUAL or p.order[1] not in numbers:
                continue
            step = step_of(points, p)
            for item in REVISED_ITEMS:
                now, before = p.values[item], step.prev[item] if step and step.prev else None
                if p.kind == WITHDRAWN and now is None:
                    out[item] = nan
                elif step and step.prev and now != before:
                    out[item] += nan if None in (now, before) else now - before
        return {f"revision_{item}": v for item, v in out.items()}


def _statement_columns(db: Session, prices: Prices, by_row: Mapping[int, Sequence],
                       cutoffs: Sequence[datetime]) -> dict[str, np.ndarray]:
    out: dict[str, np.ndarray] = {}
    if not by_row:
        return out
    n, first = len(prices.sessions), min(by_row)
    for item in REVISED_ITEMS:
        out[f"revision_{item}"] = np.where(np.arange(n) < first, nan, 0.0)
    book = Book(db, prices, cutoffs)
    for row in sorted({*by_row, *(r for r in prices.basis_rows if r > first)}):
        fresh = by_row.get(row, ())
        if fresh:
            book.add(row, fresh)
            for name, value in book.revisions(fresh).items():
                out[name][row] = value
        for name, value in {**book.per_share_items(row), **(book.items(row) if fresh else {})}.items():
            out.setdefault(name, np.full(n, nan))[row:] = nan if value is None else value
    return out


def _short_rows(db: Session, codes: Sequence[str], last: date) -> dict[str, list]:
    P = ShortPosition
    seller = case(RENAMED_SELLERS, value=P.seller, else_=P.seller).label("seller")
    rows = db.execute(select(P.code, P.disc_date, P.calc_date, seller, P.client, P.fund, P.ratio, P.notes)
                      .where(P.code.in_(codes), P.disc_date <= last, P.calc_date.is_not(None))
                      .order_by(P.code, P.disc_date, P.seq))
    return {code: list(group) for code, group in groupby(rows, key=attrgetter("code"))}


def _short_reported(reports: Iterable, sessions: Sequence[date], cutoffs: Sequence[datetime],
                    known_from: date) -> np.ndarray:
    out = np.zeros(len(sessions))
    by_row: dict[int, list] = {}
    for r in reports:
        by_row.setdefault(bisect_left(cutoffs, readable_on(r.disc_date)), []).append(r)
        by_row.setdefault(bisect_right(sessions, r.calc_date + timedelta(days=SHORT_REPORT_DAYS)), [])
    book = ShortReports()
    for row in sorted(r for r in by_row if r < len(sessions)):
        for r in by_row[row]:
            book.add(r)
        out[row:] = sum(r.ratio for r in book.outstanding(sessions[row]))
    out[:bisect_left(sessions, known_from)] = nan
    return out


def _margin_rows(db: Session, codes: Sequence[str], last: date) -> dict[str, list]:
    B = MarginBalance
    rows = db.execute(select(B.code, B.date, B.pub_date, *(getattr(B, name) for name in MARGIN_BALANCES.values()))
                      .where(B.code.in_(codes), B.date <= last).order_by(B.code, B.date))
    return {code: list(group) for code, group in groupby(rows, key=attrgetter("code"))}


def _margin_balances(balances: Iterable, prices: Prices, cutoffs: Sequence[datetime]) -> dict[str, np.ndarray]:
    sessions = prices.sessions
    out = {name: np.full(len(sessions), nan) for name in MARGIN_BALANCES}
    for b in balances:
        published = balance_published_on(b.date, b.pub_date, sessions)
        if b.date < sessions[0] or published is None:
            continue
        counted = bisect_right(sessions, b.date) - 1
        held = slice(bisect_left(cutoffs, readable_on(published)), counted + MARGIN_BALANCE_SESSIONS + 1)
        for name, column in MARGIN_BALANCES.items():
            volume = getattr(b, column)
            out[name][held] = nan if volume is None else volume / prices.shares_per_base[counted]
    return out


def _dividends(statements: Iterable, prices: Prices, calendar: tuple[date, ...]) -> dict[int, float]:
    paid: dict[date, float] = {}
    for s in sorted(statements, key=disclosure_order):
        if is_actual(s) and s.type_of_period in DIVIDEND_KEYS and s.period_end:
            value = num(json.loads(s.raw_json or "{}"), DIVIDEND_KEYS[s.type_of_period])
            if value is not None:
                paid[s.period_end] = value
    out: dict[int, float] = {}
    for record, value in paid.items():
        if len(calendar) <= 3 or not calendar[3] <= record <= calendar[-1]:
            continue
        cum = last_cum_date(record, calendar)
        ex_row = bisect_left(prices.sessions, cum) + 1
        if cum >= prices.sessions[0] and ex_row < len(prices.sessions):
            out[ex_row] = out.get(ex_row, 0.0) + value
    return out


def _price_rows(db: Session, codes: Sequence[str], last: date) -> dict[str, list]:
    P = DailyPrice
    rows = db.execute(select(P.code, P.date, *(getattr(P, name) for name in PRICE_COLUMNS), P.ex_rt)
                      .where(P.code.in_(codes), P.date <= last).order_by(P.code, P.date))
    return {code: list(group) for code, group in groupby(rows, key=attrgetter("code"))}


def _readable(statements: Iterable, cutoffs: Sequence[datetime]) -> list[tuple[int, Any]]:
    out = []
    for s in statements:
        s.gross_profit = None
        row = bisect_left(cutoffs, readable_on(s.disclosed_date, s.disclosed_time))
        if row < len(cutoffs):
            out.append((row, s))
    return out


def _cutoffs(sessions: Iterable[date]) -> list[datetime]:
    return [datetime.combine(d, SPEC.information_cutoff) for d in sessions]


def _benchmarks(db: Session, sessions: tuple[date, ...]) -> Benchmarks:
    last = sessions[-1]
    total = dict(db.execute(select(IndexBar.date, IndexBar.close)
                            .where(IndexBar.code == SPEC.benchmark_code, IndexBar.date <= last)).all())
    price = {d: (opened, closed) for d, opened, closed in
             db.execute(select(Topix.date, Topix.open, Topix.close).where(Topix.date <= last))}
    columns = {"topix_tr": [total.get(d) for d in sessions], "topix": [price[d][1] for d in sessions],
               "topix_open": [price[d][0] for d in sessions]}
    return Benchmarks({name: np.array(values, dtype=float) for name, values in columns.items()})


def build(db: Session, as_of: date | None = None) -> Panel:
    query = select(Topix.date).where(Topix.close.is_not(None)).order_by(Topix.date)
    sessions = tuple(db.scalars(query if as_of is None else query.where(Topix.date <= as_of)))
    if not sessions:
        raise ValueError(f"営業日が無い: as_of={as_of}")
    last = sessions[-1]
    row_of = {d: i for i, d in enumerate(sessions)}
    cutoffs = _cutoffs(sessions)
    calendar = trading_days(sessions, last + timedelta(days=CALENDAR_AHEAD_DAYS))
    listings, rostered = _roster(db, sessions, row_of)
    known, outcomes = ({i.name: np.full((len(sessions), len(listings)), nan, np.float32) for i in items if i.name not in rostered}
                       for items in (KNOWN, OUTCOMES))
    one_price: dict[str, list[int]] = {}
    for code, day in no_open_days(db):
        if day <= last:
            one_price.setdefault(code, []).append(row_of[day])
    first_short = db.scalar(select(func.min(ShortPosition.disc_date)))
    shorts_from = first_short + timedelta(days=SHORT_REPORT_DAYS) if first_short else date.max
    for start in range(0, len(listings), CODES_PER_CHUNK):
        chunk = listings[start:start + CODES_PER_CHUNK]
        codes = [x.code for x in chunk]
        price_rows, short_rows, margin_rows = (read(db, codes, last) for read in (_price_rows, _short_rows, _margin_rows))
        history = history_rows(db, Statement.__table__.columns, Statement.code.in_(codes),
                               Statement.disclosed_date <= last)
        for j, listing in enumerate(chunk, start):
            columns = _price_columns(price_rows.get(listing.code, ()), row_of)
            readable = _readable(history.get(listing.code, ()), cutoffs)
            for spell in listing.spells:
                cut = slice(spell.first, spell.stop)
                prices = Prices(columns, spell, sessions)
                own = [(row, s) for row, s in readable if s.disclosed_date >= spell.since]
                by_row: dict[int, list] = {}
                for row, s in own:
                    if row < spell.stop:
                        by_row.setdefault(max(row - spell.first, 0), []).append(s)
                stuck = [row - spell.first for row in one_price.get(listing.code, ()) if spell.first <= row < spell.stop]
                for name, column in {**prices.known(), **_statement_columns(db, prices, by_row, cutoffs[cut]),
                                     **_margin_balances(margin_rows.get(listing.code, ()), prices, cutoffs[cut])}.items():
                    known[name][cut, j] = column
                known["short_reported"][cut, j] = _short_reported(
                    (r for r in short_rows.get(listing.code, ()) if r.calc_date >= spell.since),
                    prices.sessions, cutoffs[cut], shorts_from)
                for name, column in prices.outcomes(_dividends((s for _, s in own), prices, calendar), stuck).items():
                    outcomes[name][cut, j] = column
    return Panel(sessions, tuple(x.code for x in listings), Known({**known, **rostered}), Outcomes(outcomes),
                 {name: spec.version for name, spec in SPECS.items()}, _benchmarks(db, sessions))


def attach_events(panel: Panel, name: str, rows: Iterable[tuple[str, datetime | str, float]]) -> Panel:
    if name in panel.known:
        raise ValueError(f"known にもう {name} がある")
    column_of = {code: j for j, code in enumerate(panel.codes)}
    cutoffs = _cutoffs(panel.sessions)
    events = np.full((len(panel.sessions), len(panel.codes)), nan, np.float32)
    for at, code, value in sorted(((readable_on(at), code, value) for code, at, value in rows), key=itemgetter(0, 1)):
        row = bisect_left(cutoffs, at)
        if code in column_of and at.date() >= panel.sessions[0] and row < len(cutoffs):
            events[row, column_of[code]] = value
    return replace(panel, known=Known({**panel.known, name: events}))


def save(panel: Panel, folder: Path) -> None:
    items = {i.name: {"meaning": i.meaning, "unit": i.unit} for i in (*KNOWN, *OUTCOMES, *BENCHMARKS)}
    parts = {"known": panel.known, "outcomes": panel.outcomes, "benchmarks": panel.benchmarks}
    for part, columns in parts.items():
        (folder / part).mkdir(parents=True, exist_ok=True)
        for name, array in columns.items():
            np.save(folder / part / f"{name}.npy", array)
    meta = {"spec_versions": dict(panel.spec_versions), "digest": panel.digest,
            "sessions": [str(d) for d in panel.sessions], "codes": list(panel.codes),
            **{part: {name: items.get(name) for name in columns} for part, columns in parts.items()}}
    (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def load(folder: Path) -> Panel:
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    known, outcomes, benchmarks = ({name: np.load(folder / part / f"{name}.npy", mmap_mode="r") for name in meta[part]}
                                   for part in ("known", "outcomes", "benchmarks"))
    panel = Panel(tuple(map(date.fromisoformat, meta["sessions"])), tuple(meta["codes"]), Known(known), Outcomes(outcomes),
                  meta["spec_versions"], Benchmarks(benchmarks))
    if panel.digest != meta["digest"]:
        raise ValueError(f"{folder} の中身が meta.json の digest と違う")
    return panel
