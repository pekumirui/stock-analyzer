from __future__ import annotations

import json
from datetime import date, datetime, time

import pytest

from app.db import SessionLocal
from app.market import analytics
from app.market.analytics import attach_restated, attach_standards, company_irregular_years
from app.market.forecast_range import CURRENT_KEYS, NEXT_KEYS
from app.models import Statement, Stock, XbrlFiling, XbrlFinancial, XbrlStdItem
from app.xbrl.revisions import xbrl_points

CODE = "13010"
M = 1_000_000
FY24, FY25, FY26 = date(2024, 3, 31), date(2025, 3, 31), date(2026, 3, 31)
Q3_DAY = date(2025, 2, 7)
FY_DAY = date(2025, 5, 12)
REV_SALES = 777_123
REV_XBRL_SALES = 888_321
EDINET_GP = 66_543


def _pl(sales: float) -> dict:
    return {"net_sales": sales * M, "operating_profit": sales * M / 10, "ordinary_profit": sales * M / 10,
            "profit": sales * M / 20, "eps": sales / 10}


def _stmt(no: str, period: str, fy_end: date, end: date, disclosed: date, clock: str | None, *,
          actual: dict | None = None, fy: dict | None = None, nx: dict | None = None,
          doc: str | None = None) -> Statement:
    start = date(fy_end.year - 1, 4, 1)
    s = Statement(disclosure_no=no, code=CODE, disclosed_date=disclosed, disclosed_time=clock,
                  type_of_period=period, type_of_document=doc or f"{period}FinancialStatements_Consolidated_JP",
                  fiscal_year_start=start, fiscal_year_end=fy_end, period_start=start, period_end=end,
                  is_revision=doc == "EarnForecastRevision")
    raw = {}
    for k, v in (actual or {}).items():
        setattr(s, k, v)
    for k, v in (fy or {}).items():
        setattr(s, "fy_" + k, v)
        raw[CURRENT_KEYS[k]] = v
    if nx:
        raw["NxtFYEn"] = FY26.isoformat()
        raw.update({NEXT_KEYS[k]: v for k, v in nx.items()})
    s.raw_json = json.dumps(raw)
    return s


STATEMENTS = [
    _stmt("fy24", "FY", FY24, FY24, date(2024, 5, 10), "15:00", actual=_pl(900), nx=_pl(1000)),
    _stmt("q1", "1Q", FY25, date(2024, 6, 30), date(2024, 8, 9), "15:00", actual=_pl(240), fy=_pl(1000)),
    _stmt("q2", "2Q", FY25, date(2024, 9, 30), date(2024, 11, 8), "15:00", actual=_pl(490), fy=_pl(1000)),
    _stmt("q3", "3Q", FY25, date(2024, 12, 31), Q3_DAY, "15:00", actual=_pl(745), fy=_pl(1000)),
    _stmt("rev", "FY", FY25, FY25, Q3_DAY, "15:30", fy=_pl(REV_SALES), doc="EarnForecastRevision"),
    _stmt("fy25", "FY", FY25, FY25, FY_DAY, None, actual=_pl(1010), nx=_pl(1100)),
]


def _seed_xbrl(db) -> None:
    items = {code: XbrlStdItem(code=code, statement="PL", label_ja=code)
             for code in ("net_sales", "operating_income", "ordinary_income", "net_income", "eps_basic",
                          "gross_profit")}
    db.add_all(items.values())
    db.flush()

    def filing(source: str, doc_id: str, doc_type: str, period: str, at: datetime) -> XbrlFiling:
        f = XbrlFiling(code=CODE, source=source, doc_id=doc_id, doc_type=doc_type, period_type=period,
                       submitted_at=at, raw_path=doc_id, parse_status="parsed", created_at=at)
        db.add(f)
        db.flush()
        return f

    def forecast(f: XbrlFiling, sales: float) -> None:
        db.add(XbrlFinancial(code=CODE, filing_id=f.id, std_item_id=items["net_sales"].id, is_consolidated=True,
                             period_type=f.period_type, period_end=FY25, value=sales * M, value_kind="forecast",
                             range_side="point", target_period="FY", generated_at=f.submitted_at))

    forecast(filing("tdnet", "0812q3", "quarterly", "Q3", datetime.combine(Q3_DAY, time(15))), 1000)
    forecast(filing("tdnet", "0812rev", "forecast_revision", "FY", datetime.combine(Q3_DAY, time(15, 30))),
             REV_XBRL_SALES)
    gp = filing("edinet", "S100Q2", "quarterly", "Q2", datetime(2024, 11, 14, 15, 0))
    db.add(XbrlFinancial(code=CODE, filing_id=gp.id, std_item_id=items["gross_profit"].id, is_consolidated=True,
                         period_type="Q2", period_start=date(2024, 4, 1), period_end=date(2024, 9, 30),
                         value=EDINET_GP * M, value_kind="actual", generated_at=gp.submitted_at))


