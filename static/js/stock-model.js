const MODEL_PL_ANCHOR_ORDER = ["net_sales", "gross_profit", "sga", "operating_income", "net_income", "eps"];
const MODEL_ANCHOR_META = {
  net_sales: {label: "売上高", unit: "jpy_m", agg: "sum", main: true},
  gross_profit: {label: "売上総利益", unit: "jpy_m", agg: "sum", marginLabel: "粗利率"},
  sga: {label: "販管費", unit: "jpy_m", agg: "sum", marginLabel: "販管費率"},
  operating_income: {label: "営業利益", unit: "jpy_m", agg: "sum", main: true, marginLabel: "営業利益率"},
  net_income: {label: "純利益", unit: "jpy_m", agg: "sum", main: true},
  eps: {label: "EPS", unit: "jpy", agg: "sum"},
};
const MODEL_SUFFIX = {jpy_m: "百万円", jpy: "円", pct: "%", ratio: "倍", days: "日", count: ""};
const MODEL_UNIT_TAG = {jpy_m: "百万", jpy: "円", pct: "%", ratio: "倍", days: "日", count: ""};
const MODEL_DEFAULT_STEP = {pct: 0.005, ratio: 0.05, days: 1, jpy: 1, jpy_m: 1, count: 1};
const MODEL_FUNCS = {
  prev: "前期", yoy: "前年同期", lag: "過去期", val: "指定期", sum: "合計", min: "最小", max: "最大",
  abs: "絶対値", round: "四捨五入", if: "もし", and: "かつ", or: "または", not: "でない",
  coalesce: "空なら", market: "市場データ",
};
const MODEL_OPS = {"*": "×", "/": "÷", "-": "−"};
const MODEL_TOKEN = /"[^"]*"|[A-Za-z_][A-Za-z0-9_]*|[0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?|<=|>=|==|!=|\s+|\S/g;
const MODEL_DEFAULT_ACTUAL_QS = 4;

const modelEsc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const modelIsObj = v => v !== null && typeof v === "object";

let stockModel = modelFreshState();
let modelFlashTimer = 0;
let modelTreeDraggedAt = 0;

function modelFreshState(){
  return {
    code: "", view: "summary", modelKey: null, revision: null,
    res: null, req: null, summary: null, sumReq: null, list: null,
    quartersVisible: false, scenario: "", edits: {}, openBasis: new Set(), openGroups: new Set(),
    thesisIndex: 0, treeRoot: "", treeView: {x: 0, y: 0, scale: 1, fitted: false}, treeSelected: "", issuesOpen: false,
    editing: null, tip: null, flash: "",
  };
}

function modelAuthorLabel(name){
  return (name || "未記録").replace(/^[a-z0-9._-]+\/(?=[a-z0-9._-]+$)/i, "");
}

function modelSeriesLabel(modelKey, authorAi){
  if(!modelKey || modelKey === "default") return modelAuthorLabel(authorAi || "既定モデル");
  return modelAuthorLabel(modelKey);
}

function modelSeriesShortLabel(modelKey, authorAi){
  const base = (!modelKey || modelKey === "default") ? String(authorAi || "").trim() : String(modelKey).trim();
  if(!base) return "既定";
  const slash = base.indexOf("/");
  const name = (slash >= 0 ? base.slice(slash + 1) : base).trim();
  const lower = name.toLowerCase();
  const named = /(?:^|[^a-z])(opus|sonnet|haiku|fable|neon|carbon|astra|grok)(?:[^a-z]|$)/.exec(lower);
  if(named) return named[1];
  const gpt = /(?:^|[^a-z0-9])(gpt-[0-9]+(?:\.[0-9]+)?[a-z]?)(?:[^a-z0-9]|$)/.exec(lower);
  if(gpt) return gpt[1];
  const gem = /^gemini[-_\s]+(\d[\w.-]*)$/.exec(lower);
  if(gem) return gem[1];
  return name;
}

function modelTrim(v){
  return Number(Number(v).toPrecision(12));
}

function modelDigits(x){
  const s = String(modelTrim(Math.abs(x)));
  if(s.includes("e-")) return 3;
  const i = s.indexOf(".");
  return i < 0 ? 0 : Math.min(3, s.length - i - 1);
}

function modelShown(v, unit){
  return v == null ? null : modelTrim(unit === "pct" ? v * 100 : v);
}

function modelStored(v, unit){
  return modelTrim(unit === "pct" ? v / 100 : v);
}

function modelStep(row){
  if(row && Number.isFinite(row.step) && row.step > 0) return row.step;
  return MODEL_DEFAULT_STEP[row && row.unit] ?? 1;
}

function modelRowDigits(row){
  if(row && Number.isFinite(row.step) && row.step > 0 && row.step < 1 && row.unit !== "pct"){
    return modelDigits(row.step);
  }
  return undefined;
}

function modelFmt(v, unit, digits){
  if(v == null || !Number.isFinite(v)) return "–";
  let s;
  if(unit === "pct") s = `${fmt(v * 100, digits ?? 1)}%`;
  else if(unit === "ratio") s = fmt(v, digits ?? 2);
  else if(unit === "days") s = fmt(v, digits ?? 1);
  else if(unit === "jpy") s = fmt(v, digits ?? (Math.round(Math.abs(v) * 100) >= 10000 ? 0 : Math.min(2, modelDigits(v))));
  else s = fmt(v, digits ?? 0);
  return s.replace(/^-(?=0(\.0+)?%?$)/, "");
}

function modelFmtSigned(v, unit, digits){
  if(v == null || !Number.isFinite(v)) return "–";
  const body = modelFmt(Math.abs(v), unit, digits);
  if(body === "0" || body === "0.0" || body === "0.0%" || body === "0.00") return body;
  return (v > 0 ? "+" : "−") + body;
}

function modelFmtMult(v){
  if(v == null || !Number.isFinite(v)) return "–";
  return `${fmt(v, 1)}倍`;
}

function modelInputText(v, unit, step){
  const shown = modelShown(v, unit);
  return shown == null ? "" : String(Number(shown.toFixed(modelDigits(modelShown(step, unit)))));
}

function modelParse(text, unit){
  const s = String(text || "").normalize("NFKC").replace(/[,\s%]/g, "").replace(/[−–]/g, "-");
  if(s === "") return null;
  const v = Number(s);
  return Number.isFinite(v) ? modelStored(v, unit) : undefined;
}

function modelQuarterLabel(qId, isActual){
  const m = /^(\d{4})-(\d)Q$/.exec(String(qId || ""));
  if(!m) return String(qId || "");
  return `${m[1].slice(2)}/${m[2]}Q${isActual ? "" : "E"}`;
}

function modelFyLabel(fyId, hasForecast){
  const s = String(fyId || "");
  return hasForecast && !s.endsWith("E") ? `${s}E` : s;
}

function modelSavedAt(s){
  return String(s || "").replace("T", " ").slice(0, 16);
}

function modelRowLabels(doc){
  const labels = {};
  for(const id of MODEL_PL_ANCHOR_ORDER){
    if(doc.plAnchors && doc.plAnchors[id]) labels[id] = MODEL_ANCHOR_META[id].label;
  }
  for(const r of doc.rows || []) labels[r.id] = r.label;
  return labels;
}

function modelFormulaParts(formula, labels){
  const out = [];
  const tokens = String(formula || "").match(MODEL_TOKEN) || [];
  for(const [index, tok] of tokens.entries()){
    if(/^\s+$/.test(tok)){
      if(out.length) out.push({text: " "});
    } else if(tok === "market" && tokens.slice(index + 1).find(t => t.trim()) === "("){
      out.push({text: MODEL_FUNCS.market, fn: tok});
    } else if(labels[tok] !== undefined){
      out.push({text: labels[tok], row: tok});
    } else if(MODEL_FUNCS[tok]){
      out.push({text: MODEL_FUNCS[tok], fn: tok});
    } else {
      out.push({text: MODEL_OPS[tok] || tok});
    }
  }
  return out;
}

function modelReadableHtml(formula, labels){
  return modelFormulaParts(formula, labels).map(t =>
    t.row ? `<button type="button" class="fm-ref" data-goto="${modelEsc(t.row)}">${modelEsc(t.text)}</button>`
      : t.fn ? `<i class="fm-fn">${modelEsc(t.text)}</i>` : modelEsc(t.text)
  ).join("");
}

function modelScenarioOverrides(doc, scenarioId){
  if(!scenarioId) return {};
  const sc = doc.scenarios.find(s => s.id === scenarioId);
  const out = {};
  for(const [id, v] of Object.entries(sc && sc.overrides ? sc.overrides : {})){
    out[id] = modelIsObj(v) ? {...v} : v;
  }
  return out;
}

function modelFyQuarterIds(plan, fyId){
  const ann = (plan && plan.annuals || []).find(a => a.id === fyId);
  return ann ? ann.quarterIds : [];
}

function modelMergeOverrides(doc, plan, scenarioId, edits){
  const out = modelScenarioOverrides(doc, scenarioId);
  for(const [rowId, rowEdits] of Object.entries(edits || {})){
    if(!modelIsObj(rowEdits) || !Object.keys(rowEdits).length) continue;
    const base = modelIsObj(out[rowId]) ? {...out[rowId]} : {};
    for(const key of Object.keys(rowEdits)){
      if(/^FY\d{2}$/.test(key)){
        for(const qId of modelFyQuarterIds(plan, key)) delete base[qId];
      }
    }
    out[rowId] = {...base, ...rowEdits};
  }
  return out;
}

function modelEditCount(edits){
  let n = 0;
  for(const v of Object.values(edits || {})){
    n += modelIsObj(v) ? Object.keys(v).length : 1;
  }
  return n;
}

function modelCompute(doc, plan, scenarioId, edits, market, actuals){
  const baseOv = modelScenarioOverrides(doc, scenarioId);
  const baseRes = modelEvaluate(doc, plan, baseOv, market, actuals);
  const changed = modelEditCount(edits) > 0;
  const overrides = changed ? modelMergeOverrides(doc, plan, scenarioId, edits) : baseOv;
  const curRes = changed ? modelEvaluate(doc, plan, overrides, market, actuals) : baseRes;
  return {
    base: baseRes.computed,
    computed: curRes.computed,
    issues: curRes.issues || [],
    overrides,
    changed,
  };
}

function modelCloseNum(a, b){
  if(a == null && b == null) return true;
  if(a == null || b == null) return false;
  return Math.abs(Number(a) - Number(b)) <= 1e-6 * Math.max(1, Math.abs(Number(a)), Math.abs(Number(b)));
}

function modelMismatch(doc, plan, savedComputed, market, actuals){
  if(!savedComputed) return 0;
  const mine = modelEvaluate(doc, plan, {}, market, actuals).computed;
  let n = 0;
  const ids = [
    ...MODEL_PL_ANCHOR_ORDER.filter(id => doc.plAnchors && doc.plAnchors[id]),
    ...(doc.rows || []).map(r => r.id),
  ];
  for(const id of ids){
    const mq = (mine.quarters || {})[id] || {};
    const sq = (savedComputed.quarters || {})[id] || {};
    for(const q of plan.quarters || []){
      if(!modelCloseNum(mq[q.id] ?? null, sq[q.id] ?? null)) n++;
    }
  }
  for(const ann of plan.annuals || []){
    const ma = (mine.annuals || {})[ann.id] || {};
    const sa = (savedComputed.annuals || {})[ann.id] || {};
    for(const id of ids){
      if(!modelCloseNum(ma[id] ?? null, sa[id] ?? null)) n++;
    }
  }
  return n;
}

function modelQuarterYM(qId, fyEndMonth){
  const m = /^(\d{4})-([1-4])Q$/.exec(String(qId || ""));
  if(!m) return String(qId || "");
  const endM = Number(fyEndMonth);
  if(!Number.isInteger(endM) || endM < 1 || endM > 12) return `${m[1].slice(2)}/${m[2]}Q`;
  const total = Number(m[1]) * 12 + (endM - 1) - (4 - Number(m[2])) * 3;
  const y = Math.floor(total / 12);
  const mo = ((total % 12) + 12) % 12 + 1;
  return `${String(y).slice(-2)}.${String(mo).padStart(2, "0")}`;
}

function modelFyYM(fyId, fyEndMonth){
  const m = /^FY(\d{2})/.exec(String(fyId || ""));
  if(!m) return String(fyId || "");
  const endM = Number(fyEndMonth);
  if(!Number.isInteger(endM) || endM < 1 || endM > 12) return `FY${m[1]}`;
  return `${m[1]}.${String(endM).padStart(2, "0")}`;
}

function modelPrevFy(fyId){
  const m = /^FY(\d{2})$/.exec(String(fyId || ""));
  if(!m) return null;
  const n = Number(m[1]) - 1;
  return n >= 0 ? `FY${String(n).padStart(2, "0")}` : null;
}

