from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from app.fin_model import check_model
from tests.fin_model.sample_model import forecast

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "static" / "js"


def _sample_res() -> dict[str, Any]:
    doc = {
        "schemaVersion": "2.0",
        "meta": {
            "code": "9556",
            "companyName": "INTLOOP",
            "asOfDate": "2026-12-13",
            "fiscalYearEndMonth": 7,
            "consolidation": "consolidated",
            "sources": [
                {"title": "FY27/7 1Q決算説明資料", "date": "2026-12-11", "note": "p.11-14 人員推移"},
            ],
        },
        "horizon": {
            "startQuarter": "2025-3Q",
            "actualThrough": "2027-1Q",
            "endQuarter": "2029-4Q",
            "currentFy": "FY27",
        },
        "theses": [
            {
                "id": "hiring_pace",
                "title": "コンサル採用ペースと採用費のトレードオフ",
                "hypothesis": "採用単価上昇で純増が鈍化すると足元の販管費は浮くが、4Q以降の売上天井を下押しする",
                "evidence": "1Q説明資料 p.14、および同業SES各社の採用費率上昇",
                "nextQuarterCheck": "2027-2Q末の人員が 810 人未満なら来期売上成長前提を引き下げる",
                "rowIds": ["hires", "active_hc", "sga_recruiting"],
            },
            {
                "id": "margin_leverage",
                "title": "稼働率改善による限界利益レバレッジ",
                "hypothesis": "稼働率が88%超に定着すると固定販管費が吸収され営業利益率が10%台へ切り上がる",
                "evidence": "直近4Qの粗利率推移と固定販管費の鈍化傾向",
                "nextQuarterCheck": "2027-2Qの粗利率が31%を維持できるか確認する",
                "rowIds": ["utilization", "gross_profit", "operating_income"],
            },
        ],
        "plAnchors": {
            "net_sales": {"formula": "active_hc * utilization * monthly_price * 3", "basis": "稼働人員×稼働率×月単価×3か月"},
            "gross_profit": {"formula": "net_sales - cogs_var - cogs_fixed", "basis": "売上 − 外注変動原価 − 社内固定原価"},
            "sga": {"formula": "sga_fixed + sga_recruiting", "basis": "固定販管費 ＋ 採用・教育費"},
            "operating_income": {"formula": "gross_profit - sga", "basis": "粗利 − 販管費"},
            "net_income": {"formula": "operating_income * 0.68", "basis": "営業利益 × (1 − 実効税率32%)"},
            "eps": {"formula": "net_income * 1000000 / market(\"netShares\")", "basis": "純利益 ÷ 自己株控除後株式数"},
        },
        "actualOverrides": {
            "2026-2Q": {
                "net_sales": {"value": 6400.0, "reason": "決算期変更に伴う3か月組替値（説明資料p.35）"},
            },
        },
        "rows": [
            {
                "id": "cogs_var",
                "label": "外注変動原価",
                "block": "pl_breakdown",
                "parentAnchor": "gross_profit",
                "kind": "formula",
                "unit": "jpy_m",
                "agg": "sum",
                "formula": "net_sales * 0.66",
                "basis": "フリーランス報酬率（売上比66%）",
            },
            {
                "id": "cogs_fixed",
                "label": "社内固定原価",
                "block": "pl_breakdown",
                "parentAnchor": "gross_profit",
                "kind": "input",
                "unit": "jpy_m",
                "agg": "sum",
                "values": {
                    "2026-3Q": 200, "2026-4Q": 205, "2027-1Q": 210,
                    "2027-2Q": 215, "2027-3Q": 220, "2027-4Q": 220,
                    "FY28": 920, "FY29": 980,
                },
                "basis": "正社員デリバリー固定人件費",
                "step": 10,
            },
            {
                "id": "sga_fixed",
                "label": "固定販管費",
                "block": "pl_breakdown",
                "parentAnchor": "sga",
                "kind": "input",
                "unit": "jpy_m",
                "agg": "sum",
                "values": {
                    "2026-3Q": 1320, "2026-4Q": 1350, "2027-1Q": 1380,
                    "2027-2Q": 1400, "2027-3Q": 1420, "2027-4Q": 1440,
                    "FY28": 5900, "FY29": 6200,
                },
                "basis": "本社人件費・地代家賃",
                "step": 20,
            },
            {
                "id": "sga_recruiting",
                "label": "採用・教育費",
                "block": "pl_breakdown",
                "parentAnchor": "sga",
                "kind": "formula",
                "unit": "jpy_m",
                "agg": "sum",
                "formula": "hires * 5",
                "basis": "採用1人あたり5百万円（エージェント費含む）",
            },
            {
                "id": "active_hc",
                "label": "稼働人員",
                "block": "kpi",
                "kind": "input",
                "unit": "count",
                "agg": "end",
                "values": {
                    "2026-3Q": 720, "2026-4Q": 750, "2027-1Q": 780,
                    "2027-2Q": 820, "2027-3Q": 860, "2027-4Q": 900,
                    "FY28": 1020, "FY29": 1150,
                },
                "basis": "期末正社員＋常駐フリーランス稼働人数",
                "step": 20,
            },
            {
                "id": "hires",
                "label": "四半期採用数",
                "block": "kpi",
                "parentId": "active_hc",
                "kind": "input",
                "unit": "count",
                "agg": "sum",
                "values": {
                    "2026-3Q": 42, "2026-4Q": 45, "2027-1Q": 38,
                    "2027-2Q": 50, "2027-3Q": 55, "2027-4Q": 55,
                    "FY28": 220, "FY29": 240,
                },
                "basis": "下期採用回復見込み（同業採用難を考慮し保守的）",
                "step": 5,
            },
            {
                "id": "utilization",
                "label": "稼働率",
                "block": "kpi",
                "kind": "input",
                "unit": "pct",
                "agg": "avg",
                "values": {
                    "2026-3Q": 0.87, "2026-4Q": 0.875, "2027-1Q": 0.88,
                    "2027-2Q": 0.885, "2027-3Q": 0.89, "2027-4Q": 0.895,
                    "FY28": 0.90, "FY29": 0.905,
                },
                "basis": "案件引き合い堅調で89%前後を維持",
                "step": 0.005,
            },
            {
                "id": "monthly_price",
                "label": "月単価",
                "block": "kpi",
                "kind": "input",
                "unit": "jpy_m",
                "agg": "avg",
                "values": {
                    "2026-3Q": 3.85, "2026-4Q": 3.90, "2027-1Q": 3.95,
                    "2027-2Q": 4.00, "2027-3Q": 4.05, "2027-4Q": 4.10,
                    "FY28": 4.20, "FY29": 4.35,
                },
                "basis": "DX案件シフトによる単価改定",
                "step": 0.1,
            },
        ],
        "scenarios": [
            {
                "id": "hiring_slowdown",
                "label": "採用難継続ケース",
                "description": "下期以降も採用数が直近1Q並み（38人/Q）に留まる場合",
                "overrides": {
                    "hires": {"2027-2Q": 38, "2027-3Q": 38, "2027-4Q": 38, "2028-1Q": 40, "2028-2Q": 40, "2028-3Q": 40, "2028-4Q": 40},
                    "active_hc": {"2027-2Q": 800, "2027-3Q": 820, "2027-4Q": 840, "FY28": 910, "FY29": 980},
                },
            },
        ],
    }
    focus = forecast("hires", 20, 70)
    doc["nextQuarter"] = focus["nextQuarter"]
    doc["scenarios"] += focus["scenarios"]
    market = {
        "price": 4820.0,
        "asOfPrice": 4750.0,
        "netShares": 9500000.0,
        "marketCapM": 45790.0,
        "cashM": 6800.0,
        "debtM": 1600.0,
        "netCashM": 5200.0,
        "latestBsDate": "2026-10-31",
    }
    actuals = {
        "quarters": {
            "2025-3Q": {"net_sales": 5600.0, "gross_profit": 1700.0, "sga": 1200.0, "operating_income": 500.0, "net_income": 340.0, "eps": 35.79},
            "2025-4Q": {"net_sales": 5900.0, "gross_profit": 1800.0, "sga": 1240.0, "operating_income": 560.0, "net_income": 380.0, "eps": 40.00},
            "2026-1Q": {"net_sales": 6100.0, "gross_profit": 1870.0, "sga": 1280.0, "operating_income": 590.0, "net_income": 401.0, "eps": 42.21},
            "2026-2Q": {"net_sales": 6200.0, "gross_profit": 1950.0, "sga": 1310.0, "operating_income": 640.0, "net_income": 435.0, "eps": 45.79},
            "2026-3Q": {"net_sales": 7250.0, "gross_profit": 2250.0, "sga": 1520.0, "operating_income": 730.0, "net_income": 496.0, "eps": 52.21},
            "2026-4Q": {"net_sales": 7700.0, "gross_profit": 2410.0, "sga": 1580.0, "operating_income": 830.0, "net_income": 564.0, "eps": 59.37},
            "2027-1Q": {"net_sales": 8200.0, "gross_profit": 2580.0, "sga": 1570.0, "operating_income": 1010.0, "net_income": 687.0, "eps": 72.32},
        },
        "guidance": {
            "fy": "FY27",
            "net_sales": 37000.0,
            "operating_income": 4900.0,
            "net_income": 3330.0,
            "eps": 350.53,
            "ranges": {
                "net_sales": [36000.0, 38000.0],
                "operating_income": [4500.0, 5300.0],
            },
        },
        "postSaveQuarters": [],
    }
    checked = check_model(doc, market=market, actuals=actuals)
    assert checked.model is not None, checked.issues
    return {
        "code": "95560",
        "revision": 2,
        "saved_at": "2026-12-13T09:30:00+09:00",
        "creator_ai": "Claude Opus",
        "author_ai": "Gemini",
        "revisions": [
            {"revision": 1, "saved_at": "2026-12-10T18:00:00+09:00", "author_ai": "Claude Opus"},
            {"revision": 2, "saved_at": "2026-12-13T09:30:00+09:00", "author_ai": "Gemini"},
        ],
        "doc": checked.model.doc,
        "plan": checked.model.plan,
        "market": market,
        "actuals": actuals,
        "computed": checked.computed,
        "issues": [i.to_dict() for i in checked.issues],
    }


