from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.market import screen_metrics as sm
from app.market.stock_classes import BEFORE, OPEN
from app.models import Base, DailyPrice, Indicator, MarginBalance, ScreenMetric, Statement, Stock, StockClassInterval, Topix

AS_OF = date(2026, 12, 22)
CODE = "99990"
MN = 1_000_000


@pytest.fixture
def db():
    eng = create_engine("sqlite://", future=True)
    Base.metadata.create_all(eng)
    with sessionmaker(bind=eng, autoflush=False, future=True)() as session:
        yield session
    eng.dispose()


def _weekdays(n: int) -> list[date]:
    out, d = [], AS_OF
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def _list(db, code: str = CODE, *, product: str = "011", market: str = "プライム", valid_to: date = OPEN) -> None:
    db.add(Stock(code=code, name="テスト", market=market, sector33="機械", product_category=product))
    db.add(StockClassInterval(code=code, valid_from=BEFORE, valid_to=valid_to, sector33="機械", market=market,
                              product_category=product))


def _prices(db, code: str = CODE, n: int = 80, skip: tuple[int, ...] = (), splits: dict[date, float] | None = None) -> None:
    for i, d in enumerate(_weekdays(n)):
        if i - n in skip:
            continue
        db.add(DailyPrice(code=code, date=d, close=1000.0 + i, adj_close=1000.0 + i, turnover=2e8, market_cap=50_000.0,
                          adj_factor=(splits or {}).get(d, 1.0)))


def _topix(db, n: int = 80) -> None:
    db.add_all(Topix(date=d, close=1.0) for d in _weekdays(n))


def _report(year: int, period: str = "FY", *, sales=None, op=None, np=None, eps=None, disclosed: date | None = None, **raw):
    end = date(year, 3, 31)
    start = date(year - 1, 4, 1)
    period_end = {"1Q": date(year - 1, 6, 30), "2Q": date(year - 1, 9, 30), "3Q": date(year - 1, 12, 31), "FY": end}[period]
    day = disclosed or period_end + timedelta(days=40)
    keys = {"fy_net_sales": "FSales", "fy_operating_profit": "FOP", "fy_profit": "FNP", "fy_eps": "FEPS"}
    return Statement(
        disclosure_no=f"{day:%Y%m%d}{period}{year}", code=CODE, disclosed_date=day, disclosed_time="15:30:00",
        type_of_period=period, type_of_document=f"{period}FinancialStatements_Consolidated_JP",
        period_start=start, period_end=period_end, fiscal_year_start=start, fiscal_year_end=end,
        net_sales=sales and sales * MN, operating_profit=None if op is None else op * MN,
        profit=None if np is None else np * MN, eps=eps, is_revision=False,
        **{col: float(raw[k]) for col, k in keys.items() if k in raw}, raw_json=json.dumps({k: str(v) for k, v in raw.items()}))


def _annual(ops: list[float | None], last: int = 2026) -> list[Statement]:
    return [_report(last - len(ops) + 1 + i, op=v, sales=1000) for i, v in enumerate(ops)]


def _row(db) -> ScreenMetric:
    sm.rebuild(db, AS_OF)
    return db.get(ScreenMetric, CODE)


def _seed(db, *stmts: Statement, **prices) -> ScreenMetric:
    _list(db)
    _topix(db)
    _prices(db, **prices)
    db.add_all(stmts)
    db.commit()
    return _row(db)


def test_growth_keeps_the_worst_year_and_the_average(db) -> None:
    r = _seed(db, *_annual([100, 200, 220, 242, 484, 580.8]))
    assert (r.op_growth_1y, r.op_growth_min_2y, r.op_growth_min_3y, r.op_growth_min_5y) == (20.0, 20.0, 10.0, 10.0)
    assert (r.op_growth_avg_3y, r.op_growth_avg_5y) == (38.2, 42.2)
    assert r.op_margin == 58.1
    assert r.gp_growth_1y is None


@pytest.mark.parametrize("ops,one,low,avg", [
    ([-10, 20, 40, 50], 25.0, None, None),
    ([10, -5, 40, 80], 100.0, None, 100.0),
    ([10, 20, 40, -8], -120.0, -120.0, None),
    ([None, 20, 40, 50], 25.0, None, None),
    ([20, 40, 50], 25.0, None, None),
])
def test_growth_from_a_loss_or_a_missing_year_has_no_value(db, ops, one, low, avg) -> None:
    r = _seed(db, *_annual(ops))
    assert (r.op_growth_1y, r.op_growth_min_3y, r.op_growth_avg_3y) == (one, low, avg)


