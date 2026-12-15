from __future__ import annotations

import json
from datetime import date, datetime
from itertools import product
from types import SimpleNamespace

from app.db import SessionLocal
from app.market.forecast_range import parse_raw
from app.market.forecasts import num
from app.market.ingest import _statement_row, upsert_statements
from app.models import Statement
from app.xbrl.statements import merge_into, statement_row
from tools.market.restore_statement_meta import main as restore_meta

JQUANTS, XBRL = "J", "X"
MAX_LEN = 4
CODE = "72030"
FY_START, H1_END, FY_END = date(2026, 4, 1), date(2026, 9, 30), date(2027, 3, 31)
WRONG_PERIOD_END = date(2025, 8, 31)

XBRL_META = {
    "code": CODE, "disclosed_date": date(2026, 11, 5), "disclosed_time": "13:55:00",
    "type_of_period": "2Q", "type_of_document": "2QFinancialStatements_Consolidated_IFRS",
    "period_start": FY_START, "period_end": H1_END, "fiscal_year_start": FY_START, "fiscal_year_end": FY_END,
    "is_revision": False,
}
JQUANTS_DOCS = {
    "financial": ("3Q", "3QFinancialStatements_Consolidated_Foreign", False),
    "revision": ("FY", "EarnForecastRevision", True),
}
JQUANTS_PERIODS = {
    "period_start": date(2025, 3, 1), "period_end": WRONG_PERIOD_END,
    "fiscal_year_start": date(2025, 3, 1), "fiscal_year_end": date(2026, 2, 28),
}
FIXED_PERIODS = {
    "period_start": date(2026, 3, 1), "period_end": date(2026, 8, 31),
    "fiscal_year_start": date(2026, 3, 1), "fiscal_year_end": date(2027, 2, 28),
}
NUMBERS = {
    "net_sales": (100.0, 200.0),
    "operating_profit": (10.0, 20.0),
    "ordinary_profit": (9.0, None),
    "profit": (None, 15.0),
    "eps": (1.5, None),
    "fy_net_sales": (400.0, 800.0),
    "fy_operating_profit": (None, 40.0),
    "fy_eps": (3.0, None),
    "f2_net_sales": (None, None),
}
XBRL_RANGES = {"FOP": [30.0, 50.0]}


def _jquants_raw(no: str, doc: str) -> dict:
    period, doc_type, _ = JQUANTS_DOCS[doc]
    return {
        "DiscNo": no, "Code": CODE, "DiscDate": "2026-11-06", "DiscTime": "15:30:00",
        "CurPerType": period, "DocType": doc_type,
        "CurPerSt": "2025-03-01", "CurPerEn": WRONG_PERIOD_END.isoformat(),
        "CurFYSt": "2025-03-01", "CurFYEn": "2026-02-28",
        "Sales": "100", "OP": "10", "OdP": "9", "NP": "", "EPS": "1.5",
        "FSales": "400", "FOP": "", "FEPS": "3",
    }


def _fact(code, kind, target, start, end, value, side="point"):
    return SimpleNamespace(code=code, value_kind=kind, target_period=target, period_start=start,
                           period_end=end, is_consolidated=1, value=value, range_side=side)


def _xbrl_row(no: str) -> dict:
    filing = SimpleNamespace(doc_id="0812" + no, disclosure_no=no, code=CODE, doc_type="quarterly", period_type="Q2",
                             fiscal_year_end=H1_END, submitted_at=datetime(2026, 11, 5, 13, 55),
                             title="決算短信〔IFRS〕（連結）", accounting_standard="IFRS")
    facts = [
        _fact("net_sales", "actual", "Q2", FY_START, H1_END, 200.0),
        _fact("operating_income", "actual", "Q2", FY_START, H1_END, 20.0),
        _fact("net_income", "actual", "Q2", FY_START, H1_END, 15.0),
        _fact("net_sales", "forecast", "FY", FY_START, FY_END, 800.0),
        _fact("operating_income", "forecast", "FY", FY_START, FY_END, 30.0, "lower"),
        _fact("operating_income", "forecast", "FY", FY_START, FY_END, 50.0, "upper"),
    ]
    return statement_row(filing, facts)


