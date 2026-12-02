const SEG_PERIODS = [8, 20];
const SEG_CHART_ITEMS = [["seg_net_sales", "売上"], ["seg_profit", "利益"]];
const SEG_DONUTS = [["seg_net_sales", "売上構成", "セグメント別の売上がありません。"], ["seg_profit", "利益構成", "セグメント別の利益がありません。"]];
const SEG_NO_PROFIT = "黒字のセグメントがありません。";
const SEG_EMPTY = "セグメント情報がありません（単一セグメントの会社など）。";
const SEG_OTHER_VIEW = {
  annual: "通期のセグメント情報がありません。四半期を見てください。",
  quarterly: "四半期のセグメント情報がありません。通期を見てください。",
};
const segEsc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

let stockSegView = "annual";
let stockSegPeriods = SEG_PERIODS[0];
let stockSegItem = SEG_CHART_ITEMS[0][0];
let stockSegCache = new Map();
let stockSegOff = new Set();
let stockSegLast = null;

function resetStockSegments(){
  stockSegCache = new Map();
  stockSegOff = new Set();
  stockSegLast = null;
  segShow(null, "");
}

const segBusiness = d => ((d && d.segments) || []).filter(s => s.kind === "segment");
const segHas = vs => (vs || []).some(v => v != null);

function segColors(d){
  return Object.fromEntries(segBusiness(d).map((s, i) => [s.key, CHART_COLORS[i] || CHART_OTHER]));
}

function segPeriodName(p){
  return (FS_PT[p.period_type] || [p.period_type || ""])[0];
}

function segDonut(d, item, colors){
  const last = (d.periods || []).length - 1;
  const rows = segBusiness(d).map(s => ({key: s.key, name: s.label, color: colors[s.key], v: ((s.values || {})[item] || [])[last] ?? null}))
    .filter(r => r.v != null);
  const plus = rows.filter(r => r.v > 0);
  const total = plus.reduce((a, r) => a + r.v, 0);
  return {has: rows.length > 0, total, segs: plus.map(r => ({...r, share: r.v / total})), losses: rows.filter(r => r.v < 0)};
}

function segDonutHtml(d, item, title, none, colors){
  const p = d.periods[d.periods.length - 1];
  const label = (d.item_labels || {})[item] || "";
  const head = `<h4>${segEsc(`${p.label} ${segPeriodName(p)} ${title}`)}${label ? ` <span class="sub">${segEsc(label)}</span>` : ""}</h4>`;
  const m = segDonut(d, item, colors);
  if(!m.segs.length) return `<div class="seg-donut">${head}<p class="sub">${m.has ? SEG_NO_PROFIT : none}</p>${segLossTable(m.losses)}</div>`;
  const svg = donutSvg(m.segs.map(s => ({...s, name: segEsc(s.name), v: s.v / 1e6})), "百万円", fmt(m.total / 1e6), "百万円",
    segEsc(`${title} ${label}`));
  const rows = m.segs.map(s => `<tr><td class="l"><i class="seg-c" style="background:${s.color}"></i>${segEsc(s.name)}</td>`
    + `<td class="num">${fmt(s.v / 1e6)}</td><td class="num">${(s.share * 100).toFixed(1)}%</td></tr>`).join("");
  return `<div class="seg-donut">${head}<div class="seg-donut-body">${svg}`
    + `<table class="sheet seg-share">${rows}${segLossRows(m.losses)}</table></div></div>`;
}

function segLossRows(losses){
  return losses.map(s => `<tr><td class="l"><i class="seg-c" style="background:${s.color}"></i>${segEsc(s.name)}</td>`
    + `<td class="num"><span class="loss">${fmt(s.v / 1e6)}</span></td><td class="num sub">赤字</td></tr>`).join("");
}

function segLossTable(losses){
  return losses.length ? `<table class="sheet seg-share">${segLossRows(losses)}</table>` : "";
}

function segDonutsHtml(d, colors){
  return SEG_DONUTS.map(([item, title, none]) => segDonutHtml(d, item, title, none, colors)).join("");
}

function segChartItems(d){
  return SEG_CHART_ITEMS.filter(([item]) => segBusiness(d).some(s => segHas((s.values || {})[item])));
}

