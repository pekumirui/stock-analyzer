from __future__ import annotations

import json
from datetime import date, datetime, time

import pytest

from app.db import SessionLocal
from app.fin_model.actuals import (
    build_actuals,
    build_market,
    balance_sheet,
    fy_id,
    model_context,
    parse_quarter_id,
    post_save_quarters,
    quarter_id,
)
from app.market.forecast_range import CURRENT_KEYS, NEXT_KEYS
from app.models import DailyPrice, Statement, Stock, XbrlFiling, XbrlFinancial, XbrlStdItem

CODE = "95560"
M = 1_000_000
FY25, FY26, FY27 = date(2025, 7, 31), date(2026, 7, 31), date(2027, 7, 31)
JULY_FYE_CUMULATIVE_SALES_M = [
    ("20241210000001", "1Q", FY25, date(2024, 10, 31), date(2024, 12, 10), 100),
    ("20250310000001", "2Q", FY25, date(2025, 1, 31), date(2025, 3, 10), 210),
    ("20250610000001", "3Q", FY25, date(2025, 4, 30), date(2025, 6, 10), 330),
    ("20250910000001", "FY", FY25, date(2025, 7, 31), date(2025, 9, 10), 460),
    ("20251210000001", "1Q", FY26, date(2025, 10, 31), date(2025, 12, 10), 120),
    ("20260310000001", "2Q", FY26, date(2026, 1, 31), date(2026, 3, 10), 250),
    ("20260610000001", "3Q", FY26, date(2026, 4, 30), date(2026, 6, 10), 390),
    ("20260910000001", "FY", FY26, date(2026, 7, 31), date(2026, 9, 10), 540),
    ("20261210000001", "1Q", FY27, date(2026, 10, 31), date(2026, 12, 10), 150),
]
REVISION_NO = "20261212000001"


def _forecast(sales: float) -> dict:
    return {"net_sales": sales * M, "operating_profit": sales * M / 10, "profit": sales * M / 20, "eps": sales / 10}


def statements(code: str = CODE) -> list[Statement]:
    out = []
    for no, period, fy_end, end, disclosed, sales in JULY_FYE_CUMULATIVE_SALES_M:
        start = date(fy_end.year - 1, 8, 1)
        s = Statement(disclosure_no=no, code=code, disclosed_date=disclosed,
                      disclosed_time="15:30" if no.startswith("2026121") else "15:00",
                      type_of_period=period, type_of_document=f"{period}FinancialStatements_Consolidated_JP",
                      fiscal_year_start=start, fiscal_year_end=fy_end, period_start=start, period_end=end,
                      net_sales=sales * M, operating_profit=sales * M / 10, ordinary_profit=sales * M / 10,
                      profit=sales * M / 20, eps=sales / 10)
        raw: dict = {"ShOutFY": 10_000_000, "TrShFY": 400_000 if fy_end == FY27 else 500_000}
        if period == "FY":
            raw.update({"NxtFYEn": (FY27 if fy_end == FY26 else FY26).isoformat(),
                        **{NEXT_KEYS[k]: v for k, v in _forecast(520).items()}})
        elif fy_end == FY27:
            for k, v in _forecast(520).items():
                setattr(s, "fy_" + k, v)
                raw[CURRENT_KEYS[k]] = v
            s.forecast_ranges = {"FSales": [500 * M, 540 * M]}
        s.raw_json = json.dumps(raw)
        out.append(s)
    revision = Statement(disclosure_no=REVISION_NO, code=code, disclosed_date=date(2026, 12, 12), disclosed_time="15:00",
                         type_of_period="FY", type_of_document="EarnForecastRevision", is_revision=True,
                         fiscal_year_start=date(2026, 8, 1), fiscal_year_end=FY27)
    for k, v in _forecast(560).items():
        setattr(revision, "fy_" + k, v)
    revision.raw_json = json.dumps({CURRENT_KEYS[k]: v for k, v in _forecast(560).items()})
    return [*out, revision]


PRICES = [(date(2026, 12, 9), 980.0, 1.0, None), (date(2026, 12, 10), 1000.0, 1.0, None),
          (date(2026, 12, 11), 510.0, 0.5, "1")]