function modelColumns(doc, plan, actuals){
  const qs = plan.quarters || [];
  const anns = plan.annuals || [];
  const curFy = doc.horizon && doc.horizon.currentFy;
  const prevFy = modelPrevFy(curFy);
  const fyEnd = doc.meta && doc.meta.fiscalYearEndMonth;
  const postSet = new Set((actuals && actuals.postSaveQuarters) || []);
  const actualQs = qs.filter(q => q.isActual);
  const fyMatched = prevFy ? actualQs.filter(q => q.fy === prevFy || q.fy === curFy) : [];
  const shownActuals = fyMatched.length ? fyMatched : actualQs.slice(-MODEL_DEFAULT_ACTUAL_QS);
  const cols = [];

  shownActuals.forEach(q => {
    const qp = modelQParts(q.id);
    cols.push({
      key: q.id, kind: "q", qId: q.id, fy: q.fy, isActual: true, isForecast: false,
      label: modelQuarterYM(q.id, fyEnd), badge: qp.q || "実績", badgeCls: qp.cls || "fm-b-act",
    });
  });

  const curFcQs = qs.filter(q => !q.isActual && q.fy === curFy);
  let edgePlaced = false;
  function addForecast(q, fySep = false){
    const isPost = postSet.has(q.id);
    const qp = modelQParts(q.id);
    cols.push({
      key: q.id, kind: "q", qId: q.id, fy: q.fy, isActual: false, isForecast: true,
      label: modelQuarterYM(q.id, fyEnd),
      prefixBadge: isPost ? "着地" : "AI予", prefixBadgeCls: isPost ? "fm-b-new" : "fm-b-fc",
      badge: qp.q || "予想", badgeCls: qp.cls || "fm-b-fc",
      edge: !edgePlaced, fySep, isPostSave: isPost,
    });
    edgePlaced = true;
  }
  curFcQs.forEach(q => addForecast(q));

  const curAnn = anns.find(a => a.id === curFy);
  if(curAnn){
    cols.push({
      key: curAnn.id, kind: "fy", fy: curAnn.id, isActual: !curAnn.hasForecast, isForecast: curAnn.hasForecast,
      label: modelFyYM(curAnn.id, fyEnd),
      prefixBadge: curAnn.hasForecast ? "AI予" : "", prefixBadgeCls: curAnn.hasForecast ? "fm-b-fc" : "",
      badge: "通期", badgeCls: "qb-fy",
      fySep: true, isCurrentFy: true,
    });
    const g = actuals && actuals.guidance;
    if(g && g.fy === curFy){
      cols.push({
        key: "__guidance__", kind: "guidance", fy: curFy, isActual: false, isForecast: false,
        label: modelFyYM(curFy, fyEnd), badge: "会社計画", badgeCls: "qb-fy",
      });
      cols.push({
        key: "__guidance_diff__", kind: "guidance_diff", fy: curFy, isActual: false, isForecast: false,
        label: "計画差", badge: "予想−計画", badgeCls: "fm-b-diff",
      });
    }
  }

  const futureAnns = anns.filter(a => a.hasForecast && a.id !== curFy);
  futureAnns.forEach((ann, annIdx) => {
    const expandQs = annIdx === 0;
    if(expandQs){
      ann.quarterIds.forEach((qId, idx) => {
        const q = qs.find(x => x.id === qId) || {id: qId, fy: ann.id, isActual: false};
        const isPost = !q.isActual && postSet.has(q.id);
        const qp = modelQParts(q.id);
        cols.push({
          key: q.id, kind: "q", qId: q.id, fy: ann.id, isActual: q.isActual, isForecast: !q.isActual,
          label: modelQuarterYM(q.id, fyEnd),
          prefixBadge: q.isActual ? "" : (isPost ? "着地" : "AI予"),
          prefixBadgeCls: q.isActual ? "" : (isPost ? "fm-b-new" : "fm-b-fc"),
          badge: qp.q || "予想", badgeCls: qp.cls || "fm-b-fc",
          fySep: idx === 0, edge: !edgePlaced && !q.isActual, isPostSave: isPost,
        });
        if(!q.isActual) edgePlaced = true;
      });
    }
    cols.push({
      key: ann.id, kind: "fy", fy: ann.id, isActual: false, isForecast: true,
      label: modelFyYM(ann.id, fyEnd),
      prefixBadge: "AI予", prefixBadgeCls: "fm-b-fc",
      badge: "通期", badgeCls: "qb-fy",
      fySep: !expandQs, edge: !edgePlaced && !expandQs,
    });
    if(!expandQs) edgePlaced = true;
  });

  qs.filter(q => !q.isActual && q.fy !== curFy && !anns.some(a => a.id === q.fy))
    .forEach((q, i) => addForecast(q, i === 0));
  return cols;
}

function modelRowTree(rows){
  const byId = new Map(rows.map(r => [r.id, r]));
  return rows.map(row => {
    const ancestors = [];
    for(let p = row.parentId; p && ancestors.length < 50; p = (byId.get(p) || {}).parentId){
      ancestors.push(p);
    }
    return {row, depth: ancestors.length, ancestors};
  });
}

function modelSheetRows(doc){
  const out = [];
  const anchors = doc.plAnchors || {};
  const bdRows = (doc.rows || []).filter(r => r.block === "pl_breakdown");
  const kpiRows = (doc.rows || []).filter(r => r.block === "kpi");

  out.push({type: "sec", id: "__sec_pl__", label: "損益計算書（PL）"});
  for(const id of MODEL_PL_ANCHOR_ORDER){
    const spec = anchors[id];
    if(!spec) continue;
    const meta = MODEL_ANCHOR_META[id];
    const children = bdRows.filter(r => r.parentAnchor === id);
    const tree = modelRowTree(children);
    const hasChild = new Set();
    for(const it of tree) hasChild.add(it.row.parentId || id);
    out.push({
      type: "anchor", id, label: meta.label, unit: meta.unit, agg: meta.agg, main: !!meta.main,
      hasMargin: !!(meta.marginLabel && anchors.net_sales), marginLabel: meta.marginLabel || "",
      formula: spec.formula, basis: spec.basis, ancestors: [], hasChildren: hasChild.has(id),
    });
    for(const item of tree){
      out.push({
        type: "row", id: item.row.id, row: item.row, depth: item.depth + 1, isBreakdown: true,
        ancestors: [...item.ancestors, id], hasChildren: hasChild.has(item.row.id),
      });
    }
  }

  if(kpiRows.length){
    out.push({type: "sec", id: "__sec_kpi__", label: "ドライバー KPI・先行指標"});
    const tree = modelRowTree(kpiRows);
    const hasChild = new Set();
    for(const it of tree) if(it.row.parentId) hasChild.add(it.row.parentId);
    for(const item of tree){
      out.push({
        type: "row", id: item.row.id, row: item.row, depth: item.depth, isBreakdown: false,
        ancestors: item.ancestors, hasChildren: hasChild.has(item.row.id),
      });
    }
  }

  return out;
}

function modelAuthorsHtml(res){
  const first = modelEsc(modelAuthorLabel(res.creator_ai));
  const current = modelEsc(modelAuthorLabel(res.author_ai));
  const item = (label, name) => `<span class="fm-author" title="保存時の自己申告">${label} ${name}</span>`;
  return res.revision === 1 ? item("作成AI", current) : item("初版AI", first) + item("この版AI", current);
}

function modelValVal(computed, id, col){
  if(col.kind === "q") return ((computed.quarters || {})[id] || {})[col.qId] ?? null;
  if(col.kind === "fy") return ((computed.annuals || {})[col.fy] || {})[id] ?? null;
  return null;
}

function modelGuidanceDiff(computed, actuals, fyId, anchorId){
  const v = ((computed.valuations || {})[fyId] || {}).guidanceDiff;
  if(v && v[anchorId]) return v[anchorId];
  const g = actuals && actuals.guidance;
  if(!g || g.fy !== fyId || g[anchorId] == null) return null;
  const mv = ((computed.annuals || {})[fyId] || {})[anchorId];
  if(mv == null) return null;
  const diff = mv - g[anchorId];
  return {diff, pct: g[anchorId] ? diff / Math.abs(g[anchorId]) : null};
}

function modelNavHtml(summary, res, st){
  const list = (summary && summary.models) || (res && res.series) || [];
  const activeKey = st.view === "detail" ? (st.modelKey || (res && res.model_key)) : null;
  const tabs = [
    `<button type="button" class="ftab${st.view === "summary" ? " on" : ""}" role="tab" aria-selected="${st.view === "summary"}" data-view="summary">サマリー</button>`,
  ];
  for(const m of list){
    const lbl = modelSeriesShortLabel(m.model_key, m.author_ai);
    const full = modelSeriesLabel(m.model_key, m.author_ai);
    const on = st.view === "detail" && activeKey === m.model_key;
    const tip = `${full}（版${m.revision} / ${modelSavedAt(m.saved_at)}）`;
    tabs.push(
      `<button type="button" class="ftab${on ? " on" : ""}" role="tab" aria-selected="${on}" data-open-model="${modelEsc(m.model_key)}" title="${modelEsc(tip)}">`
      + `${modelEsc(lbl)}</button>`
    );
  }
  return `<div class="fin-tabs fm-nav-tabs">${tabs.join("")}</div>`;
}

function modelQParts(qId){
  const m = /^(\d{4})-([1-4])Q$/.exec(String(qId || ""));
  if(!m) return {fy: String(qId || ""), q: "", cls: ""};
  return {fy: `FY${m[1].slice(2)}`, q: `${m[2]}Q`, cls: `qb-${m[2]}Q`};
}

function modelHasNextQuarter(summary){
  const models = (summary && summary.models) || [];
  return !!(summary && summary.nextQuarterId && models.some(m => m.nextQuarter));
}

function modelSummaryBarHtml(){
  return `<span class="fm-sum-unit sub">金額:百万円</span>`;
}

function modelSummaryRateHtml(val, sales){
  if(val == null || !sales) return "";
  return `<span class="fm-rate">${modelEsc(modelFmt(val / sales, "pct"))}</span>`;
}

