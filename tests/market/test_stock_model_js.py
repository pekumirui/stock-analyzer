from __future__ import annotations

import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.fin_model import Model, Facts, check_model, evaluate_model

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "static" / "js"
LASERTEC = ROOT / "tests" / "fin_model" / "lasertec_6920.json"
FORECAST = ["FY27E", "FY28E", "FY29E", "FY30E", "FY31E"]

_NODE = r"""
const fs = require("fs"), vm = require("vm"), path = require("path");
global.document = {querySelectorAll(){ return []; }};
for(const f of ["api.js", "stock-model-eval.js", "stock-fs-chart.js", "stock-model.js"]){
  vm.runInThisContext(fs.readFileSync(path.join(process.argv[1], f), "utf8"), {filename: f});
}
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const out = {};
for(const [name, src] of Object.entries(input.calls)) out[name] = new Function("doc", "plan", "values", src)(input.doc, input.plan, input.values);
console.log(JSON.stringify(out));
"""


@lru_cache(maxsize=1)
def _lasertec() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    check = check_model(json.loads(LASERTEC.read_text(encoding="utf-8")), Facts())
    assert check.model is not None
    return check.model.doc, check.model.plan, check.computed


def _run(**calls: str) -> dict[str, Any]:
    doc, plan, values = _lasertec()
    payload = {"doc": doc, "plan": plan, "values": values, "calls": calls}
    out = subprocess.run(["node", "-e", _NODE, str(JS)], input=json.dumps(payload), check=True,
                         capture_output=True, text=True)
    return json.loads(out.stdout)


def test_数の書き方は単位で決まり_nullは横棒() -> None:
    got = _run(fmt="""return [
      modelFmt(1234567.4, "jpy_m"), modelFmt(-0.2, "jpy_m"), modelFmt(0.25821, "pct"), modelFmt(36.2, "ratio"),
      modelFmt(520, "days"), modelFmt(94286400, "count"), modelFmt(23318, "jpy"), modelFmt(1003.27, "jpy"),
      modelFmt(87.5, "jpy"), modelFmt(null, "pct"), modelFmt(-0.00001, "pct"),
      modelFmt(1457.2560624, "jpy"), modelFmt(-150.5, "jpy"), modelFmt(99.996, "jpy"), modelFmt(12.3456, "jpy"), modelFmt(-3, "jpy"),
      modelDeltaText(0.02, "pct", 0.01), modelDeltaText(-0.005, "pct", 0.005), modelDeltaText(0, "pct", 0.0025),
      modelDeltaText(-10, "days", 10)];""")["fmt"]
    assert got == ["1,234,567", "0", "25.8%", "36.20", "520.0", "94,286,400", "23,318", "1,003",
                   "87.5", "–", "0.0%", "1,457", "-151", "100", "12.35", "-3", "+2.0pt", "−0.5pt", "±0.00pt", "−10日"]


def test_上書きはシナリオの上に利用者のずらしとセルを重ね_シナリオを替えても残る() -> None:
    got = _run(ov="""
      const edits = {gross_margin: {FY28E: 0.62}, terminal_growth: 0.03};
      const shifts = {rev_growth: 0.01};
      const bull = modelCompute(doc, plan, "bull", edits, shifts);
      const bear = modelCompute(doc, plan, "bear", edits, shifts);
      return {bull: bull.overrides, bear: bear.overrides, count: modelEditCount(edits, shifts),
        none: modelEditCount({}, {rev_growth: 0})};""")["ov"]
    assert got["bull"]["rev_growth"] == {"FY27E": 0.268216369829, "FY28E": 0.23, "FY29E": 0.16, "FY30E": 0.11, "FY31E": 0.09}
    assert got["bull"]["gross_margin"] == {"FY28E": 0.62, "FY29E": 0.6, "FY30E": 0.6, "FY31E": 0.6}
    assert got["bull"]["wacc"] == 0.084
    assert got["bull"]["terminal_growth"] == 0.03
    assert got["bear"]["rev_growth"] == {"FY27E": 0.11, "FY28E": 0.06, "FY29E": 0.04, "FY30E": 0.03, "FY31E": 0.03}
    assert got["bear"]["gross_margin"]["FY28E"] == 0.62
    assert got["bear"]["gross_margin"]["FY27E"] == 0.53
    assert got["bear"]["terminal_growth"] == 0.03
    assert got["count"] == 3
    assert got["none"] == 0


