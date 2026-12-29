from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta

import numpy as np
import pytest
from sqlalchemy import and_, create_engine, delete, or_, select, update
from sqlalchemy.orm import Session

from app.market import analytics
from app.market.stock_classes import BEFORE, OPEN
from app.models import (Base, DailyPrice, IndexBar, MarginBalance, ShortPosition, Statement, StockClassInterval, Topix,
                        XbrlFiling)
from app.paper_trade.calendar import is_session
from app.point_in_time import readable_on
from app.research.panel import BENCHMARKS, KNOWN, OUTCOMES, Known, Outcomes, Panel, attach_events, build, load, save
from app.research.spec import SPEC, UNIVERSES

FIRST, LAST = date(2018, 11, 1), date(2020, 2, 28)
SESSIONS = [d for n in range((LAST - FIRST).days + 1) if is_session(d := FIRST + timedelta(days=n))]
SPLIT, HELD, GONE, BACK, LARGE, SMALL = "10010", "10020", "10030", "10040", "10050", "10060"
SPLIT_DAY = date(2019, 9, 27)
GONE_DAY, LEFT_DAY, BACK_DAY = date(2019, 8, 1), date(2019, 5, 7), date(2019, 11, 1)
RECLASSED_DAY = date(2019, 10, 31)
NO_INDEX_DAY = date(2019, 6, 3)


def _at(day: date) -> int:
    return SESSIONS.index(day)


def _interval(code: str, scale: str, since: date = BEFORE, until: date = OPEN, sector: str = "機械",
              market: str = "プライム") -> StockClassInterval:
    return StockClassInterval(code=code, valid_from=since, valid_to=until, sector33=sector, market=market,
                              scale_category=scale, product_category="011")


def _bar(code: str, day: date, close: float, *, factor: float = 1.0, shares: float = 1e8, **over) -> DailyPrice:
    values = {"open": close * 0.99, "high": close * 1.01, "low": close * 0.98, "close": close, "volume": 1000.0,
              "turnover": close * 1000, "market_cap": close * shares / 1e6, "upper_limit": 0, "lower_limit": 0}
    return DailyPrice(code=code, date=day, adj_factor=factor, ex_rt=None if factor == 1.0 else "1", **{**values, **over})


PERIOD_MONTHS = {"1Q": (6, 30, -1), "2Q": (9, 30, -1), "3Q": (12, 31, -1), "FY": (3, 31, 0)}
COLUMN_OF = {"Sales": "net_sales", "OP": "operating_profit", "NP": "profit", "EPS": "eps",
             "FOP": "fy_operating_profit", "FNP": "fy_profit", "FEPS": "fy_eps"}


def _statement(code: str, year: int, period: str, at: datetime, kind: str = "", withdrawn: str | None = None,
               **raw: float) -> Statement:
    month, day, back = PERIOD_MONTHS[period]
    columns = {column: float(raw[key]) for key, column in COLUMN_OF.items() if key in raw}
    start = date(year - 1, 4, 1)
    return Statement(
        disclosure_no=f"{at:%Y%m%d%H%M}{code}", code=code, disclosed_date=at.date(), disclosed_time=f"{at:%H:%M:%S}",
        type_of_period=period, type_of_document=kind or f"{period}FinancialStatements_Consolidated_JP",
        period_start=start, period_end=date(year + back, month, day), fiscal_year_start=start, fiscal_year_end=date(year, 3, 31),
        is_revision=bool(kind), withdrawn_forecasts=withdrawn, raw_json=json.dumps({k: str(v) for k, v in raw.items()}),
        **columns)


REVISION = "EarnForecastRevision"
FLOOR = UNIVERSES[-1].turnover_floor
RISE_DAY, FALL_DAY = date(2019, 1, 7), date(2019, 9, 2)
SHARES = {"ShOutFY": 1.1e8, "TrShFY": 1e7}


SHORTS_SINCE, SHORTS_KNOWN = date(2018, 5, 1), date(2019, 5, 1)


def _short(code: str, disclosed: date, calculated: date, ratio: float, *, seller: str = "A", seq: int = 1,
           notes: str | None = None) -> ShortPosition:
    return ShortPosition(disc_date=disclosed, seq=seq, code=code, calc_date=calculated, seller=seller, ratio=ratio, notes=notes)


def _shorts() -> Iterator[ShortPosition]:
    yield _short(HELD, SHORTS_SINCE, date(2018, 4, 26), 0.03, seller="古い報告")
    yield _short(HELD, date(2018, 8, 20), date(2018, 8, 16), 0.02, seller="B")
    yield _short(HELD, date(2019, 6, 7), date(2019, 6, 5), 0.0054)
    yield _short(HELD, date(2019, 6, 12), date(2019, 6, 10), 0.0080)
    yield _short(HELD, date(2019, 6, 14), date(2019, 6, 10), 0.0, notes="報告を取り消します")
    yield _short(HELD, date(2019, 6, 19), date(2019, 6, 17), 0.0049)
    yield _short(BACK, date(2019, 5, 9), date(2019, 4, 26), 0.01)
    yield _short(BACK, date(2019, 11, 6), date(2019, 11, 1), 0.007, seller="B")


def _margin(code: str, counted: date, long: float, short: float, published: date | None = None) -> MarginBalance:
    return MarginBalance(code=code, date=counted, pub_date=published, iss_type="2", long_vol=long, short_vol=short)


