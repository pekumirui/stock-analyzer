from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.geo_regions.parser import BlockResult, Filing, parse_filing

SALES_PRIORITY = (
    "RevenueIFRS",
    "SalesIFRS",
    "NetSalesIFRS",
    "OperatingRevenuesIFRS",
    "Revenue2IFRS",
    "NetSales",
    "OperatingRevenue1",
    "OperatingRevenue2",
    "OperatingRevenues",
    "GrossOperatingRevenue",
    "Revenue",
    "NetSalesOfCompletedConstructionContracts",
    "NetSalesSummaryOfBusinessResults",
    "RevenueIFRSSummaryOfBusinessResults",
    "OperatingRevenue1SummaryOfBusinessResults",
    "RevenuesUSGAAPSummaryOfBusinessResults",
    "OrdinaryIncomeBNK",
    "OrdinaryIncomeINS",
)

ELEMENT_SHORT = {
    "RevenuesFromExternalCustomersInformationForEachRegionTextBlock": "jp_rev",
    "RevenuesFromExternalCustomersInformationForEachRegionNATextBlock": "jp_rev_na",
    "DescriptionOfFactAndReasonWhyRevenuesFromExternalCustomersForEachRegionAreNotPresented": "jp_rev_reason",
    "PropertyPlantAndEquipmentInformationForEachRegionTextBlock": "jp_ppe",
    "PropertyPlantAndEquipmentInformationForEachRegionNATextBlock": "jp_ppe_na",
    "DescriptionOfFactAndReasonWhyPropertyPlantAndEquipmentForEachRegionAreNotPresented": "jp_ppe_reason",
    "InformationAboutGeographicalAreasIFRSTextBlock": "ifrs_geo",
    "NotesIFRSTextBlock/geo_heading": "ifrs_notes_fallback",
}


def _std(filing: Filing) -> str:
    raw = filing.accounting_standard or ""
    if "IFRS" in raw:
        return "IFRS"
    if "US" in raw:
        return "USGAAP"
    return "JPGAAP"


def _primary_sales(sales: dict[str, int]) -> tuple[str, int] | None:
    for name in SALES_PRIORITY:
        if name in sales:
            return name, sales[name]
    return None


def reconcile(filing: Filing, block: BlockResult) -> dict | None:
    rows = [r for r in block.rows if r["table"] == "revenue"]
    if not rows:
        return None
    unit = rows[0]["unit_yen"]
    parts = [r for r in rows if r["in_sum"]]
    totals = [r for r in rows if r["is_total"]]
    part_sum = sum(r["value_yen"] for r in parts)
    total = totals[-1]["value_yen"] if totals else None
    tol = unit * max(1, len(parts))
    out = {
        "doc_id": filing.doc_id,
        "context": block.context,
        "unit": unit,
        "n_parts": len(parts),
        "sum": part_sum,
        "total": total,
        "sum_eq_total": None if total is None else abs(part_sum - total) <= tol,
        "sum_gap": None if total is None else part_sum - total,
    }
    sales = filing.facts.get(block.context, {})
    primary = _primary_sales(sales)
    reference = total if total is not None else part_sum
    ref_tol = unit if total is not None else tol
    out["sales_tag"] = primary[0] if primary else None
    out["sales"] = primary[1] if primary else None
    out["eq_sales"] = None if not primary else abs(reference - primary[1]) <= ref_tol
    out["sales_gap"] = None if not primary else reference - primary[1]
    out["eq_any_revenue_fact"] = next((k for k, v in sales.items() if abs(reference - v) <= ref_tol), None)
    return out


def reconcile_ppe(filing: Filing, block: BlockResult, rows: list[dict], std: str) -> dict:
    unit = rows[0]["unit_yen"]
    parts = [r for r in rows if r["in_sum"]]
    totals = [r for r in rows if r["is_total"]]
    part_sum = sum(r["value_yen"] for r in parts)
    total = totals[-1]["value_yen"] if totals else None
    reference = total if total is not None else part_sum
    bs = filing.facts.get(block.context.replace("Duration", "Instant"), {}).get("PropertyPlantAndEquipment")
    return {
        "doc_id": filing.doc_id,
        "sum_eq_total": None if total is None else abs(part_sum - total) <= unit * max(1, len(parts)),
        "sum_gap": None if total is None else part_sum - total,
        "eq_bs_ppe": None if bs is None or std != "JPGAAP" else abs(reference - bs) <= unit * max(1, len(parts)),
        "bs_gap": None if bs is None else reference - bs,
    }


