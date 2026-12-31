const MODEL_REPORT_ACTUAL_QS = 8;
const MODEL_REPORT_STANCE = {bullish: "強気", neutral: "中立", cautious: "慎重"};
const MODEL_REPORT_SIDE = {bull: "ブル", bear: "ベア"};

let modelReport = {res: null, list: [], docs: new Map(), id: null, off: new Set(), error: false};

function modelReportChartModel(res){
  if(!res || !res.plan || !res.computed) return null;
  const comp = res.computed.quarters || {}, act = (res.actuals && res.actuals.quarters) || {};
  const plan = res.plan.quarters || [];
  const fyEnd = res.doc && res.doc.meta && res.doc.meta.fiscalYearEndMonth;
  const planned = new Set(plan.filter(q => q.isActual).map(q => q.id));
  const reported = Object.keys(act).filter(id => act[id] && act[id].net_sales != null);
  const actualIds = [...new Set([...planned, ...reported])].sort().slice(-MODEL_REPORT_ACTUAL_QS);
  const last = actualIds[actualIds.length - 1] || "";
  const forecastIds = plan.filter(q => !q.isActual && q.id > last).map(q => q.id);
  const ids = [...actualIds, ...forecastIds];
  if(!ids.length) return null;
  const fromModel = new Set([...planned, ...forecastIds]);
  const yen = (id, k) => {
    const v = fromModel.has(id) ? (comp[k] || {})[id] : (act[id] || {})[k];
    return v == null ? null : v * 1e6;
  };
  const sales = ids.map(id => yen(id, "net_sales")), op = ids.map(id => yen(id, "operating_income"));
  return {
    periods: ids.map((id, i) => ({label: modelQuarterYM(id, fyEnd), sub: modelQParts(id).q, forecast: i >= actualIds.length})),
    series: [
      fscSeries("net_sales", sales, {kind: "bar"}),
      fscSeries("operating_income", op, {kind: "bar"}),
      fscSeries("op_margin", sales.map((s, i) => fscRatio(op[i], s)), {kind: "line", axis: "right", unit: "pct"}),
    ],
    stacks: [["net_sales"], ["operating_income"]],
    forecastFrom: forecastIds.length ? actualIds.length : null,
  };
}

function modelReportPointsHtml(title, cls, items, row){
  return `<div class="fm-rep-side ${cls}"><h4>${title}</h4>`
    + (items.length ? `<ul>${items.map(row).join("")}</ul>` : `<p class="sub">なし</p>`)
    + `</div>`;
}

function modelReportHtml(rep, list){
  const doc = rep.doc || {};
  const stance = MODEL_REPORT_STANCE[doc.stance] || doc.stance || "";
  const pick = list.length > 1
    ? `<select id="fm-rep-pick" aria-label="レポート">${list.map(r => `<option value="${r.id}"${r.id === rep.id ? " selected" : ""}>`
      + `${modelEsc(modelSavedAt(r.saved_at))} ${modelEsc(modelAuthorLabel(r.author_ai))}（${modelEsc(MODEL_REPORT_STANCE[r.stance] || r.stance)}）</option>`).join("")}</select>`
    : "";
  const point = p => `<li><b>${modelEsc(p.claim)}</b><span class="sub">${modelEsc(p.evidence)}</span></li>`;
  const rejected = r => `<li><span class="fm-rep-tag">${modelEsc(MODEL_REPORT_SIDE[r.side] || r.side)}</span><b>${modelEsc(r.claim)}</b>`
    + `<span class="sub">${modelEsc(r.reason)}</span></li>`;
  const bull = doc.bullSurvived || [], bear = doc.bearSurvived || [], rej = doc.rejected || [];
  const debate = bull.length || bear.length || rej.length
    ? `<div class="fm-rep-debate">`
      + modelReportPointsHtml("残ったブル論", "fm-rep-bull", bull, point)
      + modelReportPointsHtml("残ったベア論", "fm-rep-bear", bear, point)
      + modelReportPointsHtml("退けた論点", "fm-rep-rej", rej, rejected)
      + `</div>`
    : "";
  const sections = doc.sections || {};
  const secs = Object.entries(rep.section_titles || {}).filter(([k]) => String(sections[k] || "").trim())
    .map(([k, title]) => `<details class="fm-rep-sec" data-sec="${modelEsc(k)}"${k === "summary" ? " open" : ""}><summary>${modelEsc(title)}</summary>`
      + `<div class="fm-md">${mdHtml(sections[k])}</div></details>`).join("");
  const sources = doc.sources || [];
  const src = sources.length
    ? `<details class="fm-rep-src"><summary>出典 (${sources.length})</summary><ul>${sources.map(s =>
      `<li><a href="${modelEsc(s.url)}" target="_blank" rel="noopener noreferrer">${modelEsc(s.title)}</a>`
      + `${[s.date, s.note].filter(Boolean).length ? ` <span class="sub">${[s.date, s.note].filter(Boolean).map(modelEsc).join(" / ")}</span>` : ""}</li>`).join("")}</ul></details>`
    : "";
  return `<section class="fm-rep" aria-labelledby="fm-rep-h">`
    + `<div class="fm-rep-head"><h3 id="fm-rep-h">銘柄分析レポート</h3>`
    + `<span class="fm-stance fm-stance-${modelEsc(doc.stance)}">${modelEsc(stance)}</span>`
    + `<span class="sub">版${rep.model_revision} / ${modelEsc(modelAuthorLabel(rep.author_ai))} / ${modelEsc(modelSavedAt(rep.saved_at))}</span>`
    + pick + `</div>`
    + `<p class="fm-rep-reason">${modelEsc(doc.stanceReason)}</p>`
    + (secs ? `<div class="fm-rep-secs">${secs}</div>` : "")
    + (debate ? `<details class="fm-rep-sec"><summary>強気・弱気の論点と検証結果</summary>${debate}</details>` : "")
    + `<details class="fm-rep-sec" id="fm-chart-section"><summary>四半期の売上高・営業利益</summary>`
    + `<figure class="fm-rep-fig"><figcaption>実績と、このモデルの基本予想</figcaption><div id="fm-rep-chart"></div></figure></details>`
    + src
    + `</section>`;
}