def _margins() -> Iterator[MarginBalance]:
    yield _margin(HELD, date(2019, 8, 2), 1000, 100)
    yield _margin(HELD, date(2019, 8, 9), 2000, 0)
    yield _margin(HELD, date(2019, 10, 7), 3000, 300, published=date(2019, 10, 8))
    yield _margin(HELD, date(2019, 10, 8), 4000, 400, published=date(2019, 10, 11))
    yield _margin(SPLIT, date(2019, 9, 20), 1000, 100)
    yield _margin(SPLIT, date(2019, 9, 27), 2200, 200)
    yield _margin(BACK, date(2019, 10, 30), 5000, 500)
    yield _margin(BACK, BACK_DAY, 6000, 600)


LARGE_REPORTS = (
    (2018, "3Q", date(2018, 2, 5), 300, 36), (2018, "FY", date(2018, 5, 8), 400, 60),
    (2019, "1Q", date(2018, 8, 3), 100, 10), (2019, "2Q", date(2018, 11, 5), 210, 25),
    (2019, "3Q", date(2019, 2, 5), 330, 45), (2019, "FY", date(2019, 5, 8), 460, 70),
    (2020, "1Q", date(2019, 8, 5), 110, 12), (2020, "2Q", date(2019, 11, 5), 215, 30),
    (2020, "3Q", date(2020, 2, 5), 345, 48))
QUARTER_ITEMS = ("quarter_sales_change", "quarter_operating_profit_change")


def _world() -> Iterator:
    yield from (Topix(date=d, open=999.0 + i, close=1000.0 + i) for i, d in enumerate(SESSIONS))
    yield from (IndexBar(code=SPEC.benchmark_code, date=d, close=2000.0 + i) for i, d in enumerate(SESSIONS) if d != NO_INDEX_DAY)
    yield _interval(SPLIT, "TOPIX Core30", until=RECLASSED_DAY)
    yield _interval(SPLIT, "TOPIX Large70", since=RECLASSED_DAY, sector="電気機器")
    yield _interval(HELD, "TOPIX Mid400")
    yield _interval(GONE, "TOPIX Small 1", until=GONE_DAY)
    yield _interval(BACK, "TOPIX Small 1", until=LEFT_DAY)
    yield _interval(BACK, "TOPIX Mid400", since=BACK_DAY)
    yield _interval(LARGE, "TOPIX Large70")
    yield _interval(SMALL, "-")
    for i, d in enumerate(SESSIONS):
        after = d >= SPLIT_DAY
        price = 1000.0 + i
        yield _bar(SPLIT, d, price / 2 if after else price, factor=0.5 if d == SPLIT_DAY else 1.0, shares=2e8 if after else 1e8)
        yield _bar(HELD, d, 500.0 + i % 7)
        yield _bar(LARGE, d, 800.0 + i % 11)
        yield _bar(SMALL, d, 700.0 + i % 5, turnover=2 * FLOOR.average_yen if RISE_DAY <= d < FALL_DAY else 0.0)
        if d < GONE_DAY:
            yield _bar(GONE, d, 300.0 - i)
        if d < LEFT_DAY or d >= BACK_DAY:
            yield _bar(BACK, d, 200.0 + i)

    yield _statement(SPLIT, 2019, "2Q", datetime(2018, 11, 9, 15, 0), OP=40e8, NP=30e8, EPS=30, FOP=100e8, FNP=70e8, FEPS=70,
                     FDivAnn=20, Div2Q=10, ShEq=900e8, TA=2000e8, CashEq=150e8, CFO=45e8, **SHARES)
    yield _statement(SPLIT, 2019, "2Q", datetime(2019, 2, 4, 18, 59), REVISION, FOP=110e8, FNP=77e8, FEPS=77)
    yield _statement(SPLIT, 2019, "2Q", datetime(2019, 2, 6, 19, 1), REVISION, FOP=120e8, FNP=84e8, FEPS=84)
    yield _statement(SPLIT, 2019, "FY", datetime(2019, 5, 11, 10, 0), OP=125e8, NP=85e8, EPS=85, NxFOP=130e8, NxFNp=90e8,
                     NxFEPS=90, DivFY=12, DivAnn=22, NxFDivAnn=30, ShEq=950e8, TA=2100e8, CashEq=160e8, CFO=95e8, **SHARES)
    yield _statement(SPLIT, 2020, "2Q", datetime(2019, 11, 8, 15, 0), OP=60e8, NP=40e8, EPS=20, FOP=130e8, FNP=90e8, FEPS=45,
                     FDivAnn=15, Div2Q=16, ShEq=980e8, TA=2200e8, CashEq=170e8, CFO=50e8, ShOutFY=2.2e8, TrShFY=2.4e7)

    yield _statement(HELD, 2019, "3Q", datetime(2019, 2, 8, 15, 0), OP=30e8, NP=20e8, EPS=20, FOP=50e8, FNP=35e8, FEPS=35,
                     FDivAnn=10, ShEq=300e8, **SHARES)
    yield _statement(HELD, 2019, "3Q", datetime(2019, 2, 20, 15, 0), OP=28e8, NP=19e8, EPS=19, FOP=48e8, FNP=35e8, FEPS=35,
                     ShEq=299e8, **SHARES)
    yield _statement(HELD, 2019, "2Q", datetime(2019, 3, 15, 15, 0), REVISION, withdrawn="operating_profit,profit,eps,div_annual")
    yield _statement(HELD, 2020, "3Q", datetime(2020, 2, 7, 15, 0), OP=35e8, NP=22e8, EPS=22, FOP=60e8, FNP=40e8, FEPS=40,
                     ShEq=320e8, **SHARES)
    no_clock = _statement(HELD, 2020, "2Q", datetime(2020, 2, 14), REVISION, FOP=66e8, FNP=44e8, FEPS=44)
    no_clock.disclosed_time = None
    yield no_clock

    yield _statement(GONE, 2019, "FY", datetime(2019, 5, 10, 15, 0), OP=5e8, NP=3e8, EPS=3, NxFOP=6e8, NxFNp=4e8, NxFEPS=4,
                     DivFY=6, DivAnn=6, ShEq=50e8, **SHARES)
    yield _statement(BACK, 2019, "3Q", datetime(2019, 2, 12, 15, 0), OP=9e8, NP=6e8, EPS=6, FOP=12e8, FNP=8e8, FEPS=8,
                     ShEq=70e8, **SHARES)
    yield from _shorts()
    yield from _margins()
    for year, period, told, sales, profit in LARGE_REPORTS:
        yield _statement(LARGE, year, period, datetime.combine(told, time(15, 0)), Sales=sales * 1e8, OP=profit * 1e8)