def test_quarter_compares_with_the_same_quarter_last_year(db) -> None:
    r = _seed(db, _report(2026, "1Q", sales=100, op=10), _report(2026, "2Q", sales=220, op=-5, disclosed=date(2025, 11, 10)),
              _report(2026, sales=400, op=50), _report(2027, "1Q", sales=110, op=20),
              _report(2027, "2Q", sales=300, op=40, FOP=80 * MN, FSales=500 * MN))
    assert (r.sales_yoy_cum, r.sales_yoy_q) == (36.4, 58.3)
    assert (r.op_yoy_cum, r.op_turned_profit) == (None, True)
    assert (r.op_progress, r.op_progress_diff) == (50.0, 60.0)
    assert r.last_earnings_date == date(2026, 11, 9)


def test_late_correction_of_an_older_period_is_not_the_latest_quarter(db) -> None:
    r = _seed(db, _report(2026, "1Q", sales=100, op=10), _report(2026, sales=400, op=50),
              _report(2027, "1Q", sales=120, op=15), _report(2026, sales=410, op=45, disclosed=date(2026, 10, 26)))
    assert (r.last_earnings_date, r.sales_yoy_cum, r.op_yoy_cum) == (date(2026, 8, 9), 20.0, 50.0)
    assert r.op_margin == 11.0


def test_forecast_is_compared_with_last_year_and_with_the_first_forecast(db) -> None:
    r = _seed(db, _report(2026, op=100, sales=1000, NxFOP=120 * MN, NxFSales=1100 * MN, NxtFYEn="2027-03-31"),
              _report(2027, "1Q", op=30, sales=250, FOP=120 * MN, FSales=1100 * MN),
              _report(2027, "2Q", op=70, sales=560, FOP=150 * MN, FSales=1100 * MN))
    assert (r.fc_op_growth, r.fc_sales_growth, r.fc_op_revision) == (50.0, 10.0, 25.0)


def test_forecast_is_empty_when_the_company_gives_none(db) -> None:
    r = _seed(db, _report(2025, op=90, sales=900, NxFOP=100 * MN, NxFSales=1000 * MN, NxtFYEn="2026-03-31"),
              _report(2026, op=100, sales=1000, NxtFYEn="2027-03-31"))
    assert (r.fc_op_growth, r.fc_op_revision) == (None, None)


def test_revision_is_empty_when_the_first_forecast_came_late(db) -> None:
    r = _seed(db, _report(2026, op=100, sales=1000, NxtFYEn="2027-03-31"),
              _report(2027, "2Q", op=70, sales=560, FOP=150 * MN, FSales=1100 * MN))
    assert (r.fc_op_growth, r.fc_op_revision) == (50.0, None)


def test_value_items_follow_the_stock_page(db) -> None:
    r = _seed(db, _report(2023, eps=50.0, sales=1), _report(2024, eps=60.0, sales=1), _report(2025, eps=70.0, sales=1),
              _report(2026, eps=86.4, sales=1, NxFEPS="100.0", NxFDivAnn="30.0", BPS="539.5", ROE="0.123", EqAR="0.456",
                      NxtFYEn="2027-03-31"))
    assert (r.per, r.pbr, r.dividend_yield, r.roe, r.equity_ratio, r.payout_fc) == (10.8, 2.0, 2.78, 12.3, 45.6, 30.0)
    assert (r.eps_growth_avg_3y, r.peg_3y) == (20.0, 0.54)
    assert (r.fc_eps_growth, r.peg_fc) == (15.7, 0.69)


def test_peg_needs_growth(db) -> None:
    r = _seed(db, *[_report(y, eps=e, sales=1) for y, e in ((2023, 80.0), (2024, 80.0), (2025, 80.0))],
              _report(2026, eps=80.0, sales=1, NxFEPS="70.0", NxtFYEn="2027-03-31"))
    assert r.per is not None
    assert (r.peg_3y, r.peg_fc) == (None, None)


@pytest.mark.parametrize("paid,years,open_", [
    ([10, 11, 12], 2, True),
    ([12, 11, 12], 1, False),
    ([10, 12, 12], 0, False),
    (["", 11, 12], 1, True),
    ([12], None, None),
    ([10, 11, ""], None, None),
])
def test_dividend_streak(db, paid, years, open_) -> None:
    r = _seed(db, *[_report(2026 - len(paid) + 1 + i, sales=1, DivAnn=v) for i, v in enumerate(paid)])
    assert (r.div_up_years, r.div_up_from_start) == (years, open_)


@pytest.mark.parametrize("ex_date,latest,years", [
    (date(2025, 9, 29), {"DivAnn": "6"}, 1),
    (date(2025, 9, 29), {"DivAnn": "", "Div2Q": "5", "DivFY": "3"}, 1),
    (date(2026, 3, 30), {"DivAnn": "11"}, 1),
    (date(2026, 4, 1), {"DivAnn": "11"}, 1),
    (date(2025, 9, 29), {"DivAnn": "5"}, 0),
])
def test_dividend_streak_adjusts_for_splits(ex_date, latest, years) -> None:
    hist = [_report(2025, sales=1, DivAnn="10"), _report(2026, sales=1, **latest)]
    assert sm.dividend_streak(hist, [(ex_date, 0.5)])["div_up_years"] == years