_NODE = r"""
const fs = require("fs"), vm = require("vm"), path = require("path");
const elements = {};
global.document = {
  querySelector(sel){ return elements[sel] || (sel.startsWith("#earn-") || sel.startsWith("#en-") || sel.startsWith("#cal-") ? {addEventListener(){}} : null); },
  addEventListener(){},
  querySelectorAll(){ return []; },
};
global.window = {addEventListener(){}};
global.ResizeObserver = class { observe(){} };
for(const f of ["api.js", "earnings.js", "markdown.js", "stock-fs-chart.js", "stock-model-eval.js", "stock-model.js", "stock-model-report.js"]){
  vm.runInThisContext(fs.readFileSync(path.join(process.argv[1], f), "utf8"), {filename: f});
}

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const out = {};
for(const [name, src] of Object.entries(input.calls)){
  out[name] = new Function("res", "elements", src)(input.res, elements);
}
console.log(JSON.stringify(out));
"""


def _run(src: str, res: dict[str, Any] | None = None) -> Any:
    env = {**os.environ, "PATH": f"/home/azureuser/.local/bin:{os.environ.get('PATH', '')}"}
    payload = {"res": res or _sample_res(), "calls": {"r": src}}
    out = subprocess.run(
        ["node", "-e", _NODE, str(JS)],
        input=json.dumps(payload),
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return json.loads(out.stdout)["r"]


def test_モデルのタブと作成AIは社名を表示せず番号を保つ():
    got = _run(r"""const name = "Claude Sonnet 5.10";
        const m = {model_key: name, author_ai: name, creator_ai: "google/gemini-2.5-pro",
                   revision: 2, saved_at: "2026-12-14T10:00:00", annual: {}};
        return {nav: modelNavHtml({models: [m]}, null, modelFreshState()),
                summary: modelSummaryHtml({models: [m]}), authors: modelAuthorsHtml(m)};""")
    assert 'data-open-model="Claude Sonnet 5.10"' in got["nav"] and ">sonnet<" in got["nav"]
    assert ">sonnet ▸" in got["summary"] and 'title="Claude Sonnet 5.10' in got["summary"]
    assert "初版AI gemini-2.5-pro" in got["authors"]
    assert "この版AI Claude Sonnet 5.10" in got["authors"]


def test_数値フォーマットとパースとラベル変換の規則() -> None:
    got = _run(
        r"""return {
          fmt: [
            modelFmt(1234567.4, "jpy_m"), modelFmt(-0.2, "jpy_m"), modelFmt(0.25821, "pct"),
            modelFmt(36.2, "ratio"), modelFmt(520, "days"), modelFmt(94286400, "count"),
            modelFmt(23318, "jpy"), modelFmt(1003.27, "jpy"), modelFmt(87.5, "jpy"),
            modelFmt(null, "pct"), modelFmt(-0.00001, "pct"),
          ],
          signed: [
            modelFmtSigned(850, "jpy_m"), modelFmtSigned(-120, "jpy_m"), modelFmtSigned(0, "jpy_m"),
            modelFmtSigned(0.025, "pct"), modelFmtSigned(-0.005, "pct"),
          ],
          mult: [modelFmtMult(18.54), modelFmtMult(null)],
          parse: [
            modelParse("６２", "pct"), modelParse("1,250", "jpy_m"),
            modelParse(" ", "pct"), modelParse("abc", "pct"), modelParse("−3.5%", "pct"),
          ],
          steps: [
            modelStep({unit: "pct"}), modelStep({unit: "pct", step: 0.01}),
            modelStep({unit: "ratio"}), modelStep({unit: "jpy_m"}), modelStep({unit: "count", step: 5}),
          ],
          labels: [
            modelQuarterLabel("2027-1Q", true), modelQuarterLabel("2027-2Q", false),
            modelFyLabel("FY27", true), modelFyLabel("FY26", false),
          ],
        };"""
    )
    assert got["fmt"] == ["1,234,567", "0", "25.8%", "36.20", "520.0", "94,286,400", "23,318", "1,003", "87.5", "–", "0.0%"]
    assert got["signed"] == ["+850", "−120", "0", "+2.5%", "−0.5%"]
    assert got["mult"] == ["18.5倍", "–"]
    assert got["parse"] == [0.62, 1250, None, None, -0.035]
    assert got["steps"] == [0.005, 0.01, 0.05, 1, 5]
    assert got["labels"] == ["27/1Q", "27/2QE", "FY27E", "FY26"]


def test_数式の日本語変換は全予約関数と行名を解決する() -> None:
    got = _run(
        r"""
        const labels = modelRowLabels(res.doc);
        const text = expr => modelFormulaParts(expr, labels).map(t => t.text).join("");
        return {
          funcs: Object.keys(MODEL_FUNCS).sort(),
          sales: text(res.doc.plAnchors.net_sales.formula),
          eps: text(res.doc.plAnchors.eps.formula),
          gp: text(res.doc.plAnchors.gross_profit.formula),
          marketRowVsFn: modelFormulaParts('market + market("netShares")', {market: "市場規模"}).map(t => t.text).join(""),
          yoyExpr: text("yoy(net_sales) + prev(active_hc)"),
        };"""
    )
    expected_funcs = sorted([
        "prev", "yoy", "lag", "val", "sum", "min", "max",
        "abs", "round", "if", "and", "or", "not", "coalesce", "market",
    ])
    assert got["funcs"] == expected_funcs
    assert got["sales"] == "稼働人員 × 稼働率 × 月単価 × 3"
    assert got["eps"] == '純利益 × 1000000 ÷ 市場データ("netShares")'
    assert got["gp"] == "売上高 − 外注変動原価 − 社内固定原価"
    assert got["marketRowVsFn"] == '市場規模 + 市場データ("netShares")'
    assert got["yoyExpr"] == "前年同期(売上高) + 前期(稼働人員)"


def test_列構成は前期4Qと今期と来期4Q常時展開と再来期通期を並べる() -> None:
    got = _run(
        r"""
        const base = modelColumns(res.doc, res.plan, res.actuals);
        const noGuide = modelColumns(res.doc, res.plan, {...res.actuals, guidance: null});
        return {
          baseKeys: base.map(c => c.key),
          edgeKey: base.find(c => c.edge).key,
          fySepKeys: base.filter(c => c.fySep).map(c => c.key),
          prefixOf: Object.fromEntries(base.filter(c => c.prefixBadge).map(c => [c.key, c.prefixBadge])),
          noGuideKeys: noGuide.map(c => c.key),
        };"""
    )
    assert got["baseKeys"] == [
        "2026-1Q", "2026-2Q", "2026-3Q", "2026-4Q", "2027-1Q",
        "2027-2Q", "2027-3Q", "2027-4Q",
        "FY27", "__guidance__", "__guidance_diff__",
        "2028-1Q", "2028-2Q", "2028-3Q", "2028-4Q", "FY28",
        "FY29",
    ]
    assert got["edgeKey"] == "2027-2Q"
    assert got["fySepKeys"] == ["FY27", "2028-1Q", "FY29"]
    assert got["prefixOf"]["2027-2Q"] == "AI予"
    assert got["prefixOf"]["FY27"] == "AI予"
    assert got["prefixOf"]["2028-1Q"] == "AI予"
    assert got["prefixOf"]["FY28"] == "AI予"
    assert got["prefixOf"]["FY29"] == "AI予"
    assert "2026-1Q" not in got["prefixOf"] and "__guidance__" not in got["prefixOf"]
    assert "__guidance__" not in got["noGuideKeys"]
    assert "__guidance_diff__" not in got["noGuideKeys"]


def test_行構成は上段PLと内訳常時展開と下段KPIの順で利益率は同行統合() -> None:
    got = _run(
        r"""
        const open = modelSheetRows(res.doc);
        const ifrsDoc = JSON.parse(JSON.stringify(res.doc));
        delete ifrsDoc.plAnchors.gross_profit;
        delete ifrsDoc.plAnchors.sga;
        ifrsDoc.rows = ifrsDoc.rows.filter(r => r.block === "kpi");
        const ifrs = modelSheetRows(ifrsDoc);
        return {
          open: open.map(x => [x.type, x.id]),
          marginAnchors: open.filter(x => x.type === "anchor" && x.hasMargin).map(x => x.id),
          ifrsAnchors: ifrs.filter(x => x.type === "anchor").map(x => x.id),
        };"""
    )
    assert got["open"] == [
        ["sec", "__sec_pl__"],
        ["anchor", "net_sales"],
        ["anchor", "gross_profit"],
        ["row", "cogs_var"],
        ["row", "cogs_fixed"],
        ["anchor", "sga"],
        ["row", "sga_fixed"],
        ["row", "sga_recruiting"],
        ["anchor", "operating_income"],
        ["anchor", "net_income"],
        ["anchor", "eps"],
        ["sec", "__sec_kpi__"],
        ["row", "active_hc"],
        ["row", "hires"],
        ["row", "utilization"],
        ["row", "monthly_price"],
    ]
    assert got["marginAnchors"] == ["gross_profit", "sga", "operating_income"]
    assert got["ifrsAnchors"] == ["net_sales", "operating_income", "net_income", "eps"]


def test_上書きはシナリオに編集を重ね通期編集は同年度の個別Qを上書きする() -> None:
    got = _run(
        r"""
        const base = modelCompute(res.doc, res.plan, "", {}, res.market, res.actuals);
        const scen = modelCompute(res.doc, res.plan, "hiring_slowdown", {}, res.market, res.actuals);
        const merged = modelMergeOverrides(res.doc, res.plan, "hiring_slowdown", {hires: {FY28: 260}});
        const edited = modelCompute(res.doc, res.plan, "hiring_slowdown", {hires: {FY28: 260}}, res.market, res.actuals);
        const saved = JSON.parse(JSON.stringify(base.computed));
        const same = modelMismatch(res.doc, res.plan, saved, res.market, res.actuals);
        saved.quarters.net_sales["2027-2Q"] += 100;
        saved.annuals.FY28.operating_income -= 50;
        const differ = modelMismatch(res.doc, res.plan, saved, res.market, res.actuals);
        return {
          baseFy28Hires: base.computed.annuals.FY28.hires,
          scenFy28Hires: scen.computed.annuals.FY28.hires,
          mergedHires: merged.hires,
          editedFy28Hires: edited.computed.annuals.FY28.hires,
          basePer28: base.computed.valuations.FY28.per,
          editedPer28: edited.computed.valuations.FY28.per,
          same, differ,
        };"""
    )
    assert got["baseFy28Hires"] == 220
    assert got["scenFy28Hires"] == 160
    assert "2028-1Q" not in got["mergedHires"] and got["mergedHires"]["FY28"] == 260
    assert got["mergedHires"]["2027-2Q"] == 38
    assert abs(got["editedFy28Hires"] - 260) < 1e-9
    assert got["editedPer28"] != got["basePer28"]
    assert got["same"] == 0
    assert got["differ"] == 2


def test_ヘッダー帯は株価併記とバリュエーション推移と会社計画比を出し弱気と強気を表示する() -> None:
    got = _run(
        r"""
        const st = modelFreshState();
        const c0 = modelCompute(res.doc, res.plan, "", {}, res.market, res.actuals);
        const html0 = modelStripHtml(res, c0, st);
        st.edits = {active_hc: {"2027-2Q": 900}};
        const c1 = modelCompute(res.doc, res.plan, "", st.edits, res.market, res.actuals);
        const html1 = modelStripHtml(res, c1, st);
        const authors = [
          modelAuthorsHtml({revision: 1, creator_ai: "Opus", author_ai: "Opus"}),
          modelAuthorsHtml({revision: 2, creator_ai: "Opus", author_ai: "Codex <GPT>"}),
          modelAuthorsHtml({revision: 3, creator_ai: "Opus", author_ai: null}),
        ];
        return {html0, html1, authors};"""
    )
    assert "4,820円" in got["html0"] and "基準時 4,750円" in got["html0"]
    assert "45,790百万" in got["html0"] and "+5,200百万" in got["html0"] and "2026-10-31" in got["html0"]
    assert "FY27E" in got["html0"] and "FY28E" in got["html0"] and "FY29E" in got["html0"]
    assert "PER" in got["html0"] and "EV/営利" in got["html0"]
    assert "会社計画比" in got["html0"] and "36,000〜38,000" in got["html0"]
    assert "基本予想" in got["html0"] and "採用難継続ケース" in got["html0"]
    assert "変更 1件" in got["html1"] and 'id="fm-reset"' in got["html1"] and "fm-val-fy moved" in got["html1"]
    assert all(label in got["html0"] for label in ('id="fm-scen"', "弱気", "強気"))
    assert "作成AI Opus" in got["authors"][0]
    assert "初版AI Opus" in got["authors"][1] and "Codex &lt;GPT&gt;" in got["authors"][1]
    assert "未記録" in got["authors"][2]


def test_最初の仮説を開き関連行チップを表示する() -> None:
    got = _run(
        r"""
        return modelThesesHtml(res.doc, modelRowLabels(res.doc));"""
    )
    assert 'aria-expanded="true" data-thesis-index="0"' in got
    assert 'aria-expanded="false" data-thesis-index="1"' in got
    assert "コンサル採用ペースと採用費のトレードオフ" in got
    assert "仮説" in got and "根拠" in got and "次Q判定" in got
    assert "2027-2Q末の人員が 810 人未満なら来期売上成長前提を引き下げる" in got
    assert 'data-goto="hires"' in got and ">四半期採用数<" in got
    assert 'data-goto="sga_recruiting"' in got and ">採用・教育費<" in got


def test_テーブルは新決算オーバーレイと実績組替と利益率1行統合と行クリック根拠式を描画する() -> None:
    res = _sample_res()
    res["actuals"]["postSaveQuarters"] = ["2027-2Q"]
    res["actuals"]["quarters"]["2027-2Q"] = {
        "net_sales": 9200.0, "gross_profit": 2910.0, "sga": 1620.0,
        "operating_income": 1290.0, "net_income": 877.0, "eps": 92.32,
    }
    res["actuals"]["quarters"]["2026-4Q"]["net_sales"] = 9500.0
    got = _run(
        r"""
        const st = modelFreshState();
        const c = modelCompute(res.doc, res.plan, "", {}, res.market, res.actuals);
        st.quartersVisible = true;
        const closed = modelSheetHtml(res.doc, res.plan, c, res.actuals, st);
        st.openBasis.add("net_sales");
        st.openGroups.add("active_hc");
        const opened = modelSheetHtml(res.doc, res.plan, c, res.actuals, st);
        return {closed, opened};""",
        res,
    )
    closed, opened = got["closed"], got["opened"]
    assert "着地" in closed
    assert "実 9,200" in closed
    assert "fm-bf" not in closed and "data-bf" not in closed and "再現値" not in closed
    assert "組替" in closed and "決算期変更に伴う3か月組替値" in closed
    assert "fm-basis-col" not in closed
    assert 'class="fm-rate"' in closed
    assert 'data-basis="net_sales"' in closed
    assert "fm-basis-row" not in closed
    assert "fm-basis-row" in opened and "稼働人員×稼働率×月単価×3か月" in opened and "稼働人員" in opened
    assert 'data-edit="monthly_price|2027-2Q"' in closed and 'data-toggle-group="active_hc"' in closed
    assert 'data-edit="hires|2027-2Q"' in opened
    assert 'data-edit="hires|FY28"' in opened
    assert 'data-edit="hires|2027-1Q"' not in opened
    assert 'data-edit="cogs_var|2027-2Q"' not in opened
    assert "data-toggle-older" not in closed and "data-toggle-fy" not in closed
    assert "AI予" in closed and "fs-src" not in closed
    assert 'data-col="2028-1Q"' in closed


def test_サマリー比較表と切替ナビとKPI分解ツリーが描画される() -> None:
    got = _run(
        r"""
        const summary = {
          code: "72030",
          currentFy: "FY27",
          fiscalYearEndMonth: 3,
          nextQuarterId: "2027-2Q",
          nextQuarterActual: {net_sales: 9200, gross_profit: 2910, sga: 1620, operating_income: 1290, net_income: 877, eps: 92.32},
          market: {price: 4820, marketCapM: 45790, netCashM: 5200},
          actualQuarters: [
            {id: "2026-2Q", fy: "FY26", values: {net_sales: 8200, gross_profit: 2560, sga: 1510, operating_income: 1050, net_income: 714, eps: 75.16}},
            {id: "2026-3Q", fy: "FY26", values: {net_sales: 8500, gross_profit: 2670, sga: 1550, operating_income: 1120, net_income: 762, eps: 80.21}},
            {id: "2026-4Q", fy: "FY26", values: {net_sales: 8800, gross_profit: 2780, sga: 1590, operating_income: 1190, net_income: 809, eps: 85.16}},
            {id: "2027-1Q", fy: "FY27", values: {net_sales: 9000, gross_profit: 2860, sga: 1600, operating_income: 1260, net_income: 857, eps: 90.21}},
          ],
          guidance: {fy: "FY27", net_sales: 37000, operating_income: 5100, net_income: 3468, eps: 365, ranges: {net_sales: [36000, 38000]}},
          models: [
            {model_key: "anthropic/claude-opus-4-6", revision: 2, saved_at: "2026-12-14T10:00:00", author_ai: "anthropic/claude-opus-4-6",
             nextQuarter: {net_sales: 9180, gross_profit: 2880, sga: 1626, operating_income: 1254, net_income: 853, eps: 89.79},
             annual: {net_sales: 37417, gross_profit: 11833, sga: 6538, operating_income: 5296, net_income: 3601, eps: 379},
             valuation: {per: 12.7, evEbit: 7.7}},
            {model_key: "google/gemini-4-neon", revision: 1, saved_at: "2026-12-14T11:00:00", author_ai: "Gemini Neon",
             nextQuarter: {net_sales: 9350, gross_profit: 2950, sga: 1640, operating_income: 1310, net_income: 890, eps: 93.7},
             annual: {net_sales: 38200, gross_profit: 12200, sga: 6600, operating_income: 5600, net_income: 3800, eps: 400},
             valuation: {per: 12.0, evEbit: 7.2}},
          ],
        };
        const st = modelFreshState();
        const nav = modelNavHtml(summary, null, st);
        const bar = modelSummaryBarHtml();
        const sumHtml = modelSummaryHtml(summary);
        const shortLabels = [
          modelSeriesShortLabel("anthropic/claude-opus-4-6", null),
          modelSeriesShortLabel("anthropic/claude-sonnet-4-6", null),
          modelSeriesShortLabel("google/gemini-4-neon", null),
          modelSeriesShortLabel("default", "Gemini Neon"),
          modelSeriesShortLabel("Gemini Carbon", "Gemini Carbon"),
          modelSeriesShortLabel("Claude Fable 5.2", "Claude Fable 5.2"),
          modelSeriesShortLabel("GPT Astra 6.2", "GPT Astra 6.2"),
          modelSeriesShortLabel("Claude Opus 5.5", "Claude Opus 5.5"),
          modelSeriesShortLabel("xai/grok-4", null),
          modelSeriesShortLabel("openai/gpt-5", null),
          modelSeriesShortLabel("google/gemini-2.5-pro", null),
          modelSeriesShortLabel("default", null),
        ];
        const c = modelCompute(res.doc, res.plan, "", {}, res.market, res.actuals);
        const treeSales = modelKpiTreeHtml(res.doc, res.plan, c, st);
        st.treeView = {x: 12, y: 8, scale: 0.8, fitted: true};
        st.treeSelected = "net_sales";
        const treeSel = modelKpiTreeHtml(res.doc, res.plan, c, st);
        st.treeRoot = "operating_income";
        st.treeSelected = "";
        const treeOp = modelKpiTreeHtml(res.doc, res.plan, c, st);
        return {nav, bar, sumHtml, shortLabels, treeSales, treeSel, treeOp};"""
    )
    assert got["shortLabels"] == ["opus", "sonnet", "neon", "neon", "carbon", "fable", "astra", "opus", "grok", "gpt-5", "2.5-pro", "既定"]
    assert 'data-view="summary"' in got["nav"]
    assert 'data-open-model="anthropic/claude-opus-4-6"' in got["nav"] and ">opus<" in got["nav"]
    assert 'data-open-model="google/gemini-4-neon"' in got["nav"] and ">neon<" in got["nav"]
    for html in (got["nav"], got["sumHtml"]):
        assert "google/" not in re.sub(r'data-[\w-]+="[^"]*"', "", html)
        assert "anthropic/" not in re.sub(r'data-[\w-]+="[^"]*"', "", html)
    assert "金額:百万円" in got["bar"]
    assert "対象期" not in got["bar"] and "株価" not in got["bar"] and "data-sum-mode" not in got["bar"]
    assert "科目（3ヶ月）" in got["sumHtml"]
    assert "26.06" in got["sumHtml"] and "26.09" in got["sumHtml"] and "27.03" in got["sumHtml"]
    assert 'class="qb qb-2Q">2Q<' in got["sumHtml"] and 'class="qb qb-1Q">1Q<' in got["sumHtml"]
    assert 'class="qb qb-fy">通期<' in got["sumHtml"] and 'class="qb qb-fy">通予<' in got["sumHtml"]
    assert "着地" in got["sumHtml"] and "実 9,200" in got["sumHtml"] and "(+20)" in got["sumHtml"]
    assert "opus ▸" in got["sumHtml"] and "neon ▸" in got["sumHtml"]
    assert "claude-opus-4-6" in got["sumHtml"] and "gemini-4-neon" in got["sumHtml"]
    assert "レンジ有" in got["sumHtml"] and "36,000〜38,000" in got["sumHtml"]
    assert 'class="fm-rate"' in got["sumHtml"]
    assert "PER" in got["sumHtml"] and "EV/営業利益" in got["sumHtml"] and "12.7倍" in got["sumHtml"]
    assert "KPI 分解ツリー" in got["treeSales"] and "27/2QE 予想" in got["treeSales"] and 'data-tree-root="net_sales"' in got["treeSales"]
    assert 'data-tree-info="net_sales"' in got["treeSales"] and 'data-tree-info="active_hc"' in got["treeSales"]
    assert "data-tree-fit" in got["treeSales"] and "data-tree-vp" in got["treeSales"]
    assert "data-tree-zoom" not in got["treeSales"]
    assert 'style="transform:translate(12px,8px) scale(0.8)"' in got["treeSel"]
    assert 'data-tree-detail="net_sales"' in got["treeSel"] and "稼働人員×稼働率×月単価×3か月" in got["treeSel"]
    assert 'data-tree-info="operating_income"' in got["treeOp"]
    css = (ROOT / "static" / "css" / "app.css").read_text(encoding="utf-8")
    assert "#st-sub-model .fm-basis-box { position:sticky; left:8px;" in css
    assert "#st-sub-model .fm-ht-viewport { position:relative; overflow:hidden; touch-action:none;" in css


def test_サマリーは1段ヘッダーでYY_MM変換が決算月に合う() -> None:
    got = _run(
        r"""
        const summary = {
          code: "91660", currentFy: "FY27", fiscalYearEndMonth: 1,
          nextQuarterId: "2027-4Q", nextQuarterActual: null,
          actualQuarters: [{id: "2027-3Q", fy: "FY27", values: {net_sales: 57474}}],
          guidance: {fy: "FY27", net_sales: 215000},
          models: [{model_key: "google/gemini-4-neon", revision: 1, saved_at: "2026-12-14T10:00:00",
                    nextQuarter: {net_sales: 53862}, annual: {net_sales: 215000}, valuation: {evEbit: 29.1}}],
        };
        return {
          sumHtml: modelSummaryHtml(summary),
          qym: [
            modelQuarterYM("2027-1Q", 1), modelQuarterYM("2027-4Q", 1),
            modelQuarterYM("2027-1Q", 3), modelQuarterYM("2027-4Q", 3),
            modelQuarterYM("2027-1Q", 7), modelQuarterYM("2027-4Q", 7),
          ],
          fym: [modelFyYM("FY27", 1), modelFyYM("FY27", 3), modelFyYM("FY27", null)],
        };"""
    )
    thead = re.search(r"<thead>(.*?)</thead>", got["sumHtml"], re.S).group(1)
    assert len(re.findall(r"<tr\b", thead)) == 1
    assert "26.10" in thead and "27.01" in thead and ">通予<" in thead and ">neon ▸<" in thead
    assert got["qym"] == ["26.04", "27.01", "26.06", "27.03", "26.10", "27.07"]
    assert got["fym"] == ["27.01", "27.03", "FY27"]


def test_DOM操作で青セル編集とステップ増減と通期展開と折りたたみとシナリオ切替が連動する() -> None:
    got = _run(
        r"""
        const ids = ["#st-sub-model", "#fm-strip", "#fm-warn", "#fm-issues", "#fm-theses", "#fm-tbl", "#fm-pop", "#fm-tip", "#fm-sheet-box"];
        for(const id of ids){
          elements[id] = {innerHTML: "", textContent: "", hidden: false, dataset: {}, style: {}, classList: {remove(){}}};
        }
        const mkTarget = (map) => ({
          closest(sel){ return map[sel] || null; },
        });
        stockModel = modelFreshState();
        stockModel.res = res;
        modelMount(res);
        const beforePer28 = modelCompute(res.doc, res.plan, "", stockModel.edits, res.market, res.actuals).computed.valuations.FY28.per;

        modelAct(mkTarget({"td[data-edit]": {dataset: {edit: "hires|FY28"}}}));
        const popOpen = !elements["#fm-pop"].hidden && elements["#fm-pop"].innerHTML.includes("通期を変更すると予想四半期に自動配分されます");
        modelStepEdit(1);
        const afterStepHires = stockModel.edits.hires.FY28;
        const afterPer28 = modelCompute(res.doc, res.plan, "", stockModel.edits, res.market, res.actuals).computed.valuations.FY28.per;

        const annualOnly = !elements["#fm-tbl"].innerHTML.includes('data-col="2028-1Q"')
          && elements["#fm-tbl"].innerHTML.includes('data-col="FY28"');
        modelAct(mkTarget({"[data-period]": {dataset: {period: "1"}}}));
        modelRender();
        const expandedHasQ = elements["#fm-tbl"].innerHTML.includes('data-col="2028-1Q"');
        const initClosed = !elements["#fm-tbl"].innerHTML.includes('data-row="sga_recruiting"')
          && elements["#fm-tbl"].innerHTML.includes('data-toggle-group="sga"');

        modelAct(mkTarget({"[data-toggle-group]": {dataset: {toggleGroup: "sga"}}}));
        modelRender();
        const openedHasBd = elements["#fm-tbl"].innerHTML.includes('data-row="sga_recruiting"')
          && elements["#fm-tbl"].innerHTML.includes("fm-bd-lbl")
          && elements["#fm-tbl"].innerHTML.includes("fm-bd-val")
          && !elements["#fm-tbl"].innerHTML.includes("└");

        modelAct(mkTarget({"[data-toggle-group]": {dataset: {toggleGroup: "sga"}}}));
        modelRender();
        modelAct(mkTarget({"[data-goto]": {dataset: {goto: "sga_recruiting"}}}));
        const sgaFlashed = elements["#fm-tbl"].innerHTML.includes('data-row="sga_recruiting"')
          && elements["#fm-tbl"].innerHTML.includes("fm-flash");

        modelAct(mkTarget({"[data-scenario]": {dataset: {scenario: "hiring_slowdown"}}}));
        modelRender();
        const scenOn = stockModel.scenario === "hiring_slowdown";

        modelAct(mkTarget({"#fm-reset": {}}));
        modelRender();
        const resetEmpty = Object.keys(stockModel.edits).length === 0;

        return {annualOnly, popOpen, afterStepHires, perChanged: beforePer28 !== afterPer28, expandedHasQ, initClosed, openedHasBd, sgaFlashed, scenOn, resetEmpty};"""
    )
    assert got == {
        "annualOnly": True,
        "popOpen": True,
        "afterStepHires": 225,
        "perChanged": True,
        "expandedHasQ": True,
        "initClosed": True,
        "openedHasBd": True,
        "sgaFlashed": True,
        "scenOn": True,
        "resetEmpty": True,
    }


def test_詳細テーブルは前期4Qと今期と来期4Qと再来期通期を並べる() -> None:
    got = _run(
        r"""
        const st = modelFreshState();
        const c = modelCompute(res.doc, res.plan, "", {}, res.market, res.actuals);
        st.quartersVisible = true;
        return modelSheetHtml(res.doc, res.plan, c, res.actuals, st);"""
    )
    th_count = len(re.findall(r"<th\b", got))
    assert th_count == 18


def test_選んだ仮説の関連項目を含むツリーを開き予想値を併記する() -> None:
    got = _run(
        r"""
        const st = stockModel = modelFreshState();
        st.res = res;
        const c = modelCompute(res.doc, res.plan, "", {}, res.market, res.actuals);
        const tree = () => modelKpiTreeHtml(res.doc, res.plan, c, st);
        const hiring = tree();
        const select = () => modelAct({closest: sel => sel === "[data-thesis-index]"
          ? {dataset: {thesisIndex: "1"}} : null});
        select();
        const margin = tree();
        const cards = modelThesesHtml(res.doc, modelRowLabels(res.doc), st.thesisIndex,
          modelKpiPeriod(res.doc, res.plan, c));
        select();
        return {hiring, margin, cards, closed: tree()};"""
    )
    def related(html: str) -> set[str]:
        return set(re.findall(r'class="[^"]*fm-related[^"]*" data-tree-info="([^"]+)"', html))

    assert related(got["hiring"]) == {"active_hc", "hires", "sga_recruiting"}
    assert related(got["margin"]) == {"operating_income", "gross_profit", "utilization"}
    assert not related(got["closed"])
    assert 'aria-expanded="true" data-thesis-index="1"' in got["cards"]
    assert 'data-goto="utilization">稼働率<strong>88.5%</strong>' in got["cards"]


def test_segment_table_shows_unresearched_business_and_escapes_names():
    html = _run("""
      const plan = {quarters:[{id:'2027-1Q',isActual:true},{id:'2027-2Q',isActual:false}]};
      const items = {'<小売>':{sales:100,profit:10},'全社':{adjustment:true,profit:-1}};
      const segments = {'2027-1Q':{start:'2026-04-01',end:'2026-06-30',items}};
      return modelSegmentsHtml(res.doc, plan, {computed:{quarters:{}}}, {segments});
    """)
    assert "調査 0 / 1" in html and "&lt;小売&gt;" in html and "10.0%" in html
    assert "未調査" in html and "27/2QE" in html


def test_予想値だけの事業別は調査済みと書かない():
    html = _run("""
      const plan = {quarters:[{id:'2027-1Q',isActual:true},{id:'2027-2Q',isActual:false}]};
      const segments = {'2027-1Q':{start:'2026-04-01',end:'2026-06-30',items:{'小売':{sales:100,profit:10}}}};
      const item = {name:'小売',salesRow:'s',profitRow:'p',research:'',evidence:'',nextCheck:'',kpiRows:[],adjustment:false};
      const doc = {...res.doc, segments:{mode:'disclosed',evidence:'',items:[item]}};
      return modelSegmentsHtml(doc, plan, {computed:{quarters:{s:{'2027-2Q':321},p:{'2027-2Q':45}}}}, {segments});
    """)
    assert "予想のみ" in html and "321" in html and "45" in html
    assert "調査" not in html.replace("AI調査</th>", "")


def test_次Qは単独予想と発表後の誤差を表示し出典をエスケープする():
    got = _run(r"""
        const {doc, plan, market, actuals} = res;
        doc.nextQuarter = {drivers: [{rowId:"hires", observed:"<b>実績</b>", source:"月次", published:"2026-12-10",
          assumption:"採用継続", invalidate:"採用停止"}]};
        const c = modelCompute(doc, plan, "", {}, market, actuals);
        const before = modelNextQuarterHtml(res, c, modelFreshState());
        actuals.quarters["2027-2Q"] = {operating_income:0};
        return [before, modelNextQuarterHtml(res, c, modelFreshState())];""")
    assert "次Q予想" in got[0] and "2027-2Q" in got[0] and "実績−試算" not in got[0]
    assert "実績−試算" in got[1] and "前年同期差" in got[1]
    assert "&lt;b&gt;実績&lt;/b&gt;" in got[1] and "採用停止" in got[1]


def test_次Qの単独表が売上比と前年同期比と前Q比を概要と同じ書式で示す():
    html = _run(r"""
        const {doc, plan, market, actuals} = res;
        const c = modelCompute(doc, plan, "", {}, market, actuals);
        const periods = ["2026-2Q", "2027-1Q", "2027-2Q"];
        for(const [id, values] of Object.entries({
          net_sales:[273804, 477727, 530969], operating_income:[113571, 266819, 279211],
          gross_profit:[169708, 339825, 364711], net_income:[78713, 193303, 204554],
          sga:[56196, 73243, 85500], eps:[108.41, 267.72, 283.33],
        })){
          periods.forEach((q, i) => { c.computed.quarters[id][q] = values[i]; });
        }
        actuals.quarters = {};
        return modelNextQuarterHtml(res, c, modelFreshState());""")
    assert 'class="sheet fin"' in html
    assert "<th>粗利</th><th>販管費</th><th>営利</th>" in html
    annual, quarter = html.split("前年同期差")[1].split("前Q差")
    assert all(x in annual for x in ["前年同期比", "+257,165", "+93.9%", "+29,304", "+52.1%", "2.5倍", "+174.92"])
    assert all(x in quarter for x in ["前Q比", "+53,242", "+11.1%", "+12,257", "+16.7%", "+4.6%", "+15.61"])
    assert all(x in html for x in ["(68.7%)", "(52.6%)", "(38.5%)", "(20.5%)", "(15.3%)", "(16.1%)"])
    assert "NaN" not in html and "Infinity" not in html


def test_次Qの増減率は未開示とゼロと赤字を区別する():
    out = _run(r"""
        return [[10,null],[null,10],[10,0,"net_sales"],[10,-1],[-1,5],[-2,-3],[90,100],[200,100]]
          .map(([cur, ref, id]) => modelGrowthHtml(cur, ref, id || "operating_income"));""")
    assert out[:3] == ["–"] * 3
    assert [re.sub("<[^>]+>", "", s) for s in out[3:]] == ["黒転", "赤転", "赤継", "-10.0%", "2.0倍"]


def test_来期の途中まで入力した予想は通期列なしで表示する() -> None:
    keys = _run(r"""
        const plan = {...res.plan,
          quarters: res.plan.quarters.filter(q => q.id <= "2028-1Q"),
          annuals: res.plan.annuals.filter(a => a.id <= "FY27")};
        return modelColumns(res.doc, plan, res.actuals).map(c => c.key);
    """)
    assert keys[-1] == "2028-1Q"
    assert "FY28" not in keys
