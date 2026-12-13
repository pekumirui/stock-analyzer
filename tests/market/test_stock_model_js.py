from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "static" / "js"


def _sample_res() -> dict[str, Any]:
    quarters = [
        {"id": "2025-3Q", "fy": "FY25", "q": 3, "isActual": True},
        {"id": "2025-4Q", "fy": "FY25", "q": 4, "isActual": True},
        {"id": "2026-1Q", "fy": "FY26", "q": 1, "isActual": True},
        {"id": "2026-2Q", "fy": "FY26", "q": 2, "isActual": True},
        {"id": "2026-3Q", "fy": "FY26", "q": 3, "isActual": True},
        {"id": "2026-4Q", "fy": "FY26", "q": 4, "isActual": True},
        {"id": "2027-1Q", "fy": "FY27", "q": 1, "isActual": True},
        {"id": "2027-2Q", "fy": "FY27", "q": 2, "isActual": False},
        {"id": "2027-3Q", "fy": "FY27", "q": 3, "isActual": False},
        {"id": "2027-4Q", "fy": "FY27", "q": 4, "isActual": False},
        {"id": "2028-1Q", "fy": "FY28", "q": 1, "isActual": False},
        {"id": "2028-2Q", "fy": "FY28", "q": 2, "isActual": False},
        {"id": "2028-3Q", "fy": "FY28", "q": 3, "isActual": False},
        {"id": "2028-4Q", "fy": "FY28", "q": 4, "isActual": False},
        {"id": "2029-1Q", "fy": "FY29", "q": 1, "isActual": False},
        {"id": "2029-2Q", "fy": "FY29", "q": 2, "isActual": False},
        {"id": "2029-3Q", "fy": "FY29", "q": 3, "isActual": False},
        {"id": "2029-4Q", "fy": "FY29", "q": 4, "isActual": False},
    ]
    annuals = [
        {"id": "FY26", "quarterIds": ["2026-1Q", "2026-2Q", "2026-3Q", "2026-4Q"], "hasForecast": False},
        {"id": "FY27", "quarterIds": ["2027-1Q", "2027-2Q", "2027-3Q", "2027-4Q"], "hasForecast": True},
        {"id": "FY28", "quarterIds": ["2028-1Q", "2028-2Q", "2028-3Q", "2028-4Q"], "hasForecast": True},
        {"id": "FY29", "quarterIds": ["2029-1Q", "2029-2Q", "2029-3Q", "2029-4Q"], "hasForecast": True},
    ]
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
        "doc": doc,
        "plan": {"quarters": quarters, "annuals": annuals},
        "market": market,
        "actuals": actuals,
        "computed": None,
        "issues": [],
    }


