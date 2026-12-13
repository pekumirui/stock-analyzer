const MODEL_VIEWS = [["summary", "サマリー"], ["drivers", "ドライバー"], ["statements", "3 表"], ["dcf", "DCF・感度"]];
const MODEL_SUFFIX = {jpy_m: "百万円", jpy: "円", pct: "", ratio: "倍", days: "日", count: ""};
const MODEL_ROW_CLASS = {subtotal: "fs-sub", total: "fs-tot", check: "fm-chk"};
const MODEL_CHART_UNIT = {jpy_m: ["money", 1e6], pct: ["pct", 100], jpy: ["yen", 1], ratio: ["num", 1], days: ["num", 1], count: ["num", 1]};
const MODEL_FUNCS = {prev: "前期", lag: "前の期", val: "期の値", sum: "合計", min: "最小", max: "最大", abs: "絶対値",
  round: "四捨五入", if: "もし", and: "かつ", or: "または", not: "でない", coalesce: "空なら", npv: "現在価値",
  last: "最終期", total: "予想期の合計", nforecast: "予想期の数", meta: "銘柄情報"};
const MODEL_OPS = {"*": "×", "/": "÷"};
const MODEL_TOKEN = /"[^"]*"|[A-Za-z_][A-Za-z0-9_]*|[0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?|<=|>=|==|!=|\s+|\S/g;
const MODEL_DEFAULT_TOLERANCE = 1;
const modelEsc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const modelIsObj = v => v !== null && typeof v === "object";
const modelForecast = doc => doc.periods.filter(p => p.type === "forecast").map(p => p.id);

let stockModel = modelFreshState();

