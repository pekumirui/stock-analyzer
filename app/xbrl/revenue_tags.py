from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from app.config import XBRL_REVENUE_TAG_FIXES_PATH

INCOME_OF_REVENUE = {"OperatingRevenues": "OperatingIncome", "OperatingRevenuesIFRS": "OperatingIncomeIFRS"}


@dataclass(frozen=True)
class RevenueTagFix:
    element: str
    values: frozenset[Decimal]


def load_revenue_tag_fixes(path: Path | None = None) -> dict[str, RevenueTagFix]:
    src = XBRL_REVENUE_TAG_FIXES_PATH if path is None else path
    out: dict[str, RevenueTagFix] = {}
    for item in json.loads(src.read_text(encoding="utf-8"))["fixes"]:
        no = str(item["disclosure_no"])
        if no in out:
            raise ValueError(f"duplicate disclosure_no in revenue tag fixes: {no}")
        if item["element"] not in INCOME_OF_REVENUE:
            raise ValueError(f"unknown element in revenue tag fixes: {no} {item['element']}")
        out[no] = RevenueTagFix(item["element"], frozenset(Decimal(v) for v in item["values"]))
    return out


@lru_cache(maxsize=1)
def revenue_tag_fixes() -> dict[str, RevenueTagFix]:
    return load_revenue_tag_fixes()