def _pct(n: int, d: int) -> str:
    return f"{n}/{d} ({100 * n / d:.1f}%)" if d else "0/0"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("zips", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--rows", type=Path)
    args = ap.parse_args(argv)

    paths = sorted(args.zips.rglob("*.zip"))
    timings: list[float] = []
    status = Counter()
    filing_level = Counter()
    recon: list[dict] = []
    domestic_counts = Counter()
    odd_domestic: list[str] = []
    labels = Counter()
    domestic_labels = Counter()
    failures: dict[str, list[str]] = defaultdict(list)
    shapes = Counter()
    omissions = Counter()
    ppe_recon: list[dict] = []
    rows_out = []
    for path in paths:
        doc_type = path.parent.name
        t0 = time.perf_counter()
        try:
            filing, blocks = parse_filing(path)
        except Exception as exc:
            failures[f"crash:{type(exc).__name__}"].append(f"{path.stem} {exc}")
            continue
        timings.append(time.perf_counter() - t0)
        std = _std(filing)
        level = "dedicated_element" if filing.blocks else "notes_heading_only" if blocks else "none"
        filing_level[(doc_type, std, level)] += 1
        for block in blocks:
            kind = ELEMENT_SHORT[block.element]
            key = block.status.split(":")[0] if block.status.startswith("failed") else block.status
            status[(doc_type, std, kind, key)] += 1
            shapes.update(n for n in block.notes if n in ("vertical", "horizontal"))
            if block.status.startswith("failed"):
                failures[block.status].append(f"{filing.doc_id} {kind} {block.context} {';'.join(block.notes)}")
            rows_out.extend(block.rows)
            if block.status in ("omitted_domestic_90", "no_table"):
                omissions[(block.status, block.notes[-1][:90] if block.notes else "")] += 1
            ppe = [r for r in block.rows if r["table"] == "ppe"]
            if ppe:
                ppe_recon.append(reconcile_ppe(filing, block, ppe, std))
            rev = [r for r in block.rows if r["table"] == "revenue"]
            if not rev:
                continue
            rec = reconcile(filing, block)
            if rec:
                rec.update(doc_type=doc_type, std=std)
                recon.append(rec)
            dom = [r for r in rev if r["is_domestic"]]
            domestic_counts[len(dom)] += 1
            if len(dom) != 1:
                odd_domestic.append(f"{filing.doc_id} {block.context} domestic={[r['region_label'] for r in dom]} labels={[r['region_label'] for r in rev]}")
            for r in rev:
                labels[(r["region_label"], r["is_domestic"], r["is_total"], r["in_sum"])] += 1
                if r["is_domestic"]:
                    domestic_labels[r["region_label"]] += 1

    lines: list[str] = ["# KAB-687 地域ごとの情報: ルールで読めるかの計測", ""]
    lines.append(f"ZIP {len(paths)} 件（{', '.join(f'{k}={v}' for k, v in sorted(Counter(p.parent.name for p in paths).items()))}）")
    lines += ["", "## 書類ごとに地域の要素があるか", "", "| 書類 | 基準 | 地域の要素 | 件数 |", "|---|---|---|---|"]
    for (doc_type, std, what), n in sorted(filing_level.items()):
        lines.append(f"| {doc_type} | {std} | {what} | {n} |")
    lines += ["", "## ブロックごとの状態（当期の context だけ）", "", "| 書類 | 基準 | 要素 | 状態 | 件数 |", "|---|---|---|---|---|"]
    for (doc_type, std, kind, key), n in sorted(status.items()):
        lines.append(f"| {doc_type} | {std} | {kind} | {key} | {n} |")
    lines += ["", f"表の向き: {dict(shapes)}", ""]

    lines += ["## 売上の突き合わせ", ""]
    with_total = [r for r in recon if r["total"] is not None]
    with_sales = [r for r in recon if r["eq_sales"] is not None]
    lines.append(f"- 読めた売上の表: {len(recon)}")
    lines.append(f"- 合計行あり: {_pct(len(with_total), len(recon))}。地域の和 = 合計行: {_pct(sum(1 for r in with_total if r['sum_eq_total']), len(with_total))}")
    lines.append(f"- 合計（無ければ地域の和）= 同じ書類の売上（優先順の 1 タグ）: {_pct(sum(1 for r in with_sales if r['eq_sales']), len(with_sales))}")
    lines.append(f"- 合計 = 当期・同じ context の売上系の事実のどれか: {_pct(sum(1 for r in recon if r['eq_any_revenue_fact']), len(recon))}")
    by_group = defaultdict(lambda: [0, 0])
    for r in recon:
        g = by_group[(r["doc_type"], r["std"])]
        g[1] += 1
        g[0] += bool(r["eq_any_revenue_fact"]) and r["sum_eq_total"] is not False
    for (doc_type, std), (ok, n) in sorted(by_group.items()):
        lines.append(f"  - {doc_type} {std}: 和=合計 かつ 売上と一致 {_pct(ok, n)}")
    lines += ["", "### 不一致", "", "| doc_id | context | 単位 | 地域の和 | 合計行 | 和-合計 | 売上タグ | 合計-売上 | 一致した事実 |", "|---|---|---|---|---|---|---|---|---|"]
    for r in recon:
        if r["sum_eq_total"] is False or not r["eq_any_revenue_fact"]:
            lines.append(
                f"| {r['doc_id']} | {r['context']} | {r['unit']:,} | {r['sum']:,} | {r['total'] if r['total'] is None else format(r['total'], ',')} | "
                f"{r['sum_gap'] if r['sum_gap'] is None else format(r['sum_gap'], ',')} | {r['sales_tag']} | "
                f"{r['sales_gap'] if r['sales_gap'] is None else format(r['sales_gap'], ',')} | {r['eq_any_revenue_fact']} |"
            )

    lines += ["", "## 有形固定資産・非流動資産の表", ""]
    with_total = [r for r in ppe_recon if r["sum_eq_total"] is not None]
    lines.append(f"- 読めた表: {len(ppe_recon)}。合計行あり {len(with_total)}。地域の和 = 合計行: {_pct(sum(1 for r in with_total if r['sum_eq_total']), len(with_total))}")
    jp = [r for r in ppe_recon if r["eq_bs_ppe"] is not None]
    lines.append(f"- 日本基準で合計 = 同じ書類の連結 BS の有形固定資産（PropertyPlantAndEquipment）: {_pct(sum(1 for r in jp if r['eq_bs_ppe']), len(jp))}")
    lines += [f"  - 和≠合計: {r['doc_id']} 和-合計 {r['sum_gap']:,}" for r in with_total if not r["sum_eq_total"]]
    lines += [f"  - BS と不一致: {r['doc_id']} 合計-BS {r['bs_gap']:,}" for r in jp if not r["eq_bs_ppe"]]
    lines += ["", "## 省略・表なしの文（上位 15）", ""]
    lines += [f"- {k[0]}: {n} 「{k[1]}」" for k, n in omissions.most_common(15)]

    total_dom = sum(domestic_counts.values())
    lines += ["", "## 国内の判定", "", f"- 国内の行がちょうど 1 つ: {_pct(domestic_counts[1], total_dom)}。内訳 {dict(sorted(domestic_counts.items()))}", ""]
    lines += ["国内と判定したラベル:", ""]
    lines += [f"- {label}: {n}" for label, n in domestic_labels.most_common()]
    lines += ["", "ラベル上位 40（ラベル, 国内, 合計, 和に入れる）:", ""]
    lines += [f"- {k}: {n}" for k, n in labels.most_common(40)]
    lines += ["", "国内が 0 / 2 以上の表:", ""]
    lines += [f"- {x}" for x in odd_domestic]

    lines += ["", "## 失敗", ""]
    for reason, items in sorted(failures.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"- {reason}: {len(items)}")
        lines += [f"  - {x}" for x in items[:5]]

    if timings:
        q = sorted(timings)
        lines += [
            "",
            "## 時間（1 書類、ZIP を開いてインスタンスを読むところから）",
            "",
            (
                f"- n={len(q)} 平均 {statistics.mean(q) * 1000:.0f} ms / 中央 {statistics.median(q) * 1000:.0f} ms / "
                f"p95 {q[int(len(q) * 0.95) - 1] * 1000:.0f} ms / 最大 {q[-1] * 1000:.0f} ms / 合計 {sum(q):.1f} s"
            ),
        ]
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if args.rows:
        with args.rows.open("w", encoding="utf-8") as fh:
            for r in rows_out:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        with args.rows.with_suffix(".recon.jsonl").open("w", encoding="utf-8") as fh:
            for r in recon:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