@pytest.fixture
def db() -> Iterator[Session]:
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def world(db: Session) -> Session:
    db.add_all(_world())
    db.commit()
    return db


def _column(panel: Panel, name: str, code: str) -> np.ndarray:
    part = panel.known if name in panel.known else panel.outcomes
    return part[name][:, panel.codes.index(code)]


def _forget_after(db: Session, day: date) -> None:
    for model in (DailyPrice, Topix, IndexBar):
        db.execute(delete(model).where(model.date > day))
    db.execute(delete(ShortPosition).where(ShortPosition.disc_date >= day))
    db.execute(delete(MarginBalance).where(or_(MarginBalance.pub_date >= day, and_(
        MarginBalance.pub_date.is_(None), MarginBalance.date > SESSIONS[max(_at(day) - 3, 0)]))))
    db.execute(delete(StockClassInterval).where(StockClassInterval.valid_from > day))
    db.execute(update(StockClassInterval).where(StockClassInterval.valid_to > day).values(valid_to=OPEN))
    cutoff = datetime.combine(day, SPEC.information_cutoff)
    for no, disclosed, clock in db.execute(
            select(Statement.disclosure_no, Statement.disclosed_date, Statement.disclosed_time)).all():
        if readable_on(disclosed, clock) > cutoff:
            db.execute(delete(Statement).where(Statement.disclosure_no == no))
    db.commit()


@pytest.mark.parametrize("day", [
    date(2018, 11, 9), date(2019, 2, 4), date(2019, 2, 6), date(2019, 2, 20), date(2019, 3, 15), date(2019, 5, 7),
    date(2019, 5, 10), date(2019, 7, 31), date(2019, 8, 1), date(2019, 9, 26), date(2019, 9, 27), date(2019, 10, 30),
    date(2019, 11, 1), date(2019, 11, 8), date(2020, 2, 14), date(2019, 2, 19), date(2019, 10, 15),
    SHORTS_KNOWN, date(2019, 6, 7), date(2019, 6, 14), date(2019, 6, 17), date(2019, 8, 5), date(2019, 8, 19),
    date(2019, 8, 6), date(2019, 8, 7), date(2019, 8, 14), date(2019, 8, 27), date(2019, 10, 1), date(2019, 10, 9),
    date(2019, 10, 11)])
def test_rows_never_see_what_came_later(world: Session, day: date) -> None:
    whole = build(world)
    asked = build(world, as_of=day)
    _forget_after(world, day)
    truncated = build(world)

    assert asked.digest == truncated.digest
    assert truncated.sessions == tuple(SESSIONS[:_at(day) + 1])
    for name, expected in truncated.known.items():
        for j, code in enumerate(truncated.codes):
            np.testing.assert_array_equal(expected[:, j], _column(whole, name, code)[:_at(day) + 1], err_msg=f"{name} {code}")


def test_a_disclosure_after_the_cutoff_is_seen_the_next_session(world: Session) -> None:
    panel = build(world)
    forecast, revised = (_column(panel, name, SPLIT) for name in ("forecast_profit", "revision_operating_profit"))
    before, after = _at(date(2019, 2, 4)), _at(date(2019, 2, 6))
    assert list(forecast[before - 1:after + 2]) == pytest.approx([70e8, 77e8, 77e8, 77e8, 84e8])
    assert list(revised[before - 1:after + 3]) == pytest.approx([0, 10e8, 0, 0, 10e8, 0])


def test_a_disclosure_on_a_holiday_is_seen_the_next_session(world: Session) -> None:
    panel = build(world)
    year_end = _column(panel, "forecast_year_end", SPLIT)
    monday = _at(date(2019, 5, 13))
    assert [date(1970, 1, 1) + timedelta(days=int(v)) for v in year_end[monday - 1:monday + 1]] == [
        date(2019, 3, 31), date(2020, 3, 31)]
    assert _column(panel, "revision_profit", SPLIT)[monday] == 0


