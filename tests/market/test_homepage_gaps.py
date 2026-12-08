from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import BriefingDocument, DailyPrice, Homepage, Stock, TanshinCover
from app.xbrl.codes import jq_lookup_code
from jobs.market.homepage_briefing import DEFAULT_CONFIG, FOUND_SLACK, load_registry
from tools.briefing import homepage_gaps as mod

COVER = datetime(2026, 10, 29, 15, 0, 0)
OLDER = datetime(2026, 8, 1, 15, 0, 0)
EDGE = COVER - FOUND_SLACK
OUTSIDE = EDGE - timedelta(seconds=1)
NONE = "11110"
STALE = "22220"
QUIET = "33330"
NEAR = "44440"


def _stamp(when: datetime) -> str:
    return when.strftime("%Y-%m-%d %H:%M:%S")


def _seed(tmp_path: Path) -> tuple[Path, str]:
    configured = jq_lookup_code(load_registry(DEFAULT_CONFIG)[0].code)
    registered = {jq_lookup_code(issuer.code) for issuer in load_registry(DEFAULT_CONFIG)}
    assert configured in registered
    for code in (NONE, STALE, QUIET, NEAR):
        assert code not in registered
    db_path = tmp_path / "stock.db"
    engine = create_engine(f"sqlite:///{db_path}")
    for table in (Stock, Homepage, TanshinCover, BriefingDocument, DailyPrice):
        table.__table__.create(engine)
    with Session(engine) as db:
        db.add_all([
            Stock(code=NONE, name="資料なし", scale_category="TOPIX Small"),
            Stock(code=STALE, name="古い資料", scale_category="TOPIX Mid400"),
            Stock(code=configured, name="登録会社", scale_category="TOPIX Large70"),
            Stock(code=QUIET, name="表紙なし", scale_category="TOPIX Large70"),
            Stock(code=NEAR, name="直前あり", scale_category="TOPIX Large70"),
            Homepage(
                code=NONE, url="https://none.example/", host="none.example",
                source="manual", origin="manual", changed_at=COVER, checked_at=COVER,
            ),
            Homepage(
                code=configured, url="https://registered.example/ir", host="registered.example",
                source="manual", origin="manual", changed_at=COVER, checked_at=COVER,
            ),
            TanshinCover(
                disclosure_no="c-none", code=NONE, disclosed_at=COVER, title="決算短信",
                source="xbrl_summary", has_material=True, checked_at=COVER,
            ),
            TanshinCover(
                disclosure_no="c-stale", code=STALE, disclosed_at=COVER, title="決算短信",
                source="xbrl_summary", has_material=True, checked_at=COVER,
            ),
            TanshinCover(
                disclosure_no="c-known", code=configured, disclosed_at=COVER, title="決算短信",
                source="xbrl_summary", has_material=True, checked_at=COVER,
            ),
            TanshinCover(
                disclosure_no="c-quiet-old", code=QUIET, disclosed_at=OLDER, title="決算短信",
                source="xbrl_summary", has_material=True, checked_at=OLDER,
            ),
            TanshinCover(
                disclosure_no="c-quiet-new", code=QUIET, disclosed_at=COVER, title="決算短信",
                source="xbrl_summary", has_material=False, checked_at=COVER,
            ),
            TanshinCover(
                disclosure_no="c-near", code=NEAR, disclosed_at=COVER, title="決算短信",
                source="xbrl_summary", has_material=True, checked_at=COVER,
            ),
            BriefingDocument(
                source="tdnet", document_id="failed-none", code=NONE, pubdate=_stamp(COVER),
                title="決算説明資料", rel_path="x.pdf", status="failed", saved_at=COVER,
            ),
            BriefingDocument(
                source="irbank", document_id="old-stale", code=STALE, pubdate="2020-04-30 00:00:00",
                title="決算説明資料", rel_path="x.pdf", status="saved", saved_at=COVER,
            ),
            BriefingDocument(
                source="homepage", document_id="edge-stale", code=STALE, pubdate=_stamp(OUTSIDE),
                title="決算説明資料", rel_path="y.pdf", status="saved", saved_at=COVER,
            ),
            BriefingDocument(
                source="tdnet", document_id="near-deck", code=NEAR, pubdate=_stamp(EDGE),
                title="決算説明資料", rel_path="z.pdf", status="saved", saved_at=COVER,
            ),
            DailyPrice(code=NONE, date=datetime(2020, 4, 30).date(), market_cap=100000),
            DailyPrice(code=NONE, date=datetime(2026, 12, 8).date(), market_cap=100),
            DailyPrice(code=STALE, date=datetime(2026, 12, 8).date(), market_cap=900),
            DailyPrice(code=configured, date=datetime(2026, 6, 1).date(), market_cap=80000),
            DailyPrice(code=configured, date=datetime(2026, 12, 8).date(), market_cap=400),
            DailyPrice(code=QUIET, date=datetime(2026, 12, 8).date(), market_cap=99999),
            DailyPrice(code=NEAR, date=datetime(2026, 12, 8).date(), market_cap=88888),
        ])
        db.commit()
    engine.dispose()
    return db_path, configured


def _expect(configured: str) -> str:
    rows = [
        "\t".join(mod.COLUMNS),
        "\t".join((
            STALE, "古い資料", "TOPIX Mid400", _stamp(COVER), _stamp(OUTSIDE), "2", "900", "", "0",
        )),
        "\t".join((
            configured, "登録会社", "TOPIX Large70", _stamp(COVER), "", "0", "400",
            "https://registered.example/ir", "1",
        )),
        "\t".join((
            NONE, "資料なし", "TOPIX Small", _stamp(COVER), "", "0", "100", "https://none.example/", "0",
        )),
        "n=3 n_none=2 n_stale=1 n_in_registry=1 n_not_in_registry=2",
    ]
    return "\n".join(rows) + "\n"


@pytest.mark.parametrize("via", ["flag", "prod", "url"])
def test_census_lists_material_covers_without_a_nearby_deck(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], via: str) -> None:
    db, configured = _seed(tmp_path)
    before = db.read_bytes()
    monkeypatch.delenv("PROD_RO_DB", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    argv: list[str] = []
    if via == "flag":
        monkeypatch.setenv("PROD_RO_DB", str(tmp_path / "missing.db"))
        argv = ["--db", str(db)]
    elif via == "prod":
        monkeypatch.setenv("PROD_RO_DB", str(db))
    else:
        monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db}")
    db.chmod(0o444)
    try:
        rc = mod.main(argv)
    finally:
        db.chmod(0o644)
    assert rc == 0
    assert db.read_bytes() == before
    out = capsys.readouterr().out
    assert out == _expect(configured)
    assert QUIET not in out
    assert NEAR not in out
    assert "100000" not in out
    assert "99999" not in out
    assert "88888" not in out


def test_missing_database_exits(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "nope.db"
    rc = mod.main(["--db", str(missing)])
    assert rc == 2
    assert capsys.readouterr().out == f"db が無い: {missing}\n"