function segChartModel(d, item, colors){
  const rows = segBusiness(d).filter(s => segHas((s.values || {})[item]));
  if(!rows.length) return null;
  const series = rows.map(s => ({key: s.key, name: s.label, color: colors[s.key], values: s.values[item],
    kind: "bar", axis: "left", unit: "money"}));
  return {periods: d.periods.map(p => ({label: p.label, sub: segPeriodName(p)})), series, stacks: [series.map(s => s.key)]};
}

function segRatio(v, signed){
  if(v == null) return "";
  const s = `${signed && v > 0 ? "+" : ""}${fmt(v, 1)}`;
  return v < 0 ? `<span class="loss">${s}</span>` : s;
}

function segRow(label, values, marks, cell, cls = "l d1"){
  if(!segHas(values)) return "";
  return `<tr><td class="${cls}" title="${segEsc(label)}"><span class="fs-lbl">${segEsc(label)}</span></td>`
    + values.map((v, i) => `<td class="${marks[i] ? `num ${marks[i]}` : "num"}">${cell(v)}</td>`).join("") + `</tr>`;
}

function segSecRow(name, color, span){
  const chip = color ? `<i class="seg-c" style="background:${color}"></i>` : "";
  return `<tr class="fs-sec fs-sec0"><td class="l" colspan="${span + 1}" title="${segEsc(name)}"><span class="fs-sec-lbl">${chip}${segEsc(name)}</span></td></tr>`;
}

function segTableHtml(d, colors){
  const ps = d.periods || [];
  if(!ps.length || !(d.segments || []).length) return "";
  const marks = fsColMarks(ps);
  const L = d.item_labels || {};
  const money = v => fsAmount(v, "money");
  const pct = v => segRatio(v, false);
  const growth = v => segRatio(v, true);
  let h = `<thead><tr><th class="l">セグメント</th>${ps.map((p, i) => fsHeadCell(p, false, marks[i])).join("")}</tr></thead><tbody>`;
  for(const s of segBusiness(d)){
    const v = s.values || {}, yoy = s.yoy || {};
    const sales = v.seg_net_sales ? "seg_net_sales" : "seg_external_sales";
    h += segSecRow(s.label, colors[s.key], ps.length)
      + segRow(L[sales] || "売上", v[sales], marks, money)
      + segRow(L.seg_profit || "利益", v.seg_profit, marks, money)
      + segRow("利益率%", s.margin, marks, pct)
      + segRow("売上前年比%", yoy.seg_net_sales, marks, growth)
      + segRow("利益前年比%", yoy.seg_profit, marks, growth)
      + segRow(L.seg_assets || "資産", v.seg_assets, marks, money)
      + segRow("資産利益率%", v.seg_assets ? s.roa : null, marks, pct);
  }
  const bottom = d.segments.filter(s => s.kind !== "segment");
  if(bottom.length){
    h += segSecRow("調整・合計", "", ps.length);
    for(const s of bottom){
      for(const [item, values] of Object.entries(s.values || {})){
        if(item === "seg_external_sales" && s.values.seg_net_sales) continue;
        h += segRow(`${s.label} ${L[item] || ""}`.trim(), values, marks, money, "l");
      }
    }
  }
  return h + `</tbody>`;
}

function segMeta(d){
  return [d.consolidated === false ? "個別" : "", "単位: 百万円"].filter(Boolean).join(" / ");
}

function syncStockSegButtons(){
  document.querySelectorAll("#st-seg-view .ftab").forEach(b => b.classList.toggle("on", b.dataset.segview === stockSegView));
  document.querySelectorAll("#st-seg-periods .ftab").forEach(b => b.classList.toggle("on", Number(b.dataset.periods) === stockSegPeriods));
}

function loadStockSegments(code, view, periods){
  const key = `${code}|${view}|${periods}`;
  if(stockSegCache.has(key)) return stockSegCache.get(key);
  const req = api(`/api/stock/${code}/segments?view=${view}&periods=${periods}`, {signal: stockAc.signal});
  stockSegCache.set(key, req);
  req.catch(() => { if(stockSegCache.get(key) === req) stockSegCache.delete(key); });
  return req;
}