def test_画面の計算はPythonのエンジンと全セル一致し_食い違いを数える() -> None:
    doc, plan, _ = _lasertec()
    edits = json.dumps({"gross_margin": {"FY28E": 0.62}, "wacc": 0.08})
    got = _run(r="""
      const c = modelCompute(doc, plan, "bull", EDITS, {dio: -20});
      const changed = JSON.parse(JSON.stringify(values));
      changed.share_price = changed.share_price + 1;
      changed.revenue.FY28E = 0;
      return {values: c.values, overrides: c.overrides, same: modelMismatch(doc, plan, values),
        differ: modelMismatch(doc, plan, changed)};""".replace("EDITS", edits))["r"]
    assert got["same"] == 0
    assert got["differ"] == 2
    python = evaluate_model(Model(doc, plan), overrides=got["overrides"]).values
    assert got["values"] == json.loads(json.dumps(python))
    assert got["overrides"]["dio"] == {p: v - 20 for p, v in zip(FORECAST, [520, 480, 450, 430, 420])}


def test_期間行のスライダーの幅は結果がminとmaxに収まる範囲() -> None:
    got = _run(r="""return [
      modelShiftRange({min: -0.2, max: 0.5, step: 0.01}, [0.2582163698288391, 0.18, 0.12, 0.08, 0.06]),
      modelShiftRange({min: 300, max: 600, step: 10}, [520, 480, 450, 430, 420]),
      modelShiftRange({min: 0.1, max: 0.2, step: 0.01}, [0.05, 0.3]),
      modelShiftRange({min: 0.1, max: 0.2, step: 0.01}, [0.5, null]),
      modelShiftRange({min: 0, max: 1, step: 0.1}, [null, null])];""")["r"]
    assert got == [
        {"lo": -0.26, "hi": 0.24, "step": 0.01},
        {"lo": -120, "hi": 80, "step": 10},
        {"lo": 0, "hi": 0.15, "step": 0.01},
        {"lo": -0.4, "hi": 0, "step": 0.01},
        {"lo": 0, "hi": 0, "step": 0.1},
    ]


def test_感度分析はいまの上書きの上で計算し_いちばん近いマスを指す() -> None:
    doc, plan, _ = _lasertec()
    got = _run(r="""
      const c = modelCompute(doc, plan, "base", {wacc: 0.08}, {rev_growth: 0.05});
      return {sens: modelSensitivity(doc, plan, c.overrides, c.values), overrides: c.overrides};""")["r"]
    s = doc["sensitivity"]
    model = Model(doc, plan)
    for i in (0, 6):
        for j in (0, 4):
            over = {**got["overrides"], "wacc": s["rowParam"]["values"][i], "terminal_growth": s["colParam"]["values"][j]}
            assert got["sens"]["cells"][i][j] == evaluate_model(model, overrides=over).values["share_price"]
    assert got["sens"]["near"] == [1, 2]
    base = _run(r="const c = modelCompute(doc, plan, 'base', {}, {}); return modelSensitivity(doc, plan, c.overrides, c.values).near;")["r"]
    assert base == [3, 2]


def test_数式は行idを行の名前に置き換えて読める形にする() -> None:
    got = _run(r="""
      const labels = Object.fromEntries(doc.rows.map(r => [r.id, r.label]));
      const text = id => modelFormulaParts(doc.rows.find(r => r.id === id).formula, labels).map(t => t.text).join("");
      return [text("revenue"), text("other_current_assets"), text("op_income"),
        modelFormulaParts("if(a >= 1, b, c)", {a: "A", b: "B", c: "C"})];""")["r"]
    assert got[0] == "四捨五入(前期(売上高) × (1 + 売上高成長率), 0)"
    assert got[1] == '期の値(その他の流動資産, "FY26")'
    assert got[2] == "売上総利益 - 販売費及び一般管理費"
    assert got[3] == [{"text": "もし", "fn": "if"}, {"text": "("}, {"text": "A", "row": "a"}, {"text": " "}, {"text": ">="},
                      {"text": " "}, {"text": "1"}, {"text": ","}, {"text": " "}, {"text": "B", "row": "b"}, {"text": ","},
                      {"text": " "}, {"text": "C", "row": "c"}, {"text": ")"}]


def test_数式を読む表示はエンジンの関数を全部日本語の名前で読む() -> None:
    from app.fin_model.formula import FUNCTIONS

    named = _run(r="return Object.keys(MODEL_FUNCS);")["r"]
    assert sorted(named) == sorted(FUNCTIONS)