def test_a_disclosure_without_a_clock_is_seen_the_next_session(world: Session) -> None:
    forecast = _column(build(world), "forecast_operating_profit", HELD)
    day = _at(date(2020, 2, 14))
    assert list(forecast[day:day + 2]) == pytest.approx([60e8, 66e8])


def test_a_correction_changes_only_what_it_states_and_a_withdrawal_leaves_nothing(world: Session) -> None:
    panel = build(world)
    first, corrected, withdrawn = (_at(date(2019, *d)) for d in ((2, 8), (2, 20), (3, 15)))
    assert _column(panel, "forecast_dividend", HELD)[corrected] == 10
    assert _column(panel, "equity", HELD)[[first, corrected]] == pytest.approx([300e8, 299e8])
    assert _column(panel, "revision_operating_profit", HELD)[corrected] == pytest.approx(-2e8)
    for name in ("forecast_profit", "forecast_operating_profit", "forecast_year_end", "forecast_dividend"):
        assert np.isnan(_column(panel, name, HELD)[withdrawn]), name
    assert np.isnan(_column(panel, "revision_profit", HELD)[withdrawn])
    assert _column(panel, "revision_profit", HELD)[withdrawn + 1] == 0


def _amounts(panel: Panel, code: str, *days: date) -> list[tuple[float, ...]]:
    columns = [_column(panel, name, code) / 1e8 for name in ("total_assets", "cash", "annual_profit", "annual_operating_cash_flow")]
    return [tuple(column[_at(d)] for column in columns) for d in days]


def test_a_quarter_moves_only_the_balances_it_states_and_never_the_annual_amounts(world: Session) -> None:
    told = date(2019, 8, 9)
    world.add(_statement(SPLIT, 2020, "1Q", datetime.combine(told, time(15)), NP=20e8, TA=2150e8))
    world.commit()
    got = _amounts(build(world), SPLIT, date(2019, 5, 10), date(2019, 5, 13), told, date(2019, 11, 8))
    np.testing.assert_allclose(got, [(2000, 150, np.nan, np.nan), (2100, 160, 85, 95), (2150, 160, 85, 95),
                                     (2200, 170, 85, 95)], rtol=1e-6)


def test_a_corrected_annual_report_changes_only_the_annual_amounts_it_states(world: Session) -> None:
    corrected = date(2019, 5, 20)
    world.add(_statement(SPLIT, 2019, "FY", datetime.combine(corrected, time(15)), NP=84e8))
    world.commit()
    got = _amounts(build(world), SPLIT, date(2019, 5, 17), corrected)
    np.testing.assert_allclose(got, [(2100, 160, 85, 95), (2100, 160, 84, 95)], rtol=1e-6)


def test_an_annual_amount_missing_from_the_newest_year_is_not_taken_from_the_year_before(world: Session) -> None:
    world.add(_statement(GONE, 2018, "FY", datetime(2018, 5, 10, 15, 0), NP=2e8, CFO=4e8))
    world.commit()
    got = _amounts(build(world), GONE, date(2019, 5, 9), date(2019, 5, 10))
    np.testing.assert_allclose(got, [(np.nan, np.nan, 2, 4), (np.nan, np.nan, 3, np.nan)], rtol=1e-6)


def test_operating_profit_is_compared_with_the_same_period_a_year_ago(world: Session) -> None:
    panel = build(world)
    change = _column(panel, "operating_profit_change", HELD)
    day = _at(date(2020, 2, 7))
    assert np.isnan(change[day - 1])
    assert change[day] == pytest.approx(7e8)


def _quarters(panel: Panel, *days: date) -> list[tuple[float, float]]:
    sales, profit = (_column(panel, name, LARGE) / 1e8 for name in QUARTER_ITEMS)
    return [(sales[_at(d)], profit[_at(d)]) for d in days]


def test_a_quarter_alone_is_compared_with_the_same_quarter_a_year_ago(world: Session) -> None:
    got = _quarters(build(world), date(2019, 5, 8), date(2019, 8, 5), date(2019, 11, 5), date(2020, 2, 5))
    np.testing.assert_allclose(got, [(30, 1), (10, 2), (-5, 3), (10, -2)], rtol=1e-6)


def test_a_quarter_is_unknown_without_the_quarter_before_it(world: Session) -> None:
    assert np.isnan(_quarters(build(world), date(2018, 11, 5), date(2019, 2, 5), date(2019, 5, 7))).all()
    world.execute(delete(Statement).where(Statement.code == LARGE, Statement.fiscal_year_end == date(2020, 3, 31),
                                          Statement.type_of_period == "1Q"))
    panel = build(world)
    assert np.isnan(_quarters(panel, date(2019, 11, 5))).all()
    assert _column(panel, "operating_profit_change", LARGE)[_at(date(2019, 11, 5))] == pytest.approx(5e8)


def test_correcting_an_earlier_quarter_moves_the_newest_one(world: Session) -> None:
    corrected = date(2019, 11, 20)
    world.add(_statement(LARGE, 2020, "1Q", datetime.combine(corrected, time(15)), Sales=112e8, OP=14e8))
    world.commit()
    got = _quarters(build(world), date(2019, 11, 19), corrected)
    np.testing.assert_allclose(got, [(-5, 3), (-7, 1)], rtol=1e-6)


@pytest.mark.parametrize(("restated", "expected"), [
    ({}, (np.nan, np.nan)), ({"2Q": time(15)}, (np.nan, np.nan)), ({"1Q": time(15), "2Q": time(19, 1)}, (np.nan, np.nan)),
    ({"1Q": time(15), "2Q": time(15)}, (5, 4))])