function modelFreshState(){
  return {code: "", revision: null, res: null, req: null, list: null, scenario: "", edits: {}, shifts: {},
    view: "summary", folded: new Set(), open: "", issuesOpen: false, chartOff: {}};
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

function modelInputText(v, unit, step){
  const shown = modelShown(v, unit);
  return shown == null ? "" : String(Number(shown.toFixed(modelDigits(modelShown(step, unit)))));
}

function modelDeltaText(d, unit, step){
  const digits = Math.max(unit === "pct" ? 1 : 0, modelDigits(modelShown(step, unit)));
  const sign = d > 0 ? "+" : d < 0 ? "−" : "±";
  const body = fmt(Math.abs(modelShown(d, unit)), digits);
  return `${sign}${body}${unit === "pct" ? "pt" : MODEL_SUFFIX[unit] || ""}`;
}

function modelScenarioOverrides(doc, scenarioId){
  const sc = (doc.scenarios || []).find(s => s.id === scenarioId);
  const out = {};
  for(const [id, v] of Object.entries(sc ? sc.overrides : {})) out[id] = modelIsObj(v) ? {...v} : v;
  return out;
}

function modelOverrides(doc, scenarioId, edits, shifts, base){
  const out = modelScenarioOverrides(doc, scenarioId);
  const forecast = modelForecast(doc);
  for(const [id, d] of Object.entries(shifts)){
    const cells = {...(modelIsObj(out[id]) ? out[id] : {})};
    for(const p of forecast) if(base[id][p] != null) cells[p] = modelTrim(base[id][p] + d);
    out[id] = cells;
  }
  for(const [id, v] of Object.entries(edits)){
    out[id] = modelIsObj(v) ? {...(modelIsObj(out[id]) ? out[id] : {}), ...v} : v;
  }
  return out;
}

function modelEditCount(edits, shifts){
  let n = Object.values(shifts).filter(d => d !== 0).length;
  for(const v of Object.values(edits)) n += modelIsObj(v) ? Object.keys(v).length : 1;
  return n;
}

function modelCompute(doc, plan, scenarioId, edits, shifts){
  const base = modelEvaluate(doc, plan, modelScenarioOverrides(doc, scenarioId));
  const changed = modelEditCount(edits, shifts) > 0;
  const overrides = modelOverrides(doc, scenarioId, edits, shifts, base.values);
  const result = changed ? modelEvaluate(doc, plan, overrides) : base;
  return {base: base.values, overrides, values: result.values, issues: result.issues};
}

function modelSnap(x, step, dir){
  const k = dir < 0 ? Math.ceil(x / step - 1e-9) : Math.floor(x / step + 1e-9);
  return modelTrim(k * step);
}

function modelShiftRange(slider, cells){
  const known = cells.filter(v => v != null);
  if(!known.length) return {lo: 0, hi: 0, step: slider.step};
  let lo = slider.min - Math.min(...known), hi = slider.max - Math.max(...known);
  if(lo > hi){
    lo = slider.min - known[0];
    hi = slider.max - known[0];
  }
  return {lo: modelSnap(Math.min(lo, 0), slider.step, -1), hi: modelSnap(Math.max(hi, 0), slider.step, 1), step: slider.step};
}

function modelFormulaParts(formula, labels){
  const out = [];
  const tokens = String(formula || "").match(MODEL_TOKEN) || [];
  for(const [index, tok] of tokens.entries()){
    if(/^\s+$/.test(tok)){
      if(out.length) out.push({text: " "});
    } else if(tok === "meta" && tokens.slice(index + 1).find(t => t.trim()) === "("){
      out.push({text: MODEL_FUNCS.meta, fn: tok});
    } else if(labels[tok] !== undefined) out.push({text: labels[tok], row: tok});
    else if(MODEL_FUNCS[tok]) out.push({text: MODEL_FUNCS[tok], fn: tok});
    else out.push({text: MODEL_OPS[tok] || tok});
  }
  return out;
}

function modelTableRows(rows, folded, allRows){
  const byId = new Map((allRows || rows).map(r => [r.id, r]));
  const parents = new Set(rows.map(r => r.parentId).filter(Boolean));
  return rows.map(row => {
    let depth = 0, hidden = false;
    for(let p = row.parentId; p && depth < 50; p = (byId.get(p) || {}).parentId){
      depth++;
      if(folded.has(p)) hidden = true;
    }
    return {row, depth, hidden, parent: parents.has(row.id), folded: folded.has(row.id)};
  });
}

function modelCell(values, row, periodId){
  const v = values[row.id];
  return row.isScalar ? v : (v || {})[periodId] ?? null;
}

function modelKpis(doc, values, saved){
  const rows = new Map(doc.rows.map(r => [r.id, r]));
  const ids = doc.periods.map(p => p.id);
  const kpis = (doc.kpiCards || []).map(card => {
    const row = rows.get(card.rowId);
    const periodId = row.isScalar ? null : card.periodId;
    const value = modelCell(values, row, periodId);
    const was = saved ? modelCell(saved, row, periodId) : value;
    let compare = null;
    if(card.compareTo === "currentPrice" && value != null && doc.meta.currentPrice){
      compare = {label: "現在株価比", ratio: value / doc.meta.currentPrice - 1};
    }
    if(card.compareTo === "prevPeriod" && periodId){
      const at = ids.indexOf(periodId);
      const prev = at > 0 ? modelCell(values, row, ids[at - 1]) : null;
      if(prev && value != null) compare = {label: `${doc.periods[at - 1].label}比`, ratio: value / prev - 1};
    }
    return {label: card.label, rowId: row.id, periodId, unit: row.unit, value, was,
      changed: was !== value, compare};
  });
  if(doc.valuation?.terminalPvRowId){
    const value = modelTerminalShare(doc.valuation, values);
    const was = saved ? modelTerminalShare(doc.valuation, saved) : value;
    kpis.push({label: "継続価値の比率", unit: "pct", value, was, changed: was !== value});
  }
  return kpis;
}

function modelChecks(doc, values){
  const out = {rows: 0, failed: []};
  for(const row of doc.rows){
    if(row.kind !== "check") continue;
    out.rows++;
    const tol = Number.isFinite(row.tolerance) ? row.tolerance : MODEL_DEFAULT_TOLERANCE;
    for(const p of row.isScalar ? [null] : doc.periods.map(x => x.id)){
      const v = modelCell(values, row, p);
      if(v != null && Math.abs(v) > tol) out.failed.push({rowId: row.id, periodId: p, value: v});
    }
  }
  return out;
}

function modelSensitivity(doc, plan, overrides, values){
  const s = doc.sensitivity;
  if(!s) return null;
  const nearest = (vs, at) => at == null ? -1 : vs.reduce((best, v, i) => Math.abs(v - at) < Math.abs(vs[best] - at) ? i : best, 0);
  const cells = s.rowParam.values.map(r => s.colParam.values.map(c =>
    modelEvaluate(doc, plan, {...overrides, [s.rowParam.rowId]: r, [s.colParam.rowId]: c}).values[s.targetRowId]));
  return {cells, near: [nearest(s.rowParam.values, values[s.rowParam.rowId]), nearest(s.colParam.values, values[s.colParam.rowId])]};
}

function modelMismatch(doc, plan, saved){
  const mine = modelEvaluate(doc, plan, {}).values;
  let n = 0;
  for(const row of doc.rows){
    if(row.isScalar){ if(mine[row.id] !== saved[row.id]) n++; continue; }
    for(const p of doc.periods) if(mine[row.id][p.id] !== ((saved[row.id] || {})[p.id] ?? null)) n++;
  }
  return n;
}

function modelPeriodBadge(p){
  if(p.type === "actual") return ["実績", "fm-b-act"];
  return p.isGuidance ? ["会社計画", "fm-b-plan"] : ["予想", "fm-b-fc"];
}

function modelChartModel(doc, chart, values){
  const rows = new Map(doc.rows.map(r => [r.id, r]));
  const periods = new Map(doc.periods.map(p => [p.id, p]));
  const series = chart.series.map((s, i) => {
    const row = rows.get(s.rowId);
    const [unit, scale] = MODEL_CHART_UNIT[row.unit] || ["num", 1];
    return {key: s.rowId, name: s.label || row.label, color: CHART_COLORS[i % CHART_COLORS.length], kind: s.chartType,
      axis: s.yAxis, unit, values: chart.periodIds.map(p => { const v = modelCell(values, row, p); return v == null ? null : v * scale; })};
  });
  const bars = series.filter(s => s.kind === "bar").map(s => s.key);
  const shade = chart.periodIds.findIndex(p => periods.get(p).type === "forecast");
  return {periods: chart.periodIds.map(p => ({label: periods.get(p).label, sub: modelPeriodBadge(periods.get(p))[0]})),
    series, stacks: chart.type === "stacked_bar" ? [bars] : bars.map(k => [k]), shadeFrom: shade < 0 ? null : shade};
}

function modelReadableHtml(row, labels){
  return modelFormulaParts(row.formula, labels).map(t =>
    t.row ? `<b class="fm-ref" data-goto="${modelEsc(t.row)}">${modelEsc(t.text)}</b>`
      : t.fn ? `<i class="fm-fn">${modelEsc(t.text)}</i>` : modelEsc(t.text)).join("");
}

function modelExplainHtml(row, labels){
  const parts = [];
  if(row.formula){
    parts.push(`<div class="fm-f-read">${modelReadableHtml(row, labels)}</div>`);
    parts.push(`<code class="fm-f-dsl">${modelEsc(row.id)} = ${modelEsc(row.formula)}</code>`);
    const scope = row.isScalar ? "" : row.applyFormulaToActuals ? "実績の期も値の無いセルは数式で出す" : "予想の期だけ数式で出す";
    if(scope) parts.push(`<div class="sub">${scope}${row.allowNull ? "。前提の無い期は空（–）でよい行" : ""}</div>`);
  } else {
    parts.push(`<div class="sub">${row.kind === "input" ? "入力（前提・実績の値）" : ""}<code class="fm-f-dsl">${modelEsc(row.id)}</code></div>`);
  }
  if(row.note) parts.push(`<div class="fm-f-note">${modelEsc(row.note)}</div>`);
  return `<div class="fm-f-box">${parts.join("")}</div>`;
}

function modelCellClass(row, periodId, isForecast, value, view){
  const cls = ["num"];
  if(isForecast) cls.push("fm-fc");
  if(view.edge === periodId) cls.push("fs-edge");
  if(row.kind === "input") cls.push("fm-in");
  if(row.kind === "check" && value != null){
    const tol = Number.isFinite(row.tolerance) ? row.tolerance : MODEL_DEFAULT_TOLERANCE;
    cls.push(Math.abs(value) > tol ? "fm-ng" : "fm-ok");
  } else if(value != null && value < 0 && row.unit === "jpy_m") cls.push("loss");
  const edit = view.edits[row.id];
  const edited = periodId === null ? edit !== undefined && !modelIsObj(edit) : modelIsObj(edit) && edit[periodId] !== undefined;
  if(edited || (isForecast && view.shifts[row.id])) cls.push("fm-ed");
  if(row.formula && !(row.kind === "input")) cls.push("fm-fx");
  return {cls: cls.join(" "), edited};
}

function modelValueCell(row, periodId, isForecast, view){
  const value = modelCell(view.values, row, periodId);
  const {cls, edited} = modelCellClass(row, periodId, isForecast, value, view);
  const editable = row.kind === "input" && (periodId === null || isForecast);
  const attrs = [`class="${cls}"`, `data-p="${modelEsc(periodId || "")}"`];
  if(editable) attrs.push(`data-edit="${modelEsc(row.id)}|${modelEsc(periodId || "")}"`);
  else if(row.formula) attrs.push(`data-formula="${modelEsc(row.id)}"`);
  if(edited){
    const was = modelCell(view.base, row, periodId);
    attrs.push(`title="元の値 ${modelEsc(modelFmt(was, row.unit))}"`);
  }
  const undo = edited ? `<button type="button" class="fm-undo" data-restore="${modelEsc(row.id)}|${modelEsc(periodId || "")}" aria-label="元の値に戻す">↺</button>` : "";
  return `<td ${attrs.join(" ")}>${undo}${modelEsc(modelFmt(value, row.unit))}</td>`;
}

function modelLabelCell(item, view){
  const {row, depth, parent, folded} = item;
  const tw = parent ? `<button type="button" class="fm-tw" data-fold="${modelEsc(row.id)}" aria-expanded="${!folded}" aria-label="${folded ? "開く" : "畳む"}">${folded ? "▸" : "▾"}</button>` : "";
  const mark = row.formula ? `<span class="fm-fx-mark" aria-hidden="true">ƒ</span>` : "";
  const open = view.open === row.id ? " on" : "";
  return `<td class="l${depth ? ` d${Math.min(depth, 2)}` : ""}${open}" data-formula="${modelEsc(row.id)}" title="${modelEsc(row.label)}">`
    + `<span class="fs-lbl">${tw}${modelEsc(row.label)}${mark}</span></td>`;
}

function modelPeriodTableHtml(doc, rows, view){
  const forecast = new Set(modelForecast(doc));
  const ps = doc.periods.filter(p => forecast.has(p.id) || rows.some(r => modelCell(view.values, r, p.id) != null));
  let h = `<thead><tr><th class="l">項目</th>` + ps.map(p => {
    const [txt, cls] = modelPeriodBadge(p);
    const mark = [forecast.has(p.id) ? "fm-fc" : "", view.edge === p.id ? "fs-edge" : ""].filter(Boolean).join(" ");
    return `<th${mark ? ` class="${mark}"` : ""} data-period="${modelEsc(p.id)}">${modelEsc(p.label)}<span class="g"><span class="qb ${cls}">${txt}</span></span></th>`;
  }).join("") + `</tr></thead><tbody>`;
  const labels = view.labels;
  for(const item of modelTableRows(rows, view.folded, doc.rows)){
    if(item.hidden) continue;
    const row = item.row;
    const cls = [MODEL_ROW_CLASS[row.kind] || "", view.open === row.id ? "on" : ""].filter(Boolean).join(" ");
    h += `<tr${cls ? ` class="${cls}"` : ""} data-row="${modelEsc(row.id)}">${modelLabelCell(item, view)}`
      + ps.map(p => modelValueCell(row, p.id, forecast.has(p.id), view)).join("") + `</tr>`;
    if(view.open === row.id) h += `<tr class="fm-f"><td class="l" colspan="${ps.length + 1}">${modelExplainHtml(row, labels)}</td></tr>`;
  }
  return h + `</tbody>`;
}

function modelScalarTableHtml(rows, view){
  let h = `<tbody>`;
  for(const item of modelTableRows(rows, view.folded)){
    if(item.hidden) continue;
    const row = item.row;
    const cls = [MODEL_ROW_CLASS[row.kind] || "", view.open === row.id ? "on" : ""].filter(Boolean).join(" ");
    const unit = MODEL_SUFFIX[row.unit] ? `<span class="fm-u">${MODEL_SUFFIX[row.unit]}</span>` : "";
    h += `<tr${cls ? ` class="${cls}"` : ""} data-row="${modelEsc(row.id)}">${modelLabelCell(item, view)}`
      + modelValueCell(row, null, false, view).replace(/<\/td>$/, `${unit}</td>`) + `</tr>`;
    if(view.open === row.id) h += `<tr class="fm-f"><td class="l" colspan="2">${modelExplainHtml(row, view.labels)}</td></tr>`;
  }
  return h + `</tbody>`;
}

function modelSensitivityHtml(doc, sens, values){
  const s = doc.sensitivity;
  const rows = new Map(doc.rows.map(r => [r.id, r]));
  const target = rows.get(s.targetRowId);
  const head = (p, v) => {
    const unit = rows.get(p.rowId).unit;
    return modelFmt(v, unit, unit === "pct" ? Math.max(1, ...p.values.map(x => modelDigits(x * 100))) : undefined);
  };
  const vsPrice = (doc.kpiCards || []).some(k => k.rowId === s.targetRowId && k.compareTo === "currentPrice");
  const price = doc.meta.currentPrice;
  let h = `<thead><tr><th class="l">${modelEsc(s.rowParam.label)} ＼ ${modelEsc(s.colParam.label)}</th>`
    + s.colParam.values.map((v, j) => `<th${j === sens.near[1] ? ` class="fm-near-col"` : ""}>${modelEsc(head(s.colParam, v))}</th>`).join("")
    + `</tr></thead><tbody>`;
  s.rowParam.values.forEach((rv, i) => {
    h += `<tr><th class="l${i === sens.near[0] ? " fm-near-row" : ""}">${modelEsc(head(s.rowParam, rv))}</th>` + sens.cells[i].map((v, j) => {
      const cls = ["num"];
      if(vsPrice && v != null && price) cls.push(v >= price ? "pos" : "neg");
      if(i === sens.near[0] && j === sens.near[1]) cls.push("fm-near");
      return `<td class="${cls.join(" ")}">${modelEsc(modelFmt(v, target.unit))}</td>`;
    }).join("") + `</tr>`;
  });
  const now = values[s.targetRowId];
  const at = p => `${p.label} ${modelFmt(values[p.rowId], rows.get(p.rowId).unit, 2)}`;
  const cap = `いまの前提: ${at(s.rowParam)}・${at(s.colParam)} → ${target.label} ${modelFmt(now, target.unit)}${MODEL_SUFFIX[target.unit] || ""}`;
  return {table: h + `</tbody>`, caption: cap};
}

function modelKpisHtml(kpis, checks, issues){
  const cards = kpis.map(k => {
    const suffix = MODEL_SUFFIX[k.unit] && k.value != null ? `<small>${MODEL_SUFFIX[k.unit]}</small>` : "";
    const cmp = k.compare ? `<div class="d">${modelEsc(k.compare.label)} ${pct(k.compare.ratio * 100)}</div>` : "";
    const was = k.changed ? `<div class="w">変更前 ${modelEsc(modelFmt(k.was, k.unit))}</div>` : "";
    return `<div class="fm-kpi${k.changed ? " moved" : ""}"><div class="k">${modelEsc(k.label)}</div>`
      + `<div class="v">${modelEsc(modelFmt(k.value, k.unit))}${suffix}</div>${cmp}${was}</div>`;
  });
  const errors = issues.filter(i => i.level === "error" && i.code !== "CHECK_FAILED").length;
  const ng = checks.failed.length;
  const warnings = issues.filter(i => i.level === "warning").length;
  const state = ng || errors ? "ng" : warnings ? "warn" : "ok";
  const check = !checks.rows ? "チェック行なし" : ng ? `チェック NG ${ng} 件` : "チェック OK";
  const head = errors ? `計算の error ${errors} 件` : !ng && warnings ? `要確認 ${warnings} 件` : check;
  const err = errors || state === "warn" ? `<div class="d">${state === "warn" && checks.rows ? "検算行は許容差内" : check}</div>` : "";
  const more = issues.length ? `<div class="w">${state === "warn" ? "警告の詳細" : issues.length + " 件を見る"}</div>` : "";
  cards.push(`<button type="button" id="fm-check" class="fm-kpi fm-check ${state}" aria-expanded="false"${issues.length ? "" : " disabled"}>`
    + `<div class="k">検証</div><div class="v">${head}</div>${err}${more}</button>`);
  return cards.join("");
}

function modelIssuesHtml(issues, labels){
  if(!issues.length) return "";
  return `<ul class="fm-issues">` + issues.map(i => `<li><span class="qb ${i.level === "error" ? "qb-up" : "qb-rev"}">${modelEsc(i.code)}</span> `
    + `${i.rowId ? `<b class="fm-ref" data-goto="${modelEsc(i.rowId)}">${modelEsc(labels[i.rowId] || i.rowId)}</b> ` : ""}${modelEsc(i.message)}</li>`).join("") + `</ul>`;
}

function modelViews(doc){
  const tabs = new Set(doc.sections.map(s => s.tab));
  if((doc.charts || []).length) tabs.add("summary");
  if(doc.sensitivity) tabs.add("dcf");
  return MODEL_VIEWS.filter(([id]) => tabs.has(id));
}

function modelSections(doc, view){
  return doc.sections.filter(s => s.tab === view).sort((a, b) => a.order - b.order).map(sec => {
    const rows = doc.rows.filter(r => r.sectionId === sec.id);
    return {sec, period: rows.filter(r => !r.isScalar), scalar: rows.filter(r => r.isScalar)};
  });
}

function modelDriverRows(doc){
  const rows = doc.rows.filter(r => r.slider);
  return {featured: rows.filter(r => r.slider.featured), other: rows.filter(r => !r.slider.featured)};
}

function modelSavedAt(s){
  return String(s || "").replace("T", " ").slice(0, 16);
}

function resetStockModel(){
  stockModel = modelFreshState();
  const host = $("#st-sub-model");
  if(host) host.removeAttribute("data-mounted");
  $("#fm-main").hidden = true;
  $("#fm-empty").hidden = true;
}

function loadStockModel(){
  const st = stockModel;
  const code = stockCode, rev = st.revision;
  if(st.res && st.code === code) return Promise.resolve(st.res);
  if(st.req) return st.req;
  const query = rev ? `?revision=${rev}` : "";
  st.req = api(`/api/stock/${code}/model` + query, {signal: stockAc.signal}).then(d => {
    if(code === stockCode && rev === stockModel.revision){
      stockModel.res = d;
      stockModel.code = code;
    }
    return d;
  }).finally(() => { if(code === stockCode && stockModel.req === st.req) stockModel.req = null; });
  return st.req;
}

async function renderStockModelTab(){
  const code = stockCode;
  let res;
  try { res = await loadStockModel(); }
  catch(e){
    if(e.name === "AbortError" || code !== stockCode) return;
    if(String(e.message) === "404") return modelShowEmpty(code);
    $("#fm-main").hidden = true;
    stockMsg("読み込めませんでした。");
    return;
  }
  if(code !== stockCode || stockSub !== "model" || res !== stockModel.res) return;
  $("#fm-empty").hidden = true;
  $("#fm-main").hidden = false;
  if($("#st-sub-model").dataset.mounted !== `${code}|${res.revision}`) modelMount(res);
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
  box.innerHTML += `<h3>モデルのある銘柄</h3><div class="tbl-wrap"><table class="sheet fm-list"><thead><tr><th class="l">銘柄</th><th class="l">基準日</th><th>版</th><th class="l">初版の AI</th><th class="l">最新版の AI</th><th class="l">保存</th></tr></thead><tbody>`
    + list.map(m => `<tr><td class="l"><a href="#stock/${modelEsc(m.code)}/model">${modelEsc(m.code.slice(0, 4))} ${modelEsc(m.name || "")}</a></td>`
      + `<td class="l">${modelEsc(m.as_of_date || "–")}</td><td class="num">${m.revision}</td>`
      + `<td class="l">${modelEsc(m.creator_ai || "未記録")}</td><td class="l">${modelEsc(m.author_ai || "未記録")}</td>`
      + `<td class="l">${modelEsc(modelSavedAt(m.saved_at))}</td></tr>`).join("")
    + `</tbody></table></div>`;
}

function modelMount(res){
  const st = stockModel;
  const host = $("#st-sub-model");
  host.dataset.mounted = `${res.code}|${res.revision}`;
  const doc = res.doc;
  if(!(doc.scenarios || []).some(s => s.id === st.scenario)) st.scenario = (doc.scenarios || [])[0] ? doc.scenarios[0].id : "";
  const views = modelViews(doc);
  if(!views.some(([id]) => id === st.view)) st.view = (views[0] || ["summary"])[0];
  modelHeadRender(res);
  if(!res.plan){
    $("#fm-warn").hidden = false;
    $("#fm-warn").innerHTML = `保存した文書を検証できず、計算できません。${modelIssuesHtml(res.issues, {})}`;
    $("#fm-layout").hidden = true;
    return;
  }
  $("#fm-layout").hidden = false;
  const miss = res.values ? modelMismatch(doc, res.plan, res.values) : 0;
  $("#fm-warn").hidden = !miss;
  $("#fm-warn").textContent = miss ? `画面の計算がサーバーの計算と ${miss} セル食い違います。古い画面が残っているかもしれないので、再読み込みしてください。` : "";
  $("#fm-views").innerHTML = views.map(([id, txt]) => `<button type="button" class="ftab${id === st.view ? " on" : ""}" data-view="${id}">${txt}</button>`).join("");
  modelDriversMount(doc);
  modelBodyMount(doc);
  modelRender();
}

function modelAuthorsHtml(res){
  const first = modelEsc(res.creator_ai || "未記録");
  const current = modelEsc(res.author_ai || "未記録");
  const item = (label, name) => `<span class="fm-author" title="保存時の自己申告">${label}　${name}</span>`;
  return res.revision === 1 ? item("作成 AI", current) : item("初版の AI", first) + item("この版の AI", current);
}

function modelHeadRender(res){
  const doc = res.doc, m = doc.meta;
  const revs = res.revisions || [];
  const pick = revs.length > 1
    ? `<select id="fm-rev" aria-label="版">${revs.slice().reverse().map(r => `<option value="${r.revision}"${r.revision === res.revision ? " selected" : ""}>版 ${r.revision}（${modelEsc(modelSavedAt(r.saved_at))}） ${modelEsc(r.author_ai || "未記録")}</option>`).join("")}</select>`
    : `<span>版 ${res.revision}（保存 ${modelEsc(modelSavedAt(res.saved_at))}）</span>`;
  const srcs = (m.sources || []).map(s => `<li>${s.url ? `<a href="${modelEsc(s.url)}" target="_blank" rel="noopener noreferrer">${modelEsc(s.title)}</a>` : modelEsc(s.title)}${s.date ? ` <span class="sub">${modelEsc(s.date)}</span>` : ""}</li>`).join("");
  $("#fm-head").innerHTML = `<b>財務モデル</b><span>基準日 ${modelEsc(m.asOfDate)}</span><span>株価 ${modelEsc(fmt(m.currentPrice, Number.isInteger(m.currentPrice) ? 0 : 1))} 円</span>${pick}`
    + modelAuthorsHtml(res)
    + (doc.valuation ? `<span>評価日 ${modelEsc(doc.valuation.date)}</span><span>現金残高の時点 ${modelEsc(doc.valuation.cashDate)}</span>` : "")
    + `<span class="sub">金額は百万円</span>`
    + (srcs ? `<details class="fm-src"><summary>出どころ ${(m.sources || []).length} 件</summary><ul>${srcs}</ul></details>` : "");
}

function modelDriverHtml(row){
  const id = modelEsc(row.id);
  const shown = row.isScalar ? (row.unit === "pct" ? "%" : MODEL_SUFFIX[row.unit] || "") : (row.unit === "pct" ? "pt" : MODEL_SUFFIX[row.unit] || "");
  const step = modelShown(row.slider.step, row.unit);
  return `<div class="fm-dr" data-driver="${id}">`
    + `<div class="fm-dr-h"><label for="fm-s-${id}">${modelEsc(row.label)}</label><button type="button" class="fm-undo" data-undo="${id}" aria-label="元に戻す" hidden>↺</button><span class="fm-dr-v"></span></div>`
    + `<div class="fm-dr-c"><input type="range" id="fm-s-${id}" data-slider="${id}" step="${row.slider.step}">`
    + `<input type="number" class="fm-dr-n" data-num="${id}" step="${step}" inputmode="decimal" aria-label="${modelEsc(row.label)}（${shown || "値"}）"><span class="fm-dr-u">${shown}</span></div></div>`;
}

function modelDriversMount(doc){
  const {featured, other} = modelDriverRows(doc);
  const box = $("#fm-drivers");
  if(!featured.length && !other.length){
    box.hidden = true;
    box.innerHTML = "";
    $("#fm-layout").classList.add("solo");
    return;
  }
  $("#fm-layout").classList.remove("solo");
  box.hidden = false;
  const open = !(typeof matchMedia === "function" && matchMedia("(max-width:860px)").matches);
  box.innerHTML = `<details class="fm-dr-box"${open ? " open" : ""}><summary>前提を動かす <span class="sub">${featured.length + other.length} 本</span></summary>`
    + featured.map(modelDriverHtml).join("")
    + (other.length ? `<details class="fm-more"><summary>その他の前提 ${other.length} 本</summary>${other.map(modelDriverHtml).join("")}</details>` : "")
    + `</details>`;
}

function modelBodyMount(doc){
  const st = stockModel, body = $("#fm-body");
  document.querySelectorAll("#fm-views .ftab").forEach(b => b.classList.toggle("on", b.dataset.view === st.view));
  let h = "";
  if(st.view === "summary"){
    h += (doc.charts || []).map(c => `<section class="fm-sec"><h3>${modelEsc(c.title)}</h3><div class="fm-chart" data-chart="${modelEsc(c.id)}"></div></section>`).join("");
  }
  if(st.view === "dcf" && doc.sensitivity){
    h += `<section class="fm-sec"><h3>${modelEsc(doc.sensitivity.title)}</h3><p class="sub fm-sens-cap" id="fm-sens-cap"></p>`
      + `<div class="tbl-wrap"><table class="sheet fm-sens" id="fm-sens"></table></div></section>`;
  }
  for(const {sec, period, scalar} of modelSections(doc, st.view)){
    h += `<section class="fm-sec"><h3>${modelEsc(sec.label)}</h3>`
      + (scalar.length ? `<div class="tbl-wrap fm-sc-wrap"><table class="sheet fin fs fm-sc" data-scalars="${modelEsc(sec.id)}"></table></div>` : "")
      + (period.length ? `<div class="tbl-wrap fm-wrap"><table class="sheet fin fs fm-tbl" data-periods="${modelEsc(sec.id)}"></table></div>` : "")
      + `</section>`;
  }
  body.innerHTML = h || `<p class="sub">この表示に出す行がありません。</p>`;
  body.dataset.scrolled = "";
  body.dataset.shape = "";
}

function modelViewState(c){
  const st = stockModel, doc = st.res.doc;
  return {values: c.values, base: c.base, edits: st.edits, shifts: st.shifts, folded: st.folded, open: st.open,
    edge: modelForecast(doc)[0], labels: Object.fromEntries(doc.rows.map(r => [r.id, r.label]))};
}

function modelRender(skip){
  const st = stockModel, res = st.res;
  if(!res || !res.plan) return;
  const doc = res.doc;
  const c = modelCompute(doc, res.plan, st.scenario, st.edits, st.shifts);
  modelBarRender(doc);
  const checks = modelChecks(doc, c.values);
  $("#fm-kpis").innerHTML = modelKpisHtml(modelKpis(doc, c.values, c.base), checks, c.issues);
  const issues = $("#fm-issues");
  issues.hidden = !st.issuesOpen || !c.issues.length;
  issues.innerHTML = st.issuesOpen ? modelIssuesHtml(c.issues, Object.fromEntries(doc.rows.map(r => [r.id, r.label]))) : "";
  const check = $("#fm-check");
  if(check) check.setAttribute("aria-expanded", String(!issues.hidden));
  modelDriversSync(doc, c, skip);
  modelBodyFill(doc, c);
  return c;
}

function modelBarRender(doc){
  const st = stockModel;
  const scen = doc.scenarios || [];
  const n = modelEditCount(st.edits, st.shifts);
  const desc = (scen.find(s => s.id === st.scenario) || {}).description;
  $("#fm-bar").innerHTML = (scen.length ? `<div class="fin-tabs" id="fm-scen" role="group" aria-label="シナリオ">`
    + scen.map(s => `<button type="button" class="ftab${s.id === st.scenario ? " on" : ""}" data-scenario="${modelEsc(s.id)}">${modelEsc(s.label)}</button>`).join("") + `</div>` : "")
    + (n ? `<span class="fm-chg">＋変更 ${n} 件</span><button type="button" class="fm-reset" id="fm-reset">リセット</button>` : "")
    + (desc ? `<span class="sub fm-desc">${modelEsc(desc)}</span>` : "");
}

function modelDriversSync(doc, c, skip){
  const st = stockModel;
  const first = modelForecast(doc)[0];
  const firstLabel = (doc.periods.find(p => p.id === first) || {}).label || "";
  for(const row of doc.rows.filter(r => r.slider)){
    const el = document.querySelector(`#fm-drivers [data-driver="${row.id}"]`);
    if(!el) continue;
    const range = el.querySelector("[data-slider]"), num = el.querySelector("[data-num]");
    const digits = modelDigits(modelShown(row.slider.step, row.unit));
    let pos, text, changed;
    if(row.isScalar){
      pos = c.values[row.id];
      text = modelFmt(pos, row.unit, Math.max(digits, row.unit === "pct" ? 1 : 0));
      changed = st.edits[row.id] !== undefined;
      if(skip !== row.id){ range.min = row.slider.min; range.max = row.slider.max; }
    } else {
      const r = modelShiftRange(row.slider, modelForecast(doc).map(p => c.base[row.id][p]));
      pos = st.shifts[row.id] || 0;
      text = `${modelDeltaText(pos, row.unit, row.slider.step)} → ${firstLabel} ${modelFmt(c.values[row.id][first], row.unit, row.unit === "pct" ? Math.max(1, digits) : undefined)}`;
      changed = !!st.shifts[row.id] || modelIsObj(st.edits[row.id]);
      if(skip !== row.id){ range.min = r.lo; range.max = r.hi; }
    }
    if(skip !== row.id && pos != null) range.value = pos;
    range.setAttribute("aria-valuetext", text);
    if(document.activeElement !== num) num.value = modelInputText(pos, row.unit, row.slider.step);
    el.querySelector(".fm-dr-v").textContent = text;
    el.querySelector("[data-undo]").hidden = !changed;
    el.classList.toggle("moved", changed);
  }
}

function modelShapeKey(st){
  const edits = Object.entries(st.edits).flatMap(([id, v]) => modelIsObj(v) ? Object.keys(v).map(p => `${id}|${p}`) : [id]);
  return JSON.stringify([st.view, st.open, [...st.folded], edits.sort(), Object.keys(st.shifts).sort()]);
}

function modelPatchTable(table, doc, view){
  const rows = new Map(doc.rows.map(r => [r.id, r]));
  const forecast = new Set(modelForecast(doc));
  for(const tr of table.querySelectorAll("tr[data-row]")){
    const row = rows.get(tr.dataset.row);
    for(const td of tr.querySelectorAll("td[data-p]")){
      const p = td.dataset.p || null;
      const value = modelCell(view.values, row, p);
      const {cls} = modelCellClass(row, p, p !== null && forecast.has(p), value, view);
      if(td.className !== cls) td.className = cls;
      const text = modelFmt(value, row.unit);
      const node = [...td.childNodes].find(n => n.nodeType === 3);
      if(node && node.nodeValue !== text) node.nodeValue = text;
    }
  }
}

function modelBodyFill(doc, c){
  const st = stockModel, view = modelViewState(c);
  if(st.view === "summary"){
    for(const chart of doc.charts || []){
      const host = document.querySelector(`#fm-body [data-chart="${chart.id}"]`);
      if(host) fsChartMount(host, modelChartModel(doc, chart, c.values), st.chartOff[chart.id] || (st.chartOff[chart.id] = new Set()));
    }
  }
  const sensTbl = $("#fm-sens");
  if(sensTbl){
    const sens = modelSensitivity(doc, stockModel.res.plan, c.overrides, c.values);
    const out = modelSensitivityHtml(doc, sens, c.values);
    sensTbl.innerHTML = out.table;
    $("#fm-sens-cap").textContent = out.caption;
  }
  const body = $("#fm-body");
  const shape = modelShapeKey(st);
  const patch = body.dataset.shape === shape;
  body.dataset.shape = shape;
  for(const {sec, period, scalar} of modelSections(doc, st.view)){
    const pt = document.querySelector(`#fm-body [data-periods="${sec.id}"]`);
    const sc = document.querySelector(`#fm-body [data-scalars="${sec.id}"]`);
    if(patch){
      for(const t of [pt, sc]) if(t) modelPatchTable(t, doc, view);
      continue;
    }
    if(pt) pt.innerHTML = modelPeriodTableHtml(doc, period, view);
    if(sc) sc.innerHTML = modelScalarTableHtml(scalar, view);
  }
  if(!body.dataset.scrolled){
    body.dataset.scrolled = "1";
    body.querySelectorAll(".fm-wrap").forEach(wrap => {
      const th = wrap.querySelector(`th[data-period="${view.edge}"]`), lead = wrap.querySelector("th");
      if(th && lead) wrap.scrollLeft = Math.max(0, th.offsetLeft - lead.offsetWidth - th.offsetWidth * 2);
    });
  }
}

function modelSetScalar(row, v){
  const st = stockModel;
  const base = modelCompute(st.res.doc, st.res.plan, st.scenario, {}, {}).base[row.id];
  if(v === null || v === base) delete st.edits[row.id];
  else st.edits[row.id] = v;
}

function modelSetCell(rowId, periodId, v){
  const st = stockModel;
  const cells = {...(modelIsObj(st.edits[rowId]) ? st.edits[rowId] : {})};
  if(v === null) delete cells[periodId];
  else cells[periodId] = v;
  if(Object.keys(cells).length) st.edits[rowId] = cells;
  else delete st.edits[rowId];
}

function modelSetShift(rowId, d){
  if(d) stockModel.shifts[rowId] = d;
  else delete stockModel.shifts[rowId];
}

function modelParse(text, unit){
  const s = String(text || "").normalize("NFKC").replace(/[,\s%]/g, "").replace(/[−–]/g, "-");
  if(s === "") return null;
  const v = Number(s);
  return Number.isFinite(v) ? modelStored(v, unit) : undefined;
}

function modelRow(id){
  return stockModel.res.doc.rows.find(r => r.id === id);
}

let modelFrame = 0;

function modelSliderInput(el){
  const row = modelRow(el.dataset.slider);
  const v = modelTrim(Number(el.value));
  if(row.isScalar) modelSetScalar(row, v);
  else modelSetShift(row.id, v);
  if(modelFrame) return;
  modelFrame = requestAnimationFrame(() => {
    modelFrame = 0;
    modelRender(row.id);
  });
}

function modelNumberChange(el){
  const row = modelRow(el.dataset.num);
  const v = modelParse(el.value, row.unit);
  if(v === undefined) return modelRender();
  if(row.isScalar) modelSetScalar(row, v);
  else modelSetShift(row.id, v || 0);
  modelRender();
}

function modelStartEdit(td){
  if(td.querySelector("input")) return;
  const [rowId, periodId] = td.dataset.edit.split("|");
  const row = modelRow(rowId);
  const st = stockModel;
  const c = modelCompute(st.res.doc, st.res.plan, st.scenario, st.edits, st.shifts);
  const now = modelCell(c.values, row, periodId || null);
  const input = document.createElement("input");
  input.type = "text";
  input.className = "fm-cell-in";
  input.inputMode = "decimal";
  input.value = now == null ? "" : String(modelShown(now, row.unit));
  input.setAttribute("aria-label", `${row.label} ${periodId}`);
  td.textContent = "";
  td.appendChild(input);
  input.focus();
  input.select();
  let done = false;
  const finish = commit => {
    if(done) return;
    done = true;
    if(commit){
      const v = modelParse(input.value, row.unit);
      if(v !== undefined){
        const was = modelCell(c.base, row, periodId || null);
        const value = v === null || v === was ? null : v;
        if(row.isScalar) modelSetScalar(row, value);
        else modelSetCell(rowId, periodId, value);
      }
    }
    modelRender();
  };
  input.addEventListener("keydown", e => {
    if(e.key === "Enter"){ e.preventDefault(); finish(true); }
    if(e.key === "Escape"){ e.preventDefault(); finish(false); }
  });
  input.addEventListener("blur", () => finish(true));
}

function modelRestore(key){
  const [rowId, periodId] = key.split("|");
  if(periodId) modelSetCell(rowId, periodId, null);
  else delete stockModel.edits[rowId];
  modelRender();
}

function modelGoto(rowId){
  const st = stockModel, doc = st.res.doc;
  const row = doc.rows.find(r => r.id === rowId);
  const sec = row && doc.sections.find(s => s.id === row.sectionId);
  if(!sec) return;
  st.open = rowId;
  for(let p = row.parentId; p; p = (doc.rows.find(r => r.id === p) || {}).parentId) st.folded.delete(p);
  if(st.view !== sec.tab){
    st.view = sec.tab;
    modelBodyMount(doc);
  }
  modelRender();
  const tr = document.querySelector(`#fm-body tr[data-row="${rowId}"]`);
  if(tr) tr.scrollIntoView({block: "center", behavior: "smooth"});
}

function modelAct(t, e){
  const st = stockModel;
  const hit = sel => t.closest(sel);
  let el;
  if((el = hit("[data-scenario]"))){ st.scenario = el.dataset.scenario; return true; }
  if(hit("#fm-reset")){ st.edits = {}; st.shifts = {}; return true; }
  if((el = hit("[data-undo]"))){
    delete st.edits[el.dataset.undo];
    delete st.shifts[el.dataset.undo];
    return true;
  }
  if((el = hit("#fm-views [data-view]"))){
    if(el.dataset.view === st.view) return false;
    st.view = el.dataset.view;
    st.open = "";
    modelBodyMount(st.res.doc);
    return true;
  }
  if(hit("#fm-check")){ st.issuesOpen = !st.issuesOpen; return true; }
  if((el = hit("[data-goto]"))){ modelGoto(el.dataset.goto); return false; }
  if((el = hit("[data-restore]"))){ e.stopPropagation(); modelRestore(el.dataset.restore); return false; }
  if((el = hit("[data-fold]"))){
    const id = el.dataset.fold;
    if(st.folded.has(id)) st.folded.delete(id); else st.folded.add(id);
    return true;
  }
  if((el = hit("td[data-edit]"))){
    const key = el.dataset.edit;
    if(st.open){ st.open = ""; modelRender(); }
    const td = document.querySelector(`#fm-body td[data-edit="${key}"]`);
    if(td) modelStartEdit(td);
    return false;
  }
  if((el = hit("[data-formula]"))){
    st.open = st.open === el.dataset.formula ? "" : el.dataset.formula;
    return true;
  }
  return false;
}

function modelClick(e){
  const st = stockModel;
  if(!st.res || !st.res.plan) return;
  const keep = e.target.closest("tr.fm-f, [data-formula], [data-goto], td[data-edit]");
  const closing = !!st.open && !keep;
  if(closing) st.open = "";
  if(modelAct(e.target, e) || closing) modelRender();
}

if(typeof document !== "undefined" && document.addEventListener){
  const host = $("#st-sub-model");
  host.addEventListener("click", modelClick);
  host.addEventListener("input", e => { if(e.target.matches("[data-slider]")) modelSliderInput(e.target); });
  host.addEventListener("change", e => {
    const t = e.target;
    if(t.matches("[data-num]")) return modelNumberChange(t);
    if(t.id === "fm-rev"){
      stockModel.revision = Number(t.value);
      stockModel.res = null;
      stockModel.edits = {};
      stockModel.shifts = {};
      stockModel.open = "";
      return renderStockModelTab();
    }
    const k = t.dataset && t.dataset.k;
    const chart = t.closest(".fm-chart");
    if(k && chart){
      const off = stockModel.chartOff[chart.dataset.chart] || (stockModel.chartOff[chart.dataset.chart] = new Set());
      if(t.checked) off.delete(k); else off.add(k);
      modelRender();
    }
  });
  document.addEventListener("click", e => {
    if(!stockModel.open || !stockModel.res || e.composedPath().includes(host)) return;
    stockModel.open = "";
    modelRender();
  });
  window.renderStockModelTab = renderStockModelTab;
  window.resetStockModel = resetStockModel;
}

if(typeof module !== "undefined" && module.exports){
  module.exports = {modelFmt, modelInputText, modelDeltaText, modelOverrides, modelEditCount, modelCompute, modelShiftRange, modelFormulaParts,
    modelTableRows, modelKpis, modelChecks, modelSensitivity, modelMismatch, modelChartModel, modelPeriodTableHtml,
    modelScalarTableHtml, modelSensitivityHtml, modelViews, modelSections, modelDriverRows, modelParse, modelDigits};
}