def test_行は文書の並びのままで_子が先でも親で畳める() -> None:
    got = _run(r="""
      const bs = doc.rows.filter(r => r.sectionId === "bs");
      const view = folded => modelTableRows(bs, new Set(folded)).filter(x => !x.hidden).map(x => [x.row.id, x.depth, x.parent, x.folded]);
      return {open: view([]), folded: view(["current_assets"])};""")["r"]
    ids = [r[0] for r in got["open"]]
    assert ids[:5] == ["cash", "receivables", "inventory", "other_current_assets", "current_assets"]
    assert got["open"][0] == ["cash", 1, False, False]
    assert got["open"][4] == ["current_assets", 0, True, False]
    folded = [r[0] for r in got["folded"]]
    assert folded[:2] == ["current_assets", "ppe"]
    assert ["current_assets", 0, True, True] in got["folded"]
    assert len(folded) == len(ids) - 4


def test_KPIは現在株価比と前の期比を添え_scalar行は期を持たない() -> None:
    got = _run(r="""
      const c = modelCompute(doc, plan, "base", {wacc: 0.08}, {});
      return modelKpis(doc, c.values, c.base);""")["r"]
    price = next(k for k in got if k["rowId"] == "share_price")
    assert price["periodId"] is None
    assert price["changed"] is True
    assert price["compare"]["label"] == "現在株価比"
    assert abs(price["compare"]["ratio"] - (price["value"] / 36360 - 1)) < 1e-12
    op = next(k for k in got if k["rowId"] == "op_income")
    assert op["periodId"] == "FY27E"
    assert op["compare"]["label"] == "FY26.6比"
    assert op["changed"] is False
    assert next(k for k in got if k["rowId"] == "per_forward")["compare"] is None


def test_チェック行の外れを数える() -> None:
    got = _run(r="""
      const ok = modelChecks(doc, values);
      const bad = JSON.parse(JSON.stringify(values));
      bad.bs_balance_check.FY29E = 5;
      bad.bs_balance_check.FY22 = -0.5;
      return {ok, bad: modelChecks(doc, bad)};""")["r"]
    assert got["ok"] == {"rows": 1, "failed": []}
    assert got["bad"]["failed"] == [{"rowId": "bs_balance_check", "periodId": "FY29E", "value": 5}]


def test_表は全部空の実績の列を出さず_実績と予想を見出しで分ける() -> None:
    got = _run(r="""
      const view = {values, base: values, edits: {gross_margin: {FY28E: 0.62}}, shifts: {}, folded: new Set(), open: "gross_margin",
        edge: "FY27E", labels: Object.fromEntries(doc.rows.map(r => [r.id, r.label]))};
      const rows = sec => doc.rows.filter(r => r.sectionId === sec && !r.isScalar);
      return {ufcf: modelPeriodTableHtml(doc, rows("ufcf"), view), pl: modelPeriodTableHtml(doc, rows("pl"), view),
        drivers: modelPeriodTableHtml(doc, rows("assumptions"), view)};""")["r"]
    heads = lambda html: re.findall(r'data-period="([^"]+)"', html)
    assert heads(got["ufcf"]) == FORECAST
    assert heads(got["pl"])[0] == "FY22"
    assert ">実績<" in got["pl"] and ">会社計画<" in got["pl"] and ">予想<" in got["pl"]
    assert 'data-edit="gross_margin|FY28E"' in got["drivers"]
    assert 'data-edit="gross_margin|FY26"' not in got["drivers"]
    assert 'data-restore="gross_margin|FY28E"' in got["drivers"]
    assert 'class="fm-f"' in got["drivers"]
    assert 'class="fs-sub' in got["pl"] and 'class="fs-tot' in got["pl"]


def test_グラフは単位で目盛りを選び_予想の期に色を敷く() -> None:
    got = _run(r="""
      const m = modelChartModel(doc, doc.charts[0], values);
      const eps = modelChartModel(doc, doc.charts[2], values);
      const old = {periods: [{label: "25.03", sub: "通期"}], series: [{key: "a", name: "a", color: "#000", values: [1e6], kind: "bar", axis: "left", unit: "money"}], stacks: [["a"]]};
      return {units: m.series.map(s => [s.key, s.unit, s.axis, s.kind]), stacks: m.stacks, shade: m.shadeFrom,
        first: m.series[0].values[0], margin: m.series[2].values[0], epsUnit: eps.series[0].unit,
        svgShade: fsChartSvg(m, 600).includes("fsc-shade"), oldShade: fsChartSvg(old, 600).includes("fsc-shade"),
        fmt: [fsChartFmt(1003.27, "yen"), fsChartFmt(36.2, "num"), fsChartFmt(1234567890, "money"), fsChartFmt(12.345, "pct")],
        sub: m.periods.map(p => p.sub)};""")["r"]
    assert got["units"] == [["revenue", "money", "left", "bar"], ["op_income", "money", "left", "bar"], ["op_margin", "pct", "right", "line"]]
    assert got["stacks"] == [["revenue"], ["op_income"]]
    assert got["shade"] == 5
    assert got["first"] == 90379 * 1e6
    assert abs(got["margin"] - 32493 / 90379 * 100) < 1e-9
    assert got["epsUnit"] == "yen"
    assert got["svgShade"] is True
    assert got["oldShade"] is False
    assert got["fmt"] == ["1,003.27 円", "36.2", "1,235 百万円", "12.3%"]
    assert got["sub"] == ["実績"] * 5 + ["会社計画"] + ["予想"] * 4