def test_a_quarter_after_a_new_standard_needs_last_year_restated(world: Session, monkeypatch: pytest.MonkeyPatch,
                                                                 restated: dict[str, time], expected: tuple) -> None:
    last_year = {"1Q": {"net_sales": 95e8, "operating_profit": 9e8}, "2Q": {"net_sales": 195e8, "operating_profit": 23e8}}
    monkeypatch.setattr(analytics, "_restated_from", lambda db, f, s, book: {
        **dict.fromkeys(analytics.METRIC_KEYS), **last_year[s.type_of_period]})
    for s in world.scalars(select(Statement).where(Statement.code == LARGE, Statement.fiscal_year_end == date(2020, 3, 31))):
        s.type_of_document = s.type_of_document.replace("_JP", "_IFRS")
        if s.type_of_period in restated:
            at = datetime.combine(s.disclosed_date, restated[s.type_of_period])
            world.add(XbrlFiling(code=LARGE, source="tdnet", doc_id=s.type_of_period, doc_type="quarterly",
                                 fiscal_year_end=s.period_end, accounting_standard="IFRS", submitted_at=at, raw_path="",
                                 parse_status="parsed", created_at=at))
    world.commit()
    np.testing.assert_allclose(_quarters(build(world), date(2019, 11, 5)), [expected], rtol=1e-6)


def test_short_reports_are_summed_over_sellers_from_the_session_after_they_are_published(world: Session) -> None:
    short = _column(build(world), "short_reported", HELD)
    assert np.isnan(short[:_at(SHORTS_KNOWN)]).all()
    changes = [(SESSIONS[i], round(float(short[i]), 6)) for i in range(_at(SHORTS_KNOWN), len(SESSIONS))
               if i == _at(SHORTS_KNOWN) or short[i] != short[i - 1]]
    assert changes == [
        (SHORTS_KNOWN, 0.02), (date(2019, 6, 10), 0.0254), (date(2019, 6, 13), 0.028), (date(2019, 6, 17), 0.0254),
        (date(2019, 6, 20), 0.02), (date(2019, 8, 19), 0)]


def test_a_stock_without_short_reports_has_none_and_a_relisted_one_starts_over(world: Session) -> None:
    panel = build(world)
    np.testing.assert_array_equal(_column(panel, "short_reported", LARGE)[_at(SHORTS_KNOWN):], 0)
    back = _column(panel, "short_reported", BACK)
    assert list(back[_at(BACK_DAY):_at(date(2019, 11, 7)) + 1]) == pytest.approx([0, 0, 0, 0.007])


def test_a_renamed_seller_replaces_its_own_report(world: Session) -> None:
    world.add_all([_short(LARGE, date(2019, 6, 7), date(2019, 6, 5), 0.01, seller="JPモルガン証券株式会社", seq=2),
                   _short(LARGE, date(2019, 6, 12), date(2019, 6, 10), 0.02, seller="JPM Securities Japan Co Ltd.", seq=2)])
    world.commit()
    short = _column(build(world), "short_reported", LARGE)
    assert list(short[[_at(date(2019, 6, 10)), _at(date(2019, 6, 13))]]) == pytest.approx([0.01, 0.02])


def _changes(values: np.ndarray) -> list[tuple[date, float]]:
    shown = np.nan_to_num(values, nan=-1)
    return [(SESSIONS[i], float(shown[i])) for i in range(1, len(SESSIONS)) if shown[i] != shown[i - 1]]


def test_a_margin_balance_is_seen_from_the_session_after_its_publication_until_it_is_too_old(world: Session) -> None:
    panel = build(world)
    long, short = (_changes(_column(panel, name, HELD)) for name in ("margin_long", "margin_short"))
    second_session, after_a_holiday, ten_sessions_on = date(2019, 8, 7), date(2019, 8, 15), date(2019, 8, 27)
    dated, delayed, too_old = date(2019, 10, 9), date(2019, 10, 15), date(2019, 10, 24)
    seen = (second_session, after_a_holiday, ten_sessions_on, dated, delayed, too_old)
    assert long == list(zip(seen, (1000, 2000, -1, 3000, 4000, -1)))
    assert short == list(zip(seen, (100, 0, -1, 300, 400, -1)))
    assert np.isnan(_column(panel, "margin_long", LARGE)).all()


def test_a_margin_balance_is_in_the_shares_of_its_own_day(world: Session) -> None:
    long = _changes(_column(build(world), "margin_long", SPLIT))
    assert long == [(date(2019, 9, 26), 1000), (date(2019, 10, 2), 1100), (date(2019, 10, 15), -1)]


def test_a_relisted_stock_does_not_inherit_a_margin_balance(world: Session) -> None:
    assert _changes(_column(build(world), "margin_long", BACK))[0] == (date(2019, 11, 7), 6000)