function modelReportDrawChart(){
  const host = $("#fm-rep-chart");
  if(!host) return;
  const m = modelReportChartModel(modelReport.res);
  const fig = host.parentElement;
  if(fig) fig.hidden = !m;
  if(m) fsChartMount(host, m, modelReport.off);
}

function modelReportPaint(){
  const host = $("#fm-report");
  if(!host) return;
  const rep = modelReport.docs.get(modelReport.id);
  host.hidden = !rep && !modelReport.error;
  host.innerHTML = rep ? modelReportHtml(rep, modelReport.list)
    : modelReport.error ? `<p class="sub">銘柄分析レポートを読み込めませんでした。</p>` : "";
  const chart = $("#fm-chart-section");
  if(rep && chart){
    chart.hidden = !modelReportChartModel(modelReport.res);
    chart.addEventListener("toggle", () => {
      if(chart.open) modelReportDrawChart();
    });
  }
}

async function modelReportPick(id){
  const s = modelReport;
  try {
    if(!s.docs.has(id)) s.docs.set(id, await api(`/api/stock/${s.res.code}/reports/${id}`, {signal: stockAc.signal}));
  } catch(e){
    if(e.name === "AbortError" || modelReport !== s) return;
    s.error = true;
  }
  if(modelReport !== s) return;
  s.id = s.docs.has(id) ? id : null;
  modelReportPaint();
}

async function modelReportMount(res){
  const s = modelReport = {res, list: [], docs: new Map(), id: null, off: new Set(), error: false};
  modelReportPaint();
  let d;
  try {
    d = await api(`/api/stock/${res.code}/reports?model_key=${encodeURIComponent(res.model_key)}&model_revision=${res.revision}`, {signal: stockAc.signal});
  } catch(e){
    if(e.name === "AbortError" || modelReport !== s) return;
    s.error = true;
    return modelReportPaint();
  }
  if(modelReport !== s) return;
  s.list = d.reports || [];
  if(s.list.length) return modelReportPick(s.list[0].id);
}

if(typeof document !== "undefined" && document.addEventListener){
  document.addEventListener("change", e => {
    const t = e.target, host = $("#fm-report");
    if(!t || !host || !host.contains(t)) return;
    if(t.id === "fm-rep-pick") return modelReportPick(Number(t.value));
    const k = t.dataset && t.dataset.k;
    if(!k) return;
    if(t.checked) modelReport.off.delete(k); else modelReport.off.add(k);
    modelReportDrawChart();
  });
  let width = 0;
  window.addEventListener("resize", () => {
    const host = $("#fm-rep-chart");
    if(!host || !host.offsetParent || host.clientWidth === width) return;
    width = host.clientWidth;
    requestAnimationFrame(modelReportDrawChart);
  });
}