function segShow(d, msg){
  const has = !!d && (d.segments || []).length > 0;
  const m = $("#st-seg-msg");
  m.textContent = msg;
  m.hidden = !msg;
  for(const id of ["#st-seg-donuts", "#st-seg-item", "#st-seg-cap", "#st-seg-wrap"]) $(id).hidden = !has;
  if(!has){
    $("#st-seg-donuts").innerHTML = "";
    $("#st-seg-item").innerHTML = "";
    $("#st-seg-meta").textContent = "";
    $("#st-seg-tbl").innerHTML = "";
    const host = $("#st-seg-chart");
    host.hidden = true;
    host.innerHTML = "";
    return;
  }
  const colors = segColors(d);
  $("#st-seg-donuts").innerHTML = segDonutsHtml(d, colors);
  $("#st-seg-meta").textContent = segMeta(d);
  $("#st-seg-tbl").innerHTML = segTableHtml(d, colors);
  drawStockSegChart();
  const wrap = $("#st-seg-wrap");
  wrap.scrollTop = 0;
  wrap.scrollLeft = wrap.scrollWidth;
}

function drawStockSegChart(){
  const d = stockSegLast, host = $("#st-seg-chart"), ctl = $("#st-seg-item");
  if(!d || !host) return;
  const items = segChartItems(d);
  const item = items.some(([k]) => k === stockSegItem) ? stockSegItem : (items[0] || [""])[0];
  ctl.innerHTML = SEG_CHART_ITEMS.map(([k, txt]) => `<button type="button" class="ftab${k === item ? " on" : ""}" data-segitem="${k}"`
    + `${items.some(([x]) => x === k) ? "" : " disabled"}>${txt}</button>`).join("");
  const m = item ? segChartModel(d, item, segColors(d)) : null;
  if(!m){
    host.hidden = true;
    host.innerHTML = "";
    return;
  }
  fsChartMount(host, m, stockSegOff);
}

async function renderStockSegments(){
  syncStockSegButtons();
  const code = stockCode, view = stockSegView, n = stockSegPeriods;
  const current = () => code === stockCode && view === stockSegView && n === stockSegPeriods && stockSub === "segments";
  let d;
  try {
    d = await loadStockSegments(code, view, n);
  } catch(e){
    if(e.name === "AbortError" || !current()) return;
    stockSegLast = null;
    segShow(null, "読み込めませんでした。");
    return;
  }
  if(!current()) return;
  stockSegLast = d;
  const empty = !(d.segments || []).length;
  segShow(d, empty ? (d.other_view_available ? SEG_OTHER_VIEW[view] : SEG_EMPTY) : "");
}

if(typeof document !== "undefined" && document.addEventListener){
  document.querySelectorAll("#st-seg-view .ftab").forEach(b => b.onclick = () => {
    if(b.dataset.segview === stockSegView) return;
    stockSegView = b.dataset.segview;
    renderStockSegments();
  });
  document.querySelectorAll("#st-seg-periods .ftab").forEach(b => b.onclick = () => {
    const n = Number(b.dataset.periods);
    if(n === stockSegPeriods) return;
    stockSegPeriods = n;
    renderStockSegments();
  });
  document.addEventListener("click", e => {
    const b = e.target && e.target.closest && e.target.closest("#st-seg-item [data-segitem]");
    if(!b || b.disabled) return;
    stockSegItem = b.dataset.segitem;
    drawStockSegChart();
  });
  document.addEventListener("change", e => {
    const k = e.target && e.target.dataset && e.target.dataset.k;
    const host = $("#st-seg-chart");
    if(!k || !host || !host.contains(e.target)) return;
    if(e.target.checked) stockSegOff.delete(k); else stockSegOff.add(k);
    drawStockSegChart();
  });
  let segWidth = 0;
  window.addEventListener("resize", () => {
    const host = $("#st-seg-chart");
    if(!host || host.hidden || !stockSegLast || host.clientWidth === segWidth) return;
    segWidth = host.clientWidth;
    requestAnimationFrame(drawStockSegChart);
  });
}