def test_a_split_does_not_move_returns_or_per_share_items(world: Session) -> None:
    panel = build(world)
    day = _at(SPLIT_DAY)
    whole_price = np.array([1000.0 + i for i in range(len(SESSIONS))])
    assert _column(panel, "index_close", SPLIT) == pytest.approx(whole_price)
    assert _column(panel, "close", SPLIT)[day] == pytest.approx(whole_price[day] / 2)
    assert _column(panel, "index_volume", SPLIT)[day - 1:day + 1] == pytest.approx([1000, 500])
    assert _column(panel, "return_close", SPLIT)[day - 3] == pytest.approx(whole_price[day - 2] / whole_price[day - 3] - 1)

    shares, forecast, paid = (_column(panel, n, SPLIT) for n in ("shares", "forecast_dividend", "annual_dividend"))
    reported = _at(date(2019, 11, 8))
    assert list(shares[[day - 1, day, reported - 1, reported]]) == pytest.approx([1e8, 1e8, 1e8, 0.98e8])
    assert list(forecast[[day - 1, day, reported]]) == pytest.approx([30, 30, 30])
    assert list(paid[[day - 1, day, reported]]) == pytest.approx([22, 22, 22])


def test_a_forecast_dividend_in_the_shares_of_a_coming_split_is_unknown_until_the_split(world: Session) -> None:
    announced = _statement(SPLIT, 2020, "1Q", datetime(2019, 8, 9, 15, 0), OP=30e8, NP=20e8, EPS=20, FOP=130e8, FNP=90e8,
                           FEPS=45, FDivAnn=18, ShEq=960e8, **SHARES)
    world.add(announced)
    world.commit()
    forecast = _column(build(world), "forecast_dividend", SPLIT)
    told, split = _at(date(2019, 8, 9)), _at(SPLIT_DAY)
    assert forecast[told - 1] == 30
    assert np.isnan(forecast[told:split]).all()
    assert forecast[split] == pytest.approx(36)


@pytest.mark.parametrize(("yen", "until_split", "after_split"), [(15, np.nan, 30), (18, 18, 36), (30, 30, 30), (0, 0, 0)])
def test_a_dividend_revision_that_looks_like_a_split_waits_for_the_split(world: Session, yen: float, until_split: float,
                                                                         after_split: float) -> None:
    world.add(_statement(SPLIT, 2020, "FY", datetime(2019, 8, 20, 15, 0), "DividendForecastRevision", FDivAnn=yen))
    world.commit()
    forecast = _column(build(world), "forecast_dividend", SPLIT)
    told, split = _at(date(2019, 8, 20)), _at(SPLIT_DAY)
    np.testing.assert_allclose(forecast[[told - 1, told, split - 1, split]], [30, until_split, until_split, after_split])


def test_shares_wait_until_the_market_cap_tells_a_split_from_an_issue(world: Session) -> None:
    doubled = {"ShOutFY": 2.2e8, "TrShFY": 2e7}
    world.add_all([_statement(code, 2020, "1Q", datetime(2019, 8, 9, 15, 0), **doubled) for code in (SPLIT, HELD)])
    issued = _at(date(2019, 8, 13))
    for day in SESSIONS[issued:]:
        world.get(DailyPrice, (HELD, day)).market_cap *= 2
    world.commit()
    shares = {code: _column(build(world), "shares", code) for code in (SPLIT, HELD)}
    split = _at(SPLIT_DAY)
    assert np.isnan(shares[SPLIT][issued - 1:split]).all()
    assert shares[SPLIT][split] == pytest.approx(1e8)
    assert np.isnan(shares[HELD][issued - 1])
    assert shares[HELD][issued] == pytest.approx(2e8)


@pytest.mark.parametrize(("record", "last_cum"), [
    (date(2019, 6, 30), date(2019, 6, 25)), (date(2019, 7, 17), date(2019, 7, 11)), (date(2019, 7, 18), date(2019, 7, 16)),
    (date(2019, 9, 30), date(2019, 9, 26))])
def test_dividends_go_to_whoever_held_at_the_last_cum_close(world: Session, record: date, last_cum: date) -> None:
    paying = _statement(LARGE, 2020, "1Q", datetime(2019, 11, 1, 15, 0), Div1Q=8)
    paying.period_end = record
    world.add(paying)
    world.commit()
    panel = build(world)
    cum = _at(last_cum)
    paid = _column(panel, "dividend", LARGE)
    assert list(np.flatnonzero(paid)) == [cum + 1]
    assert paid[cum + 1] == 8
    raw_open, raw_close = (_column(panel, name, LARGE).astype(float) for name in ("open", "close"))
    for name, price in (("return_open", raw_open), ("return_close", raw_close)):
        got = _column(panel, name, LARGE)
        assert got[cum] == pytest.approx((price[cum + 1] + 8) / price[cum] - 1, abs=1e-6)
        assert got[cum - 1] == pytest.approx(price[cum] / price[cum - 1] - 1, abs=1e-6)
        assert got[cum + 1] == pytest.approx(price[cum + 2] / price[cum + 1] - 1, abs=1e-6)


def test_a_dividend_before_a_split_on_the_same_day_is_per_old_share(world: Session) -> None:
    panel = build(world)
    day = _at(SPLIT_DAY)
    close = [1000.0 + day - 1, 1000.0 + day]
    assert _column(panel, "dividend", SPLIT)[day] == 16
    assert _column(panel, "return_close", SPLIT)[day - 1] == pytest.approx((close[1] + 16) / close[0] - 1, abs=1e-6)


def test_a_corrected_dividend_replaces_the_first_one(world: Session) -> None:
    world.add_all([_statement(LARGE, 2020, "2Q", datetime(2019, 11, day, 15, 0), Div2Q=yen) for day, yen in ((1, 8), (6, 9))])
    world.commit()
    paid = _column(build(world), "dividend", LARGE)
    assert list(paid[np.flatnonzero(paid)]) == [9]


