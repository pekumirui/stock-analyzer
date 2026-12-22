from __future__ import annotations

import re

from jobs.monthly.html_issuers._branded import parse_branded

_PREFIXES: tuple[tuple[str, str], ...] = (
    ("海外事業", "海外"),
    ("宅食事業", "宅食"),
)
_RESET_MARKS: tuple[str, ...] = ("国内外食",)
_OTHER_ISSUER_HEAD_RE = re.compile(
    r"ロイヤルホスト|てんや|ほっかほっか亭|店舗流通ネット|グループ合計|ドラッグストア事業"
)


def _has_other_issuer_heading(html: str) -> bool:
    return bool(_OTHER_ISSUER_HEAD_RE.search(html or ""))


def parse(html: str, *, as_of: str | None = None, fy_end_month: int | None = None) -> dict:
    if _has_other_issuer_heading(html):
        raise ValueError("7522 page does not match declaration")
    return parse_branded(html, "7522", _PREFIXES, _RESET_MARKS, as_of=as_of, fy_end_month=fy_end_month)
