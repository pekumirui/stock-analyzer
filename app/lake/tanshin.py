from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd
from sqlalchemy.engine import Engine

from app import corpus, lake
from app.corpus import Entry, Source
from app.corpus import tanshin as corpus_tanshin
from app.lake.decisions import MODEL, Question, Score, question_set

SOURCE = "tanshin_decisions"
PREAMBLE = "入力は日本の上場会社の決算短信の添付資料（経営成績の概況、今後の見通しなど。表は除いてある）。"
QUESTIONS = (
    Question(
        "outlook",
        PREAMBLE + "会社が示す今後の業績の見通しは、弱気から強気のどこにあたるか。過去の実績ではなく、先行きについての記述で判断する。",
        (
            "とても弱気: 大きな減収・減益、下方修正、事業環境の急な悪化を見込んでいる",
            "弱気: 減収・減益や環境の悪化を見込み、慎重な見方が中心",
            "中立: 横ばいを見込む、強気と弱気の材料が釣り合う、または先行きにほとんど触れていない",
            "強気: 増収・増益や環境の改善を見込み、前向きな見方が中心",
            "とても強気: 大きな成長、上方修正、需要の力強い拡大を見込んでいる",
        ),
    ),
    Question(
        "pass_through",
        PREAMBLE + "原材料費・人件費・物流費などのコストの上昇を、販売価格に転嫁できているか。会社の記述で判断する。",
        (
            "できていない: 値上げが通らず、コストの上昇で利益が大きく削られている",
            "あまりできていない: 値上げを進めているが、コストの上昇に追いつかず利益が減っている",
            "判断できない: 価格転嫁にもコストの上昇にも触れていない",
            "おおむねできている: 値上げや価格改定でコストの上昇をほぼ吸収している",
            "できている: 価格転嫁が進み、利益率の維持・改善につながっている",
        ),
    ),
    Question(
        "cost_burden",
        PREAMBLE + "原材料・エネルギー・物流・人件費の上昇や人手不足は、この会社の業績にどれほど重くのしかかっているか。会社の記述で判断する。",
        (
            "無い: コストの上昇や人手不足に触れていない、または影響は無いと書いている",
            "軽い: 触れているが、影響は小さい、または和らいでいる",
            "中くらい: 利益を押し下げる要因の一つに挙げている",
            "重い: 利益を押し下げる主な要因に挙げている",
            "とても重い: 大幅な減益や事業の制約（受注を断る、営業時間を縮める など）につながっている",
        ),
    ),
)
QUESTION_SET = question_set(QUESTIONS)
QUESTION_CHARS = sum(len(q.instructions) + sum(map(len, q.criteria)) for q in QUESTIONS)


def pending(engine: Engine, done: set[str], *, since: date | None, limit: int) -> list[Entry]:
    out = [e for e in corpus.latest(engine, Source.TDNET, corpus_tanshin.SECTION, since=since) if e.doc_id not in done]
    return out[:limit] if limit else out


def scored_keys(now: datetime, root: Path | None = None) -> set[str]:
    done = lake.read(SOURCE, now, root=root)
    mine = done[(done["model"] == MODEL) & (done["question_set"] == QUESTION_SET)]
    return set(mine["key"])


def rows(doc: Entry, scores: dict[str, Score], scored_at: datetime) -> list[dict]:
    return [
        {
            "code": doc.code,
            "key": doc.doc_id,
            "available_at": pd.Timestamp(doc.available_at),
            "scored_at": pd.Timestamp(scored_at),
            "model": MODEL,
            "question_set": QUESTION_SET,
            "question": q.key,
            "value": scores[q.key].value,
            "confidence": scores[q.key].confidence,
            "probabilities": list(scores[q.key].probabilities),
            "input_sha256": doc.sha256,
        }
        for q in QUESTIONS
    ]
