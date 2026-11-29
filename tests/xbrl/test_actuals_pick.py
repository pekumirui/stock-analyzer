from __future__ import annotations

import json
import os

import pytest

from app.config import XBRL_STANDARD_LABELS_PATH
from app.xbrl import three_statements as fst

from tests.xbrl.actuals_pick_cases import (FULL, FULL_ROWS, SMALL_ROWS, STANDARD_LABELS, Allow, Doc, mismatches,
                                           three_code)

FULL_RUN = os.environ.get("FORMAL_FULL") == "1"
MAX_LEN = {"three": 6 if FULL_RUN else 5, "row": 4, "gross": 5}
REGRESSION = {
    "three": Allow(),
    "row": Allow(partial_row=True, same_day=True),
    "gross": Allow(),
}
KNOWN_LIMITS = [
    ("three", "partial_xbrl"),
    ("three", "pdf_after_xbrl"),
    ("three", "big_partial_pdf"),
    ("three", "orphan_partial"),
    ("gross", "same_day"),
]


@pytest.mark.parametrize("view", list(REGRESSION))
def test_every_order_of_documents_gives_the_last_stated_value(view: str) -> None:
    assert mismatches(view, MAX_LEN[view], REGRESSION[view]) == []


@pytest.mark.parametrize("view,flag", KNOWN_LIMITS)
def test_known_limits_still_break_the_rule(view: str, flag: str) -> None:
    assert mismatches(view, 3, Allow(**{flag: True}), limit=1) != []


@pytest.mark.xfail(strict=True, reason="KAB-635: PDF の一部訂正が、標準ラベルで要素に寄せた行に当たらない")
def test_a_partial_pdf_correction_replaces_a_row_matched_by_the_standard_labels(monkeypatch) -> None:
    book = fst.standard_book(json.loads(XBRL_STANDARD_LABELS_PATH.read_text(encoding="utf-8")))
    monkeypatch.setattr(fst, "_standard_book", lambda: book)
    seq = [Doc("pdf", FULL, FULL_ROWS, "v1", 0), Doc("pdf", frozenset({"a"}), SMALL_ROWS, "v2", 0)]
    assert three_code(seq, STANDARD_LABELS) == three_code(seq)
