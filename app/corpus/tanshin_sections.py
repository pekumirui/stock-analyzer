from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

SECTIONS: dict[str, str] = {
    "results": "経営成績",
    "financial_position": "財政状態（キャッシュ・フローを含む）",
    "outlook": "業績予想（将来予測情報）",
    "dividend": "利益配分（配当の方針）",
    "notes": "財務諸表と注記",
    "other": "その他",
}
FIRST = "other"
QUALITATIVE = frozenset({"results", "financial_position", "outlook", "dividend"})

_RESULTS = (
    "経営成績等の概況", "当四半期決算に関する定性的情報", "当中間決算に関する定性的情報", "当中間期決算に関する定性的情報",
    "経営成績に関する説明", "当期の経営成績の概況", "当四半期の経営成績の概況", "当中間期の経営成績の概況",
    "当四半期連結累計期間の経営成績の概況", "当期の経営成績", "経営成績に関する分析", "経営成績の概況",
    "連結経営成績に関する説明", "経営成績", "連結経営成績に関する定性的情報", "経営成績の状況",
    "当四半期連結累計期間の経営成績等の概況", "当四半期累計期間の経営成績の概況", "業績の状況", "業績の概況",
    "当期の経営成績・財政状態の概況", "経営成績の分析", "連結経営成績の概況", "当連結会計年度の経営成績", "連結経営成績",
    "財政状態及び経営成績の状況", "業績全般の概況", "経営成績・財政状態に関する分析", "当中間連結会計期間の経営成績の概況",
    "経営成績に関する概況", "業績の概要", "経営成績・財政状態の概況", "当中間連結会計期間の経営成績等の概況",
    "当期の経営成績等の概況", "経営成績に関する定性的情報", "連結経営成績等の概況", "当期の概況", "当連結会計年度の概況",
    "全般の概況", "当中間期に関する定性的情報", "当中間期の経営成績に関する説明", "当社グループの経営成績", "経営成績のポイント",
    "定性的情報・財務諸表等", "当第3四半期連結累計期間の経営成績", "当四半期の経営成績等の概況", "経営成績等の概要",
    "当中間期の経営成績等の概況", "当連結会計年度の経営成績の概況", "当四半期の経営成績に関する説明",
    "当第1四半期連結累計期間の経営成績", "財政状態及び経営成績に関する説明", "当期の経営成績に関する概況",
    "当四半期決算の経営成績等の概況", "当四半期の連結業績等に関する定性的情報", "経営成績について", "経営成績及び財政状態",
    "経営成績等に関する説明", "当四半期連結累計期間の経営成績", "当四半期の経営成績", "業績等の状況", "経営成績の概況及び分析",
    "経営成績等の状況の概要", "当中間連結会計期間の経営成績", "業績等の概要", "当中間期の連結業績等に関する定性的情報",
    "経営成績に関する概要", "当期決算に関する定性的情報", "当中間連結会計期間に関する定性的情報",
)
_FINANCIAL_POSITION = (
    "財政状態に関する説明", "当期の財政状態の概況", "当期のキャッシュ・フローの概況", "キャッシュ・フローの状況",
    "資産、負債及び純資産の状況", "当四半期の財政状態の概況", "当中間期の財政状態の概況",
    "当四半期連結累計期間の財政状態の概況", "資産、負債及び資本の状況", "財政状態の分析", "財政状態に関する分析",
    "キャッシュ・フローに関する説明", "資産、負債、純資産の状況", "財政状態", "キャッシュ・フローの状況の分析",
    "連結財政状態に関する説明", "財政状態の状況", "資産・負債及び純資産の状況", "連結財政状態に関する定性的情報",
    "財政状態の概況", "資産、負債および純資産の状況", "キャッシュ・フローの概況", "当中間期のキャッシュ・フローの概況",
    "連結キャッシュ・フローの状況", "連結財政状態", "当四半期累計期間の財政状態の概況", "キャッシュ・フローの状況に関する分析",
    "キャッシュ・フローの分析", "当四半期のキャッシュ・フローの概況", "資産・負債・純資産の状況", "財政状態の変動状況",
    "当期のキャッシュ・フローの状況", "資産、負債および資本の状況", "キャッシュ・フローの状況に関する説明",
    "資産、負債、資本の状況", "キャッシュ・フローについて", "財政状態に関する概況", "当中間連結会計期間の財政状態の概況",
    "連結財政状態の概況", "資産、負債及び純資産の概況", "キャッシュフローの状況", "当期の財政状態及びキャッシュ・フローの概況",
    "当四半期の財政状態に関する説明", "財政状況", "資産、負債及び純資産の状況に関する分析",
    "資産、負債および純資産の状況の分析", "資産、負債及び純資産に関する分析", "資産、負債、純資産の状況に関する分析",
    "財政状態に関する定性的情報", "連結キャッシュ・フローの状況に関する定性的情報",
)
_OUTLOOK = (
    "連結業績予想などの将来予測情報に関する説明", "今後の見通し", "業績予想などの将来予測情報に関する説明", "次期の見通し",
    "連結業績予想に関する定性的情報", "連結業績予想等の将来予測情報に関する説明", "連結業績予想", "業績予想",
    "次期の業績見通し", "業績見通し", "連結業績予想に関する説明", "連結業績見通し", "連結業績の見通し", "連結業績予想について",
    "業績予想等の将来予測情報に関する説明", "連結業績予想などの将来予測情報に関する定性的情報", "業績予想に関する定性的情報",
)
_DIVIDEND = (
    "利益配分に関する基本方針及び当期・次期の配当", "利益配分に関する基本方針", "利益配分に関する基本方針および当期・次期の配当",
    "利益配分に関する基本方針及び当期の配当", "利益分配に関する基本方針及び当期・次期の配当", "当期・次期の配当",
)
_NOTES = (
    "四半期連結財務諸表及び主な注記", "連結財務諸表及び主な注記", "中間連結財務諸表及び主な注記", "四半期財務諸表及び主な注記",
    "要約四半期連結財務諸表及び主な注記", "財務諸表及び主な注記", "中間財務諸表及び主な注記", "個別財務諸表及び主な注記",
    "要約中間連結財務諸表及び主な注記", "四半期連結財務諸表および主な注記", "連結財務諸表および主な注記",
    "四半期連結財務諸表に関する注記事項", "連結財務諸表に関する注記事項", "中間連結財務諸表に関する注記事項",
    "四半期財務諸表に関する注記事項", "要約四半期連結財務諸表に関する注記事項", "財務諸表に関する注記事項",
    "中間財務諸表に関する注記事項", "要約中間連結財務諸表に関する注記事項", "個別財務諸表に関する注記事項",
    "要約四半期連結財務諸表に関する注記", "注記事項", "サマリー情報(注記事項)に関する事項",
)
_OTHER = (
    "会計基準の選択に関する基本的な考え方", "継続企業の前提に関する重要事象等", "企業集団の状況", "経営方針",
    "補足説明資料", "決算補足説明資料", "四半期決算説明資料", "四半期決算補足説明資料",
)
HEADINGS: dict[str, str] = {
    key: section
    for section, keys in (
        ("results", _RESULTS), ("financial_position", _FINANCIAL_POSITION), ("outlook", _OUTLOOK),
        ("dividend", _DIVIDEND), ("notes", _NOTES), ("other", _OTHER),
    )
    for key in keys
}
TOP_LEVEL_HEADINGS: dict[str, str] = {"その他": "other", "補足情報": "other", "参考": "other", "参考情報": "other"}
CONTENTS = frozenset({"添付資料の目次", "目次", "添付資料目次", "頁", "ページ"})
STATEMENTS = frozenset({
    "四半期連結貸借対照表", "四半期連結損益計算書及び四半期連結包括利益計算書", "四半期連結損益計算書", "四半期連結包括利益計算書",
    "四半期連結累計期間", "連結キャッシュ・フロー計算書", "連結損益計算書及び連結包括利益計算書", "連結貸借対照表",
    "連結株主資本等変動計算書", "連結損益計算書", "連結包括利益計算書", "四半期連結キャッシュ・フロー計算書", "中間連結貸借対照表",
    "中間連結損益計算書及び中間連結包括利益計算書", "第3四半期連結累計期間", "四半期貸借対照表", "四半期損益計算書",
    "中間連結キャッシュ・フロー計算書", "第1四半期連結累計期間", "第2四半期連結累計期間", "損益計算書", "貸借対照表",
    "株主資本等変動計算書", "中間連結損益計算書", "中間連結包括利益計算書", "資産の部", "負債の部", "要約四半期連結財政状態計算書",
    "純資産の部", "四半期累計期間", "要約四半期連結持分変動計算書", "要約四半期連結キャッシュ・フロー計算書", "キャッシュ・フロー計算書",
    "要約四半期連結損益計算書及び要約四半期連結包括利益計算書", "要約四半期連結包括利益計算書", "要約四半期連結損益計算書",
    "中間貸借対照表", "中間損益計算書", "四半期キャッシュ・フロー計算書", "連結財政状態計算書", "連結持分変動計算書",
    "第3四半期累計期間", "中間キャッシュ・フロー計算書", "第1四半期累計期間", "個別財務諸表", "四半期連結損益及び包括利益計算書",
    "要約中間連結財政状態計算書", "要約中間連結持分変動計算書", "第2四半期累計期間", "要約中間連結キャッシュ・フロー計算書",
    "要約中間連結損益計算書及び要約中間連結包括利益計算書", "要約中間連結包括利益計算書", "中間連結株主資本等変動計算書",
    "要約中間連結損益計算書", "連結損益及び包括利益計算書", "中間連結会計期間", "中間株主資本等変動計算書", "四半期連結会計期間",
    "中間財務諸表", "中間連結損益及び包括利益計算書", "要約四半期連結財務諸表", "四半期連結財務諸表", "第3四半期連結会計期間",
    "連結財務諸表", "要約四半期連結純損益計算書", "四半期連結損益計算書及び四半期連結包括利益計算書四半期連結損益計算書",
    "第2四半期連結会計期間", "資本の部", "要約連結貸借対照表", "四半期連結損益計算書および四半期連結包括利益計算書", "中間会計期間",
    "要約四半期連結純損益計算書及び要約四半期連結包括利益計算書", "当連結会計年度", "前連結会計年度", "負債及び純資産の部", "財務諸表",
    "要約四半期連結損益計算書及び要約四半期連結包括利益計算書要約四半期連結損益計算書", "連結純損益計算書", "要約連結損益計算書",
    "(参考)四半期個別財務諸表", "四半期財務諸表", "要約中間連結財務諸表", "負債及び資本の部", "中間連結財務諸表",
    "要約四半期連結損益計算書および要約四半期連結包括利益計算書", "連結損益計算書および連結包括利益計算書", "投資主資本等変動計算書",
    "四半期個別損益計算書", "四半期個別貸借対照表",
})
NOTE_HEADINGS = frozenset({
    "継続企業の前提に関する注記", "株主資本の金額に著しい変動があった場合の注記", "セグメント情報", "セグメント情報等", "重要な後発事象",
    "会計方針の変更", "セグメント情報等の注記", "1株当たり情報", "追加情報", "四半期連結財務諸表の作成に特有の会計処理の適用",
    "時価の算定に関する会計基準等の適用", "収益認識に関する会計基準等の適用", "税金費用の計算", "報告セグメントの変更等に関する事項",
    "四半期連結キャッシュ・フロー計算書に関する注記", "キャッシュ・フロー計算書に関する注記", "収益認識関係",
    "「法人税、住民税及び事業税等に関する会計基準」等の適用", "会計方針の変更に関する注記", "時価の算定に関する会計基準の適用指針の適用",
    "表示方法の変更", "企業結合等関係", "重要な後発事象の注記", "会計上の見積りの変更", "連結損益計算書関係",
    "連結の範囲又は持分法適用の範囲の変更", "四半期連結財務諸表の作成に特有の会計処理に関する注記", "持分法の適用に関する事項",
    "1株当たり情報の注記", "四半期財務諸表の作成に特有の会計処理の適用", "中間連結財務諸表の作成に特有の会計処理の適用",
    "連結キャッシュ・フロー計算書関係", "連結貸借対照表関係", "四半期キャッシュ・フロー計算書に関する注記", "連結の範囲の重要な変更",
    "連結株主資本等変動計算書関係",
})

