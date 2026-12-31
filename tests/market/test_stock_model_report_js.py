from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from tests.fin_model.sample_model import report_doc
from tests.market.test_stock_model_js import _sample_res

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "static" / "js"
M = 1_000_000
TITLES = {"summary": "0 要約", "business": "1 事業の概要", "recentResults": "2 直近の決算", "growth": "3 成長の論点",
          "financials": "4 財務の質・株主還元・バリュエーション", "debate": "5 検証で変わった点・決着していない争点・主要リスク",
          "outlook": "6 総合判断と次の決算で見る KPI"}

_NODE = r"""
const fs = require("fs"), vm = require("vm"), path = require("path");
const elements = {};
const el = () => ({innerHTML: "", hidden: false, dataset: {}, style: {}, querySelector(){ return null; }});
global.document = {querySelector(sel){ return elements[sel] || null; }, querySelectorAll(){ return []; }};
global.window = {};
global.stockAc = {signal: null};
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const fetched = [];
global.fetch = async url => {
  fetched.push(url);
  const body = input.routes[url];
  return body === undefined ? {ok: false, status: 500} : {ok: true, json: async () => body};
};
for(const f of ["api.js", "markdown.js", "stock-fs-chart.js", "stock-model-eval.js", "stock-model.js", "stock-model-report.js"]){
  vm.runInThisContext(fs.readFileSync(path.join(process.argv[1], f), "utf8"), {filename: f});
}
elements["#fm-report"] = el();
(async () => {
  const r = await new (Object.getPrototypeOf(async function(){}).constructor)("res", "elements", "fetched", input.src)(input.res, elements, fetched);
  console.log(JSON.stringify(r));
})();
"""


def _run(src: str, res: dict[str, Any] | None = None, routes: dict[str, Any] | None = None) -> Any:
    payload = {"res": res or _sample_res(), "routes": routes or {}, "src": src}
    out = subprocess.run(["node", "-e", _NODE, str(JS)], input=json.dumps(payload), check=True,
                         capture_output=True, text=True)
    return json.loads(out.stdout)


def _chart(res: dict[str, Any]) -> dict[str, Any]:
    return _run(r"""const m = modelReportChartModel(res);
        return {periods: m.periods, forecastFrom: m.forecastFrom, stacks: m.stacks,
                series: Object.fromEntries(m.series.map(s => [s.key, {values: s.values, kind: s.kind, axis: s.axis, unit: s.unit}]))};""", res)


def _with_history(res: dict[str, Any]) -> dict[str, Any]:
    older = {"2024-1Q": 4100.0, "2024-2Q": 4300.0, "2024-3Q": 4500.0, "2024-4Q": 4700.0, "2025-1Q": 5000.0, "2025-2Q": 5300.0}
    for qid, sales in older.items():
        res["actuals"]["quarters"][qid] = {"net_sales": sales, "operating_income": sales / 10}
    return res


def test_グラフは直近8四半期の実績にモデルの予想四半期をつなぎ_売上と営業利益は棒で利益率は右軸の線():
    res = _with_history(_sample_res())
    comp = res["computed"]["quarters"]
    forecast = [q["id"] for q in res["plan"]["quarters"] if not q["isActual"]]
    got = _chart(res)

    ids = ["2025-2Q", "2025-3Q", "2025-4Q", "2026-1Q", "2026-2Q", "2026-3Q", "2026-4Q", "2027-1Q", *forecast]
    assert len(got["periods"]) == len(ids)
    assert got["forecastFrom"] == 8
    assert [p["forecast"] for p in got["periods"]] == [False] * 8 + [True] * len(forecast)
    assert (got["periods"][0]["label"], got["periods"][0]["sub"]) == ("25.01", "2Q")
    assert got["stacks"] == [["net_sales"], ["operating_income"]]

    sales, op, margin = (got["series"][k] for k in ("net_sales", "operating_income", "op_margin"))
    assert (sales["kind"], sales["axis"], op["kind"], op["axis"]) == ("bar", "left", "bar", "left")
    assert (margin["kind"], margin["axis"], margin["unit"]) == ("line", "right", "pct")
    assert sales["values"][0] == 5300 * M
    assert sales["values"][4] == 6400 * M
    assert sales["values"][8:] == [comp["net_sales"][q] * M for q in forecast]
    assert op["values"][8:] == [comp["operating_income"][q] * M for q in forecast]
    assert margin["values"][7] == 1010 / 8200 * 100


def test_保存後に発表された四半期は実績として描き_予想はその後ろから始まる():
    res = _sample_res()
    res["actuals"]["quarters"]["2027-2Q"] = {"net_sales": 9000.0, "operating_income": 1100.0}
    res["actuals"]["postSaveQuarters"] = ["2027-2Q"]
    got = _chart(res)
    labels = [(p["label"], p["forecast"]) for p in got["periods"]]
    assert labels[7] == ("27.01", False)
    assert labels[8] == ("27.04", True)
    assert got["series"]["net_sales"]["values"][7] == 9000 * M
    assert got["forecastFrom"] == 8


def test_計算の無い文書にはグラフを作らない():
    res = _sample_res()
    res["plan"] = None
    assert _run("return modelReportChartModel(res);", res) is None


def _report(doc: dict[str, Any], rid: int = 7) -> dict[str, Any]:
    return {"id": rid, "code": "95560", "model_key": "Gemini", "model_revision": 2, "author_ai": "Claude Opus 5.5",
            "saved_at": "2026-12-15T10:00:00", "doc": doc, "section_titles": TITLES}


