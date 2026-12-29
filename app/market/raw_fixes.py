from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from sqlalchemy import Float, cast, func, or_
from sqlalchemy.orm import Session

from ..config import STATEMENT_RAW_FIXES_PATH
from ..models import Statement
from ..xbrl.statements import is_xbrl_raw

RAW_FIELDS = ("TA", "CashEq", "CFO", "CFI", "CFF")


@dataclass(frozen=True)
class FieldFix:
    recorded: str
    correct: str


@dataclass(frozen=True)
class RawCandidate:
    rule: str
    disclosure_no: str
    code: str
    ta: str
    eq: str
    cash: str

    def line(self) -> str:
        return (
            f"WARNING jquants statements raw-candidate rule={self.rule} code={self.code} "
            f"disclosure_no={self.disclosure_no} TA={self.ta} Eq={self.eq} CashEq={self.cash}"
        )


def load_raw_fixes(path: Path | None = None) -> dict[str, dict[str, FieldFix]]:
    src = STATEMENT_RAW_FIXES_PATH if path is None else path
    raw = json.loads(src.read_text(encoding="utf-8"))
    out: dict[str, dict[str, FieldFix]] = {}
    for item in raw.get("fixes") or []:
        no = str(item["disclosure_no"]).strip()
        if no in out:
            raise ValueError(f"duplicate disclosure_no in raw fixes: {no}")
        fields = item.get("fields") or {}
        if not fields:
            raise ValueError(f"empty fields in raw fixes: {no}")
        unknown = set(fields) - set(RAW_FIELDS)
        if unknown:
            raise ValueError(f"bad fields in raw fixes: {no} {sorted(unknown)}")
        parsed: dict[str, FieldFix] = {}
        for name, pair in fields.items():
            recorded, correct = str(pair["recorded"]), str(pair["correct"])
            if recorded == correct:
                raise ValueError(f"raw fix recorded equals correct: {no} {name}")
            parsed[name] = FieldFix(recorded, correct)
        out[no] = parsed
    return out


@lru_cache(maxsize=1)
def default_raw_fixes() -> dict[str, dict[str, FieldFix]]:
    return load_raw_fixes()


def apply_raw_fix(row: dict, fixes: dict[str, dict[str, FieldFix]] | None = None) -> dict:
    table = default_raw_fixes() if fixes is None else fixes
    found = table.get(row["disclosure_no"])
    if not found or not row.get("raw_json") or is_xbrl_raw(row["raw_json"]):
        return row
    raw = json.loads(row["raw_json"])
    changed = False
    for field, fix in found.items():
        got = "" if raw.get(field) is None else str(raw.get(field))
        if got == fix.correct:
            continue
        if got != fix.recorded:
            print(
                f"WARNING jquants statements raw-fix-mismatch disclosure_no={row['disclosure_no']} "
                f"code={row['code']} field={field} recorded={fix.recorded} jquants={got or '-'}",
                flush=True,
            )
            continue
        raw[field] = fix.correct
        changed = True
    if not changed:
        return row
    return {**row, "raw_json": json.dumps(raw, ensure_ascii=False)}


def _num(raw: dict, key: str) -> float | None:
    value = raw.get(key)
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _shown(raw: dict, key: str) -> str:
    value = raw.get(key)
    return "-" if value in (None, "") else str(value)


def anomaly_rules(raw: dict) -> tuple[str, ...]:
    ta, eq, cash = _num(raw, "TA"), _num(raw, "Eq"), _num(raw, "CashEq")
    rules: list[str] = []
    if cash is not None and cash < 0:
        rules.append("cash-neg")
    if ta is not None and ta > 0 and cash is not None and cash > ta:
        rules.append("cash-gt-ta")
    if ta is not None and ta > 0 and eq is not None and eq > ta:
        rules.append("eq-gt-ta")
    return tuple(rules)


def candidate_from_raw(disclosure_no: str, code: str, raw: dict) -> list[RawCandidate]:
    return [
        RawCandidate(rule, disclosure_no, code, _shown(raw, "TA"), _shown(raw, "Eq"), _shown(raw, "CashEq"))
        for rule in anomaly_rules(raw)
    ]


def raw_candidates_from_rows(rows: list[dict]) -> list[RawCandidate]:
    out: list[RawCandidate] = []
    for row in rows:
        if not row.get("raw_json"):
            continue
        try:
            raw = json.loads(row["raw_json"])
        except (TypeError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        out.extend(candidate_from_raw(row["disclosure_no"], row["code"], raw))
    return out


def open_raw_candidates(db: Session) -> list[RawCandidate]:
    S = Statement
    ta = cast(func.json_extract(S.raw_json, "$.TA"), Float)
    eq = cast(func.json_extract(S.raw_json, "$.Eq"), Float)
    cash = cast(func.json_extract(S.raw_json, "$.CashEq"), Float)
    rows = (
        db.query(S.disclosure_no, S.code, S.raw_json)
        .filter(
            S.type_of_document.contains("FinancialStatements"),
            S.raw_json.is_not(None),
            or_(cash < 0, cash > ta, eq > ta),
        )
        .order_by(S.disclosed_date, S.disclosure_no)
        .all()
    )
    packed = [
        {"disclosure_no": no, "code": code, "raw_json": raw_json}
        for no, code, raw_json in rows
        if not is_xbrl_raw(raw_json)
    ]
    return raw_candidates_from_rows(packed)


def warn_raw_candidates(
    db: Session, rows: list[dict], *, fixes: dict[str, dict[str, FieldFix]] | None = None,
) -> int:
    listed = default_raw_fixes() if fixes is None else fixes
    found = [c for c in raw_candidates_from_rows(rows) if c.disclosure_no not in listed]
    seen = {(c.disclosure_no, c.rule) for c in found}
    found += [
        c for c in open_raw_candidates(db)
        if (c.disclosure_no, c.rule) not in seen and c.disclosure_no not in listed
    ]
    for c in found:
        print(c.line(), flush=True)
    return len(found)