_MARK = re.compile(r"^[○◯〇●◎■□◆◇▼▽▶►・※]+")
_NUMBER = re.compile(
    r"^(?:[(（]?\s*(?:\d{1,2}|[一二三四五六七八九十]{1,3}|[a-zA-Zア-ン])\s*[)）]"
    r"|\d{1,2}(?:[-‐－―.．]\d{1,2})*\s*[.．、:：]?|[一二三四五六七八九十]{1,3}[.．、]|第\d+)"
)
_BRACKET = re.compile(r"^[【〔\[<＜《(（](.*)[】〕\]>＞》)）]$")
_TOC = re.compile(r"[.・･·⋯]{3,}(?:[Pp]\.?)?[\d\-－―‐−—~]*$")
_TOP_LEVEL = re.compile(r"^[○◯〇●◎■□◆◇]?(\d{1,2})[.．]")
UNIT = re.compile(r"^[(（]\s*単位\s*[:：]?[^)）]*[)）]$")
PROSE = "。"


class Drop(StrEnum):
    CONTENTS = "contents"
    UNIT = "unit"
    EMPTY_HEADING = "empty_heading"
    EMPTY_STATEMENT = "empty_statement"


@dataclass(frozen=True)
class Line:
    text: str
    section: str | None
    drop: Drop | None = None


