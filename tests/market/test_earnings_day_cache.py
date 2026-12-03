from __future__ import annotations

from datetime import date

from app.db import SessionLocal
from app.models import Statement, Stock

DAY = "2026-11-13"
URL = f"/api/earnings?date={DAY}&today=2026-12-02"


def _add(code: str, no: str) -> None:
    with SessionLocal() as db:
        if db.get(Stock, code) is None:
            db.add(Stock(code=code, name=f"銘柄{code}"))
        db.add(Statement(disclosure_no=no, code=code, disclosed_date=date.fromisoformat(DAY),
                         disclosed_time="15:00:00", type_of_period="2Q",
                         type_of_document="2QFinancialStatements_Consolidated_JP",
                         fiscal_year_end=date(2027, 3, 31), net_sales=1000.0, operating_profit=100.0,
                         profit=50.0, eps=5.0))
        db.commit()


def _codes(c, **headers) -> list[str]:
    r = c.get(URL, headers=headers)
    assert r.status_code == 200
    return [row["code"] for row in r.json()["actuals"]]


def test_list_shows_statement_committed_after_previous_request(c) -> None:
    _add("99710", "c1")
    assert _codes(c) == ["99710"]
    assert _codes(c) == ["99710"]
    _add("99720", "c2")
    assert _codes(c) == ["99710", "99720"]


def test_gzip_and_identity_bodies_match(c) -> None:
    for i in range(30):
        code = f"98{i:02d}0"
        _add(code, f"g{i}")
    plain = c.get(URL, headers={"Accept-Encoding": "identity"})
    packed = c.get(URL, headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in plain.headers
    assert packed.headers["content-encoding"] == "gzip"
    assert plain.headers["content-type"] == packed.headers["content-type"] == "application/json"
    assert plain.content == packed.content