def test_price_items(db) -> None:
    db.add(Indicator(code=CODE, date=AS_OF, high_52w=1200.0, rs_rank=88))
    r = _seed(db, _report(2026, sales=1), skip=(-3,))
    assert (r.price_date, r.market_cap, r.rs_rank) == (AS_OF, 500.0, 88)
    assert r.turnover_20d == 1.9
    assert r.from_high_52w == round((1079 / 1200 - 1) * 100, 1)
    assert r.ret_20d == round((1079 / 1058 - 1) * 100, 1)


def _margin(db, app_date: date, *, long: float, short: float, splits: list[tuple[date, float, str]] = ()):
    _list(db)
    _topix(db)
    _prices(db)
    db.flush()
    for p in db.query(DailyPrice):
        p.volume = 1000.0
        for ex_date, factor, ex_rt in splits:
            if p.date >= ex_date and ex_rt != "3":
                p.volume /= factor
            if p.date == ex_date:
                p.adj_factor, p.ex_rt = factor, ex_rt
    db.query(StockClassInterval).update({"margin_type": "貸借"})
    db.add(MarginBalance(code=CODE, date=app_date, pub_date=app_date + timedelta(days=1), iss_type="2", long_vol=long, short_vol=short))
    db.commit()
    r = _row(db)
    return r.margin_type, r.margin_ratio, r.margin_long_days, r.margin_short_days


D18, D21 = date(2026, 12, 18), date(2026, 12, 21)


@pytest.mark.parametrize("long,short,want", [
    (5000.0, 2000.0, ("貸借", 2.5, 5.0, 2.0)),
    (5000.0, 0.0, ("貸借", None, 5.0, 0.0)),
    (0.0, 2000.0, ("貸借", 0.0, 0.0, 2.0)),
])
def test_margin_items(db, long, short, want) -> None:
    assert _margin(db, D21, long=long, short=short) == want


@pytest.mark.parametrize("app_date,ex_date,factor,ex_rt,want", [
    (D18, D21, 0.5, "1", 5.0),
    (D21, D21, 0.5, "1", 2.5),
    (D21, AS_OF, 0.2, "1", 5.0),
    (D21, AS_OF, 10.0, "2", 5.0),
    (D21, AS_OF, 0.9, "3", 5.0),
    (D21, _weekdays(30)[0], 0.5, "1", 2.5),
])
def test_margin_days_count_shares_on_one_basis_across_a_split(db, app_date, ex_date, factor, ex_rt, want) -> None:
    assert _margin(db, app_date, long=5000.0, short=100.0, splits=[(ex_date, factor, ex_rt)])[2] == want


def test_margin_items_are_empty_while_the_balance_is_not_published(db) -> None:
    assert _margin(db, AS_OF, long=5000.0, short=100.0) == ("貸借", None, None, None)


def test_old_indicator_is_not_mixed_with_a_newer_price(db) -> None:
    db.add(Indicator(code=CODE, date=_weekdays(2)[0], high_52w=1200.0, rs_rank=88))
    r = _seed(db)
    assert (r.rs_rank, r.from_high_52w, r.sales_growth_1y) == (None, None, None)


def test_only_listed_common_stocks_with_a_price_are_kept(db) -> None:
    _topix(db)
    for code, extra in {CODE: {}, "13060": {"product": "014"}, "25935": {}, "77430": {"valid_to": AS_OF}, "11110": {},
                        "22220": {"market": "TOKYO PRO MARKET"}}.items():
        _list(db, code, **extra)
        if code != "11110":
            _prices(db, code, 3)
    db.add(ScreenMetric(code="88880", price_date=AS_OF, computed_at=sm.datetime(2026, 1, 1)))
    db.commit()
    assert sm.rebuild(db, AS_OF) == 1
    assert [c for (c,) in db.query(ScreenMetric.code)] == [CODE]


def test_a_failed_run_keeps_the_last_values(db, monkeypatch) -> None:
    _seed(db)
    monkeypatch.setattr(sm, "price_metrics", lambda *_a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        sm.rebuild(db, AS_OF)
    assert db.query(ScreenMetric).count() == 1


def test_later_disclosures_are_not_used(db) -> None:
    r = _seed(db, *_annual([100, 110]), _report(2027, "3Q", op=1, sales=1, disclosed=AS_OF + timedelta(days=1)))
    assert r.last_earnings_date == date(2026, 5, 10)