def test_レポートは立場と検証のあとも残った主張と節の見出しの順に本文を出し_要約だけ開く():
    doc = report_doc()
    doc["stance"] = "bullish"
    doc["sections"]["recentResults"] = ("## 1Q\n\n- 売上 **180** 百万円\n- 営業利益 35 百万円\n\n"
                                        "| 項目 | 1Q |\n|---|---|\n| 売上高 | 1,800 |\n| 利益率 | 19.4% |")
    html = _run("return modelReportHtml(res, [{id: 7, saved_at: res.saved_at, author_ai: res.author_ai, stance: 'bullish'}]);",
                _report(doc))
    assert 'class="fm-stance fm-stance-bullish">強気<' in html
    assert "残ったブル論" in html and "受注残が売上の 1.5 年分ある" in html
    assert "退けた論点" in html and ">ブル<" in html and "過去 3 年の単価の伸びは 3% 前後" in html
    order = [html.index(f"<summary>{t}</summary>") for t in TITLES.values()]
    assert order == sorted(order)
    assert html.count("<details class=\"fm-rep-sec\"") == 7
    assert html.count(" open>") == 1 and 'data-sec="summary" open' in html
    assert "<h5>1Q</h5>" in html
    assert "<ul><li>売上 <strong>180</strong> 百万円</li><li>営業利益 35 百万円</li></ul>" in html
    assert '<th class="l">項目</th><th class="num">1Q</th>' in html
    assert '<td class="l">売上高</td><td class="num">1,800</td>' in html
    assert "fm-rep-pick" not in html
    assert 'href="https://example.com/recruit"' in html


def test_本文と検証の主張の_HTML_は文字として出し_http_以外のリンクは作らない():
    doc = report_doc()
    doc["stanceReason"] = '<img src=x onerror="alert(1)">'
    doc["bullSurvived"][0]["claim"] = "<b>太字</b>"
    doc["sections"]["growth"] = ('<script>alert(1)</script>\n\n[押す](javascript:alert(1)) と [資料](https://example.com/a?x=1&y="2")\n\n'
                                 "| <i>a</i> |\n|---|\n| <svg onload=alert(1)> |")
    doc["sources"][0]["title"] = '"><script>alert(2)</script>'
    html = _run("return modelReportHtml(res, []);", _report(doc))
    for raw in ("<script", "<img", "<svg", "<i>", "<b>太字", 'href="javascript', "onerror=\""):
        assert raw not in html, raw
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in html
    assert "[押す](javascript:alert(1))" in html
    assert '<a href="https://example.com/a?x=1&amp;y=&quot;2&quot;" target="_blank" rel="noopener noreferrer">資料</a>' in html


def test_レポートの無い版では何も出さず_複数あれば最新を出して古い版を選べる():
    list_url = "/api/stock/95560/reports?model_key=Gemini&model_revision=2"
    res = _sample_res()
    res["model_key"] = "Gemini"
    empty = _run("""await modelReportMount(res);
        const h = elements["#fm-report"];
        return {hidden: h.hidden, html: h.innerHTML, fetched};""", res, {list_url: {"code": "95560", "reports": []}})
    assert empty == {"hidden": True, "html": "", "fetched": [list_url]}

    old, new = report_doc(), report_doc()
    new["stance"] = "cautious"
    items = [{"id": 9, "model_key": "Gemini", "model_revision": 2, "author_ai": "Claude Opus 5.5", "saved_at": "2026-12-16T10:00:00",
              "stance": "cautious", "stance_reason": new["stanceReason"]},
             {"id": 4, "model_key": "Gemini", "model_revision": 2, "author_ai": "Gemini Neon", "saved_at": "2026-12-14T10:00:00",
              "stance": "neutral", "stance_reason": old["stanceReason"]}]
    got = _run("""await modelReportMount(res);
        const first = elements["#fm-report"].innerHTML;
        await modelReportPick(4);
        return {hidden: elements["#fm-report"].hidden, first, second: elements["#fm-report"].innerHTML, fetched};""",
               res, {list_url: {"code": "95560", "reports": items},
                     "/api/stock/95560/reports/9": _report(new, 9), "/api/stock/95560/reports/4": _report(old, 4)})
    assert got["hidden"] is False
    assert ">慎重<" in got["first"] and '<option value="9" selected>' in got["first"]
    assert ">中立<" in got["second"] and '<option value="4" selected>' in got["second"]
    assert got["fetched"] == [list_url, "/api/stock/95560/reports/9", "/api/stock/95560/reports/4"]


def test_一覧を読めなければ_1_行で知らせる():
    res = _sample_res()
    res["model_key"] = "Gemini"
    got = _run("""await modelReportMount(res);
        return {hidden: elements["#fm-report"].hidden, html: elements["#fm-report"].innerHTML};""", res)
    assert got == {"hidden": False, "html": '<p class="sub">銘柄分析レポートを読み込めませんでした。</p>'}


def test_幅の広い画面では本文の節を全部開く():
    html = _run("global.matchMedia = q => ({matches: q === '(min-width:900px)'});"
                "try { return modelReportHtml(res, []); } finally { delete global.matchMedia; }",
                _report(report_doc()))
    assert html.count("<details class=\"fm-rep-sec\"") == html.count("<details class=\"fm-rep-sec\" data-sec=") == 7
    assert html.count('" open><summary>') == 7