def seed_company(code: str = CODE, *, with_revision: bool = True) -> None:
    db = SessionLocal()
    try:
        if db.get(Stock, code) is not None:
            return
        db.add(Stock(code=code, name="七月決算"))
        rows = statements(code)
        for s in rows if with_revision else rows[:-1]:
            db.merge(s)
        gp = db.query(XbrlStdItem).filter_by(code="gross_profit").one_or_none()
        if gp is None:
            gp = XbrlStdItem(code="gross_profit", statement="PL", label_ja="売上総利益")
            db.add(gp)
            db.flush()
        for s in rows[:-1]:
            at = datetime.combine(s.disclosed_date, time(15))
            f = XbrlFiling(code=code, source="tdnet", doc_id="0812" + s.disclosure_no, doc_type="quarterly",
                           period_type="Q2", submitted_at=at, raw_path=s.disclosure_no + code, parse_status="parsed",
                           created_at=at)
            db.add(f)
            db.flush()
            db.add(XbrlFinancial(code=code, filing_id=f.id, std_item_id=gp.id, is_consolidated=True, period_type="Q2",
                                 period_start=s.period_start, period_end=s.period_end, value=s.net_sales * 0.4,
                                 value_kind="actual", generated_at=at))
        for day, close, factor, ex_rt in PRICES:
            db.merge(DailyPrice(code=code, date=day, close=close, adj_factor=factor, ex_rt=ex_rt))
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module", autouse=True)
def _seeded(_fresh_db_per_file):
    seed_company()


@pytest.fixture
def db():
    session = SessionLocal()
    yield session
    session.close()


@pytest.mark.parametrize(("fy_end", "n", "qid"), [
    (date(2027, 7, 31), 1, "2027-1Q"),
    (date(2027, 3, 31), 4, "2027-4Q"),
    (date(2026, 12, 31), 2, "2026-2Q"),
])
def test_四半期_id_は決算期末の年と第何四半期(fy_end, n, qid):
    assert quarter_id(fy_end, n) == qid
    assert parse_quarter_id(qid) == (fy_end.year, n)


def test_通期_id_は年の下2桁():
    assert (fy_id(2027), fy_id(2100), fy_id(2009)) == ("FY27", "FY00", "FY09")


@pytest.mark.parametrize("bad", ["2027Q1", "2027-5Q", "27-1Q", "", "FY27"])
def test_四半期_id_の形が違えば断る(bad):
    with pytest.raises(ValueError):
        parse_quarter_id(bad)


def test_保存後の四半期は_actualThrough_より後で値のある期だけを昇順に():
    quarters = {"2026-4Q": {"net_sales": 1.0}, "2027-1Q": {"net_sales": 2.0}, "2027-2Q": {"net_sales": None},
                "2027-3Q": {"net_sales": 3.0}}
    assert post_save_quarters(quarters, "2026-4Q") == ["2027-1Q", "2027-3Q"]
    assert post_save_quarters(quarters, "2027-3Q") == []
    assert post_save_quarters(quarters, None) == []


def test_7月決算の累計を_3か月単独にし_決算期の年で四半期_id_を付け_EPS_は分割後の株数に直す(db):
    quarters = build_actuals(db, CODE)["quarters"]
    assert list(quarters) == ["2025-1Q", "2025-2Q", "2025-3Q", "2025-4Q", "2026-1Q", "2026-2Q", "2026-3Q", "2026-4Q",
                              "2027-1Q"]
    sales = {q: v["net_sales"] for q, v in quarters.items()}
    assert sales == pytest.approx({"2025-1Q": 100, "2025-2Q": 110, "2025-3Q": 120, "2025-4Q": 130,
                                   "2026-1Q": 120, "2026-2Q": 130, "2026-3Q": 140, "2026-4Q": 150, "2027-1Q": 150})
    q = quarters["2026-2Q"]
    assert q["operating_income"] == pytest.approx(13)
    assert q["net_income"] == pytest.approx(6.5)
    assert q["gross_profit"] == pytest.approx(52)
    assert q["sga"] == pytest.approx(52 - 13)
    assert q["eps"] == pytest.approx(13 / 2)
    assert set(q) == {"net_sales", "gross_profit", "sga", "operating_income", "net_income", "eps", "consolidated"}
    assert q["consolidated"] is True


def test_会社計画は決算のあとの修正を優先し_分割後に出た修正の_EPS_はそのまま_無ければ短信のレンジを返す(db):
    revised = build_actuals(db, CODE)["guidance"]
    assert revised == {"fy": "FY27", "net_sales": pytest.approx(560), "operating_income": pytest.approx(56),
                       "net_income": pytest.approx(28), "eps": pytest.approx(56.0), "ranges": {}}
    before = build_actuals(db, CODE, as_of=datetime(2026, 12, 11, 23))["guidance"]
    assert before["fy"] == "FY27" and before["net_sales"] == pytest.approx(520)
    assert before["ranges"] == {"net_sales": [pytest.approx(500), pytest.approx(540)]}