@pytest.fixture(scope="module", autouse=True)
def _seeded(_fresh_db_per_file):
    db = SessionLocal()
    try:
        db.merge(Stock(code=CODE, name="テスト"))
        for s in STATEMENTS:
            db.merge(s)
        _seed_xbrl(db)
        db.commit()
    finally:
        db.close()


def _get(c, **params):
    r = c.get(f"/api/earnings/detail/{CODE}", params=params)
    assert r.status_code == 200, r.text
    return r


@pytest.mark.parametrize("params", [
    {}, {"disclosure_no": "q3"}, {"disclosure_no": "q2"}, {"date": Q3_DAY.isoformat()},
    {"disclosure_no": "q3", "rev_source": "xbrl"}, {"disclosure_no": "fy25", "rev_source": "jquants"},
])
def test_far_future_as_of_is_byte_identical_to_no_as_of(c, params) -> None:
    assert _get(c, **params, as_of="2100-01-01T00:00").content == _get(c, **params).content


def test_statement_at_1530_is_hidden_at_1529_and_shown_at_1530(c) -> None:
    before = _get(c, disclosure_no="q3", as_of="2025-02-07T15:29").text
    at = _get(c, disclosure_no="q3", as_of="2025-02-07T15:30").text
    assert str(REV_SALES) not in before
    assert str(REV_SALES) in at
    assert [r["kind"] for r in json.loads(at)["revisions"] if r["kind"] not in
            {r["kind"] for r in json.loads(before)["revisions"]}] == ["forecast_revised"]


def test_actual_statement_header_follows_the_clock(c) -> None:
    assert _get(c, as_of="2025-02-07T14:59").json()["disclosure_no"] == "q2"
    assert _get(c, as_of="2025-02-07T15:00").json()["disclosure_no"] == "q3"
    assert _get(c, as_of="2025-02-07T15:00:00+09:00").json()["disclosure_no"] == "q3"
    assert _get(c, as_of="2025-02-07T06:00:00Z").json()["disclosure_no"] == "q3"
    assert _get(c, date=Q3_DAY.isoformat(), as_of="2025-02-07T14:59").json()["disclosure_no"] == "q2"


def test_statement_without_time_is_hidden_until_end_of_day(c) -> None:
    late = _get(c, as_of="2025-05-12T23:59:58").json()
    assert late["disclosure_no"] == "q3"
    assert "2025-05-12" not in json.dumps(late)
    assert _get(c, as_of="2025-05-12T23:59:59").json()["disclosure_no"] == "fy25"
    assert _get(c, as_of="2025-05-12").json()["disclosure_no"] == "q3"


def test_same_day_xbrl_filing_after_as_of_is_not_a_revision_point(c) -> None:
    before = _get(c, disclosure_no="q3", rev_source="xbrl", as_of="2025-02-07T15:29").text
    at = _get(c, disclosure_no="q3", rev_source="xbrl", as_of="2025-02-07T15:30").text
    assert str(REV_XBRL_SALES) not in before
    assert str(REV_XBRL_SALES) in at
    db = SessionLocal()
    try:
        assert [p.values["net_sales"] for p in xbrl_points(db, CODE, Q3_DAY, as_of=datetime(2025, 2, 7, 15, 29))] \
            == [1000 * M]
    finally:
        db.close()