def _compact(line: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", line))


def heading_key(line: str) -> str:
    key = _MARK.sub("", _TOC.sub("", _compact(line)))
    number = _NUMBER.match(key)
    if number and number.end() < len(key):
        key = key[number.end():]
    bracket = _BRACKET.match(key)
    return bracket.group(1) if bracket else key


def _heading(line: str, key: str) -> str | None:
    if key in HEADINGS:
        return HEADINGS[key]
    if key in TOP_LEVEL_HEADINGS and _TOP_LEVEL.match(_compact(line)):
        return TOP_LEVEL_HEADINGS[key]
    return None


def _drop(compact: str, key: str) -> Drop | None:
    if _TOC.search(compact) or key in CONTENTS:
        return Drop.CONTENTS
    if UNIT.match(compact):
        return Drop.UNIT
    return None


def _contents_entries(raws: list[str], keys: list[str], drops: list[Drop | None]) -> None:
    for c in [i for i, key in enumerate(keys) if key in CONTENTS]:
        first = None
        for j in range(c + 1, len(raws)):
            if drops[j]:
                continue
            if PROSE in raws[j]:
                break
            top = _TOP_LEVEL.match(_compact(raws[j]))
            if top and first is not None and int(top.group(1)) <= first:
                for k in range(c + 1, j):
                    drops[k] = drops[k] or Drop.CONTENTS
                break
            if top and first is None:
                first = int(top.group(1))


def lines(text: str) -> list[Line]:
    raws = text.split("\n")
    keys = [heading_key(raw) for raw in raws]
    drops = [_drop(_compact(raw), key) for raw, key in zip(raws, keys)]
    _contents_entries(raws, keys, drops)
    headings = [None if drop else _heading(raw, key) for raw, key, drop in zip(raws, keys, drops)]
    out: list[Line] = []
    section = FIRST
    entered_notes = False
    block: list[str] = []

    def close() -> None:
        empty = not any(PROSE in ln for ln in block)
        out.extend(Line(ln, None, Drop.EMPTY_STATEMENT) if empty else Line(ln, section) for ln in block)
        block.clear()

    for i, raw in enumerate(raws):
        if drops[i]:
            out.append(Line(raw, None, drops[i]))
            continue
        heading = headings[i]
        if heading in QUALITATIVE and entered_notes:
            heading = None
        if heading is not None:
            following = next((headings[j] for j in range(i + 1, len(raws)) if not drops[j]), None)
            if following in QUALITATIVE and (entered_notes or heading == "notes"):
                following = None
            if following is not None and following != heading:
                close()
                out.append(Line(raw, None, Drop.EMPTY_HEADING))
                continue
        if heading is not None or keys[i] in STATEMENTS or keys[i] in NOTE_HEADINGS:
            close()
        if heading is not None:
            section = heading
            entered_notes = entered_notes or heading == "notes"
        if keys[i] in STATEMENTS or block:
            block.append(raw)
        else:
            out.append(Line(raw, section))
    close()
    return out


def split(text: str) -> dict[str, str]:
    parts: dict[str, list[str]] = {}
    for line in lines(text):
        if line.section is not None:
            parts.setdefault(line.section, []).append(line.text)
    return {name: "\n".join(body) for name, body in parts.items()}