_NODE = r"""
const fs = require("fs"), vm = require("vm"), path = require("path");
const elements = {};
global.document = {
  querySelector(sel){ return elements[sel] || null; },
  querySelectorAll(){ return []; },
};
global.window = {};
for(const f of ["api.js", "stock-model.js"]){
  vm.runInThisContext(fs.readFileSync(path.join(process.argv[1], f), "utf8"), {filename: f});
}

global.modelEvaluate = function(doc, plan, overrides, market, actuals){
  const ov = overrides || {};
  const mk = Object.assign({price: 1000, netShares: 1000000, marketCapM: 1000, netCashM: 0}, market || {});
  const actQ = (actuals && actuals.quarters) || {};
  const actOv = doc.actualOverrides || {};
  const qs = plan.quarters || [];
  const anns = plan.annuals || [];
  const quarters = {};
  const backfit = {};
  const issues = [];
  const allRows = doc.rows || [];
  const anchors = doc.plAnchors || {};

  function expandRow(row){
    const vals = {};
    const base = Object.assign({}, row.values || {});
    for(const ann of anns){
      if(base[ann.id] != null){
        for(const qId of ann.quarterIds){
          if(base[qId] === undefined) vals[qId] = row.agg === "sum" ? base[ann.id] / 4 : base[ann.id];
        }
      }
    }
    for(const q of qs){
      if(base[q.id] !== undefined) vals[q.id] = base[q.id];
    }
    const rov = ov[row.id] || {};
    for(const ann of anns){
      if(rov[ann.id] != null){
        const fcQs = ann.quarterIds.filter(qId => {
          const q = qs.find(x => x.id === qId);
          return q && !q.isActual;
        });
        if(row.agg === "sum"){
          const actSum = ann.quarterIds.filter(qId => !fcQs.includes(qId)).reduce((s, qId) => s + (vals[qId] || 0), 0);
          const remTarget = rov[ann.id] - actSum;
          const baseSum = fcQs.reduce((s, qId) => s + (vals[qId] || 0), 0);
          for(const qId of fcQs){
            vals[qId] = baseSum !== 0 ? (vals[qId] || 0) / baseSum * remTarget : remTarget / (fcQs.length || 1);
          }
        } else {
          for(const qId of fcQs) vals[qId] = rov[ann.id];
        }
      }
    }
    for(const q of qs){
      if(rov[q.id] !== undefined) vals[q.id] = rov[q.id];
    }
    return vals;
  }

  for(const row of allRows){
    quarters[row.id] = row.kind === "input" ? expandRow(row) : {};
  }
  for(const aid of Object.keys(anchors)) quarters[aid] = {};

  function evalFormula(expr, qId){
    const scope = {market: k => mk[k] ?? null};
    for(const id of Object.keys(quarters)) scope[id] = quarters[id][qId] ?? null;
    try {
      const fn = new Function("s", "with(s){ return (" + expr + "); }");
      const v = fn(scope);
      return typeof v === "number" && Number.isFinite(v) ? v : null;
    } catch(_e){ return null; }
  }

  for(const q of qs){
    const qId = q.id;
    for(const row of allRows){
      if(row.kind !== "input" && row.id === "sga_recruiting"){
        const h = quarters.hires && quarters.hires[qId];
        quarters[row.id][qId] = h != null ? h * 5 : null;
      }
    }
    const modeledSales = quarters.active_hc && quarters.active_hc[qId] != null
      && quarters.utilization && quarters.utilization[qId] != null
      && quarters.monthly_price && quarters.monthly_price[qId] != null
      ? quarters.active_hc[qId] * quarters.utilization[qId] * quarters.monthly_price[qId] * 3 : null;
    const setAnchor = (aid, modeled) => {
      if(!anchors[aid]) return;
      if(q.isActual){
        const actual = actOv[qId] && actOv[qId][aid] ? actOv[qId][aid].value
          : (actQ[qId] && actQ[qId][aid] != null ? actQ[qId][aid] : null);
        quarters[aid][qId] = actual != null ? actual : modeled;
        if(actual != null && modeled != null){
          if(!backfit[qId]) backfit[qId] = {};
          const actualSales = quarters.net_sales[qId];
          const diff = modeled - actual;
          backfit[qId][aid] = {actual, modeled, diff, salesRatioDiff: actualSales ? diff / Math.abs(actualSales) : null};
          if(aid !== "eps" && actualSales && Math.abs(diff) > Math.max(10, Math.abs(actualSales) * 0.05)){
            issues.push({level: "warning", code: "BACKFIT_DRIFT", rowId: aid, periodId: qId, message: "バックフィット差が大きい"});
          }
        }
      } else {
        quarters[aid][qId] = modeled;
      }
    };

    setAnchor("net_sales", modeledSales);
    for(const row of allRows){
      if(row.kind !== "input" && row.id === "cogs_var"){
        const s = quarters.net_sales[qId];
        quarters[row.id][qId] = s != null ? s * 0.66 : null;
      }
    }
    const ns = quarters.net_sales[qId];
    const cv = quarters.cogs_var ? quarters.cogs_var[qId] : null;
    const cf = quarters.cogs_fixed ? quarters.cogs_fixed[qId] : null;
    setAnchor("gross_profit", ns != null && cv != null && cf != null ? ns - cv - cf : null);
    const sf = quarters.sga_fixed ? quarters.sga_fixed[qId] : null;
    const sr = quarters.sga_recruiting ? quarters.sga_recruiting[qId] : null;
    setAnchor("sga", sf != null && sr != null ? sf + sr : null);
    const gp = quarters.gross_profit ? quarters.gross_profit[qId] : null;
    const sg = quarters.sga ? quarters.sga[qId] : null;
    setAnchor("operating_income", gp != null && sg != null ? gp - sg : null);
    const op = quarters.operating_income ? quarters.operating_income[qId] : null;
    setAnchor("net_income", op != null ? op * 0.68 : null);
    const ni = quarters.net_income ? quarters.net_income[qId] : null;
    setAnchor("eps", ni != null && mk.netShares ? ni * 1000000 / mk.netShares : null);
  }

  const annuals = {};
  const valuations = {};
  const g = actuals && actuals.guidance;
  const aggMeta = {};
  for(const aid of Object.keys(anchors)) aggMeta[aid] = "sum";
  for(const r of allRows) aggMeta[r.id] = r.agg;

  for(const ann of anns){
    const rowMap = {};
    for(const [id, agg] of Object.entries(aggMeta)){
      const vs = ann.quarterIds.map(qId => (quarters[id] || {})[qId] ?? null);
      if(agg === "end") rowMap[id] = vs[vs.length - 1];
      else if(vs.some(v => v == null)) rowMap[id] = null;
      else if(agg === "avg") rowMap[id] = vs.reduce((a, b) => a + b, 0) / vs.length;
      else rowMap[id] = vs.reduce((a, b) => a + b, 0);
    }
    annuals[ann.id] = rowMap;
    const epsV = rowMap.eps;
    const opV = rowMap.operating_income;
    const evM = mk.marketCapM != null && mk.netCashM != null ? mk.marketCapM - mk.netCashM : null;
    let guidanceDiff = null;
    if(g && g.fy === ann.id){
      guidanceDiff = {};
      for(const aid of Object.keys(anchors)){
        if(g[aid] != null && rowMap[aid] != null){
          const diff = rowMap[aid] - g[aid];
          guidanceDiff[aid] = {diff, pct: g[aid] ? diff / Math.abs(g[aid]) : null};
        }
      }
    }
    valuations[ann.id] = {
      per: mk.price > 0 && epsV > 0 ? mk.price / epsV : null,
      evM,
      evEbit: evM != null && opV > 0 ? evM / opV : null,
      guidanceDiff,
    };
  }
  return {computed: {quarters, annuals, backfit, valuations}, issues};
};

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


def test_列構成は過去4期と今期通期と来期折りたたみを既定にし展開できる() -> None:
    got = _run(
        r"""
        const base = modelColumns(res.doc, res.plan, res.actuals, {showOlder: false, expandedFys: new Set()});
        const older = modelColumns(res.doc, res.plan, res.actuals, {showOlder: true, expandedFys: new Set()});
        const exp28 = modelColumns(res.doc, res.plan, res.actuals, {showOlder: false, expandedFys: new Set(["FY28"])});
        const noGuide = modelColumns(res.doc, res.plan, {...res.actuals, guidance: null}, {showOlder: false, expandedFys: new Set()});
        return {
          baseKeys: base.map(c => c.key),
          olderFlag: [base[0].toggleOlder, base[0].olderCount],
          edgeKey: base.find(c => c.edge).key,
          fySepKeys: base.filter(c => c.fySep).map(c => c.key),
          olderKeys: older.map(c => c.key),
          exp28Keys: exp28.map(c => c.key),
          noGuideKeys: noGuide.map(c => c.key),
        };"""
    )
    assert got["baseKeys"] == [
        "2026-2Q", "2026-3Q", "2026-4Q", "2027-1Q",
        "2027-2Q", "2027-3Q", "2027-4Q",
        "FY27", "__guidance__", "__guidance_diff__",
        "FY28", "FY29",
    ]
    assert got["olderFlag"] == [True, 3]
    assert got["edgeKey"] == "2027-2Q"
    assert got["fySepKeys"] == ["FY27", "FY28", "FY29"]
    assert got["olderKeys"][:7] == ["2025-3Q", "2025-4Q", "2026-1Q", "2026-2Q", "2026-3Q", "2026-4Q", "2027-1Q"]
    assert got["exp28Keys"][-6:] == ["2028-1Q", "2028-2Q", "2028-3Q", "2028-4Q", "FY28", "FY29"]
    assert "__guidance__" not in got["noGuideKeys"]
    assert "__guidance_diff__" not in got["noGuideKeys"]


def test_行構成は上段PLと対売上比率と内訳折りたたみと下段KPIの順() -> None:
    got = _run(
        r"""
        const open = modelSheetRows(res.doc, new Set());
        const foldSga = modelSheetRows(res.doc, new Set(["anchor:sga"]));
        const foldKpi = modelSheetRows(res.doc, new Set(["active_hc"]));
        const ifrsDoc = JSON.parse(JSON.stringify(res.doc));
        delete ifrsDoc.plAnchors.gross_profit;
        delete ifrsDoc.plAnchors.sga;
        ifrsDoc.rows = ifrsDoc.rows.filter(r => r.block === "kpi");
        const ifrs = modelSheetRows(ifrsDoc, new Set());
        return {
          open: open.map(x => [x.type, x.id]),
          foldSgaIds: foldSga.map(x => x.id),
          foldKpiIds: foldKpi.map(x => x.id),
          ifrsAnchors: ifrs.filter(x => x.type === "anchor" || x.type === "margin").map(x => x.id),
        };"""
    )
    assert got["open"] == [
        ["sec", "__sec_pl__"],
        ["anchor", "net_sales"],
        ["anchor", "gross_profit"],
        ["margin", "gross_profit__margin"],
        ["row", "cogs_var"],
        ["row", "cogs_fixed"],
        ["anchor", "sga"],
        ["margin", "sga__margin"],
        ["row", "sga_fixed"],
        ["row", "sga_recruiting"],
        ["anchor", "operating_income"],
        ["margin", "operating_income__margin"],
        ["anchor", "net_income"],
        ["anchor", "eps"],
        ["sec", "__sec_kpi__"],
        ["row", "active_hc"],
        ["row", "hires"],
        ["row", "utilization"],
        ["row", "monthly_price"],
    ]
    assert "sga_fixed" not in got["foldSgaIds"] and "sga_recruiting" not in got["foldSgaIds"]
    assert "cogs_var" in got["foldSgaIds"]
    assert "hires" not in got["foldKpiIds"] and "active_hc" in got["foldKpiIds"]
    assert got["ifrsAnchors"] == ["net_sales", "operating_income", "operating_income__margin", "net_income", "eps"]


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


def test_ヘッダー帯は株価併記とバリュエーション推移と会社計画比を出しシナリオ空なら欄を出さない() -> None:
    got = _run(
        r"""
        const st = modelFreshState();
        const c0 = modelCompute(res.doc, res.plan, "", {}, res.market, res.actuals);
        const html0 = modelStripHtml(res, c0, st);
        st.edits = {active_hc: {"2027-2Q": 900}};
        const c1 = modelCompute(res.doc, res.plan, "", st.edits, res.market, res.actuals);
        const html1 = modelStripHtml(res, c1, st);
        const noScenRes = JSON.parse(JSON.stringify(res));
        noScenRes.doc.scenarios = [];
        const htmlNoScen = modelStripHtml(noScenRes, c0, modelFreshState());
        const authors = [
          modelAuthorsHtml({revision: 1, creator_ai: "Opus", author_ai: "Opus"}),
          modelAuthorsHtml({revision: 2, creator_ai: "Opus", author_ai: "Codex <GPT>"}),
          modelAuthorsHtml({revision: 3, creator_ai: "Opus", author_ai: null}),
        ];
        return {html0, html1, htmlNoScen, authors};"""
    )
    assert "4,820円" in got["html0"] and "基準時 4,750円" in got["html0"]
    assert "45,790百万" in got["html0"] and "+5,200百万" in got["html0"] and "2026-10-31" in got["html0"]
    assert "FY27E" in got["html0"] and "FY28E" in got["html0"] and "FY29E" in got["html0"]
    assert "PER" in got["html0"] and "EV/営利" in got["html0"]
    assert "会社計画比" in got["html0"] and "36,000〜38,000" in got["html0"]
    assert "基本予想" in got["html0"] and "採用難継続ケース" in got["html0"]
    assert "変更 1件" in got["html1"] and 'id="fm-reset"' in got["html1"] and "fm-val-fy moved" in got["html1"]
    assert 'id="fm-scen"' not in got["htmlNoScen"] and "基本予想" not in got["htmlNoScen"]
    assert "作成AI Opus" in got["authors"][0]
    assert "初版AI Opus" in got["authors"][1] and "Codex &lt;GPT&gt;" in got["authors"][1]
    assert "未記録" in got["authors"][2]


def test_論点カードは4項目を最初から表示し関連行チップを持つ() -> None:
    got = _run(
        r"""
        return modelThesesHtml(res.doc, modelRowLabels(res.doc));"""
    )
    assert "論点1" in got and "論点2" in got
    assert "コンサル採用ペースと採用費のトレードオフ" in got
    assert "仮説" in got and "根拠" in got and "次Q判定" in got
    assert "2027-2Q末の人員が 810 人未満なら来期売上成長前提を引き下げる" in got
    assert 'data-goto="hires"' in got and ">四半期採用数<" in got
    assert 'data-goto="sga_recruiting"' in got and ">採用・教育費<" in got


def test_テーブルは新決算オーバーレイとバックフィット残差と実績組替と右端根拠式を描画する() -> None:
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
        return modelSheetHtml(res.doc, res.plan, c, res.actuals, st);""",
        res,
    )
    assert "実績着地" in got
    assert "実 9,200" in got
    assert "fm-bf" in got and "fm-bf-warn" in got
    assert 'data-bf="net_sales|2026-4Q"' in got
    assert "式による再現値:" in got
    assert "組替" in got and "決算期変更に伴う3か月組替値" in got
    assert "fm-basis-col" in got and "稼働人員" in got and "稼働人員×稼働率×月単価×3か月" in got
    assert 'data-edit="hires|2027-2Q"' in got
    assert 'data-edit="hires|FY28"' in got
    assert 'data-edit="hires|2027-1Q"' not in got
    assert 'data-edit="cogs_var|2027-2Q"' not in got
    assert 'data-toggle-older' in got and "過去3期" in got
    assert 'data-toggle-fy="FY28"' in got and "▸4Q" in got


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

        modelAct(mkTarget({"[data-toggle-fy]": {dataset: {toggleFy: "FY28"}}}));
        modelRender();
        const expandedHasQ = elements["#fm-tbl"].innerHTML.includes('data-col="2028-1Q"');

        modelAct(mkTarget({"[data-fold]": {dataset: {fold: "anchor:sga"}}}));
        modelRender();
        const sgaHidden = !elements["#fm-tbl"].innerHTML.includes('data-row="sga_recruiting"');

        modelAct(mkTarget({"[data-goto]": {dataset: {goto: "sga_recruiting"}}}));
        const sgaReopened = elements["#fm-tbl"].innerHTML.includes('data-row="sga_recruiting"')
          && elements["#fm-tbl"].innerHTML.includes("fm-flash");

        modelAct(mkTarget({"[data-scenario]": {dataset: {scenario: "hiring_slowdown"}}}));
        modelRender();
        const scenOn = stockModel.scenario === "hiring_slowdown";

        modelAct(mkTarget({"#fm-reset": {}}));
        modelRender();
        const resetEmpty = Object.keys(stockModel.edits).length === 0;

        return {popOpen, afterStepHires, perChanged: beforePer28 !== afterPer28, expandedHasQ, sgaHidden, sgaReopened, scenOn, resetEmpty};"""
    )
    assert got == {
        "popOpen": True,
        "afterStepHires": 225,
        "perChanged": True,
        "expandedHasQ": True,
        "sgaHidden": True,
        "sgaReopened": True,
        "scenOn": True,
        "resetEmpty": True,
    }


def test_列数が標準11から14列の範囲に収まる() -> None:
    got = _run(
        r"""
        const st = modelFreshState();
        const c = modelCompute(res.doc, res.plan, "", {}, res.market, res.actuals);
        return modelSheetHtml(res.doc, res.plan, c, res.actuals, st);"""
    )
    th_count = len(re.findall(r"<th\b", got))
    assert 11 <= th_count <= 14
