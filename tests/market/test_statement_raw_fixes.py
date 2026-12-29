from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from app.db import SessionLocal, init_db
from app.market.ingest import _statement_row, ingest_statements_for_date
from app.market.raw_fixes import (
    FieldFix,
    anomaly_rules,
    apply_raw_fix,
    load_raw_fixes,
    warn_raw_candidates,
)
from app.models import Statement
from deploy.alert_patterns import should_page
from tools.market.fix_statement_raw import main, plan, write


RAW = {
    "DiscDate": "2021-05-14", "DiscTime": "15:10", "Code": "96960", "DiscNo": "FIX1",
    "DocType": "FYFinancialStatements_Consolidated_JP", "CurPerType": "FY",
    "CurPerSt": "2020-04-01", "CurPerEn": "2021-03-31", "CurFYSt": "2020-04-01", "CurFYEn": "2021-03-31",
    "TA": "14000000", "Eq": "5348000000", "CashEq": "7072000000", "CFO": "1807000000",
}


@pytest.fixture
def db():
    init_db()
    s = SessionLocal()
    s.query(Statement).delete()
    s.commit()
    try:
        yield s
    finally:
        s.close()


def _fixes(**fields: tuple[str, str]) -> dict[str, dict[str, FieldFix]]:
    return {"FIX1": {name: FieldFix(*pair) for name, pair in fields.items()}}


def test_apply_raw_fix_only_when_recorded_matches() -> None:
    row = {"disclosure_no": "FIX1", "code": "96960", "raw_json": json.dumps(RAW)}
    fixes = _fixes(TA=("14000000", "14742000000"))
    got = json.loads(apply_raw_fix(row, fixes)["raw_json"])
    assert got["TA"] == "14742000000"
    assert got["CashEq"] == "7072000000"
    other = {"disclosure_no": "OTHER", "code": "96960", "raw_json": json.dumps(RAW)}
    assert apply_raw_fix(other, fixes) is other
    already = {**RAW, "TA": "14742000000"}
    kept = {"disclosure_no": "FIX1", "code": "96960", "raw_json": json.dumps(already)}
    assert json.loads(apply_raw_fix(kept, fixes)["raw_json"])["TA"] == "14742000000"


def test_apply_raw_fix_mismatch_leaves_value(capsys) -> None:
    raw = {**RAW, "TA": "15000000"}
    row = {"disclosure_no": "FIX1", "code": "96960", "raw_json": json.dumps(raw)}
    got = apply_raw_fix(row, _fixes(TA=("14000000", "14742000000")))
    assert json.loads(got["raw_json"])["TA"] == "15000000"
    assert "WARNING jquants statements raw-fix-mismatch" in capsys.readouterr().out


