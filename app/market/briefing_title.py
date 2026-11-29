from __future__ import annotations

import re
import unicodedata

_WS = re.compile(r"\s+")
_CORRECTION = ("訂正", "誤記")
_NOTICE = ("お知らせ", "開催", "中止", "延期", "公開について", "掲載について")
_EARNINGS = ("決算", "四半期", "中間", "通期", "業績")
_KINDS = (
    "説明資料",
    "説明会資料",
    "補足資料",
    "プレゼンテーション資料",
    "プレゼン資料",
)
_QA = ("質疑",)
_SCRIPT = ("ノーツ付", "ノート付", "スクリプト付", "台本付")
_ENGLISH = ("英文", "英語")
_EN_ENGLISH = re.compile(r"(?<![a-z])english(?![a-z])", re.I)
_EN_NOTICE = re.compile(
    r"\b(notice|correction|postponement|cancellation|canceled|cancelled)\b",
    re.I,
)
_EN_KIND = re.compile(
    r"presentation|briefing materials|supplementary materials|supplemental materials",
    re.I,
)
_EN_EARNINGS = re.compile(r"earning|financial results|results briefing", re.I)
_EN_QA = re.compile(
    r"(?<![a-z0-9])(?:q\s*&\s*a|questions and answers)(?![a-z0-9])",
    re.I,
)


def spaced_title(title: str | None) -> str:
    return _WS.sub(" ", unicodedata.normalize("NFKC", title or "")).strip()


def compact_title(title: str | None) -> str:
    return _WS.sub("", spaced_title(title))


def title_decision(title: str | None) -> str:
    text = compact_title(title)
    if not text:
        return "other"
    if any(word in text for word in _CORRECTION):
        return "correction"
    if any(word in text for word in _NOTICE):
        return "notice"
    folded = spaced_title(title).casefold()
    if _EN_NOTICE.search(folded):
        if "correct" in folded:
            return "correction"
        return "notice"
    earnings = any(hint in text for hint in _EARNINGS) or _EN_EARNINGS.search(folded)
    if any(kind in text for kind in _KINDS) and any(hint in text for hint in _EARNINGS):
        return "accept"
    if _EN_KIND.search(folded) and _EN_EARNINGS.search(folded):
        return "accept"
    if earnings and (any(word in text for word in _QA) or _EN_QA.search(folded)):
        return "accept"
    return "other"


def is_material_title(title: str | None) -> bool:
    return title_decision(title) == "accept"


def is_script_title(title: str | None) -> bool:
    text = compact_title(title)
    return any(word in text for word in _SCRIPT)


def is_english_version(title: str | None) -> bool:
    text = compact_title(title)
    return any(word in text for word in _ENGLISH) or bool(_EN_ENGLISH.search(spaced_title(title)))