def test_表示の切り替えはsectionのある表示だけ() -> None:
    got = _run(r="""return {views: modelViews(doc).map(v => v[0]), drivers: modelDriverRows(doc),
      dcf: modelSections(doc, "dcf").map(s => [s.sec.id, s.period.length, s.scalar.length])};""")["r"]
    assert got["views"] == ["summary", "drivers", "statements", "dcf"]
    assert [r["id"] for r in got["drivers"]["featured"]] == ["rev_growth", "gross_margin", "sga_ratio", "dio", "wacc", "terminal_growth"]
    assert len(got["drivers"]["other"]) == 8
    assert got["dcf"] == [["ufcf", 13, 0], ["valuation", 0, 18]]


def test_スライダーの数の入力欄はstepの桁で丸めて出し_pctは100倍の桁で丸める() -> None:
    got = _run(r="""return [modelInputText(0.092092, "pct", 0.0025), modelInputText(0.092092, "pct", 0.001),
      modelInputText(0.05, "pct", 0.01), modelInputText(1234.567, "jpy_m", 10), modelInputText(0.123456, "ratio", 0.05),
      modelInputText(-0.0125, "pct", 0.0025), modelInputText(null, "pct", 0.01), modelInputText(3, "count", 1)];""")["r"]
    assert got == ["9.21", "9.2", "5", "1235", "0.12", "-1.25", "", "3"]


def test_入力の数を読む() -> None:
    got = _run(r="""return [modelParse("６２", "pct"), modelParse("1,250", "jpy_m"), modelParse(" ", "pct"),
      modelParse("abc", "pct"), modelParse("−3.5%", "pct")];""")["r"]
    assert got == [0.62, 1250, None, None, -0.035]


def test_継続価値の比率は警告の有無にかかわらず変更前と現在の値を表示する():
    result = _run(r="""
      doc.valuation = {terminalPvRowId:"pv", enterpriseValueRowId:"ev"};
      const base = {...values, pv:93, ev:100};
      const card = (pv, ev) => modelKpis(doc, {...values, pv, ev}, base).at(-1);
      return [card(75.4, 100), card(93, 100), card(null, 100), card(93, 0), card(93, -10)];
    """)["r"]
    current, saved, *invalid = result
    assert current["label"] == "継続価値の比率" and current["unit"] == "pct"
    assert current["changed"] and current["value"] == 75.4 / 100 and current["was"] == 0.93
    assert not saved["changed"] and saved["value"] == 0.93
    assert all(card["value"] is None for card in invalid)


def test_警告だけのときは要確認を示し同名の行と関数を区別する():
    result = _run(r="""
      const warning = {level:"warning", code:"HIGH_TERMINAL_SHARE"};
      const checks = {rows:1, failed:[]};
      return {card:modelKpisHtml([], checks, [warning]),
        error:modelKpisHtml([], checks, [warning, {level:"error", code:"DIV_ZERO"}]),
        formula:modelFormulaParts('meta + meta ("currentPrice")', {meta:"入力"}).map(t=>t.text).join("")};
    """)["r"]
    assert "要確認 1 件" in result["card"] and "検算行は許容差内" in result["card"]
    assert "計算の error 1 件" in result["error"]
    assert result["formula"] == '入力 + 銘柄情報 ("currentPrice")'


def test_モデルの見出しは初版と選択した版の作成AIを区別する():
    first, changed, unknown = _run(r="""
      return [modelAuthorsHtml({revision:1,creator_ai:"Opus",author_ai:"Opus"}),
              modelAuthorsHtml({revision:2,creator_ai:"Opus",author_ai:"Codex <GPT>"}),
              modelAuthorsHtml({revision:3,creator_ai:"Opus",author_ai:null})];
    """)["r"]
    assert "作成 AI" in first and first.count("Opus") == 1
    assert "初版の AI" in changed and "Opus" in changed and "Codex &lt;GPT&gt;" in changed
    assert "未記録" in unknown and unknown.count("Opus") == 1