def test_load_raw_fixes_rejects_duplicates_and_unknown_fields(tmp_path: Path) -> None:
    path = tmp_path / "fixes.json"
    item = {"disclosure_no": "1", "fields": {"TA": {"recorded": "1", "correct": "2"}}}
    path.write_text(json.dumps({"fixes": [item, item]}), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        load_raw_fixes(path)
    path.write_text(
        json.dumps({"fixes": [{"disclosure_no": "1", "fields": {"Sales": {"recorded": "1", "correct": "2"}}}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="bad fields"):
        load_raw_fixes(path)
    path.write_text(json.dumps({"fixes": [item]}), encoding="utf-8")
    assert load_raw_fixes(path)["1"]["TA"] == FieldFix("1", "2")


def test_listed_fixes_apply_recorded_and_leave_other_values(capsys) -> None:
    table = load_raw_fixes()
    assert table
    for no, fields in table.items():
        raw = {"TA": "1", "Eq": "1", "CashEq": "1", "CFO": "1", "CFI": "1", "CFF": "1"}
        for name, fix in fields.items():
            raw[name] = fix.recorded
        row = {"disclosure_no": no, "code": "00000", "raw_json": json.dumps(raw)}
        got = json.loads(apply_raw_fix(row, table)["raw_json"])
        for name, fix in fields.items():
            assert got[name] == fix.correct
        name, fix = next(iter(fields.items()))
        mutated = {**raw, name: f"{fix.recorded}0"}
        kept = apply_raw_fix({"disclosure_no": no, "code": "00000", "raw_json": json.dumps(mutated)}, table)
        assert json.loads(kept["raw_json"])[name] == mutated[name]
        assert "raw-fix-mismatch" in capsys.readouterr().out


def test_ingest_rewrites_raw_json_when_recorded_matches(db, monkeypatch) -> None:
    monkeypatch.setattr("app.market.raw_fixes.default_raw_fixes", lambda: _fixes(TA=("14000000", "14742000000")))
    row = _statement_row(dict(RAW))
    assert json.loads(row["raw_json"])["TA"] == "14742000000"
    ingest_statements_for_date(db, _JQ([dict(RAW)]), "2021-05-14")
    stored = json.loads(db.get(Statement, "FIX1").raw_json)
    assert stored["TA"] == "14742000000"
    assert stored["CashEq"] == "7072000000"


def test_anomaly_rules_cover_known_shapes_and_skip_consistent_stub() -> None:
    assert anomaly_rules({"TA": "100", "Eq": "80", "CashEq": "-1"}) == ("cash-neg",)
    assert anomaly_rules({"TA": "100", "Eq": "80", "CashEq": "200"}) == ("cash-gt-ta",)
    assert anomaly_rules({"TA": "14", "Eq": "50", "CashEq": "20"}) == ("cash-gt-ta", "eq-gt-ta")
    assert anomaly_rules({"TA": "234791000", "Eq": "231461000", "CashEq": "219407000"}) == ()
    assert anomaly_rules({"TA": "", "Eq": "1", "CashEq": ""}) == ()


def test_warn_raw_candidates_pages_unlisted_anomaly(db, capsys) -> None:
    raw = {**RAW, "DiscNo": "NEW1", "TA": "100", "Eq": "50", "CashEq": "-10"}
    ingest_statements_for_date(db, _JQ([raw]), "2021-05-14", warn=True)
    out = capsys.readouterr().out
    assert "raw-candidate" in out and "disclosure_no=NEW1" in out
    assert should_page("batch", "WARNING jquants statements raw-candidate rule=cash-neg")
    ingest_statements_for_date(db, _JQ([raw]), "2021-05-14", warn=True)
    assert "raw-candidate" in capsys.readouterr().out


def test_warn_raw_candidates_skips_listed_disclosure(db, capsys) -> None:
    raw = {**RAW, "CashEq": "-10", "TA": "100", "Eq": "50"}
    db.add(Statement(
        disclosure_no="FIX1", code="96960", disclosed_date=date(2021, 5, 14),
        type_of_document=RAW["DocType"], raw_json=json.dumps(raw),
    ))
    db.commit()
    warn_raw_candidates(db, [], fixes=_fixes(CashEq=("-10", "10")))
    assert "raw-candidate" not in capsys.readouterr().out
    warn_raw_candidates(db, [], fixes={})
    assert "disclosure_no=FIX1" in capsys.readouterr().out


def test_fix_tool_dry_run_and_write(db) -> None:
    db.add(Statement(disclosure_no="FIX1", code="96960", disclosed_date=date(2021, 5, 14),
                     type_of_document=RAW["DocType"], raw_json=json.dumps(RAW)))
    db.commit()
    fixes = _fixes(TA=("14000000", "14742000000"))
    planned = plan(db, fixes)
    assert planned[0].status == "changed"
    assert json.loads(db.get(Statement, "FIX1").raw_json)["TA"] == "14000000"
    write(db, planned, fixes)
    db.expire_all()
    assert json.loads(db.get(Statement, "FIX1").raw_json)["TA"] == "14742000000"
    assert plan(db, fixes)[0].status == "unchanged"


def test_fix_tool_mismatch_does_not_write(db) -> None:
    raw = {**RAW, "TA": "999"}
    db.add(Statement(disclosure_no="FIX1", code="96960", disclosed_date=date(2021, 5, 14),
                     type_of_document=RAW["DocType"], raw_json=json.dumps(raw)))
    db.commit()
    fixes = _fixes(TA=("14000000", "14742000000"))
    planned = plan(db, fixes)
    assert planned[0].status == "mismatch"
    write(db, planned, fixes)
    db.expire_all()
    assert json.loads(db.get(Statement, "FIX1").raw_json)["TA"] == "999"


def test_main_defaults_to_dry_run(db, monkeypatch, capsys) -> None:
    db.add(Statement(disclosure_no="FIX1", code="96960", disclosed_date=date(2021, 5, 14),
                     type_of_document=RAW["DocType"], raw_json=json.dumps(RAW)))
    db.commit()
    monkeypatch.setattr("tools.market.fix_statement_raw.default_raw_fixes",
                        lambda: _fixes(TA=("14000000", "14742000000")))
    monkeypatch.setattr("app.market.raw_fixes.default_raw_fixes",
                        lambda: _fixes(TA=("14000000", "14742000000")))
    monkeypatch.setattr("tools.market.fix_statement_raw.SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    assert main([]) == 0
    assert "written=0" in capsys.readouterr().out
    db.expire_all()
    assert json.loads(db.get(Statement, "FIX1").raw_json)["TA"] == "14000000"


class _JQ:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def fins_summary(self, date: str | None = None, **kwargs) -> list[dict]:
        return [dict(r) for r in self.rows]