def test_edinet_gross_profit_filed_later_is_hidden(c) -> None:
    def gp(as_of: str):
        d = _get(c, disclosure_no="q2", as_of=as_of).json()
        return next(r for r in d["cumulative"] if r["kind"] == "actual_current")["values"]["gross_profit"]

    assert gp("2024-11-14T14:59") is None
    assert gp("2024-11-14T15:00") == EDINET_GP * M


@pytest.mark.parametrize("as_of", ["2025-02-07T15:29", "2025-05-12T12:00"])
def test_future_disclosure_no_behaves_like_an_unknown_one(c, as_of) -> None:
    future = "rev" if as_of.startswith("2025-02") else "fy25"
    assert _get(c, disclosure_no=future, as_of=as_of).content == _get(c, disclosure_no="nope", as_of=as_of).content


@pytest.mark.parametrize("bad", ["2025-02-07T15", "2025/02/07", "20250207", "2025-02-30", "yesterday"])
def test_bad_as_of_is_invalid_param(c, bad) -> None:
    r = c.get(f"/api/earnings/detail/{CODE}", params={"as_of": bad})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "INVALID_PARAM"


def test_blank_as_of_is_no_as_of(c) -> None:
    assert _get(c, as_of=" ").content == _get(c).content


def test_restated_filing_submitted_after_as_of_is_ignored(monkeypatch) -> None:
    monkeypatch.setattr(analytics, "_restated_from", lambda db, f, s, book: {k: 1.0 for k in analytics.METRIC_KEYS})
    db = SessionLocal()
    try:
        at = datetime.combine(FY_DAY, time(15, 30))
        db.add(XbrlFiling(code=CODE, source="tdnet", doc_id="0812ifrs", doc_type="annual", period_type="FY",
                          fiscal_year_end=FY25, accounting_standard="IFRS", submitted_at=at, raw_path="ifrs",
                          parse_status="parsed", created_at=at))
        db.flush()

        def restated(as_of: datetime) -> dict | None:
            s = db.get(Statement, "fy24")
            db.expunge(s)
            attach_restated(db, [s], FY_DAY, as_of=as_of)
            return getattr(s, "restated", None)

        assert restated(datetime(2025, 5, 12, 15, 29)) is None
        assert restated(datetime(2025, 5, 12, 15, 30)) is not None
    finally:
        db.rollback()
        db.close()


def test_foreign_standard_from_a_filing_after_as_of_is_ignored() -> None:
    db = SessionLocal()
    try:
        at = datetime.combine(Q3_DAY, time(15, 30))
        db.add(XbrlFiling(code=CODE, source="edinet", doc_id="S100FRGN", doc_type="annual", period_type="FY",
                          fiscal_year_end=FY24, accounting_standard="IFRS", submitted_at=at, raw_path="frgn",
                          parse_status="parsed", created_at=at))
        db.flush()

        def standard(as_of: datetime) -> str | None:
            s = Statement(disclosure_no="foreign", code=CODE, type_of_document="FYFinancialStatements_Consolidated_Foreign",
                          period_end=FY24, disclosed_date=Q3_DAY)
            attach_standards(db, [s], as_of=as_of)
            return getattr(s, "xbrl_standard", None)

        assert standard(datetime(2025, 2, 7, 15, 29)) is None
        assert standard(datetime(2025, 2, 7, 15, 30)) == "IFRS"
    finally:
        db.rollback()
        db.close()


def test_irregular_year_disclosed_after_as_of_is_ignored() -> None:
    db = SessionLocal()
    try:
        short = date(2025, 12, 31)
        db.add(Statement(disclosure_no="short", code=CODE, disclosed_date=date(2026, 2, 13), disclosed_time="15:00",
                         type_of_period="FY", type_of_document="FYFinancialStatements_Consolidated_JP",
                         fiscal_year_start=date(2025, 4, 1), fiscal_year_end=short))
        db.flush()
        assert (date(2025, 4, 1), short) not in company_irregular_years(db, CODE, as_of=datetime(2026, 2, 13, 14, 59))
        assert (date(2025, 4, 1), short) in company_irregular_years(db, CODE, as_of=datetime(2026, 2, 13, 15, 0))
    finally:
        db.rollback()
        db.close()
