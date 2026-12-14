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
const none = {...d, customers: [], periods: d.periods.map(p => ({...p, status: "none", sales: null}))};
console.log(JSON.stringify({
  table: cusTableHtml(d),
  note: cusNote(d),
  messages: [cusMessage(d), cusMessage(none), cusMessage({...d, periods: [], customers: []}),
    cusMessage({...none, periods: [none.periods[0], {...d.periods[2]}]})],
  noneTable: cusTableHtml(none),
  noneNote: cusNote(none),
}));
"""


def _p(end: str, label: str, status: str, sales: int | None = None, guessed: bool = False) -> dict:
    return {"period_start": "", "period_end": end, "label": label, "period_type": "FY", "status": status,
            "reason": None, "sales": sales, "unit_guessed": guessed, "source_label": "有報", "doc_id": "D1",
            "submitted_at": "2025-06-20 15:00", "accounting_standard": "JPGAAP", "irregular": False}


DATA = {
    "code": "12340", "name": "テスト", "consolidated": True,
    "periods": [_p("2024-03-31", "24.03", "none"), _p("2025-03-31", "25.03", "parsed", 2000 * M, guessed=True),
                _p("2026-03-31", "26.03", "failed")],
    "customers": [
        {"key": "Apple Inc.", "name": "Apple Inc.", "segment": "電子部品<部>", "values": [None, 400 * M, None],
         "share": [None, 20.0, None]},
        {"key": "<株>山田", "name": "<株>山田", "segment": None, "values": [None, 250 * M, None], "share": [None, 12.5, None]},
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


def _heads(html: str) -> list[str]:
    return [re.sub(r"<[^>]+>", " ", h).split() for h in re.findall(r"<th[^>]*>(.*?)</th>", html)]


def test_table_has_a_section_per_customer_with_sales_and_share():
    r = _run()
    assert _rows(r["table"]) == [
        ["Apple Inc. 電子部品&lt;部&gt;"], ["売上高", "", "400", ""], ["売上比%", "", "20.0", ""],
        ["&lt;株&gt;山田"], ["売上高", "", "250", ""], ["売上比%", "", "12.5", ""],
        ["書類の売上"], ["売上", "", "2,000", ""],
    ]
    assert "<株>" not in r["table"]
    assert _heads(r["table"]) == [["顧客"], ["24.03", "通期", "有報", "なし"], ["25.03", "通期", "有報", "推定"],
                                  ["26.03", "通期", "有報", "読めず"]]
    assert r["note"] == ("なし: 売上高の 10% 以上を占める顧客がいない、または記載を省略した年"
                         "　推定: 表に単位が無く、売上との比から単位を当てた年"
                         "　読めず: 有報の主要な顧客の表を読み取れなかった、または顧客の売上高が売上を超えた年")


def test_empty_states():
    r = _run()
    assert r["messages"] == ["", "どの年も、売上高の 10% 以上を占める顧客はいません。", "主要な顧客の情報がありません。",
                             "この期間に、主要な顧客を読めた年がありません。"]
    assert _heads(r["noneTable"])[1:] == [["24.03", "通期", "有報", "なし"], ["25.03", "通期", "有報", "なし"],
                                          ["26.03", "通期", "有報", "なし"]]
    assert _rows(r["noneTable"]) == []
    assert r["noneNote"].startswith("なし: ") and "読めず" not in r["noneNote"]
