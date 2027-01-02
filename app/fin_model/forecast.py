from typing import Any

from .document import MAX_QUARTERS, PL_ANCHOR_ORDER, REQUIRED_ANCHORS
from .plan import _slot

LABELS = dict(zip(PL_ANCHOR_ORDER, ("売上高", "売上総利益", "販管費", "営業利益", "純利益", "EPS"), strict=True))

SEGMENT_KEYS = (("net_sales", "売上高", "salesRow"), ("operating_income", "利益", "profitRow"))
ADJUSTMENT = "調整額"


def next_quarter(q: str) -> str:
    year, index = divmod(_slot(q) + 1, 4)
    return f"{year:04d}-{index + 1}Q"


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _input_row(row_id: str, label: str, anchor: str, unit: str, values: dict) -> dict:
    return {"id": row_id, "label": label, "block": "pl_breakdown", "parentAnchor": anchor, "kind": "input",
            "unit": unit, "agg": "sum", "values": values, "basis": "四半期単独予想"}


def _segment_plan(forecast: dict, disclosed: dict) -> tuple[list, dict | None]:
    given = {q: values["segments"] for q, values in sorted(forecast.items()) if "segments" in values}
    if not given:
        return [], None
    facts = disclosed[max(disclosed)]["items"] if disclosed else {}
    if all(fact["adjustment"] for fact in facts.values()):
        raise ValueError("事業別の実績が無い会社なので segments は渡せません")
    first = next(iter(given.values()))
    names = [*facts, *([ADJUSTMENT] if isinstance(first, dict) and ADJUSTMENT in first.keys() - facts.keys() else [])]
    gaps = []
    for q, values in sorted(forecast.items()):
        segments = given.get(q)
        if not isinstance(segments, dict) or segments.keys() != set(names):
            raise ValueError(f"{q} の segments は全期で {'、'.join(facts)} をそろえてください。"
                             f"ほかに全社との差があれば {ADJUSTMENT} を全期に足してください")
        for name, item in segments.items():
            if not isinstance(item, dict) or item.keys() != {"net_sales", "operating_income"} \
                    or not all(map(_number, item.values())):
                raise ValueError(f"{q} の {name} は net_sales と operating_income を数値で入れてください")
        for key, label, _ in SEGMENT_KEYS:
            if not _number(values[key]):
                raise ValueError(f"{q} の {key} は数値で入れてください")
            gap = sum(item[key] for item in segments.values()) - values[key]
            if abs(gap) > 0.001:
                gaps.append(f"{q} の{label} {gap:+,.10g}")
    if gaps:
        raise ValueError(f"事業別と調整額の合計が全社と合いません（合計 − 全社、百万円）: {'、'.join(gaps)}")
    rows, items = [], []
    for i, name in enumerate(names, 1):
        item = {"name": name, "adjustment": name not in facts or facts[name]["adjustment"]}
        for key, label, ref in SEGMENT_KEYS:
            item[ref] = f"segment_{i}_{key}"
            rows.append(_input_row(item[ref], f"{name} {label}予想", key, "jpy_m",
                                   {q: given[q][name][key] for q in given}))
        items.append(item)
    return rows, {"mode": "disclosed", "items": items}


def forecast_doc(meta: dict, history: dict, forecast: Any, disclosed: dict | None = None) -> dict:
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
        if not isinstance(values, dict) or not set(REQUIRED_ANCHORS) <= values.keys() <= {*LABELS, "segments"}:
            raise ValueError(f"{q} は {', '.join(REQUIRED_ANCHORS)} が必須、gross_profit・sga・segments は任意です")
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
        rows.append(_input_row(row_id, label + "予想", key, "jpy" if key == "eps" else "jpy_m",
                               {q: forecast[q][key] for q in sorted(forecast)}))
    segment_rows, plan = _segment_plan(forecast, disclosed or {})
    return {"schemaVersion": "2.1", "meta": meta, "rows": rows + segment_rows, "plAnchors": anchors,
            "horizon": {"startQuarter": start, "actualThrough": through, "endQuarter": end,
                        "currentFy": "FY" + first[2:4]},
            "nextQuarter": {"quarter": first, "drivers": []}, "theses": [], "scenarios": [],
            **({"segments": plan} if plan else {})}
