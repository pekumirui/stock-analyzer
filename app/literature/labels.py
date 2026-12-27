from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from app.literature import jstage
from app.literature.db import State, TextSource
from app.literature.store import Work, WorkDetail


@dataclass(frozen=True)
class TagKind:
    name: str
    values: Mapping[str, str]


TAGS: Mapping[str, TagKind] = {
    "target": TagKind("対象", {
        "stock_return": "個別株のリターン",
        "market_index": "指数・市場全体",
        "earnings": "業績・決算",
        "volatility": "ボラティリティ・リスク",
        "portfolio": "ポートフォリオ",
        "execution": "執行・取引費用",
        "other": "その他の対象",
    }),
    "material": TagKind("材料", {
        "price": "株価・出来高",
        "fundamentals": "財務・企業の特徴",
        "text": "ニュース・開示の文章",
        "orderflow": "板・売買・保有",
        "alternative": "代替データ",
        "mixed": "複数のデータ",
        "none": "データなし（理論）",
    }),
    "method": TagKind("手法", {
        "llm": "LLM",
        "ml": "機械学習",
        "stat": "回帰・ソート・計量",
        "theory": "理論",
        "survey": "サーベイ",
        "other": "その他の手法",
    }),
    "country": TagKind("国", {
        "us": "米国",
        "japan": "日本",
        "china": "中国",
        "other": "その他の国",
        "global": "複数の国",
        "unknown": "国の記載なし",
    }),
}

MARKS: Mapping[str, str] = {
    "borderline": "微妙",
    "title_only": "題名だけで判定",
    "no_text": "本文なし",
    "needs_review": "要確認",
    "withdrawn": "取り下げ",
}

WITHOUT_TEXT: Mapping[State, str] = {
    State.FOUND: "関係があるかの判定を待っている。",
    State.REJECTED: "市場予想との関係が薄いと判定したので、本文を取っていない。",
    State.BORDERLINE: "市場予想との関係がはっきりしない（微妙）ので、本文を取っていない。",
    State.WANTED: "本文の取得を待っている。",
    State.HAS_PDF: "PDF はある。本文への変換を待っている。",
    State.NO_TEXT: "自動で取れる本文が無い。",
    State.READY: "本文が無い。",
}
AWAITS_JSTAGE = "J-STAGE から PDF を取る順番を待っている。"
ASKS_FOR_PDF = frozenset({State.BORDERLINE, State.NO_TEXT})
FROM_PDF = "本文は AI が PDF から起こした。式と数字は PDF で確かめる。"
NEEDS_REVIEW = "PDF と照らして、合わない数字か抜けがありそうなので、要確認。"

AWAITS_FIGURES = "図 {} 枚は、これから取る。それまでは説明文だけを出す。"


def tag_name(kind: str, value: str) -> str:
    known = TAGS.get(kind)
    return known.values.get(value, value) if known else value


def marks(work: Work) -> tuple[str, ...]:
    found = {
        "borderline": work.state is State.BORDERLINE,
        "title_only": work.state is not State.BORDERLINE and not work.abstract and work.text_source is None,
        "no_text": work.text_source is None,
        "needs_review": work.needs_review,
        "withdrawn": work.withdrawn,
    }
    return tuple(key for key in MARKS if found[key])


def text_note(detail: WorkDetail) -> str:
    work = detail.work
    if work.text_source is None:
        return AWAITS_JSTAGE if jstage.will_ask(work) else WITHOUT_TEXT[work.state]
    notes = [(work.text_source is TextSource.PDF_AI, FROM_PDF), (work.needs_review, NEEDS_REVIEW),
             (bool(detail.awaited_figures), AWAITS_FIGURES.format(detail.awaited_figures))]
    return "".join(note for says, note in notes if says)
