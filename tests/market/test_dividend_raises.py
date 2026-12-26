import json
from datetime import date, timedelta

from app.db import SessionLocal
from app.models import DailyPrice, Statement, Stock

URL = "/api/screener/dividend-raises"
DAY = date(2026, 5, 20)


def test_dividend_raises(c):
    assert c.get(URL).json() == {"date": None, "results": []}
    for days in (0, 61):
        assert c.get(URL, params={"days": days}).status_code == 422

    with SessionLocal() as db:

        def add(
            code,
            old=40,
            new=44,
            close=1200,
            turnover=50000000,
            split=False,
            category="011",
            age=0,
            fy=False,
            actual=None,
            next_div=None,
        ):
            db.add(Stock(code=code, product_category=category))
            for i in range(21):
                db.add(
                    DailyPrice(
                        code=code,
                        date=DAY - timedelta(days=i),
                        close=close,
                        turnover=turnover,
                        adj_factor=0.5 if split and i == 4 else 1,
                    )
                )
            for n, raw in enumerate(
                [
                    {"FDivAnn": old},
                    {"FDivAnn": new, "DivAnn": actual, "NxFDivAnn": next_div},
                ]
            ):
                db.add(
                    Statement(
                        code=code,
                        disclosure_no=f"{code}-{n}",
                        disclosed_date=DAY - timedelta(days=age if n else 30),
                        fiscal_year_end=date(2026, 3, 31),
                        type_of_document="FYFinancialStatements"
                        if fy and n
                        else "DividendForecastRevision",
                        raw_json=json.dumps(raw),
                    )
                )

        add("10010")
        add("10020", new=43.99)
        add("10030", close=1300)
        add("10040", turnover=49999999)
        add("10050", split=True)
        add("10060", category="013")
        add("10070", old=0)
        add("10080", old=30, new=35, close=1000, age=1)
        add("10090", fy=True, actual=40, next_div=48)
        add("10100", fy=True, actual=50, next_div=45)
        add("10110", fy=True, actual=50, next_div=30)
        add("10120", new=180)
        db.commit()

    res = c.get(URL)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["date"] == DAY.isoformat()
    rows = {row["code"]: row for row in data["results"]}
    assert list(rows) == ["10090", "10100", "10010", "10080"]
    assert rows["10010"]["raise_pct"] == 10
    assert rows["10080"]["yield_pct"] == 3.5
    assert rows["10090"]["basis"] == "来期予想"
    assert rows["10100"]["basis"] == "実績"
    assert rows["10100"]["after_dividend"] == 50
    assert rows["10100"]["dividend"] == 45
    assert len(c.get(URL, params={"days": 1}).json()["results"]) == 3


def test_next_year_forecast_is_baseline_and_later_disclosures_do_not_leak(c):
    code = "32700"
    with SessionLocal() as db:
        db.add(Stock(code=code, product_category="011"))
        for i in range(20):
            db.add(
                DailyPrice(
                    code=code,
                    date=DAY - timedelta(days=i),
                    close=1000,
                    turnover=60000000,
                )
            )
        for n, (age, fy, raw) in enumerate(
            [
                (60, True, {"DivAnn": 25, "NxFDivAnn": 30}),
                (0, False, {"FDiv2Q": 15, "FDivFY": 20}),
                (0, False, {"FDivAnn": 36}),
                (-1, False, {"FDivAnn": 45}),
            ]
        ):
            db.add(
                Statement(
                    code=code,
                    disclosure_no=f"prior-{n}",
                    disclosed_date=DAY - timedelta(days=age),
                    disclosed_time=f"{12 + n}:00:00",
                    fiscal_year_end=date(2026 if fy else 2027, 3, 31),
                    type_of_document="FYFinancialStatements"
                    if fy
                    else "DividendForecastRevision",
                    raw_json=json.dumps(raw),
                )
            )
        db.commit()
    rows = [r for r in c.get(URL).json()["results"] if r["code"] == code]
    assert len(rows) == 1
    assert rows[0]["before_dividend"] == 30
    assert rows[0]["after_dividend"] == 35