@pytest.mark.parametrize(("close", "flag", "buyable", "sellable"), [
    (600.0, "upper_limit", 0, 1), (400.0, "lower_limit", 1, 0), (520.0, None, 1, 1)])
def test_a_day_stuck_at_the_limit_fills_only_the_other_side(world: Session, close: float, flag: str | None,
                                                            buyable: int, sellable: int) -> None:
    day = SESSIONS[70]
    bar = world.get(DailyPrice, (HELD, day))
    for name in ("open", "high", "low", "close"):
        setattr(bar, name, close)
    if flag:
        setattr(bar, flag, 1)
    world.commit()
    panel = build(world)
    assert (_column(panel, "buyable", HELD)[70], _column(panel, "sellable", HELD)[70]) == (buyable, sellable)


def test_a_day_without_trades_fills_nothing_and_keeps_the_last_close(world: Session) -> None:
    world.delete(world.get(DailyPrice, (HELD, SESSIONS[70])))
    world.commit()
    panel = build(world)
    price = _column(panel, "index_close", HELD)
    assert (_column(panel, "buyable", HELD)[70], _column(panel, "sellable", HELD)[70]) == (0, 0)
    assert np.isnan(price[70])
    returns = _column(panel, "return_close", HELD)
    assert returns[69] == 0
    assert returns[70] == pytest.approx(price[71] / price[69] - 1, abs=1e-6)


def test_a_delisted_stock_is_sold_at_its_last_close(world: Session) -> None:
    panel = build(world)
    last = _at(GONE_DAY) - 1
    delisted, held_open, held_close = (_column(panel, n, GONE) for n in ("delisted", "return_open", "return_close"))
    assert list(delisted[last - 1:last + 1]) == [0, 1]
    assert held_open[last] == pytest.approx(1 / 0.99 - 1, abs=1e-6)
    assert held_close[last] == 0
    for part in (panel.known, panel.outcomes):
        for name, values in part.items():
            assert name.startswith("in_") or np.isnan(values[last + 1:, panel.codes.index(GONE)]).all(), name
    assert np.isnan(_column(panel, "return_close", HELD)[-1])
    assert not _column(panel, "delisted", HELD).any()


def test_a_relisted_stock_starts_over(world: Session) -> None:
    panel = build(world)
    back = _at(BACK_DAY)
    assert _column(panel, "delisted", BACK)[_at(LEFT_DAY) - 1] == 1
    for name in ("index_close", "forecast_profit", "equity"):
        assert np.isnan(_column(panel, name, BACK)[_at(LEFT_DAY):back]).all(), name
    assert _column(panel, "index_close", BACK)[back] == pytest.approx(200 + back)
    assert np.isnan(_column(panel, "forecast_profit", BACK)[back:]).all()


def test_membership_follows_the_day_and_is_unknown_where_the_list_cannot_tell(db: Session) -> None:
    split_on = SESSIONS[5]
    db.add_all(Topix(date=d, close=1.0) for d in SESSIONS[:10])
    db.add_all([_interval(SPLIT, "TOPIX Core30"), _interval(LARGE, "TOPIX Large70"), _interval(HELD, "TOPIX Mid400"),
                _interval(GONE, "TOPIX Small 2", until=split_on), _interval(GONE, "TOPIX Small 1", since=split_on),
                _interval(BACK, "-", until=SESSIONS[8]), _interval(BACK, "TOPIX Small 1", since=SESSIONS[8])])
    db.commit()
    panel = build(db)
    np.testing.assert_array_equal(_column(panel, "in_TOPIX1000", GONE), [np.nan] * 5 + [1] * 5)
    np.testing.assert_array_equal(_column(panel, "in_TOPIX1000", BACK), [0] * 8 + [1] * 2)
    np.testing.assert_array_equal(_column(panel, "in_TOPIX500", GONE), [0] * 10)
    np.testing.assert_array_equal(_column(panel, "in_TOPIX500", HELD), [1] * 10)


def test_a_small_stock_enters_and_leaves_with_its_average_turnover(world: Session) -> None:
    panel = build(world)
    inside = _column(panel, "in_OUTSIDE500", SMALL)
    half = FLOOR.sessions // 2
    np.testing.assert_array_equal(np.flatnonzero(inside), np.arange(_at(RISE_DAY) + half - 1, _at(FALL_DAY) + half))
    np.testing.assert_array_equal(inside, _column(panel, "in_COMBINED", SMALL))
    for code in (SPLIT, HELD):
        assert not _column(panel, "in_OUTSIDE500", code).any() and _column(panel, "in_COMBINED", code).all()


def _listed_for(days: int, code: str, scale: str, since: int = 0, *, turnover: float = 2e8, traded_every: int = 1, **over) -> Iterator:
    yield _interval(code, scale, since=SESSIONS[since] if since else BEFORE, **over)
    yield from (_bar(code, d, 100.0, turnover=turnover) for d in SESSIONS[since:days:traded_every])