function modelSummaryHtml(summary){
  const qs = (summary.actualQuarters || []).slice(-4);
  const models = summary.models || [];
  const g = summary.guidance || null;
  const curFy = summary.currentFy;
  const fyEnd = summary.fiscalYearEndMonth;
  const fyYM = curFy ? modelFyYM(curFy, fyEnd) : "今期";
  const nextQId = summary.nextQuarterId || null;
  const nextQAct = summary.nextQuarterActual || null;
  const hasNextQ = modelHasNextQuarter(summary);
  const nqp = nextQId ? modelQParts(nextQId) : null;
  const nextYM = nextQId ? modelQuarterYM(nextQId, fyEnd) : "";

  const modelHeadCell = (m, ym, chipHtml, cls, colAttr) => {
    const lbl = modelSeriesShortLabel(m.model_key, m.author_ai);
    const full = modelSeriesLabel(m.model_key, m.author_ai);
    const tip = `${full}（版${m.revision}${m.as_of_date ? ` / 基準日 ${m.as_of_date}` : ""}）クリックで詳細へ`;
    return `<th class="${cls}" data-col="${modelEsc(colAttr)}">`
      + `${modelEsc(ym)}<span class="g">${chipHtml}</span>`
      + `<span class="g fs-src"><button type="button" class="fm-sum-mbtn" data-open-model="${modelEsc(m.model_key)}" title="${modelEsc(tip)}">`
      + `<span class="fm-sum-n">${modelEsc(lbl)} ▸</span></button></span></th>`;
  };
  const valCell = (v, sales, unit, hasMargin, extraCls, extraAttrs, postHtml) => {
    const cls = ["num", extraCls, v != null && v < 0 && unit === "jpy_m" ? "loss" : ""].filter(Boolean).join(" ");
    const rate = hasMargin ? modelSummaryRateHtml(v, sales) : "";
    return `<td class="${cls}"${extraAttrs || ""}>${modelEsc(modelFmt(v, unit))}${rate}${postHtml || ""}</td>`;
  };

  let headRow = `<tr><th class="l">科目（3ヶ月）</th>`;
  for(const q of qs){
    const qp = modelQParts(q.id);
    const ym = modelQuarterYM(q.id, fyEnd);
    const badge = qp.q ? `<span class="g"><span class="qb ${qp.cls}">${qp.q}</span></span>` : "";
    headRow += `<th data-col="${modelEsc(q.id)}">${modelEsc(ym)}${badge}<span class="g fs-src">&nbsp;</span></th>`;
  }
  if(hasNextQ){
    const qChip = nqp && nqp.q ? `<span class="qb ${nqp.cls}">${nqp.q}</span>` : "";
    const statusChip = nextQAct ? `<span class="qb fm-b-new">着地</span>` : "";
    models.forEach((m, idx) => {
      const cls = ["fm-fc", idx === 0 ? "fs-edge" : "", nextQAct ? "fm-post-col" : ""].filter(Boolean).join(" ");
      headRow += modelHeadCell(m, nextYM, `${qChip}${statusChip}`, cls, `next:${m.model_key}`);
    });
  }
  models.forEach((m, idx) => {
    const cls = ["fm-fy-col", idx === 0 ? "fm-fy-sep" : ""].filter(Boolean).join(" ");
    headRow += modelHeadCell(m, fyYM, `<span class="qb qb-fy">通期</span>`, cls, `fy:${m.model_key}`);
  });
  if(g){
    const gSub = g.ranges && Object.keys(g.ranges).length ? "レンジ有" : "会社";
    headRow += `<th class="fm-g-col fm-fy-sep" data-col="__guidance__">${modelEsc(fyYM)}<span class="g"><span class="qb qb-fy">通予</span></span><span class="g fs-src">${gSub}</span></th>`;
  }
  headRow += `</tr>`;

  let body = "";
  for(const id of MODEL_PL_ANCHOR_ORDER){
    const meta = MODEL_ANCHOR_META[id];
    const hasMargin = !!meta.marginLabel;
    const uTag = meta.unit === "jpy" ? `<span class="fm-utag">円</span>` : "";
    const trCls = ["fm-anchor", meta.main ? "fm-anchor-main" : ""].filter(Boolean).join(" ");
    body += `<tr class="${trCls}" data-row="${modelEsc(id)}"><td class="l"><span class="fs-lbl">${modelEsc(meta.label)}${uTag}</span></td>`;

    for(const q of qs){
      const v = (q.values || {})[id] ?? null;
      body += valCell(v, (q.values || {}).net_sales ?? null, meta.unit, hasMargin, "");
    }
    if(hasNextQ){
      const actVal = nextQAct ? nextQAct[id] ?? null : null;
      models.forEach((m, idx) => {
        const nq = m.nextQuarter || {};
        const v = nq[id] ?? null;
        const extraCls = ["fm-fc", idx === 0 ? "fs-edge" : "", nextQAct ? "fm-post-col" : ""].filter(Boolean).join(" ");
        let postHtml = "";
        let tipAttr = "";
        if(actVal != null){
          const diff = v != null ? actVal - v : null;
          const dCls = diff != null ? (diff > 0 ? "pos" : diff < 0 ? "neg" : "") : "";
          const tip = `AI予想: ${modelFmt(v, meta.unit)} / 発表実績: ${modelFmt(actVal, meta.unit)}${diff != null ? ` (予実差 ${modelFmtSigned(diff, meta.unit)})` : ""}`;
          tipAttr = ` title="${modelEsc(tip)}"`;
          postHtml = `<span class="fm-post">実 ${modelEsc(modelFmt(actVal, meta.unit))}${diff != null ? ` <span class="${dCls}">(${modelEsc(modelFmtSigned(diff, meta.unit))})</span>` : ""}</span>`;
        }
        body += valCell(v, nq.net_sales ?? null, meta.unit, hasMargin, extraCls, tipAttr, postHtml);
      });
    }
    models.forEach((m, idx) => {
      const ann = m.annual || {};
      const extraCls = ["fm-fy-col", idx === 0 ? "fm-fy-sep" : ""].filter(Boolean).join(" ");
      body += valCell(ann[id] ?? null, ann.net_sales ?? null, meta.unit, hasMargin, extraCls);
    });
    if(g){
      const rng = g.ranges && g.ranges[id];
      const tip = rng ? `レンジ: ${modelFmt(rng[0], meta.unit)}〜${modelFmt(rng[1], meta.unit)}` : "";
      const rngSub = rng ? `<span class="fm-sub">${modelFmt(rng[0], meta.unit)}〜${modelFmt(rng[1], meta.unit)}</span>` : "";
      body += valCell(g[id] ?? null, g.net_sales ?? null, meta.unit, hasMargin, "fm-g-col fm-fy-sep", tip ? ` title="${modelEsc(tip)}"` : "", rngSub);
    }
    body += `</tr>`;
  }

  const valRows = [
    {id: "__per__", label: "PER", key: "per"},
    {id: "__evebit__", label: "EV/営業利益", key: "evEbit"},
  ];
  valRows.forEach((vr, rIdx) => {
    body += `<tr class="fm-sum-val${rIdx === 0 ? " fm-sum-val-top" : ""}" data-row="${vr.id}"><td class="l"><span class="fs-lbl">${vr.label}</span></td>`;
    for(const q of qs) body += `<td class="num sub">–</td>`;
    if(hasNextQ){
      models.forEach((m, idx) => {
        const cls = ["num", "sub", "fm-fc", idx === 0 ? "fs-edge" : "", nextQAct ? "fm-post-col" : ""].filter(Boolean).join(" ");
        body += `<td class="${cls}">–</td>`;
      });
    }
    models.forEach((m, idx) => {
      const v = (m.valuation || {})[vr.key];
      const cls = ["num", "fm-fy-col", idx === 0 ? "fm-fy-sep" : ""].filter(Boolean).join(" ");
      body += `<td class="${cls}">${modelEsc(modelFmtMult(v))}</td>`;
    });
    if(g) body += `<td class="num fm-g-col fm-fy-sep sub">–</td>`;
    body += `</tr>`;
  });

  return `<thead>${headRow}</thead><tbody>${body}</tbody>`;
}

function modelFormulaDeps(formula, validIds){
  const seen = new Set();
  const deps = [];
  for(const part of modelFormulaParts(formula, validIds)){
    if(part.row && !seen.has(part.row)){
      seen.add(part.row);
      deps.push(part.row);
    }
  }
  return deps;
}

function modelKpiPeriod(doc, plan, c){
  const firstFcQ = (plan.quarters || []).find(q => !q.isActual);
  const curFy = (doc.horizon && doc.horizon.currentFy) || ((plan.annuals || [])[0] || {}).id;
  const valOf = id => firstFcQ
    ? (((c.computed.quarters || {})[id] || {})[firstFcQ.id] ?? null)
    : (((c.computed.annuals || {})[curFy] || {})[id] ?? null);
  const periodLbl = firstFcQ ? modelQuarterLabel(firstFcQ.id, false) : (curFy ? modelFyLabel(curFy, true) : "");

  return {periodLbl, valOf};
}

function modelKpiTreeHtml(doc, plan, c, st){
  const labels = modelRowLabels(doc);
  const anchors = doc.plAnchors || {};
  const rowById = new Map((doc.rows || []).map(r => [r.id, r]));
  const {periodLbl, valOf} = modelKpiPeriod(doc, plan, c);
  const availRoots = ["net_sales", "gross_profit", "sga", "operating_income"].filter(id => anchors[id]);
  if(!availRoots.length) return "";
  const thesisIndex = st?.thesisIndex ?? 0;
  const thesis = (doc.theses || [])[thesisIndex];
  const related = new Set(thesis?.rowIds || []);
  const tv = (st && st.treeView) || {x: 0, y: 0, scale: 1};
  const selectedId = (st && st.treeSelected) || "";

  const getSpec = id => {
    if(anchors[id]){
      const m = MODEL_ANCHOR_META[id];
      return {id, label: m.label, unit: m.unit, formula: anchors[id].formula, basis: anchors[id].basis, kind: "anchor", digits: undefined};
    }
    const r = rowById.get(id);
    if(!r) return null;
    return {id: r.id, label: r.label, unit: r.unit, formula: r.formula, basis: r.basis, kind: r.kind, digits: modelRowDigits(r)};
  };

  function buildTree(root){
    const expanded = new Set(), matches = new Set();
    const path = new Set();
    function visit(id, depth){
      const spec = getSpec(id);
      if(!spec) return null;
      if(related.has(id)) matches.add(id);
      const already = expanded.has(id);
      path.add(id);
      const deps = !already && spec.formula && depth < 5
        ? modelFormulaDeps(spec.formula, labels).filter(d => !path.has(d))
        : [];
      if(deps.length) expanded.add(id);
      const children = deps.map(d => visit(d, depth + 1)).filter(Boolean);
      path.delete(id);
      return {spec, already, children};
    }
    const branch = visit(root, 0);
    return {root, branch, count: matches.size};
  }
  const manual = availRoots.includes(st?.treeRoot);
  let tree = buildTree(manual ? st.treeRoot : availRoots[0]);
  if(!manual && related.size){
    for(const root of availRoots.slice(1)){
      if(tree.count === related.size) break;
      const candidate = buildTree(root);
      if(candidate.count > tree.count) tree = candidate;
    }
  }
  const chosen = tree.root;
  const renderBranch = ({spec, already, children}, isRoot = false) => {
    const id = spec.id;
    const val = valOf(id);
    const uSuf = MODEL_SUFFIX[spec.unit] || "";
    const valStr = val != null ? `${modelFmt(val, spec.unit, spec.digits)}${spec.unit === "pct" ? "" : uSuf}` : "–";
    const isSel = selectedId === id;
    const cardCls = [
      "fm-ht-card",
      isRoot ? "fm-ht-root" : "",
      spec.kind === "input" ? "fm-ht-in" : "",
      already ? "fm-ht-dup" : "",
      related.has(id) ? "fm-related" : "",
      isSel ? "fm-ht-sel" : "",
    ].filter(Boolean).join(" ");
    const tag = isRoot
      ? `<span class="fm-ht-tag fm-ht-tag-kgi">KGI</span>`
      : (spec.kind === "input" ? `<span class="fm-ht-tag fm-ht-tag-in">仮定</span>` : "");
    const tip = [spec.basis, spec.formula ? `式: ${spec.formula}` : ""].filter(Boolean).join(" / ");
    const subNote = already ? `<span class="fm-ht-sub">上記を参照</span>` : "";

    const card = `<button type="button" class="${cardCls}" data-tree-info="${modelEsc(id)}" aria-pressed="${isSel}" title="${modelEsc(tip)}">`
      + `<span class="fm-ht-top">${tag}<span class="fm-ht-name">${modelEsc(spec.label)}</span></span>`
      + `<span class="fm-ht-val">${modelEsc(valStr)}</span>`
      + subNote
      + `</button>`;

    if(!children.length){
      return `<div class="fm-ht-node">${card}</div>`;
    }
    const branches = children.map(d => `<div class="fm-ht-child">${renderBranch(d)}</div>`).join("");
    return `<div class="fm-ht-node fm-ht-has-ch">${card}<div class="fm-ht-children">${branches}</div></div>`;
  };

  const rootTabs = `<div class="fin-tabs fm-ht-tabs" role="group" aria-label="分解の起点">`
    + availRoots.map(id =>
      `<button type="button" class="ftab${id === chosen ? " on" : ""}" data-tree-root="${modelEsc(id)}">${modelEsc(MODEL_ANCHOR_META[id].label)}</button>`
    ).join("")
    + `</div>`;

  const fitBtn = `<button type="button" class="fm-btn fm-ht-fit" data-tree-fit>全体表示</button>`;

  let detailHtml = "";
  const selSpec = selectedId ? getSpec(selectedId) : null;
  if(selSpec){
    const sv = valOf(selSpec.id);
    const uSuf = MODEL_SUFFIX[selSpec.unit] || "";
    const svStr = sv != null ? `${modelFmt(sv, selSpec.unit, selSpec.digits)}${selSpec.unit === "pct" ? "" : uSuf}` : "–";
    const bHtml = selSpec.basis ? `<div class="fm-b-inline"><b>根拠:</b> ${modelEsc(selSpec.basis)}</div>` : "";
    const fHtml = selSpec.formula ? `<div class="fm-f-inline"><b>式:</b> ${modelReadableHtml(selSpec.formula, labels)}</div>` : "";
    const emptyMsg = !bHtml && !fHtml ? `<div class="sub">根拠・式の記載はありません</div>` : "";
    detailHtml = `<div class="fm-ht-detail" data-tree-detail="${modelEsc(selSpec.id)}">`
      + `<div class="fm-ht-detail-head">`
      + `<b>${modelEsc(selSpec.label)}</b> <span class="fm-ht-detail-val">${modelEsc(svStr)}</span> <span class="sub">(${modelEsc(periodLbl)})</span>`
      + `<button type="button" class="fm-pop-x" data-tree-info-close aria-label="閉じる">×</button>`
      + `</div>`
      + `${bHtml}${fHtml}${emptyMsg}`
      + `</div>`;
  }

  const tf = `translate(${Math.round((tv.x || 0) * 10) / 10}px,${Math.round((tv.y || 0) * 10) / 10}px) scale(${Math.round((tv.scale || 1) * 1000) / 1000})`;
  return `<div class="fm-tree-head">`
    + `<h4>KPI 分解ツリー <span class="sub">(${modelEsc(periodLbl)} 予想)</span></h4>`
    + `<div class="fm-ht-ctl">${rootTabs}${fitBtn}</div>`
    + `</div>`
    + `<div class="fm-ht-viewport" data-tree-vp><div class="fm-ht-canvas" style="transform:${tf}">${renderBranch(tree.branch, true)}</div></div>`
    + (related.size ? `<div class="fm-legend"><span>仮説 ${thesisIndex + 1} の関連項目　${tree.count} / ${related.size}</span>項目を押すと根拠と式を表示</div>` : "")
    + detailHtml;
}