def test_通期決算のあとの会社計画は来期の予想(db):
    got = build_actuals(db, CODE, as_of=datetime(2026, 12, 1))
    assert list(got["quarters"])[-1] == "2026-4Q"
    assert got["guidance"]["fy"] == "FY27" and got["guidance"]["net_sales"] == pytest.approx(520)


def _withdrawal(day: date, items: tuple[str, ...]) -> Statement:
    return Statement(disclosure_no=f"{day:%Y%m%d}000009", code=CODE, disclosed_date=day, disclosed_time="15:00",
                     type_of_period="FY", type_of_document="EarnForecastRevision", is_revision=True,
                     fiscal_year_end=FY27, raw_json="{}", withdrawn_forecasts=items)


EARNINGS_ITEMS = ("net_sales", "operating_profit", "ordinary_profit", "profit", "eps")


@pytest.mark.parametrize(("withdrawn", "expected"), [
    (EARNINGS_ITEMS, None),
    (("profit", "eps"), {"net_sales": 560, "operating_income": 56, "net_income": None, "eps": None}),
    (("div_annual",), {"net_sales": 560, "operating_income": 56, "net_income": 28, "eps": 56}),
])
def test_取り下げた予想は会社計画に出さず_取り下げていない項目は前の予想を残す(db, withdrawn, expected):
    db.add(_withdrawal(date(2026, 12, 14), withdrawn))
    db.flush()
    guidance = build_actuals(db, CODE)["guidance"]
    assert (guidance and {k: guidance[k] for k in expected or guidance}) == (expected and pytest.approx(expected))


def test_取り下げた項目はレンジも出さず_あとで出し直した予想は出す(db):
    db.add(_withdrawal(date(2026, 12, 11), ("net_sales",)))
    db.flush()
    before = build_actuals(db, CODE, as_of=datetime(2026, 12, 11, 23))["guidance"]
    assert (before["net_sales"], before["operating_income"], before["ranges"]) == (None, pytest.approx(52), {})
    assert build_actuals(db, CODE)["guidance"]["net_sales"] == pytest.approx(560)


def test_as_of_より後の開示は使わない(db):
    before = build_actuals(db, CODE, as_of=datetime(2026, 12, 10, 15, 29))
    after = build_actuals(db, CODE, as_of=datetime(2026, 12, 10, 15, 30))
    assert list(before["quarters"])[-1] == "2026-4Q"
    assert list(after["quarters"])[-1] == "2027-1Q"


def test_actualThrough_より後に入った実績を_postSaveQuarters_に出す(db):
    assert build_actuals(db, CODE, actual_through="2026-3Q")["postSaveQuarters"] == ["2026-4Q", "2027-1Q"]
    assert build_actuals(db, CODE, actual_through="2027-1Q")["postSaveQuarters"] == []


def test_連結区分が違えば実績は空(db):
    assert build_actuals(db, CODE, consolidation="non_consolidated") == {
        "quarters": {}, "guidance": None, "postSaveQuarters": []}
    with pytest.raises(ValueError):
        build_actuals(db, CODE, consolidation="both")


def test_連結を始める前の個別の四半期も業績詳細と同じく並べ_期ごとに区分を示す(db):
    before_consolidation = db.query(Statement).filter(Statement.code == CODE, Statement.period_end < FY26).all()
    for s in before_consolidation:
        s.type_of_document = s.type_of_document.replace("_Consolidated_", "_NonConsolidated_")
    db.commit()
    try:
        quarters = build_actuals(db, CODE)["quarters"]
        alone = build_actuals(db, CODE, consolidation="non_consolidated")["quarters"]
    finally:
        for s in before_consolidation:
            s.type_of_document = s.type_of_document.replace("_NonConsolidated_", "_Consolidated_")
        db.commit()
    assert {q: v["consolidated"] for q, v in quarters.items()} == {
        "2025-1Q": False, "2025-2Q": False, "2025-3Q": False, "2025-4Q": False,
        "2026-1Q": False, "2026-2Q": False, "2026-3Q": False, "2026-4Q": True, "2027-1Q": True}
    assert quarters["2026-4Q"]["net_sales"] == pytest.approx(150)
    assert list(alone) == ["2025-1Q", "2025-2Q", "2025-3Q", "2025-4Q", "2026-1Q", "2026-2Q", "2026-3Q"]
    assert not any(v["consolidated"] for v in alone.values())