def test_only_common_stocks_with_enough_turnover_and_history_are_outside(db: Session) -> None:
    days, new, enough = 80, 5, FLOOR.average_yen
    db.add_all(Topix(date=d, close=1.0) for d in SESSIONS[:days])
    db.add_all(_interval(code, scale) for code, scale in (
        ("20010", "TOPIX Core30"), ("20020", "TOPIX Large70"), ("20030", "TOPIX Mid400"), ("20040", "TOPIX Small 1")))
    db.add_all(row for rows in (
        _listed_for(days, "30010", "TOPIX Small 2"), _listed_for(days, "30020", "-", since=new),
        _listed_for(days, "30030", "-", turnover=enough), _listed_for(days, "30040", "-", turnover=enough - 1),
        _listed_for(days, "30050", "-", turnover=1.5 * enough, traded_every=2), _listed_for(days, "30055", "-"),
        _listed_for(days, "30060", "-", market="TOKYO PRO MARKET"), _listed_for(days, "30070", "TOPIX Small 1")) for row in rows)
    db.commit()
    panel = build(db)
    assert panel.codes == ("20010", "20020", "20030", "20040", "30010", "30020", "30030", "30050", "30070")
    for code, first in (("30010", 0), ("30020", new + FLOOR.sessions - 1), ("30030", 0)):
        expected = np.arange(days) >= first
        for name in ("in_OUTSIDE500", "in_OUTSIDE1000", "in_COMBINED"):
            np.testing.assert_array_equal(_column(panel, name, code), expected, err_msg=f"{name} {code}")
    np.testing.assert_array_equal(np.flatnonzero(_column(panel, "in_OUTSIDE500", "30050")), [0, 2])
    assert _column(panel, "in_OUTSIDE500", "30070").all() and not _column(panel, "in_OUTSIDE1000", "30070").any()


def test_outside_topix1000_is_unknown_until_small_1_is_labelled(db: Session) -> None:
    named = SESSIONS[5]
    db.add_all(Topix(date=d, close=1.0) for d in SESSIONS[:10])
    db.add_all(_interval(code, scale) for code, scale in (
        ("20010", "TOPIX Core30"), ("20020", "TOPIX Large70"), ("20030", "TOPIX Mid400")))
    db.add_all(row for rows in (
        _listed_for(10, "30010", "TOPIX Small 2"), _listed_for(10, "30020", "-")) for row in rows)
    db.add_all([_interval("30030", "TOPIX Small 2", until=named), _interval("30030", "TOPIX Small 1", since=named)])
    db.commit()
    panel = build(db)
    np.testing.assert_array_equal(_column(panel, "in_OUTSIDE1000", "30010"), [np.nan] * 5 + [1] * 5)
    np.testing.assert_array_equal(_column(panel, "in_OUTSIDE1000", "30020"), [1] * 10)
    np.testing.assert_array_equal(_column(panel, "in_OUTSIDE1000", "30030"), [0] * 10)
    np.testing.assert_array_equal(_column(panel, "in_OUTSIDE500", "30010"), [1] * 10)


def test_index_levels_sit_on_their_own_day(world: Session) -> None:
    levels = build(world).benchmarks
    day = _at(NO_INDEX_DAY)
    assert set(levels) == {i.name for i in BENCHMARKS}
    np.testing.assert_array_equal(levels["topix_tr"][day - 1:day + 2], [2000 + day - 1, np.nan, 2000 + day + 1])
    assert (levels["topix"][day], levels["topix_open"][day]) == (1000 + day, 999 + day)


def test_saved_panel_loads_with_the_same_digest(world: Session, tmp) -> None:
    panel = build(world)
    save(panel, tmp)
    loaded = load(tmp)
    assert loaded.digest == panel.digest == build(world).digest
    assert loaded.sessions == panel.sessions and loaded.codes == panel.codes

    np.save(tmp / "known" / "close.npy", panel.known["close"] + 1)
    with pytest.raises(ValueError, match="digest"):
        load(tmp)

    save(panel, tmp)
    np.save(tmp / "benchmarks" / "topix_tr.npy", panel.benchmarks["topix_tr"] + 1)
    with pytest.raises(ValueError, match="digest"):
        load(tmp)


def test_events_are_seen_only_on_the_first_row_that_could_read_them(world: Session) -> None:
    panel = build(world)
    friday, monday = date(2019, 5, 10), date(2019, 5, 13)
    scored = attach_events(panel, "tone", [
        (SPLIT, datetime.combine(friday, time(19, 0)), 1.0), (HELD, datetime.combine(friday, time(19, 1)), 2.0),
        (HELD, "2019-05-12", 3.0), ("99990", datetime.combine(friday, time(9)), 9.0)])
    tone = scored.known["tone"]
    assert np.argwhere(~np.isnan(tone)).tolist() == [
        [_at(friday), panel.codes.index(SPLIT)], [_at(monday), panel.codes.index(HELD)]]
    assert _column(scored, "tone", HELD)[_at(monday)] == 3.0
    assert "tone" not in panel.known and scored.digest != panel.digest


def test_outcomes_cannot_be_passed_as_known(world: Session) -> None:
    panel = build(world)
    with pytest.raises(ValueError, match="known"):
        Known({**panel.known, **panel.outcomes})
    with pytest.raises(ValueError, match="outcomes"):
        Outcomes(panel.known)
    with pytest.raises(ValueError, match="known"):
        attach_events(panel, "return_open", [])
    with pytest.raises(ValueError, match="read-only"):
        panel.known["close"][0, 0] = 0
    assert set(panel.known) == {i.name for i in KNOWN} and set(panel.outcomes) == {i.name for i in OUTCOMES}