function modelTreeApply(vp){
  const cv = vp && typeof vp.querySelector === "function" ? vp.querySelector(".fm-ht-canvas") : null;
  if(!cv) return;
  const tv = stockModel.treeView || {x: 0, y: 0, scale: 1};
  cv.style.transform = `translate(${Math.round(tv.x * 10) / 10}px,${Math.round(tv.y * 10) / 10}px) scale(${Math.round(tv.scale * 1000) / 1000})`;
}

function modelTreeFit(vp){
  const cv = vp && typeof vp.querySelector === "function" ? vp.querySelector(".fm-ht-canvas") : null;
  if(!cv) return;
  const vw = vp.clientWidth, vh = vp.clientHeight;
  const cw = cv.offsetWidth, ch = cv.offsetHeight;
  if(!vw || !vh || !cw || !ch) return;
  const pad = 10;
  const scale = Math.max(0.3, Math.min(1, (vw - pad * 2) / cw, (vh - pad * 2) / ch));
  const x = Math.max(pad, (vw - cw * scale) / 2);
  const y = Math.max(pad, (vh - ch * scale) / 2);
  stockModel.treeView = {x, y, scale, fitted: true};
  modelTreeApply(vp);
}

function modelTreeBind(vp){
  if(!vp || typeof vp.addEventListener !== "function" || vp.dataset.bound) return;
  vp.dataset.bound = "1";
  const vvFree = () => !(typeof window !== "undefined" && window.visualViewport && window.visualViewport.scale > 1.01);
  const clampScale = s => Math.max(0.3, Math.min(2.2, s));
  const tv = () => (stockModel.treeView ||= {x: 0, y: 0, scale: 1, fitted: true});

  let mode = null, sx = 0, sy = 0, vx0 = 0, vy0 = 0, s0 = 1, d0 = 1, mx0 = 0, my0 = 0, moved = false;
  const tDist = ts => Math.hypot(ts[0].clientX - ts[1].clientX, ts[0].clientY - ts[1].clientY) || 1;
  const tMid = (ts, r) => ({
    x: (ts[0].clientX + ts[1].clientX) / 2 - r.left,
    y: (ts[0].clientY + ts[1].clientY) / 2 - r.top,
  });

  vp.addEventListener("touchstart", e => {
    if(!vvFree()) return;
    const v = tv();
    if(e.touches.length === 2){
      const r = vp.getBoundingClientRect();
      const m = tMid(e.touches, r);
      mode = "pinch"; moved = true;
      d0 = tDist(e.touches); s0 = v.scale; vx0 = v.x; vy0 = v.y; mx0 = m.x; my0 = m.y;
      e.preventDefault();
    } else if(e.touches.length === 1){
      mode = "pan"; moved = false;
      sx = e.touches[0].clientX; sy = e.touches[0].clientY;
      vx0 = v.x; vy0 = v.y;
    }
  }, {passive: false});

  vp.addEventListener("touchmove", e => {
    if(!mode || !vvFree()) return;
    const v = tv();
    if(mode === "pinch" && e.touches.length === 2){
      const r = vp.getBoundingClientRect();
      const m = tMid(e.touches, r);
      const ns = clampScale(s0 * (tDist(e.touches) / d0));
      v.scale = ns;
      v.x = m.x - (mx0 - vx0) * (ns / s0);
      v.y = m.y - (my0 - vy0) * (ns / s0);
      v.fitted = true;
      modelTreeApply(vp);
      e.preventDefault();
    } else if(mode === "pan" && e.touches.length === 1){
      const dx = e.touches[0].clientX - sx, dy = e.touches[0].clientY - sy;
      if(!moved && Math.hypot(dx, dy) > 6) moved = true;
      if(moved){
        v.x = vx0 + dx;
        v.y = vy0 + dy;
        v.fitted = true;
        modelTreeApply(vp);
        e.preventDefault();
      }
    }
  }, {passive: false});

  const endTouch = e => {
    if(moved) modelTreeDraggedAt = Date.now();
    if(e.touches.length === 1 && mode === "pinch"){
      const v = tv();
      mode = "pan"; sx = e.touches[0].clientX; sy = e.touches[0].clientY; vx0 = v.x; vy0 = v.y;
    } else if(e.touches.length === 0){
      mode = null; moved = false;
    }
  };
  vp.addEventListener("touchend", endTouch);
  vp.addEventListener("touchcancel", endTouch);

  vp.addEventListener("wheel", e => {
    e.preventDefault();
    const r = vp.getBoundingClientRect();
    const cx = e.clientX - r.left, cy = e.clientY - r.top;
    const v = tv();
    const factor = e.deltaY < 0 ? 1.12 : 1 / 1.12;
    const ns = clampScale(v.scale * factor);
    v.x = cx - (cx - v.x) * (ns / v.scale);
    v.y = cy - (cy - v.y) * (ns / v.scale);
    v.scale = ns;
    v.fitted = true;
    modelTreeApply(vp);
  }, {passive: false});

  vp.addEventListener("mousedown", e => {
    if(e.button !== 0) return;
    const v = tv();
    mode = "mouse"; moved = false;
    sx = e.clientX; sy = e.clientY; vx0 = v.x; vy0 = v.y;
    vp.classList.add("fm-ht-drag");
    const onMove = me => {
      const dx = me.clientX - sx, dy = me.clientY - sy;
      if(!moved && Math.hypot(dx, dy) > 5) moved = true;
      if(moved){
        v.x = vx0 + dx;
        v.y = vy0 + dy;
        v.fitted = true;
        modelTreeApply(vp);
      }
    };
    const onUp = () => {
      if(moved) modelTreeDraggedAt = Date.now();
      mode = null; moved = false;
      vp.classList.remove("fm-ht-drag");
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  });
}

function modelGrowthHtml(value, base, id){
  if(value == null || base == null) return "–";
  const signed = id !== "net_sales" && id !== "sga";
  if(base <= 0) return signed ? gc({state:value > 0 ? "turn_profit" : "loss"}) : "–";
  if(signed && value <= 0) return gc({state:"turn_loss"});
  const change = Math.round((value / base - 1) * 1000) / 10;
  return gc({state:change >= 0 ? "up" : "down", pct:change});
}

function modelNextQuarterHtml(res, c, st){
  const {doc, plan, market, actuals} = res;
  const target = plan.quarters.find(q => !q.isActual)?.id;
  if(!target) return "";
  const prior = (Number(target.slice(0, 4)) - 1) + target.slice(4);
  const previous = doc.horizon.actualThrough;
  const history = actuals?.quarters || {};
  const actual = history[target];
  const grid = c.computed.quarters;
  const labels = {net_sales:"売上", gross_profit:"粗利", sga:"販管費", operating_income:"営利", net_income:"純利", eps:"EPS"};
  const ids = MODEL_PL_ANCHOR_ORDER.filter(id => doc.plAnchors[id]);
  const period = q => Object.fromEntries(ids.map(id => [id, q === target ? grid[id][q] : grid[id][q] ?? history[q]?.[id]]));
  const forecast = period(target), year = period(prior), last = period(previous);
  const row = (label, cls, cell) => `<tr class="${cls}"><td class="l">${label}</td>`
    + ids.map(id => `<td class="num">${cell(id)}</td>`).join("") + "</tr>";
  const amounts = (label, q, values, cls = "") => {
    const date = modelQuarterYM(q, doc.meta.fiscalYearEndMonth);
    const badge = modelQParts(q);
    return row(`${label}${under(modelEsc(date) + ' <span class="qb ' + badge.cls + '">' + badge.q + '</span>')}`, cls, id => {
      const value = values[id];
      const amount = modelFmt(value, MODEL_ANCHOR_META[id].unit, id === "eps" ? 2 : undefined);
      const rate = id === "net_sales" || id === "eps" ? "" : finMargin(values, id);
      return `<span class="${value < 0 ? "loss" : ""}">${amount}</span>${rate}`;
    });
  };
  const comparison = (label, values, base) => row(label, "", id => {
    const value = values[id], ref = base[id];
    const diff = value == null || ref == null ? null : value - ref;
    return modelFmtSigned(diff, MODEL_ANCHOR_META[id].unit, id === "eps" ? 2 : undefined)
      + under(modelGrowthHtml(value, ref, id));
  });
  const rows = amounts("前年同期", prior, year) + amounts("前Q", previous, last)
    + amounts("試算", target, forecast, "now act")
    + comparison("前年同期差" + under("前年同期比"), forecast, year)
    + comparison("前Q差" + under("前Q比"), forecast, last)
    + (actual ? amounts("実績", target, actual, "act sep") + comparison("実績−試算" + under("試算比"), actual, forecast) : "");
  const drivers = doc.nextQuarter.drivers.map(d => {
    const row = doc.rows.find(r => r.id === d.rowId);
    const value = modelFmt(grid[row.id][target], row.unit, modelRowDigits(row));
    return `<li><b>${modelEsc(row.label)}　${value}</b>　${modelEsc(d.observed)}（${modelEsc(d.source)}・${modelEsc(d.published)}）`
      + `<br>基本の仮定　${modelEsc(d.assumption)}　／　見直し　${modelEsc(d.invalidate)}</li>`;
  }).join("");
  const cases = (doc.scenarios.length ? ["bear", "", "bull"] : [""]).map(id => {
    const scenario = doc.scenarios.find(s => s.id === id);
    const base = id === (st.scenario || "") ? c.base
      : modelEvaluate(doc, plan, modelScenarioOverrides(doc, id), market, actuals).computed;
    return `<span>${modelEsc(scenario?.label || "基本")} <b>${modelFmt(base.quarters.operating_income[target], "jpy_m")}</b></span>`;
  }).join("");
  const mixed = [prior, previous].some(q => history[q]?.consolidated === (doc.meta.consolidation === "non_consolidated"));
  return `<div class="fm-heading"><b>${actual ? "予想と実績" : "次Q予想"}　${modelEsc(target)} 単独</b>百万円・EPSは円</div>`
    + `<div class="fm-next"><table class="sheet fin"><thead><tr><th class="l">決算期</th>`
    + ids.map(id => `<th>${labels[id]}</th>`).join("") + `</tr></thead><tbody>${rows}</tbody></table></div>`
    + (mixed ? "<p>比較対象に連結区分の異なる期があります。</p>" : "")
    + `<div class="fm-cases">営業利益（編集前）${cases}</div>`
    + (drivers ? `<details class="fm-drivers"><summary>予想の根拠と見直し条件</summary><ul>${drivers}</ul></details>` : "");
}

function modelStripHtml(res, c, st){
  const doc = res.doc, meta = doc.meta || {}, mk = res.market || {}, act = res.actuals || {};
  const revs = res.revisions || [];
  const revPick = revs.length > 1
    ? `<select id="fm-rev" aria-label="版">${revs.slice().reverse().map(r => `<option value="${r.revision}"${r.revision === res.revision ? " selected" : ""}>版${r.revision}（${modelEsc(modelSavedAt(r.saved_at))}）${modelEsc(modelAuthorLabel(r.author_ai))}</option>`).join("")}</select>`
    : `<span class="fm-meta-item">版${res.revision}（${modelEsc(modelSavedAt(res.saved_at))}）</span>`;

  const priceNow = mk.price;
  const priceAsOf = mk.asOfPrice;
  const priceStr = priceNow != null
    ? `${modelFmt(priceNow, "jpy")}円${priceAsOf != null && !modelCloseNum(priceNow, priceAsOf) ? ` <span class="sub">(基準時 ${modelFmt(priceAsOf, "jpy")}円)</span>` : ""}`
    : (priceAsOf != null ? `${modelFmt(priceAsOf, "jpy")}円 <span class="sub">(基準時)</span>` : "–");
  const mcapStr = mk.marketCapM != null ? `${modelFmt(mk.marketCapM, "jpy_m")}百万` : "–";
  const ncStr = mk.netCashM != null
    ? `${mk.netCashM > 0 ? "+" : ""}${modelFmt(mk.netCashM, "jpy_m")}百万${mk.latestBsDate ? ` <span class="sub">(${modelEsc(mk.latestBsDate)})</span>` : ""}`
    : "–";

  const srcs = (meta.sources || []).map(s => {
    const title = s.url ? `<a href="${modelEsc(s.url)}" target="_blank" rel="noopener noreferrer">${modelEsc(s.title)}</a>` : modelEsc(s.title);
    const tail = [s.date, s.note].filter(Boolean).map(modelEsc).join(" / ");
    return `<li>${title}${tail ? ` <span class="sub">${tail}</span>` : ""}</li>`;
  }).join("");

  const scens = doc.scenarios;
  const scenHtml = `<div class="fin-tabs fm-scen" id="fm-scen" role="group" aria-label="シナリオ">`
      + `<button type="button" class="ftab${st.scenario === "" ? " on" : ""}" data-scenario="">基本予想</button>`
      + scens.map(s => `<button type="button" class="ftab${st.scenario === s.id ? " on" : ""}" data-scenario="${modelEsc(s.id)}" title="${modelEsc(s.description || s.label)}">${modelEsc(s.label)}</button>`).join("")
      + `</div>`;
  const activeScen = scens.find(s => s.id === st.scenario);

  const nEdits = modelEditCount(st.edits);
  const editCtl = nEdits
    ? `<span class="fm-chg">変更 ${nEdits}件</span><button type="button" class="fm-btn" id="fm-reset">リセット</button>`
    : "";

  const errs = c.issues.filter(i => i.level === "error").length;
  const warns = c.issues.filter(i => i.level === "warning").length;
  const issueBtn = c.issues.length
    ? `<button type="button" id="fm-issue-btn" class="fm-issue-btn ${errs ? "ng" : "warn"}" aria-expanded="${st.issuesOpen}">${errs ? `エラー ${errs}件` : `確認 ${warns}件`}</button>`
    : "";

  const forecastAnns = (res.plan.annuals || []).filter(a => a.hasForecast);
  const valAnns = forecastAnns.length ? forecastAnns : (res.plan.annuals || []);
  const valItems = valAnns.map(a => {
    const curV = (c.computed.valuations || {})[a.id] || {};
    const baseV = (c.base.valuations || {})[a.id] || {};
    const perMoved = c.changed && !modelCloseNum(curV.per, baseV.per);
    const evMoved = c.changed && !modelCloseNum(curV.evEbit, baseV.evEbit);
    const perWas = perMoved ? `<span class="fm-was">(${modelFmtMult(baseV.per)})</span>` : "";
    const evWas = evMoved ? `<span class="fm-was">(${modelFmtMult(baseV.evEbit)})</span>` : "";
    return `<span class="fm-val-fy${perMoved || evMoved ? " moved" : ""}">`
      + `<b class="fm-fy-tag">${modelEsc(modelFyLabel(a.id, a.hasForecast))}</b>`
      + `<span class="fm-val-m">PER <strong>${modelFmtMult(curV.per)}</strong>${perWas}</span>`
      + `<span class="fm-val-m">EV/営利 <strong>${modelFmtMult(curV.evEbit)}</strong>${evWas}</span>`
      + `</span>`;
  }).join("");

  const curFy = doc.horizon && doc.horizon.currentFy;
  const annual = (c.computed.annuals || {})[curFy];
  const g = act.guidance && act.guidance.fy === curFy ? act.guidance : null;
  const metrics = annual ? ["net_sales", "operating_income"].map(id => {
    const gd = g && modelGuidanceDiff(c.computed, act, curFy, id);
    const rng = g && g.ranges && g.ranges[id];
    const range = rng ? `<span class="fm-range">（${modelFmt(rng[0], "jpy_m")}〜${modelFmt(rng[1], "jpy_m")}）</span>` : "";
    const pct = gd && gd.pct != null ? ` / ${gd.pct > 0 ? "+" : ""}${fmt(gd.pct * 100, 1)}%` : "";
    return `<div class="fm-metric"><span>${MODEL_ANCHOR_META[id].label}</span>`
      + `<strong>${modelFmt(annual[id], "jpy_m")}</strong>`
      + (gd ? `<div>会社計画比 <b class="${gd.diff > 0 ? "pos" : gd.diff < 0 ? "neg" : ""}">${modelFmtSigned(gd.diff, "jpy_m")}${pct}</b></div>`
        + `<div>計画 ${modelFmt(g[id], "jpy_m")}${range}</div>` : "")
      + `</div>`;
  }).join("") : "";

  const metaDetails = `<details class="fm-src"><summary>市場・出どころ${(meta.sources || []).length ? ` (${(meta.sources || []).length})` : ""}</summary>`
    + `<div class="fm-src-pop">`
    + `<div class="fm-meta">`
    + `<span class="fm-meta-item"><b>基準日</b> ${modelEsc(meta.asOfDate || "–")}</span>`
    + `<span class="fm-meta-item"><b>株価</b> ${priceStr}</span>`
    + `<span class="fm-meta-item"><b>時価総額</b> ${mcapStr}</span>`
    + `<span class="fm-meta-item"><b>NC</b> ${ncStr}</span>`
    + `<span class="fm-meta-item sub">金額:百万円</span>`
    + `</div>`
    + (srcs ? `<ul>${srcs}</ul>` : "")
    + `</div></details>`;

  const authorHtml = revs.length > 1 ? "" : modelAuthorsHtml(res);

  return `<div class="fm-strip-one">`
    + modelNextQuarterHtml(res, c, st)
    + `<div class="fm-heading"><b>${annual ? "今期予想　" + modelEsc(modelFyYM(curFy, meta.fiscalYearEndMonth)) : "バリュエーション"}</b><span>金額単位　百万円</span>`
    + `<button class="fm-btn fm-read" type="button" data-read-report>銘柄分析レポート ↓</button></div>`
    + `<div class="fm-overview">${metrics}<div class="fm-val-track">${valItems}</div></div>`
    + `<div class="fm-ctl">`
    + `<div class="fin-tabs fm-period" role="group" aria-label="表示期間">`
    + ["通期", "四半期を含む"].map((label, i) => {
      const on = !!st.quartersVisible === !!i;
      return `<button type="button" class="ftab${on ? " on" : ""}" data-period="${i}" aria-pressed="${on}">${label}</button>`;
    }).join("") + `</div>`
    + scenHtml + editCtl + issueBtn + revPick + authorHtml + metaDetails
    + `</div>`
    + `</div>`
    + (activeScen && activeScen.description ? `<div class="fm-scen-desc sub">${modelEsc(activeScen.label)}: ${modelEsc(activeScen.description)}</div>` : "");
}

function modelIssuesHtml(issues, labels){
  if(!issues || !issues.length) return "";
  return `<ul class="fm-issues">` + issues.map(i =>
    `<li><span class="qb ${i.level === "error" ? "qb-up" : "qb-rev"}">${modelEsc(i.code)}</span> `
    + `${i.rowId ? `<button type="button" class="fm-ref" data-goto="${modelEsc(i.rowId)}">${modelEsc(labels[i.rowId] || i.rowId)}</button> ` : ""}`
    + `${i.periodId ? `<span class="sub">[${modelEsc(i.periodId)}]</span> ` : ""}`
    + `${modelEsc(i.message)}</li>`
  ).join("") + `</ul>`;
}

function modelThesesHtml(doc, labels, active = 0, period){
  const theses = doc.theses || [];
  if(!theses.length) return "";
  return `<h3>投資仮説</h3>` + theses.map((t, idx) => {
    const open = idx === active;
    const chips = (t.rowIds || []).map(id => {
      const row = MODEL_ANCHOR_META[id] || (doc.rows || []).find(r => r.id === id);
      const val = period?.valOf(id);
      const suffix = row && row.unit !== "pct" ? MODEL_SUFFIX[row.unit] || "" : "";
      const value = row && val != null ? `<strong>${modelEsc(modelFmt(val, row.unit, modelRowDigits(row)) + suffix)}</strong>` : "";
      return `<button type="button" class="fm-chip" data-goto="${modelEsc(id)}">${modelEsc(labels[id] || id)}${value}</button>`;
    }).join("");
    return `<article class="fm-thesis" data-thesis="${modelEsc(t.id || idx)}">`
      + `<button type="button" class="fm-th-head" aria-expanded="${open}" data-thesis-index="${idx}">`
      + `<span class="fm-th-num">仮説 ${idx + 1}</span>${modelEsc(t.title)}</button>`
      + `<div class="fm-th-body"${open ? "" : " hidden"}>`
      + `<dl class="fm-th-dl">`
      + `<dt>仮説</dt><dd>${modelEsc(t.hypothesis)}</dd>`
      + `<dt>根拠</dt><dd>${modelEsc(t.evidence)}</dd>`
      + `<dt class="fm-th-chk">次Q判定</dt><dd class="fm-th-chk">${modelEsc(t.nextQuarterCheck)}</dd>`
      + `</dl>`
      + (chips ? `<div class="fm-th-caption">関連KPI　${modelEsc(period?.periodLbl || "")} 予想</div><div class="fm-th-chips">${chips}</div>` : "")
      + `</div></article>`;
  }).join("");
}

function modelIsEditedCell(row, col, edits){
  const re = edits && edits[row.id];
  if(!re) return false;
  if(col.kind === "q") return re[col.qId] !== undefined || (col.isForecast && re[col.fy] !== undefined);
  if(col.kind === "fy") return re[col.fy] !== undefined;
  return false;
}

function modelHeadCellHtml(col){
  const cls = [];
  if(col.isForecast && col.kind === "q") cls.push("fm-fc");
  if(col.kind === "fy") cls.push("fm-fy-col");
  if(col.kind === "guidance") cls.push("fm-g-col");
  if(col.kind === "guidance_diff") cls.push("fm-gd-col");
  if(col.edge) cls.push("fs-edge");
  if(col.fySep) cls.push("fm-fy-sep");
  if(col.isPostSave) cls.push("fm-post-col");

  const prefix = col.prefixBadge ? `<span class="qb ${col.prefixBadgeCls}">${modelEsc(col.prefixBadge)}</span>` : "";
  const main = col.badge ? `<span class="qb ${col.badgeCls}">${modelEsc(col.badge)}</span>` : "";
  const badges = prefix || main ? `<span class="g">${prefix}${main}</span>` : "";
  return `<th${cls.length ? ` class="${cls.join(" ")}"` : ""} data-col="${modelEsc(col.key)}">`
    + `<span class="fm-th-lbl">${modelEsc(col.label)}</span>${badges}</th>`;
}

function modelAnchorCellHtml(item, col, c, actuals, doc){
  const cls = ["num"];
  if(col.isForecast && col.kind === "q") cls.push("fm-fc");
  if(col.kind === "fy") cls.push("fm-fy-col");
  if(col.kind === "guidance") cls.push("fm-g-col");
  if(col.kind === "guidance_diff") cls.push("fm-gd-col");
  if(col.edge) cls.push("fs-edge");
  if(col.fySep) cls.push("fm-fy-sep");
  if(col.isPostSave) cls.push("fm-post-col");

  if(col.kind === "guidance"){
    const g = actuals && actuals.guidance;
    const gv = g ? g[item.id] : null;
    const rng = g && g.ranges && g.ranges[item.id];
    const tip = rng ? `レンジ: ${modelFmt(rng[0], item.unit)}〜${modelFmt(rng[1], item.unit)}` : "";
    const rngSub = rng ? `<span class="fm-sub">${modelFmt(rng[0], item.unit)}〜${modelFmt(rng[1], item.unit)}</span>` : "";
    let rateSub = "";
    if(item.hasMargin && g && g.net_sales && gv != null){
      rateSub = `<span class="fm-rate">${modelEsc(modelFmt(gv / g.net_sales, "pct"))}</span>`;
    }
    if(gv != null && gv < 0 && item.unit === "jpy_m") cls.push("loss");
    return `<td class="${cls.join(" ")}"${tip ? ` title="${modelEsc(tip)}"` : ""}>${modelEsc(modelFmt(gv, item.unit))}${rateSub}${rngSub}</td>`;
  }

  if(col.kind === "guidance_diff"){
    const gd = modelGuidanceDiff(c.computed, actuals, col.fy, item.id);
    if(!gd) return `<td class="${cls.join(" ")}">–</td>`;
    const signCls = gd.diff > 0 ? "pos" : gd.diff < 0 ? "neg" : "";
    let subHtml = gd.pct != null ? `<span class="fm-sub ${signCls}">${gd.pct > 0 ? "+" : ""}${fmt(gd.pct * 100, 1)}%</span>` : "";
    if(item.hasMargin){
      const g = actuals && actuals.guidance;
      const gr = g && g.net_sales && g[item.id] != null ? g[item.id] / g.net_sales : null;
      const ms = ((c.computed.annuals || {})[col.fy] || {}).net_sales;
      const mv = ((c.computed.annuals || {})[col.fy] || {})[item.id];
      const mr = ms && mv != null ? mv / ms : null;
      if(gr != null && mr != null){
        const d = (mr - gr) * 100;
        const pCls = d > 0.05 ? "pos" : d < -0.05 ? "neg" : "";
        const txt = Math.abs(d) < 0.05 ? "0.0pt" : `${d > 0 ? "+" : "−"}${fmt(Math.abs(d), 1)}pt`;
        subHtml += `<span class="fm-rate ${pCls}">${txt}</span>`;
      }
    }
    return `<td class="${cls.join(" ")}"><span class="${signCls}">${modelEsc(modelFmtSigned(gd.diff, item.unit))}</span>${subHtml}</td>`;
  }

  const val = modelValVal(c.computed, item.id, col);
  const baseVal = modelValVal(c.base, item.id, col);
  if(val != null && val < 0 && item.unit === "jpy_m") cls.push("loss");
  if(c.changed && !modelCloseNum(val, baseVal)) cls.push("fm-moved");

  const attrs = [];
  let extra = "";

  if(item.hasMargin){
    const sales = modelValVal(c.computed, "net_sales", col);
    if(sales && val != null){
      extra += `<span class="fm-rate">${modelEsc(modelFmt(val / sales, "pct"))}</span>`;
    }
  }

  if(col.kind === "q" && col.isActual){
    const ov = ((doc.actualOverrides || {})[col.qId] || {})[item.id];
    if(ov){
      cls.push("fm-ov");
      attrs.push(`title="実績組替: ${modelEsc(ov.reason || "")}"`, `data-ov="${modelEsc(item.id)}|${modelEsc(col.qId)}"`);
      extra += `<span class="fm-ov-tag" title="${modelEsc(ov.reason || "実績組替")}">組替</span>`;
    }
  }

  if(col.kind === "q" && col.isPostSave){
    const actVal = ((actuals && actuals.quarters || {})[col.qId] || {})[item.id];
    if(actVal != null){
      const diff = val != null ? actVal - val : null;
      const dCls = diff != null ? (diff > 0 ? "pos" : diff < 0 ? "neg" : "") : "";
      const tip = `AI予想: ${modelFmt(val, item.unit)} / 発表実績: ${modelFmt(actVal, item.unit)}${diff != null ? ` (予実差 ${modelFmtSigned(diff, item.unit)})` : ""}`;
      attrs.push(`title="${modelEsc(tip)}"`);
      extra += `<span class="fm-post">実 ${modelEsc(modelFmt(actVal, item.unit))}${diff != null ? ` <span class="${dCls}">(${modelEsc(modelFmtSigned(diff, item.unit))})</span>` : ""}</span>`;
    }
  }

  return `<td class="${cls.join(" ")}" ${attrs.join(" ")}>${modelEsc(modelFmt(val, item.unit))}${extra}</td>`;
}

function modelDataCellHtml(row, col, c, st, isBreakdown){
  const cls = ["num"];
  if(col.isForecast && col.kind === "q") cls.push("fm-fc");
  if(col.kind === "fy") cls.push("fm-fy-col");
  if(col.kind === "guidance") cls.push("fm-g-col");
  if(col.kind === "guidance_diff") cls.push("fm-gd-col");
  if(col.edge) cls.push("fs-edge");
  if(col.fySep) cls.push("fm-fy-sep");
  if(col.isPostSave) cls.push("fm-post-col");

  if(col.kind === "guidance" || col.kind === "guidance_diff"){
    return `<td class="${cls.join(" ")}"></td>`;
  }

  const val = modelValVal(c.computed, row.id, col);
  const baseVal = modelValVal(c.base, row.id, col);
  const digits = modelRowDigits(row);
  const editable = row.kind === "input" && ((col.kind === "q" && col.isForecast) || (col.kind === "fy" && col.isForecast));
  const edited = modelIsEditedCell(row, col, st.edits);

  if(row.kind === "input" && col.isForecast) cls.push("fm-in");
  if(val != null && val < 0 && row.unit === "jpy_m") cls.push("loss");
  if(edited) cls.push("fm-ed");
  else if(c.changed && !modelCloseNum(val, baseVal)) cls.push("fm-moved");

  const attrs = [];
  if(editable){
    const editKey = col.kind === "q" ? col.qId : col.fy;
    attrs.push(`data-edit="${modelEsc(row.id)}|${modelEsc(editKey)}"`);
    if(st.editing && st.editing.rowId === row.id && st.editing.key === editKey) cls.push("fm-editing");
  }
  if(edited){
    attrs.push(`title="元の値: ${modelEsc(modelFmt(baseVal, row.unit, digits))}"`);
  }
  const text = modelEsc(modelFmt(val, row.unit, digits));
  const inner = isBreakdown ? `<span class="fm-bd-val">${text}</span>` : text;
  return `<td class="${cls.join(" ")}" ${attrs.join(" ")}>${inner}</td>`;
}

function modelBasisRowHtml(id, formula, basis, labels, totalCols){
  const bHtml = basis ? `<span class="fm-b-inline"><b>根拠:</b> ${modelEsc(basis)}</span>` : "";
  const fHtml = formula ? `<span class="fm-f-inline"><b>式:</b> ${modelReadableHtml(formula, labels)}</span>` : "";
  return `<tr class="fm-basis-row" data-basis-for="${modelEsc(id)}"><td class="l" colspan="${totalCols}"><div class="fm-basis-box">${bHtml}${fHtml}</div></td></tr>`;
}

function modelSheetHtml(doc, plan, c, actuals, st){
  const all = modelColumns(doc, plan, actuals);
  const cols = st.quartersVisible || !all.some(col => col.kind === "fy")
    ? all : all.filter(col => col.kind !== "q");
  const items = modelSheetRows(doc);
  const labels = modelRowLabels(doc);
  const openBasis = st.openBasis || new Set();
  const openGroups = st.openGroups || new Set();
  const totalCols = cols.length + 1;
  const twHtml = item => {
    if(!item.hasChildren) return `<span class="fm-tw fm-tw-empty" aria-hidden="true"></span>`;
    const gOpen = openGroups.has(item.id);
    return `<button type="button" class="fm-tw" data-toggle-group="${modelEsc(item.id)}" aria-expanded="${gOpen}" aria-label="${gOpen ? "内訳を閉じる" : "内訳を開く"}">${gOpen ? "▾" : "▸"}</button>`;
  };

  let h = `<thead><tr><th class="l">科目${st.quartersVisible ? "（3ヶ月）" : ""}</th>`
    + cols.map(col => modelHeadCellHtml(col, st)).join("")
    + `</tr></thead><tbody>`;

  for(const item of items){
    if(item.type === "sec"){
      h += `<tr class="fs-sec"><td class="l" colspan="${totalCols}"><span class="fs-sec-lbl">${modelEsc(item.label)}</span></td></tr>`;
      continue;
    }
    if(item.ancestors && item.ancestors.some(a => !openGroups.has(a))) continue;
    if(item.type === "anchor"){
      const uTag = item.unit === "jpy" ? `<span class="fm-utag">円</span>` : "";
      const hasInfo = !!(item.formula || item.basis);
      const isOpen = hasInfo && openBasis.has(item.id);
      const trCls = ["fm-anchor", item.main ? "fm-anchor-main" : "", isOpen ? "fm-basis-open" : "", st.flash === item.id ? "fm-flash" : ""].filter(Boolean).join(" ");
      const lblHtml = hasInfo
        ? `<button type="button" class="fm-lbl-btn" data-basis="${modelEsc(item.id)}" aria-expanded="${isOpen}">${modelEsc(item.label)}${uTag}</button>`
        : `${modelEsc(item.label)}${uTag}`;
      h += `<tr class="${trCls}" data-row="${modelEsc(item.id)}">`
        + `<td class="l" title="${modelEsc(item.basis || item.label)}"><span class="fs-lbl">${twHtml(item)}${lblHtml}</span></td>`
        + cols.map(col => modelAnchorCellHtml(item, col, c, actuals, doc)).join("")
        + `</tr>`;
      if(isOpen) h += modelBasisRowHtml(item.id, item.formula, item.basis, labels, totalCols);
      continue;
    }
    const r = item.row;
    const uTag = MODEL_UNIT_TAG[r.unit] && !(item.isBreakdown && r.unit === "jpy_m")
      ? `<span class="fm-utag">${MODEL_UNIT_TAG[r.unit]}</span>`
      : "";
    const hasInfo = !!(r.formula || r.basis);
    const isOpen = hasInfo && openBasis.has(r.id);
    const dCls = item.depth ? ` d${Math.min(item.depth, 2)}` : "";
    const trCls = [
      item.isBreakdown ? "fm-bd" : "fm-kpi-row",
      r.kind === "subtotal" ? "fs-sub" : "",
      isOpen ? "fm-basis-open" : "",
      st.flash === r.id ? "fm-flash" : "",
    ].filter(Boolean).join(" ");
    const lblCls = item.isBreakdown ? "fs-lbl fm-bd-lbl" : "fs-lbl";
    const lblHtml = hasInfo
      ? `<button type="button" class="fm-lbl-btn" data-basis="${modelEsc(r.id)}" aria-expanded="${isOpen}">${modelEsc(r.label)}${uTag}</button>`
      : `${modelEsc(r.label)}${uTag}`;
    h += `<tr class="${trCls}" data-row="${modelEsc(r.id)}">`
      + `<td class="l${dCls}" title="${modelEsc(r.basis || r.label)}"><span class="${lblCls}">${twHtml(item)}${lblHtml}</span></td>`
      + cols.map(col => modelDataCellHtml(r, col, c, st, item.isBreakdown)).join("")
      + `</tr>`;
    if(isOpen) h += modelBasisRowHtml(r.id, r.formula, r.basis, labels, totalCols);
  }

  return h + `</tbody>`;
}

function modelPopHtml(doc, plan, c, st){
  const ed = st.editing;
  if(!ed) return "";
  const row = (doc.rows || []).find(r => r.id === ed.rowId);
  if(!row) return "";
  const isFy = /^FY\d{2}$/.test(ed.key);
  const val = isFy
    ? ((c.computed.annuals || {})[ed.key] || {})[row.id] ?? null
    : ((c.computed.quarters || {})[row.id] || {})[ed.key] ?? null;
  const baseClean = isFy
    ? ((c.base.annuals || {})[ed.key] || {})[row.id] ?? null
    : ((c.base.quarters || {})[row.id] || {})[ed.key] ?? null;
  const step = modelStep(row);
  const periodLabel = isFy ? modelFyLabel(ed.key, true) : modelQuarterLabel(ed.key, false);
  const hasEdit = !!(st.edits[row.id] && st.edits[row.id][ed.key] !== undefined);
  const unitLabel = MODEL_SUFFIX[row.unit] || "";
  const stepLabel = row.unit === "pct" ? `${fmt(step * 100, modelDigits(step * 100))}pt` : `${fmt(step, modelDigits(step))}${unitLabel}`;

  return `<div class="fm-pop-head">`
    + `<div class="fm-pop-title"><b>${modelEsc(row.label)}</b> <span class="sub">${modelEsc(periodLabel)}</span></div>`
    + `<button type="button" class="fm-pop-x" data-pop-close aria-label="閉じる">×</button>`
    + `</div>`
    + `<div class="fm-pop-row">`
    + `<button type="button" class="fm-step" data-pop-step="-1" aria-label="${modelEsc(stepLabel)}減らす">−</button>`
    + `<input type="text" class="fm-pop-in" id="fm-pop-in" inputmode="decimal" value="${modelEsc(modelInputText(val, row.unit, step))}" aria-label="${modelEsc(row.label)} ${modelEsc(periodLabel)}">`
    + `<button type="button" class="fm-step" data-pop-step="1" aria-label="${modelEsc(stepLabel)}増やす">＋</button>`
    + (unitLabel ? `<span class="fm-pop-u">${modelEsc(unitLabel)}</span>` : "")
    + `</div>`
    + `<div class="fm-pop-foot">`
    + `<span class="sub">元: ${modelEsc(modelFmt(baseClean, row.unit, modelRowDigits(row)))} / 刻み ±${modelEsc(stepLabel)}</span>`
    + `<span class="fm-pop-acts">`
    + (hasEdit ? `<button type="button" class="fm-btn" data-pop-undo>↺ 戻す</button>` : "")
    + `<button type="button" class="fm-btn fm-btn-pri" data-pop-apply>確定</button>`
    + `</span>`
    + `</div>`
    + (isFy ? `<div class="fm-pop-hint sub">通期を変更すると予想四半期に自動配分されます</div>` : "");
}

function modelTipHtml(doc, st){
  const tip = st.tip;
  const ov = tip && ((doc.actualOverrides || {})[tip.qId] || {})[tip.anchorId];
  if(!ov) return "";
  const name = modelRowLabels(doc)[tip.anchorId] || tip.anchorId;
  const qLabel = modelQuarterLabel(tip.qId, true);
  return `<div class="fm-tip-h"><b>${modelEsc(name)}（${modelEsc(qLabel)}）実績組替</b><button type="button" class="fm-pop-x" data-tip-close aria-label="閉じる">×</button></div>`
    + `<div class="fm-tip-b">${modelEsc(ov.reason || "")}</div>`;
}

function modelPositionFloat(boxEl, anchorEl, floatEl){
  if(!boxEl || !anchorEl || !floatEl || typeof boxEl.getBoundingClientRect !== "function") return;
  const br = boxEl.getBoundingClientRect();
  const ar = anchorEl.getBoundingClientRect();
  const fw = floatEl.offsetWidth || 260;
  const fh = floatEl.offsetHeight || 110;
  let left = ar.left - br.left;
  const maxLeft = Math.max(4, br.width - fw - 4);
  left = Math.max(4, Math.min(left, maxLeft));
  let top = ar.bottom - br.top + 4;
  if(ar.bottom + fh + 16 > (typeof window !== "undefined" ? window.innerHeight : 900) && ar.top - br.top > fh + 8){
    top = Math.max(4, ar.top - br.top - fh - 4);
  }
  floatEl.style.left = `${Math.round(left)}px`;
  floatEl.style.top = `${Math.round(top)}px`;
}

function resetStockModel(){
  if(modelFlashTimer){ clearTimeout(modelFlashTimer); modelFlashTimer = 0; }
  stockModel = modelFreshState();
  const host = $("#st-sub-model");
  if(host) host.removeAttribute("data-mounted");
  if($("#fm-main")) $("#fm-main").hidden = true;
  if($("#fm-empty")) $("#fm-empty").hidden = true;
  if($("#fm-summary-view")) $("#fm-summary-view").hidden = true;
  if($("#fm-detail-view")) $("#fm-detail-view").hidden = true;
}

function loadStockModelSummary(){
  const st = stockModel;
  const code = stockCode;
  if(st.summary && st.code === code) return Promise.resolve(st.summary);
  if(st.sumReq) return st.sumReq;
  st.sumReq = api(`/api/stock/${code}/models`, {signal: stockAc.signal}).then(d => {
    if(code === stockCode){
      stockModel.summary = d;
      stockModel.code = code;
    }
    return d;
  }).finally(() => { if(code === stockCode && stockModel.sumReq === st.sumReq) stockModel.sumReq = null; });
  return st.sumReq;
}

function loadStockModel(){
  const st = stockModel;
  const code = stockCode, key = st.modelKey, rev = st.revision;
  if(st.res && st.code === code && (!key || st.res.model_key === key) && (!rev || st.res.revision === rev)){
    return Promise.resolve(st.res);
  }
  if(st.req) return st.req;
  const qs = [];
  if(key) qs.push(`model_key=${encodeURIComponent(key)}`);
  if(rev) qs.push(`revision=${rev}`);
  const query = qs.length ? `?${qs.join("&")}` : "";
  st.req = api(`/api/stock/${code}/model` + query, {signal: stockAc.signal}).then(d => {
    if(code === stockCode && key === stockModel.modelKey && rev === stockModel.revision){
      stockModel.res = d;
      stockModel.modelKey = d.model_key;
      stockModel.code = code;
    }
    return d;
  }).finally(() => { if(code === stockCode && stockModel.req === st.req) stockModel.req = null; });
  return st.req;
}

function modelRenderNav(){
  const nav = $("#fm-nav");
  if(!nav) return;
  nav.innerHTML = modelNavHtml(stockModel.summary, stockModel.res, stockModel);
}

function modelRenderSummary(){
  const st = stockModel, sum = st.summary;
  if(!sum) return;
  modelRenderNav();
  if($("#fm-summary-view")) $("#fm-summary-view").hidden = false;
  if($("#fm-detail-view")) $("#fm-detail-view").hidden = true;
  if($("#fm-sum-bar")) $("#fm-sum-bar").innerHTML = modelSummaryBarHtml(sum, st);
  if($("#fm-sum-tbl")) $("#fm-sum-tbl").innerHTML = modelSummaryHtml(sum, st);
}

async function renderStockModelTab(){
  const code = stockCode;
  if(stockModel.view === "summary"){
    let sum;
    try { sum = await loadStockModelSummary(); }
    catch(e){
      if(e.name === "AbortError" || code !== stockCode) return;
      if(String(e.message) === "404") return modelShowEmpty(code);
      $("#fm-main").hidden = true;
      stockMsg("読み込めませんでした。");
      return;
    }
    if(code !== stockCode || stockSub !== "model" || stockModel.view !== "summary") return;
    $("#fm-empty").hidden = true;
    $("#fm-main").hidden = false;
    modelRenderSummary();
    return;
  }

  let res;
  try { res = await loadStockModel(); }
  catch(e){
    if(e.name === "AbortError" || code !== stockCode) return;
    if(String(e.message) === "404") return modelShowEmpty(code);
    $("#fm-main").hidden = true;
    stockMsg("読み込めませんでした。");
    return;
  }
  if(code !== stockCode || stockSub !== "model" || res !== stockModel.res || stockModel.view !== "detail") return;
  $("#fm-empty").hidden = true;
  $("#fm-main").hidden = false;
  if($("#fm-summary-view")) $("#fm-summary-view").hidden = true;
  if($("#fm-detail-view")) $("#fm-detail-view").hidden = false;
  modelRenderNav();
  if($("#st-sub-model").dataset.mounted !== `${code}|${res.model_key}|${res.revision}`) modelMount(res);
  else modelRender();
}

async function modelShowEmpty(code){
  $("#fm-main").hidden = true;
  const box = $("#fm-empty");
  box.hidden = false;
  box.innerHTML = `<p>この銘柄の財務モデルはまだありません。</p><p class="sub">AI に MCP の <code>model_put</code> で作らせると、ここで前提を動かして見られます。</p>`;
  let list = stockModel.list;
  if(!list){
    try { list = (await api("/api/models", {signal: stockAc.signal})).models; }
    catch(e){ return; }
    stockModel.list = list;
  }
  if(code !== stockCode || stockSub !== "model" || !list.length) return;
  box.innerHTML += `<h3>モデルのある銘柄</h3><div class="tbl-wrap"><table class="sheet fm-list"><thead><tr><th class="l">銘柄</th><th class="l">モデル</th><th class="l">基準日</th><th>版</th><th class="l">保存</th></tr></thead><tbody>`
    + list.map(m => `<tr><td class="l"><a href="#stock/${modelEsc(m.code)}/model">${modelEsc(m.code.slice(0, 4))} ${modelEsc(m.name || "")}</a></td>`
      + `<td class="l">${modelEsc(modelSeriesLabel(m.model_key, m.author_ai))}</td>`
      + `<td class="l">${modelEsc(m.as_of_date || "–")}</td><td class="num">${m.revision}</td>`
      + `<td class="l">${modelEsc(modelSavedAt(m.saved_at))}</td></tr>`).join("")
    + `</tbody></table></div>`;
}

function modelMount(res){
  const st = stockModel;
  const host = $("#st-sub-model");
  if(host) host.dataset.mounted = `${res.code}|${res.model_key || "default"}|${res.revision}`;
  if($("#fm-segments")) $("#fm-segments").innerHTML = "";
  st.thesisIndex = 0;
  st.treeRoot = "";
  st.treeSelected = "";
  st.treeView.fitted = false;
  modelReportMount(res);
  const doc = res.doc;
  st.editing = null;
  st.tip = null;

  if(!res.plan){
    $("#fm-strip").innerHTML = "";
    if($("#fm-tree")){ $("#fm-tree").innerHTML = ""; $("#fm-tree").hidden = true; }
    $("#fm-theses").innerHTML = "";
    $("#fm-tbl").innerHTML = "";
    $("#fm-warn").hidden = false;
    $("#fm-warn").innerHTML = `保存した文書を検証できず、計算できません。${modelIssuesHtml(res.issues, {})}`;
    return;
  }

  if(st.scenario && !doc.scenarios.some(s => s.id === st.scenario)) st.scenario = "";
  const miss = res.computed ? modelMismatch(doc, res.plan, res.computed, res.market, res.actuals) : 0;
  $("#fm-warn").hidden = !miss;
  $("#fm-warn").textContent = miss ? `画面の計算がサーバーの計算と ${miss} セル食い違います。古い画面が残っているかもしれないので、再読み込みしてください。` : "";
  modelRender();
}

function modelSegmentsHtml(doc, plan, c, actuals, selected){
  const periods = actuals?.segments || {};
  const layer = doc.segments;
  const notes = new Map((layer?.items || []).map(s => [s.name, s]));
  const actualIds = (plan.quarters || []).filter(q => q.isActual).map(q => q.id).reverse();
  const ids = actualIds.filter(id => periods[id] || layer);
  if(!ids.length && !layer) return '<div class="fm-seg-head"><b>セグメント</b> 実績なし · 単一セグメントかどうかは要確認</div>';
  const id = ids.includes(selected) ? selected : (ids.find(q => periods[q]) || ids[0]);
  const period = periods[id];
  const facts = period?.items || {};
  const forecast = modelKpiPeriod(doc, plan, c);
  const names = [...new Set([...Object.keys(facts), ...notes.keys()])];
  const labels = modelRowLabels(doc);
  const fmtM = n => modelFmt(n, "jpy_m", 0);
  const rowValue = key => c.computed.quarters?.[key]?.[id];
  const cells = (sales, profit, adj) => {
    const margin = !adj && sales > 0 && profit != null ? profit / sales : null;
    return `<td>${fmtM(sales)}</td><td class="${profit < 0 ? "negative" : ""}">${fmtM(profit)}</td><td>${modelFmt(margin, "pct")}</td>`;
  };
  let count = 0, done = 0;
  const details = [];
  const rows = names.map((name, index) => {
    const note = notes.get(name), fact = Object.hasOwn(facts, name) ? facts[name] : null;
    const adj = fact?.adjustment ?? note?.adjustment;
    if(!adj){ count++; if(note?.research) done++; }
    const sales = fact ? fact.sales : rowValue(note.salesRow);
    const profit = fact ? fact.profit : rowValue(note.profitRow);
    const src = fact ? "自動" : layer?.mode === "single" ? "全社PL" : "AI入力";
    if(note?.research) details.push(`<div hidden data-seg-note="${index}" class="fm-seg-note"><strong>${modelEsc(name)}</strong> ·
      <b>AI調査</b> ${modelEsc(note.research)}<br><b>出典</b> ${modelEsc(note.evidence)}
      <br><b>次回確認</b> ${modelEsc(note.nextCheck)}<br>
      ${[note.salesRow, note.profitRow, ...note.kpiRows].map(k =>
        `<button type="button" class="fm-chip" data-goto="${modelEsc(k)}">${modelEsc(labels[k] || k)}</button>`).join("")}
      </div>`);
    const detail = note?.research ? `<button type="button" class="fm-seg-toggle" data-seg="${index}" aria-expanded="false">調査済 ▾</button>`
      : adj ? "調整" : note ? "予想のみ" : '<span class="pending">未調査</span>';
    return `<tr><th scope="row">${modelEsc(name)} <small>${src}${period && !fact ? "・単独" : ""}</small></th>
      ${cells(sales, profit, adj)}${cells(note ? forecast.valOf(note.salesRow) : null, note ? forecast.valOf(note.profitRow) : null, adj)}
      <td>${detail}</td></tr>`;
  }).join("");
  const options = ids.map(q => `<option value="${modelEsc(q)}"${q === id ? " selected" : ""}>${modelEsc(modelQuarterLabel(q, true))}</option>`).join("");
  const span = period ? `${period.start} 〜 ${period.end} · 開示期間` : "3か月単独";
  const title = layer?.mode === "single" ? "単一セグメント" : "セグメント別業績";
  return `<div class="fm-seg-head"><b>${title}</b>${layer && !done ? "" : `<span>調査 ${done} / ${count}</span>`}
    ${options ? `<select aria-label="セグメント実績期">${options}</select>` : ""}
    ${modelEsc(span)}<span>百万円</span></div>
    <div class="fm-seg-scroll"><table class="sheet"><thead><tr><th rowspan="2">事業</th><th colspan="3">実績 · ${period ? "開示期間" : "単独"}</th>
    <th colspan="3">${modelEsc(forecast.periodLbl)} 予想 · 単独</th><th rowspan="2">AI調査</th></tr>
    <tr><th>外部売上</th><th>利益</th><th>利益率</th><th>外部売上</th><th>利益</th><th>利益率</th></tr></thead>
    <tbody>${rows}</tbody></table></div>
    ${details.join("")}
    <div class="fm-seg-foot">利益率は外部売上比。– は未開示・未設定。${period ? " 書類 " + modelEsc(period.source) : ""}
    ${layer?.evidence ? modelEsc(layer.evidence) : ""}</div>`;
}

function modelRenderSegments(res, c){
  const el = $("#fm-segments");
  if(!el) return;
  const draw = id => {
    el.innerHTML = modelSegmentsHtml(res.doc, res.plan, c, res.actuals, id);
    const select = el.querySelector?.("select");
    for(const btn of el.querySelectorAll?.("[data-seg]") || []){
      btn.onclick = () => {
        const open = btn.getAttribute("aria-expanded") !== "true";
        for(const other of el.querySelectorAll("[data-seg]")) other.setAttribute("aria-expanded", String(open && other === btn));
        for(const note of el.querySelectorAll("[data-seg-note]")) note.hidden = !open || note.dataset.segNote !== btn.dataset.seg;
      };
    }
    if(select) select.onchange = () => draw(select.value);
  };
  draw(el.querySelector?.("select")?.value);
}


function modelRender(){
  const st = stockModel, res = st.res;
  if(!res || !res.plan) return;
  const doc = res.doc;
  const c = modelCompute(doc, res.plan, st.scenario, st.edits, res.market, res.actuals);
  const labels = modelRowLabels(doc);

  modelRenderNav();
  modelRenderSegments(res, c);
  const nextScroll = $("#fm-strip .fm-next")?.scrollLeft;
  $("#fm-strip").innerHTML = modelStripHtml(res, c, st);
  if(nextScroll) $("#fm-strip .fm-next").scrollLeft = nextScroll;
  const issuesEl = $("#fm-issues");
  issuesEl.hidden = !st.issuesOpen || !c.issues.length;
  issuesEl.innerHTML = st.issuesOpen ? modelIssuesHtml(c.issues, labels) : "";
  const wrapEl = $("#fm-wrap");
  const wrapScroll = wrapEl ? wrapEl.scrollLeft : 0;
  $("#fm-tbl").innerHTML = modelSheetHtml(doc, res.plan, c, res.actuals, st);
  if(wrapEl && wrapScroll) wrapEl.scrollLeft = wrapScroll;

  $("#fm-theses").innerHTML = modelThesesHtml(doc, labels, st.thesisIndex, modelKpiPeriod(doc, res.plan, c));
  const treeEl = $("#fm-tree");
  if(treeEl){
    const treeHtml = modelKpiTreeHtml(doc, res.plan, c, st);
    treeEl.innerHTML = treeHtml;
    treeEl.hidden = !treeHtml;
    const vp = typeof treeEl.querySelector === "function" ? treeEl.querySelector("[data-tree-vp]") : null;
    if(vp){
      modelTreeBind(vp);
      if(!(st.treeView && st.treeView.fitted)) modelTreeFit(vp);
    }
  }
  const pop = $("#fm-pop");
  if(st.editing){
    pop.innerHTML = modelPopHtml(doc, res.plan, c, st);
    pop.hidden = false;
    const td = document.querySelector(`#fm-tbl td[data-edit="${st.editing.rowId}|${st.editing.key}"]`);
    if(td) modelPositionFloat($("#fm-sheet-box"), td, pop);
  } else {
    pop.hidden = true;
    pop.innerHTML = "";
  }

  const tipEl = $("#fm-tip");
  if(st.tip){
    const html = modelTipHtml(doc, st);
    tipEl.innerHTML = html;
    tipEl.hidden = !html;
    if(html){
      const td = document.querySelector(`#fm-tbl td[data-ov="${st.tip.anchorId}|${st.tip.qId}"]`);
      if(td) modelPositionFloat($("#fm-sheet-box"), td, tipEl);
    }
  } else {
    tipEl.hidden = true;
    tipEl.innerHTML = "";
  }

  return c;
}

function modelSetEdit(rowId, key, val){
  const st = stockModel, res = st.res;
  const doc = res.doc, plan = res.plan;
  const baseOv = modelScenarioOverrides(doc, st.scenario);
  const baseRes = modelEvaluate(doc, plan, baseOv, res.market, res.actuals).computed;
  const isFy = /^FY\d{2}$/.test(key);
  const baseVal = isFy
    ? ((baseRes.annuals || {})[key] || {})[rowId] ?? null
    : ((baseRes.quarters || {})[rowId] || {})[key] ?? null;

  const cells = {...(modelIsObj(st.edits[rowId]) ? st.edits[rowId] : {})};
  if(isFy){
    for(const qId of modelFyQuarterIds(plan, key)) delete cells[qId];
  }
  if(val === null || (baseVal != null && modelCloseNum(val, baseVal))){
    delete cells[key];
  } else {
    cells[key] = modelTrim(val);
  }
  if(Object.keys(cells).length) st.edits[rowId] = cells;
  else delete st.edits[rowId];
}

function modelStepEdit(dir){
  const st = stockModel, ed = st.editing;
  if(!ed || !st.res) return;
  const row = (st.res.doc.rows || []).find(r => r.id === ed.rowId);
  if(!row) return;
  const c = modelCompute(st.res.doc, st.res.plan, st.scenario, st.edits, st.res.market, st.res.actuals);
  const isFy = /^FY\d{2}$/.test(ed.key);
  const cur = isFy
    ? ((c.computed.annuals || {})[ed.key] || {})[row.id] ?? 0
    : ((c.computed.quarters || {})[row.id] || {})[ed.key] ?? 0;
  const step = modelStep(row);
  modelSetEdit(row.id, ed.key, modelTrim(cur + dir * step));
  modelRender();
}

function modelCommitPop(closeAfter){
  const st = stockModel, ed = st.editing;
  if(!ed || !st.res) return;
  const row = (st.res.doc.rows || []).find(r => r.id === ed.rowId);
  const inp = $("#fm-pop-in");
  if(row && inp){
    const parsed = modelParse(inp.value, row.unit);
    if(parsed !== undefined) modelSetEdit(row.id, ed.key, parsed);
  }
  if(closeAfter) st.editing = null;
  modelRender();
}

function modelGoto(rowId){
  const st = stockModel, res = st.res;
  if(!res) return;
  const target = modelSheetRows(res.doc).find(it => it.id === rowId);
  if(target && target.ancestors && target.ancestors.length){
    if(!st.openGroups) st.openGroups = new Set();
    for(const a of target.ancestors) st.openGroups.add(a);
  }
  st.editing = null;
  st.tip = null;
  st.flash = rowId;
  modelRender();
  const tr = document.querySelector(`#fm-tbl tr[data-row="${rowId}"]`);
  if(tr && typeof tr.scrollIntoView === "function") tr.scrollIntoView({block: "center", behavior: "smooth"});
  if(modelFlashTimer) clearTimeout(modelFlashTimer);
  if(typeof setTimeout === "function"){
    modelFlashTimer = setTimeout(() => {
      modelFlashTimer = 0;
      if(stockModel.flash === rowId){
        stockModel.flash = "";
        const cur = document.querySelector(`#fm-tbl tr.fm-flash`);
        if(cur) cur.classList.remove("fm-flash");
      }
    }, 1600);
  }
}

function modelAct(t){
  const st = stockModel;
  const hit = sel => t && typeof t.closest === "function" ? t.closest(sel) : null;
  let el;

  if((el = hit("[data-view]"))){
    const v = el.dataset.view;
    if(v === "summary"){
      st.view = "summary";
      st.editing = null;
      st.tip = null;
      renderStockModelTab();
      return false;
    }
  }
  if((el = hit("[data-open-model]"))){
    const key = el.dataset.openModel;
    if(st.modelKey !== key){
      st.modelKey = key;
      st.revision = null;
      st.res = null;
      st.req = null;
      st.edits = {};
      st.scenario = "";
      st.openBasis = new Set();
      st.openGroups = new Set();
      st.treeView = {x: 0, y: 0, scale: 1, fitted: false};
      st.treeSelected = "";
    }
    st.view = "detail";
    st.editing = null;
    st.tip = null;
    renderStockModelTab();
    return false;
  }
  if(!st.res || !st.res.plan) return false;

  if(hit("[data-read-report]")){
    $("#fm-report").scrollIntoView({block: "start"});
    return false;
  }
  if((el = hit("[data-period]"))){
    st.quartersVisible = el.dataset.period === "1";
    st.editing = null;
    st.tip = null;
    const wrap = $("#fm-wrap");
    if(wrap) wrap.scrollLeft = 0;
    return true;
  }
  if((el = hit("[data-thesis-index]"))){
    const index = Number(el.dataset.thesisIndex);
    st.thesisIndex = st.thesisIndex === index ? -1 : index;
    st.treeRoot = "";
    st.treeSelected = "";
    st.treeView.fitted = false;
    return true;
  }
  if((el = hit("[data-tree-root]"))){
    st.treeRoot = el.dataset.treeRoot;
    st.treeView = {x: 0, y: 0, scale: 1, fitted: false};
    st.treeSelected = "";
    return true;
  }
  if(hit("[data-tree-fit]")){
    st.treeView = {x: 0, y: 0, scale: 1, fitted: false};
    return true;
  }
  if((el = hit("[data-tree-info]"))){
    const id = el.dataset.treeInfo;
    st.treeSelected = st.treeSelected === id ? "" : id;
    return true;
  }
  if(hit("[data-tree-info-close]")){
    st.treeSelected = "";
    return true;
  }
  if((el = hit("[data-toggle-group]"))){
    const id = el.dataset.toggleGroup;
    if(!st.openGroups) st.openGroups = new Set();
    if(st.openGroups.has(id)) st.openGroups.delete(id);
    else st.openGroups.add(id);
    st.editing = null;
    st.tip = null;
    return true;
  }
  if((el = hit("[data-basis]"))){
    const id = el.dataset.basis;
    if(!st.openBasis) st.openBasis = new Set();
    if(st.openBasis.has(id)) st.openBasis.delete(id);
    else st.openBasis.add(id);
    st.editing = null;
    st.tip = null;
    return true;
  }
  if((el = hit("[data-scenario]"))){
    st.scenario = el.dataset.scenario;
    st.editing = null;
    st.tip = null;
    return true;
  }
  if(hit("#fm-reset")){
    st.edits = {};
    st.editing = null;
    return true;
  }
  if(hit("#fm-issue-btn")){
    st.issuesOpen = !st.issuesOpen;
    return true;
  }
  if((el = hit("[data-goto]"))){
    modelGoto(el.dataset.goto);
    return false;
  }
  if(hit("[data-pop-close]")){
    st.editing = null;
    return true;
  }
  if(hit("[data-tip-close]")){
    st.tip = null;
    return true;
  }
  if((el = hit("[data-pop-step]"))){
    modelStepEdit(Number(el.dataset.popStep));
    return false;
  }
  if(hit("[data-pop-undo]")){
    if(st.editing) modelSetEdit(st.editing.rowId, st.editing.key, null);
    return true;
  }
  if(hit("[data-pop-apply]")){
    modelCommitPop(true);
    return false;
  }
  if((el = hit("td[data-edit]"))){
    const [rowId, key] = el.dataset.edit.split("|");
    st.tip = null;
    if(st.editing && st.editing.rowId === rowId && st.editing.key === key){
      st.editing = null;
      return true;
    }
    st.editing = {rowId, key};
    modelRender();
    const inp = $("#fm-pop-in");
    if(inp){ inp.focus(); inp.select(); }
    return false;
  }
  if((el = hit("td[data-ov]"))){
    const [anchorId, qId] = el.dataset.ov.split("|");
    st.editing = null;
    st.tip = st.tip && st.tip.anchorId === anchorId && st.tip.qId === qId ? null : {anchorId, qId};
    return true;
  }
  if(hit("#fm-pop") || hit("#fm-tip")) return false;
  if(st.editing || st.tip){
    st.editing = null;
    st.tip = null;
    return true;
  }
  return false;
}

function modelClick(e){
  if(Date.now() - modelTreeDraggedAt < 250 && e.target && typeof e.target.closest === "function" && e.target.closest("[data-tree-vp]")) return;
  if(modelAct(e.target)){
    const toggle = e.target.closest("[data-thesis-index]");
    modelRender();
    if(toggle) document.querySelector(`[data-thesis-index="${toggle.dataset.thesisIndex}"]`)?.focus({preventScroll:true});
  }
}

if(typeof document !== "undefined" && document.addEventListener){
  const host = $("#st-sub-model");
  if(host){
    host.addEventListener("click", modelClick);
    host.addEventListener("keydown", e => {
      if(e.target && e.target.id === "fm-pop-in"){
        if(e.key === "Enter"){ e.preventDefault(); modelCommitPop(true); }
        if(e.key === "Escape"){ e.preventDefault(); stockModel.editing = null; modelRender(); }
      }
    });
    host.addEventListener("change", e => {
      const t = e.target;
      if(t && t.id === "fm-rev"){
        stockModel.revision = Number(t.value);
        stockModel.res = null;
        stockModel.edits = {};
        stockModel.editing = null;
        stockModel.tip = null;
        return renderStockModelTab();
      }
    });
    document.addEventListener("click", e => {
      if((!stockModel.editing && !stockModel.tip) || !stockModel.res) return;
      if(typeof e.composedPath === "function" && e.composedPath().includes(host)) return;
      stockModel.editing = null;
      stockModel.tip = null;
      modelRender();
    });
  }
  if(typeof window !== "undefined"){
    window.renderStockModelTab = renderStockModelTab;
    window.resetStockModel = resetStockModel;
  }
}

if(typeof module !== "undefined" && module.exports){
  module.exports = {
    MODEL_PL_ANCHOR_ORDER, MODEL_FUNCS, modelFmt, modelFmtSigned, modelFmtMult,
    modelInputText, modelParse, modelStep, modelQuarterLabel, modelFyLabel, modelQuarterYM, modelFyYM,
    modelFormulaParts, modelRowLabels, modelScenarioOverrides, modelMergeOverrides,
    modelEditCount, modelCompute, modelMismatch, modelColumns, modelSheetRows,
    modelSeriesLabel, modelSeriesShortLabel, modelNavHtml, modelSummaryBarHtml, modelSummaryHtml,
    modelKpiTreeHtml, modelStripHtml, modelThesesHtml, modelSheetHtml, modelPopHtml, modelTipHtml,
    modelIssuesHtml, modelAuthorsHtml, modelGuidanceDiff, modelSetEdit, modelStepEdit,
    modelSegmentsHtml, modelAct, modelMount, modelRender, modelFreshState,
  };
}
