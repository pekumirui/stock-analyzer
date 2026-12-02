from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
M = 1_000_000

_NODE = r"""
const fs = require("fs"), vm = require("vm"), path = require("path");
global.$ = () => ({innerHTML: "", textContent: "", hidden: false});
global.document = {querySelectorAll(){ return []; }};
for(const f of ["api.js", "stock-financials.js", "stock-fs-chart.js", "stock-segments.js"]){
  vm.runInThisContext(fs.readFileSync(path.join(process.argv[1], f), "utf8"), {filename: f});
}
const d = JSON.parse(process.argv[2]);
const colors = segColors(d);
const pick = m => m && {periods: m.periods.map(p => `${p.label} ${p.sub}`), stacks: m.stacks,
  series: m.series.map(s => ({key: s.key, color: s.color, values: s.values, kind: s.kind, axis: s.axis}))};
console.log(JSON.stringify({
  colors,
  palette: CHART_COLORS,
  sales: segDonut(d, "seg_net_sales", colors),
  profit: segDonut(d, "seg_profit", colors),
  donuts: segDonutsHtml(d, colors),
  noSales: segDonutsHtml({...d, segments: d.segments.map(s => ({...s, values: {seg_profit: s.values.seg_profit}}))}, colors),
  chart: pick(segChartModel(d, "seg_net_sales", colors)),
  items: segChartItems(d).map(([k]) => k),
  noChart: segChartModel(d, "seg_external_sales", colors),
  table: segTableHtml(d, colors),
  meta: [segMeta(d), segMeta({...d, consolidated: false})],
}));
"""


def _p(end: str, label: str, pt: str) -> dict:
    return {"period_start": "", "period_end": end, "label": label, "period_type": pt, "source": "edinet",
            "source_label": "有報", "doc_id": "D1", "submitted_at": "2025-06-20 15:00", "accounting_standard": "IFRS",
            "irregular": False}


DATA = {
    "code": "12340", "name": "テスト", "view": "annual", "consolidated": True, "other_view_available": True,
    "item_labels": {"seg_net_sales": "売上収益", "seg_profit": "営業利益", "seg_assets": "資産"},
    "periods": [_p("2024-03-31", "24.03", "FY"), _p("2025-03-31", "25.03", "FY")],
    "segments": [
        {"key": "小売<事業>", "label": "小売<事業>", "kind": "segment",
         "values": {"seg_net_sales": [1000 * M, 1100 * M], "seg_profit": [100 * M, 120 * M], "seg_assets": [None, 5000 * M]},
         "margin": [10.0, 10.9], "yoy": {"seg_net_sales": [None, 10.0], "seg_profit": [None, 20.0]}, "roa": [None, 2.4]},
        {"key": "卸売事業", "label": "卸売事業", "kind": "segment",
         "values": {"seg_net_sales": [3000 * M, 3300 * M], "seg_profit": [5 * M, -7 * M]},
         "margin": [0.2, -0.2], "yoy": {"seg_net_sales": [None, 10.0], "seg_profit": [None, None]}, "roa": [None, None]},
        {"key": "調整額", "label": "調整額", "kind": "bottom", "values": {"seg_profit": [-50 * M, -50 * M]},
         "margin": [None, None], "yoy": {"seg_profit": [None, None]}, "roa": [None, None]},
    ],
}


def _run() -> dict:
    out = subprocess.run(["node", "-e", _NODE, str(ROOT / "static/js"), json.dumps(DATA)],
                         check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def _rows(html: str) -> list[list[str]]:
    body = html.split("<tbody>")[1]
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", body)
    return [[re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<td[^>]*>(.*?)</td>", r)] for r in rows]


def test_segment_colors_follow_order_and_skip_bottom_rows():
    r = _run()
    assert r["colors"] == {"小売<事業>": r["palette"][0], "卸売事業": r["palette"][1]}


def test_donuts_take_latest_period_and_list_losses_separately():
    r = _run()
    sales, profit = r["sales"], r["profit"]
    assert sales["total"] == 4400 * M
    assert [(s["name"], round(s["share"], 4)) for s in sales["segs"]] == [("小売<事業>", 0.25), ("卸売事業", 0.75)]
    assert [s["name"] for s in profit["segs"]] == ["小売<事業>"] and profit["segs"][0]["share"] == 1
    assert [(s["name"], s["v"]) for s in profit["losses"]] == [("卸売事業", -7 * M)]
    assert "25.03 通期 売上構成" in r["donuts"] and "売上収益" in r["donuts"] and "25.03 通期 利益構成" in r["donuts"]
    assert "赤字" in r["donuts"] and '<span class="loss">-7</span>' in r["donuts"]
    assert "小売&lt;事業&gt;" in r["donuts"] and "小売<事業>" not in r["donuts"]


def test_donut_without_sales_says_so():
    html = _run()["noSales"]
    assert "セグメント別の売上がありません。" in html
    assert html.count('class="donut"') == 1


def test_chart_stacks_business_segments_with_the_same_colors():
    r = _run()
    assert r["chart"]["periods"] == ["24.03 通期", "25.03 通期"]
    assert r["chart"]["stacks"] == [["小売<事業>", "卸売事業"]]
    assert [(s["key"], s["color"], s["kind"], s["axis"]) for s in r["chart"]["series"]] == [
        ("小売<事業>", r["palette"][0], "bar", "left"), ("卸売事業", r["palette"][1], "bar", "left")]
    assert r["chart"]["series"][1]["values"] == [3000 * M, 3300 * M]
    assert r["items"] == ["seg_net_sales", "seg_profit"]
    assert r["noChart"] is None


def test_table_groups_rows_per_segment_then_bottom_rows():
    r = _run()
    assert _rows(r["table"]) == [
        ["小売&lt;事業&gt;"],
        ["売上収益", "1,000", "1,100"],
        ["営業利益", "100", "120"],
        ["利益率%", "10.0", "10.9"],
        ["売上前年比%", "", "+10.0"],
        ["利益前年比%", "", "+20.0"],
        ["資産", "", "5,000"],
        ["資産利益率%", "", "2.4"],
        ["卸売事業"],
        ["売上収益", "3,000", "3,300"],
        ["営業利益", "5", "-7"],
        ["利益率%", "0.2", "-0.2"],
        ["売上前年比%", "", "+10.0"],
        ["調整・合計"],
        ["調整額 営業利益", "-50", "-50"],
    ]
    sec = re.search(r'<tr class="fs-sec[^"]*"><td[^>]*title="卸売事業">(.*?)</tr>', r["table"]).group(1)
    assert f'style="background:{r["palette"][1]}"' in sec
    assert '<span class="loss">-0.2</span>' in r["table"]
    assert len(re.findall(r"<th\b", r["table"])) == 3 and "有報" in r["table"]
    assert r["meta"] == ["単位: 百万円", "個別 / 単位: 百万円"]
