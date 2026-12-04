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
const colors = geoColors(d);
const omitted = {...d, regions: [], periods: d.periods.map(p => ({...p, status: "omitted_domestic_90"}))};
const m = geoChartModel(d, colors);
console.log(JSON.stringify({
  colors,
  palette: CHART_COLORS,
  donut: geoDonut(d, colors),
  donutHtml: geoDonutHtml(d, colors),
  chart: m && {periods: m.periods.map(p => `${p.label} ${p.sub}`), stacks: m.stacks,
    series: m.series.map(s => ({key: s.key, color: s.color, values: s.values, kind: s.kind, axis: s.axis, unit: s.unit}))},
  table: geoTableHtml(d, colors),
  note: geoNote(d),
  messages: [geoMessage(d), geoMessage(omitted), geoMessage({...d, periods: [], regions: []}),
    geoMessage({...omitted, periods: [d.periods[0], {...d.periods[2]}]}),
    geoMessage({...omitted, periods: omitted.periods.map(p => ({...p, status: "in_segments"}))})],
  segmentsTable: geoTableHtml({...omitted, periods: [{...d.periods[0], status: "in_segments"}]}, {}),
  segmentsNote: geoNote({...omitted, periods: [{...d.periods[0], status: "in_segments"}, d.periods[2]]}),
  omittedTable: geoTableHtml(omitted, {}),
  omittedNote: geoNote(omitted),
  omittedChart: geoChartModel(omitted, {}),
}));
"""


def _p(end: str, label: str, status: str) -> dict:
    return {"period_start": "", "period_end": end, "label": label, "period_type": "FY", "status": status,
            "source_label": "有報", "doc_id": "D1", "submitted_at": "2025-06-20 15:00", "accounting_standard": "JPGAAP",
            "irregular": False}


DATA = {
    "code": "12340", "name": "テスト", "consolidated": True,
    "periods": [_p("2024-03-31", "24.03", "omitted_domestic_90"), _p("2025-03-31", "25.03", "parsed"),
                _p("2026-03-31", "26.03", "failed")],
    "regions": [
        {"key": "日本", "label": "日本", "is_domestic": True, "kind": "region", "values": [None, 600 * M, None],
         "share": [None, 60.0, None], "yoy": [None, None, None]},
        {"key": "北米<米>", "label": "北米<米>", "is_domestic": False, "kind": "region", "values": [None, 400 * M, None],
         "share": [None, 40.0, None], "yoy": [None, 5.0, None]},
        {"key": "うち米国", "label": "うち米国", "is_domestic": False, "kind": "subtotal", "values": [None, 300 * M, None],
         "share": [None, 30.0, None], "yoy": [None, -2.5, None]},
    ],
    "overseas": {"values": [None, 400 * M, None], "share": [None, 40.0, None]},
    "total": {"values": [None, 1000 * M, None]},
}


def _run() -> dict:
    out = subprocess.run(["node", "-e", _NODE, str(ROOT / "static/js"), json.dumps(DATA)],
                         check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def _rows(html: str) -> list[list[str]]:
    body = html.split("<tbody>")[1]
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", body)
    return [[re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<td[^>]*>(.*?)</td>", r)] for r in rows]


def _heads(html: str) -> list[str]:
    return [re.sub(r"<[^>]+>", " ", h).split() for h in re.findall(r"<th[^>]*>(.*?)</th>", html)]


def test_colors_follow_region_order_and_skip_subtotals():
    r = _run()
    assert r["colors"] == {"日本": r["palette"][0], "北米<米>": r["palette"][1]}


def test_donut_takes_the_latest_read_year():
    r = _run()
    donut = r["donut"]
    assert (donut["period"]["label"], donut["total"], donut["overseas"]) == ("25.03", 1000 * M, 40.0)
    assert [(s["name"], s["share"], s["color"]) for s in donut["segs"]] == [
        ("日本", 0.6, r["palette"][0]), ("北米<米>", 0.4, r["palette"][1])]
    assert "25.03 通期 地域構成" in r["donutHtml"] and "海外比率 40.0%" in r["donutHtml"]
    assert "北米&lt;米&gt;" in r["donutHtml"] and "北米<米>" not in r["donutHtml"]


def test_chart_stacks_regions_and_draws_the_overseas_share_on_the_right():
    r = _run()
    chart = r["chart"]
    assert chart["periods"] == ["24.03 省略", "25.03 通期", "26.03 読めず"]
    assert chart["stacks"] == [["日本", "北米<米>"]]
    assert [(s["key"], s["color"], s["kind"], s["axis"], s["unit"]) for s in chart["series"]] == [
        ("日本", r["palette"][0], "bar", "left", "money"), ("北米<米>", r["palette"][1], "bar", "left", "money"),
        ("overseas_share", "#334155", "line", "right", "pct")]
    assert chart["series"][-1]["values"] == [None, 40.0, None]
    assert r["omittedChart"] is None


def test_table_rows_and_marks():
    r = _run()
    assert _rows(r["table"]) == [
        ["日本"], ["売上", "", "600", ""], ["構成比%", "", "60.0", ""],
        ["北米&lt;米&gt;"], ["売上", "", "400", ""], ["構成比%", "", "40.0", ""], ["前年比%", "", "+5.0", ""],
        ["うち米国"], ["売上", "", "300", ""], ["構成比%", "", "30.0", ""], ["前年比%", "", "-2.5", ""],
        ["海外・合計"], ["海外売上高", "", "400", ""], ["海外比率%", "", "40.0", ""], ["合計", "", "1,000", ""],
    ]
    assert _heads(r["table"]) == [["地域"], ["24.03", "通期", "有報", "省略"], ["25.03", "通期", "有報"],
                                  ["26.03", "通期", "有報", "読めず"]]
    sec = re.search(r'<tr class="fs-sec[^"]*"><td[^>]*title="うち米国">(.*?)</tr>', r["table"]).group(1)
    assert "seg-c" not in sec
    assert r["note"] == ("省略: 本邦の売上が 90% を超え、地域の内訳を開示していない年（海外比率 10% 未満）"
                         "　読めず: 有報の地域の表を読み取れなかった、または合計が売上と合わなかった年")


def test_empty_states():
    r = _run()
    assert r["messages"] == ["", "本邦の売上が 90% を超えるため、地域の内訳を開示していません（海外比率 10% 未満）。",
                             "地域ごとの情報がありません。", "この期間に、地域の内訳を読めた年がありません。",
                             "地域の内訳はセグメント情報と同じ区分で開示されています。セグメントを見てください。"]
    assert _heads(r["omittedTable"])[1:] == [["24.03", "通期", "有報", "省略"], ["25.03", "通期", "有報", "省略"],
                                             ["26.03", "通期", "有報", "省略"]]
    assert _rows(r["omittedTable"]) == []
    assert r["omittedNote"].startswith("省略: ") and "読めず" not in r["omittedNote"]


def test_years_given_in_the_segments_are_marked_seg():
    r = _run()
    assert _heads(r["segmentsTable"])[1:] == [["24.03", "通期", "有報", "セグ"]]
    assert r["segmentsNote"] == ("セグ: 地域の内訳はセグメント情報と同じ区分（セグメントで見る）"
                                 "　読めず: 有報の地域の表を読み取れなかった、または合計が売上と合わなかった年")
