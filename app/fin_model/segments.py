"""事業別実績は開示と同じ累計を残し、比較可能な期だけ単独値を計算する。"""
from datetime import date

from .issues import SCHEMA, error


def segment_periods(table, ids, quarters):
    periods = {}
    previous = None
    for i, col in enumerate(table["periods"]):
        start, end = col["period_start"], col["period_end"]
        q = ids.get(end)
        if not q:
            continue
        items = {}
        for row in table["segments"]:
            if row["role"] in ("subtotal", "total"):
                continue
            values = {k: v[i] / 1_000_000 for k, v in row["values"].items() if v[i] is not None}
            if not values:
                continue
            items[row["label"]] = {
                "adjustment": row["role"] == "reconciling",
                "sales": values.get("seg_external_sales"), "totalSales": values.get("seg_net_sales"),
                "profit": values.get("seg_profit"),
            }
        if not items:
            continue
        period = {"start": start, "end": end, "source": col["doc_id"], "items": items}
        if previous and previous["start"] == start and previous["items"].keys() == items.keys():
            prev = previous
        else:
            prev = None
        days = (date.fromisoformat(end) - date.fromisoformat(prev["end"] if prev else start)).days
        if 75 <= days <= 105:
            for name, item in items.items():
                for key in ("sales", "profit"):
                    prior = prev["items"][name][key] if prev else 0
                    if item[key] is not None and prior is not None:
                        item[key + "Q"] = item[key] - prior
        if q in quarters:
            periods[q] = period
        previous = period
    return periods


def bind_segments(doc, actuals):
    """DB 値を計算用の行だけに入れる。保存文書には戻さない。"""
    layer = doc.segments
    if not layer:
        return doc, []
    rows = {row.id: row for row in doc.rows}
    names = set()
    used = set()
    problems = []
    periods = (actuals or {}).get("segments", {})
    h = doc.horizon
    if layer.mode == "single" and (len(layer.items) != 1 or layer.items[0].adjustment):
        problems.append(error(SCHEMA, "単一セグメントは全社の1事業を指定する"))
    for item in layer.items:
        if item.name in names:
            problems.append(error(SCHEMA, f"事業名が重複: {item.name}"))
        names.add(item.name)
        for key in item.kpi_rows:
            if key not in rows:
                problems.append(error(SCHEMA, f"{item.name} の KPI 行が無い: {key}"))
        for key, metric, anchor in ((item.sales_row, "salesQ", "net_sales"),
                                    (item.profit_row, "profitQ", "operating_income")):
            if layer.mode == "single" and key == anchor:
                continue
            row = rows.get(key)
            if not row or row.unit != "jpy_m" or row.agg != "sum" or key in used:
                problems.append(error(SCHEMA, f"{item.name} の {key} は重複しない百万円の合計行を指定する"))
                continue
            used.add(key)
            values = dict(row.values)
            for q, pl in (actuals or {}).get("quarters", {}).items():
                if not h.start_quarter <= q <= h.actual_through:
                    continue
                fact = periods.get(q, {}).get("items", {}).get(item.name, {})
                value = pl.get(anchor) if layer.mode == "single" else fact.get(metric)
                if value is not None:
                    values[q] = value
            rows[key] = row.model_copy(update={"values": values})
    return doc.model_copy(update={"rows": list(rows.values())}), problems


def coverage(doc, actuals):
    periods = (actuals or {}).get("segments", {})
    latest = max((q for q in periods if q <= doc.horizon.actual_through), default=None)
    if not latest:
        return []
    items = periods[latest]["items"]
    covered = {s.name for s in doc.segments.items if not s.adjustment} if doc.segments else set()
    return [["SEGMENT_COVERAGE", f"{name} の事業調査と予想行が未登録", None]
            for name, fact in items.items() if not fact["adjustment"] and name not in covered]


def reconcile(doc, plan, grid):
    layer = doc.get("segments")
    if not layer:
        return []
    problems = []
    for quarter in plan["quarters"]:
        if quarter["isActual"]:
            continue
        q = quarter["id"]
        for key, anchor in (("salesRow", "net_sales"), ("profitRow", "operating_income")):
            values = [grid[q][s[key]] for s in layer["items"]]
            target = grid[q][anchor]
            if None in values or target is None or abs(sum(values) - target) > 0.001:
                problems.append(error("SEGMENT_TOTAL", f"{q} の事業別予想と {anchor} が不一致。調整額も確認", anchor, q))
    return problems