def _expected(seq: tuple[str, ...], doc: str, fixed: bool) -> dict:
    seen_j, seen_x = JQUANTS in seq, XBRL in seq
    if seen_j:
        period, doc_type, revision = JQUANTS_DOCS[doc]
        meta = {"code": CODE, "disclosed_date": date(2026, 11, 6), "disclosed_time": "15:30:00",
                "type_of_period": period, "type_of_document": doc_type, "is_revision": revision,
                **(FIXED_PERIODS if fixed else JQUANTS_PERIODS)}
    else:
        meta = dict(XBRL_META)
    numbers = {col: x if seen_x and x is not None else (j if seen_j else None) for col, (j, x) in NUMBERS.items()}
    return {**meta, **numbers, "source": "xbrl" if seen_x else "jquants", "raw_is_jquants": seen_j,
            "forecast_ranges": XBRL_RANGES if seen_x else None, "raw_FOP": 40.0 if seen_x else None}


def _cases():
    for n in range(1, MAX_LEN + 1):
        for seq in product((JQUANTS, XBRL), repeat=n):
            for doc in JQUANTS_DOCS:
                for fixed in (False, True):
                    yield seq, doc, fixed


def _run(db, no: str, seq: tuple[str, ...], doc: str, fixed: bool) -> dict:
    fixes = {no: WRONG_PERIOD_END} if fixed else {}
    for step in seq:
        if step == JQUANTS:
            upsert_statements(db, [_statement_row(_jquants_raw(no, doc), fixes)])
        else:
            merge_into(db, _xbrl_row(no))
            db.commit()
    db.expire_all()
    s = db.get(Statement, no)
    got = {col: getattr(s, col) for col in (*XBRL_META, *NUMBERS, "source")}
    got["raw_is_jquants"] = json.loads(s.raw_json) == _jquants_raw(no, doc)
    got["forecast_ranges"] = s.forecast_ranges
    got["raw_FOP"] = num(parse_raw(s), "FOP")
    return got


def test_every_order_of_jquants_and_xbrl_ends_in_the_same_row() -> None:
    db = SessionLocal()
    try:
        wrong = []
        for i, (seq, doc, fixed) in enumerate(_cases()):
            no = f"2026110500{i:04d}"
            got, want = _run(db, no, seq, doc, fixed), _expected(seq, doc, fixed)
            if got != want:
                wrong.append(("".join(seq), doc, fixed, {k: (got[k], want[k]) for k in want if got[k] != want[k]}))
        assert wrong == [], f"{len(wrong)} wrong, first: {wrong[:3]}"
    finally:
        db.close()


def test_restore_tool_puts_jquants_meta_back_on_rows_xbrl_overwrote(capsys) -> None:
    db = SessionLocal()
    try:
        db.query(Statement).delete()
        stale, only_xbrl = "20261105019001", "20261105019002"
        db.add(Statement(**{**_xbrl_row(stale), "raw_json": json.dumps(_jquants_raw(stale, "revision"))}, source="xbrl"))
        db.add(Statement(**_xbrl_row(only_xbrl), source="xbrl"))
        db.commit()

        assert restore_meta([]) == 0
        db.expire_all()
        assert {c: getattr(db.get(Statement, stale), c) for c in XBRL_META} == XBRL_META
        assert "statement_meta changed=1 written=0" in capsys.readouterr().out

        assert restore_meta(["--write"]) == 0
        db.expire_all()
        want = _expected((JQUANTS,), "revision", False)
        assert {c: getattr(db.get(Statement, stale), c) for c in XBRL_META} == {c: want[c] for c in XBRL_META}
        assert {c: getattr(db.get(Statement, only_xbrl), c) for c in XBRL_META} == XBRL_META
        assert restore_meta([]) == 0
        assert "statement_meta changed=0 written=0" in capsys.readouterr().out.splitlines()[-1]
    finally:
        db.close()
