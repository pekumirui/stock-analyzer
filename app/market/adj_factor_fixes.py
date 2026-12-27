import json
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from ..config import ADJ_FACTOR_FIXES_PATH


@dataclass(frozen=True)
class AdjFactorFix:
    recorded: float
    correct: float
    evidence: str


def load_adj_factor_fixes(path: Path | None = None) -> dict[tuple[str, date], AdjFactorFix]:
    src = ADJ_FACTOR_FIXES_PATH if path is None else path
    raw = json.loads(src.read_text(encoding="utf-8"))
    out: dict[tuple[str, date], AdjFactorFix] = {}
    for item in raw.get("fixes") or []:
        code = str(item["code"]).strip()
        day = date.fromisoformat(item["date"])
        key = (code, day)
        if key in out:
            raise ValueError(f"duplicate adj_factor fix: {code} {day.isoformat()}")
        recorded = float(item["recorded"])
        correct = float(item["correct"])
        evidence = str(item.get("evidence") or "").strip()
        if recorded <= 0 or correct <= 0 or recorded == correct or not evidence:
            raise ValueError(f"bad adj_factor fix: {code} {day.isoformat()}")
        out[key] = AdjFactorFix(recorded, correct, evidence)
    return out


@lru_cache(maxsize=1)
def default_adj_factor_fixes() -> dict[tuple[str, date], AdjFactorFix]:
    return load_adj_factor_fixes()


def apply_adj_factor_fix(
    code: str,
    day: date,
    factor: float,
    *,
    fixes: dict[tuple[str, date], AdjFactorFix] | None = None,
) -> float:
    fix = (default_adj_factor_fixes() if fixes is None else fixes).get((code, day))
    if fix is None:
        return factor
    if factor != fix.recorded:
        print(
            f"WARNING jquants prices adj-factor-mismatch code={code} date={day.isoformat()} "
            f"recorded={fix.recorded:.16g} got={factor:.16g}",
            flush=True,
        )
        return factor
    return fix.correct