def test_株式数は自己株を引き_開示のあとの分割で今の株数に直す(db):
    market = build_market(db, CODE, as_of_date=date(2026, 12, 10))
    assert market["price"] == 510.0
    assert market["asOfPrice"] == 1000.0
    assert market["netShares"] == pytest.approx(9_600_000 * 2)
    assert market["marketCapM"] == pytest.approx(510 * 19_200_000 / M)
    assert (market["cashM"], market["debtM"], market["netCashM"], market["latestBsDate"]) == (None, None, None, None)


def test_as_of_の株価は前の日の終値で_分割前なら株数も分割前(db):
    market = build_market(db, CODE, as_of=datetime(2026, 12, 10, 23))
    assert market["price"] == 980.0
    assert market["netShares"] == pytest.approx(9_600_000)
    assert market["asOfPrice"] is None


def test_何も無い銘柄の_market_は全部_None(db):
    market = build_market(db, "99990")
    assert set(market.values()) == {None}
    assert build_actuals(db, "99990") == {"quarters": {}, "guidance": None, "postSaveQuarters": []}


def test_model_context_は文書の_meta_と_horizon_を既定に使う(db):
    doc = {"meta": {"asOfDate": "2026-12-09", "consolidation": "consolidated"}, "horizon": {"actualThrough": "2026-4Q"}}
    got = model_context(db, CODE, doc=doc)
    assert got["market"]["asOfPrice"] == 980.0
    assert got["actuals"]["postSaveQuarters"] == ["2027-1Q"]
    assert "bs" not in got
    assert model_context(db, CODE, doc={"meta": "壊れた"}, with_bs=True)["bs"] == {
        "latestBsDate": None, "period": None, "rows": {}}


def test_直近_BS_の現預金と有利子負債からネット現金を出す(db):
    from tests.market.test_stock_financials import STITCH, _stitched
    from tests.xbrl.test_three_statements import Seeder, x

    s = Seeder()
    _stitched(s)
    s.facts(903, "2025-03-31", [x("CurrentAssets", "i", 30), x("ShortTermLoansPayable", "i", 4),
                                x("CurrentLiabilities", "i", 4), x("BondsPayable", "i", 6),
                                x("NoncurrentLiabilities", "i", 6)])
    s.close()
    bs = balance_sheet(db, STITCH, as_of=datetime(2025, 6, 20, 15))
    assert bs["latestBsDate"] == "2025-03-31" and bs["period"]["doc_id"] == "D903"
    assert {k: bs["rows"][k]["value"] for k in ("cash", "short_debt", "long_debt")} == {
        "cash": 30, "short_debt": 4, "long_debt": 6}
    market = build_market(db, STITCH, as_of=datetime(2025, 6, 20, 15))
    assert (market["latestBsDate"], market["cashM"], market["debtM"], market["netCashM"]) == ("2025-03-31", 30, 10, 20)
    earlier = build_market(db, STITCH, as_of=datetime(2025, 6, 20, 14, 59))
    assert earlier["latestBsDate"] == "2024-09-30" and earlier["cashM"] is None and earlier["debtM"] is None
    assert build_market(db, STITCH, consolidation="non_consolidated", as_of=datetime(2025, 6, 20, 15))["latestBsDate"] == "2025-03-31"


def test_segment_snapshot_uses_fiscal_year_and_disclosure_time(db):
    from app.models import XbrlSegment

    filing = db.query(XbrlFiling).filter_by(code=CODE, doc_id="081220261210000001").one()
    item = XbrlStdItem(code="seg_external_sales", statement="SEG", label_ja="外部顧客への売上高")
    db.add(item)
    db.flush()
    db.add(XbrlSegment(code=CODE, filing_id=filing.id, std_item_id=item.id, axis="OperatingSegmentsAxis",
                       member="RetailReportableSegmentMember", member_label_ja="小売", member_kind="segment",
                       is_consolidated=True, period_type="Q1", period_start=date(2026, 8, 1),
                       period_end=date(2026, 10, 31), value=150 * M, unit="JPY", generated_at=filing.submitted_at))
    db.flush()
    before = model_context(db, CODE, as_of=datetime(2026, 12, 10, 14, 59))
    assert "segments" not in before["actuals"]
    after = model_context(db, CODE, as_of=datetime(2026, 12, 10, 15, 31))
    assert after["actuals"]["segments"]["2027-1Q"]["items"]["小売"]["salesQ"] == 150
