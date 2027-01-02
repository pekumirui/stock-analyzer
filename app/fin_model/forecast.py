"""四半期単独の予想値を、既存の計算・表示用の行に展開する。"""
from typing import Any

from .document import MAX_QUARTERS, PL_ANCHOR_ORDER, REQUIRED_ANCHORS
from .plan import _slot

LABELS = dict(zip(PL_ANCHOR_ORDER, ("売上高", "売上総利益", "販管費", "営業利益", "純利益", "EPS"), strict=True))


def next_quarter(q: str) -> str:
    year, index = divmod(_slot(q) + 1, 4)
    return f"{year:04d}-{index + 1}Q"


def forecast_doc(meta: dict, history: dict, forecast: Any) -> dict:
    if not history:
        raise ValueError("基準になる四半期実績がありません")
    if not isinstance(forecast, dict) or not forecast or len(forecast) >= MAX_QUARTERS:
        raise ValueError("forecast は四半期 ID をキーにした 1〜31 期の予想です")
    through = max(history)
    first = expected = next_quarter(through)
    keys = None
    for q, values in sorted(forecast.items()):
        if q != expected:
            raise ValueError(f"予想は {expected} から連続して入力してください")
        if not isinstance(values, dict) or not set(REQUIRED_ANCHORS) <= values.keys() <= LABELS.keys():
            raise ValueError(f"{q} は {', '.join(REQUIRED_ANCHORS)} が必須、gross_profit と sga は任意です")
        if keys is not None and keys != values.keys():
            raise ValueError("予想の項目は全期でそろえてください")
        keys = values.keys()
        expected = next_quarter(q)
    end = max(forecast)
    start = min(q for q in history if _slot(end) - _slot(q) < MAX_QUARTERS)
    rows, anchors = [], {}
    for key, label in LABELS.items():
        if key not in keys:
            continue
        row_id = "forecast_" + key
        anchors[key] = {"formula": row_id, "basis": "四半期単独予想"}
        rows.append({"id": row_id, "label": label + "予想", "block": "pl_breakdown", "parentAnchor": key,
                     "kind": "input", "unit": "jpy" if key == "eps" else "jpy_m", "agg": "sum",
                     "values": {q: forecast[q][key] for q in sorted(forecast)}, "basis": "四半期単独予想"})
    return {"schemaVersion": "2.1", "meta": meta, "rows": rows, "plAnchors": anchors,
            "horizon": {"startQuarter": start, "actualThrough": through, "endQuarter": end,
                        "currentFy": "FY" + first[2:4]},
            "nextQuarter": {"quarter": first, "drivers": []}, "theses": [], "scenarios": []}
