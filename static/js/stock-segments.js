const SEG_PERIODS = [8, 20];
const SEG_CHART_ITEMS = [["seg_net_sales", "売上"], ["seg_profit", "利益"]];
const SEG_DONUTS = [["seg_net_sales", "売上構成", "セグメント別の売上がありません。"], ["seg_profit", "利益構成", "セグメント別の利益がありません。"]];
const SEG_NO_PROFIT = "黒字のセグメントがありません。";
const SEG_EMPTY = "セグメント情報がありません（単一セグメントの会社など）。";
const SEG_OTHER_VIEW = {
  annual: "通期のセグメント情報がありません。四半期を見てください。",
  quarterly: "四半期のセグメント情報がありません。通期を見てください。",
};
const GEO_EMPTY = "地域ごとの情報がありません。";
const GEO_ALL_OMITTED = "本邦の売上が 90% を超えるため、地域の内訳を開示していません（海外比率 10% 未満）。";
const GEO_NONE_READ = "この期間に、地域の内訳を読めた年がありません。";
const GEO_ALL_SEGMENTS = "地域の内訳はセグメント情報と同じ区分で開示されています。セグメントを見てください。";
const GEO_MARK = {omitted_domestic_90: "省略", in_segments: "セグ", failed: "読めず", mismatch: "読めず", no_table: "なし"};
const GEO_MARK_NOTE = {
  "省略": "本邦の売上が 90% を超え、地域の内訳を開示していない年（海外比率 10% 未満）",
  "セグ": "地域の内訳はセグメント情報と同じ区分（セグメントで見る）",
  "読めず": "有報の地域の表を読み取れなかった、または合計が売上と合わなかった年",
  "なし": "有報に地域ごとの情報が見つからなかった年",
};
const CUS_EMPTY = "主要な顧客の情報がありません。";
const CUS_ALL_NONE = "どの年も、売上高の 10% 以上を占める顧客はいません。";
const CUS_NONE_READ = "この期間に、主要な顧客を読めた年がありません。";
const CUS_MARK = {none: "なし", no_table: "記載なし", failed: "読めず", mismatch: "読めず"};
const CUS_GUESSED = "推定";
const CUS_MARK_NOTE = {
  "なし": "売上高の 10% 以上を占める顧客がいない、または記載を省略した年",
  "記載なし": "有報に主要な顧客の記載が見つからなかった年",
  "読めず": "有報の主要な顧客の表を読み取れなかった、または顧客の売上高が売上を超えた年",
  "推定": "表に単位が無く、売上との比から単位を当てた年",
};
const GEO_SHARE = {key: "overseas_share", name: "海外比率", legend: "海外比率（右軸）", color: "#334155"};
const segEsc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

let stockSegKind = "segments";
let stockSegView = "annual";
let stockSegPeriods = SEG_PERIODS[0];
let stockSegItem = SEG_CHART_ITEMS[0][0];
let stockSegCache = new Map();
let stockSegOff = new Set();
let stockSegLast = null;
let stockGeoOff = new Set();
let stockGeoLast = null;

function resetStockSegments(){
  stockSegCache = new Map();
  stockSegOff = new Set();
  stockSegLast = null;
  stockGeoOff = new Set();
  stockGeoLast = null;
  segShow(null, "");
  geoShow(null, "");
  cusShow(null, "");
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
  return [d.consolidated === false ? "個別" : "", "単位: 百万円",
    (d.periods || []).some(p => p.restated_by) ? "組 = 会社が翌年の書類で組み直した値" : ""].filter(Boolean).join(" / ");
}

function syncStockSegButtons(){
  document.querySelectorAll("#st-seg-kind .ftab").forEach(b => b.classList.toggle("on", b.dataset.segkind === stockSegKind));
  const segments = stockSegKind === "segments";
  $("#st-seg-view").hidden = !segments;
  $("#st-seg-pane").hidden = !segments;
  $("#st-geo-pane").hidden = stockSegKind !== "regions";
  $("#st-cus-pane").hidden = stockSegKind !== "customers";
  document.querySelectorAll("#st-seg-view .ftab").forEach(b => b.classList.toggle("on", b.dataset.segview === stockSegView));
  document.querySelectorAll("#st-seg-periods .ftab").forEach(b => b.classList.toggle("on", Number(b.dataset.periods) === stockSegPeriods));
}

function loadStockSegments(code, view, periods){
  const key = `${code}|${view}|${periods}`;
  const url = view === "regions" ? `/api/stock/${code}/regions?periods=${periods}`
    : view === "customers" ? `/api/stock/${code}/customers?periods=${periods}`
    : `/api/stock/${code}/segments?view=${view}&periods=${periods}`;
  if(stockSegCache.has(key)) return stockSegCache.get(key);
  const req = api(url, {signal: stockAc.signal});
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
  if(stockSegKind === "regions") return renderStockRegions();
  if(stockSegKind === "customers") return renderStockCustomers();
  const code = stockCode, view = stockSegView, n = stockSegPeriods;
  const current = () => code === stockCode && stockSegKind === "segments" && view === stockSegView
    && n === stockSegPeriods && stockSub === "segments";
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

const geoBars = d => ((d && d.regions) || []).filter(r => r.kind === "region");

function geoColors(d){
  return Object.fromEntries(geoBars(d).map((r, i) => [r.key, CHART_COLORS[i] || CHART_OTHER]));
}

function geoLatestParsed(d){
  return ((d && d.periods) || []).map(p => p.status).lastIndexOf("parsed");
}

function geoDonut(d, colors){
  const i = geoLatestParsed(d);
  if(i < 0) return null;
  const rows = geoBars(d).map(r => ({key: r.key, name: r.label, color: colors[r.key], v: r.values[i]})).filter(r => r.v > 0);
  const total = rows.reduce((a, r) => a + r.v, 0);
  if(!rows.length) return null;
  return {period: d.periods[i], total, overseas: d.overseas.share[i], segs: rows.map(r => ({...r, share: r.v / total}))};
}

function geoDonutHtml(d, colors){
  const m = geoDonut(d, colors);
  if(!m) return "";
  const title = `${m.period.label} ${segPeriodName(m.period)} 地域構成`;
  const sub = m.overseas == null ? "" : ` <span class="sub">海外比率 ${fmt(m.overseas, 1)}%</span>`;
  const svg = donutSvg(m.segs.map(s => ({...s, name: segEsc(s.name), v: s.v / 1e6})), "百万円", fmt(m.total / 1e6), "百万円",
    segEsc(title));
  const rows = m.segs.map(s => `<tr><td class="l"><i class="seg-c" style="background:${s.color}"></i>${segEsc(s.name)}</td>`
    + `<td class="num">${fmt(s.v / 1e6)}</td><td class="num">${(s.share * 100).toFixed(1)}%</td></tr>`).join("");
  return `<div class="seg-donut"><h4>${segEsc(title)}${sub}</h4><div class="seg-donut-body">${svg}`
    + `<table class="sheet seg-share">${rows}</table></div></div>`;
}

function geoChartModel(d, colors){
  if(geoLatestParsed(d) < 0) return null;
  const series = geoBars(d).filter(r => segHas(r.values)).map(r => ({key: r.key, name: r.label, color: colors[r.key],
    values: r.values, kind: "bar", axis: "left", unit: "money"}));
  if(!series.length) return null;
  const share = {...GEO_SHARE, values: d.overseas.share, kind: "line", axis: "right", unit: "pct"};
  return {periods: d.periods.map(p => ({label: p.label, sub: GEO_MARK[p.status] || segPeriodName(p)})),
    series: segHas(share.values) ? [...series, share] : series, stacks: [series.map(s => s.key)]};
}

function segTagHead(p, mark, tag, notes){
  const th = fsHeadCell(p, false, mark);
  if(!tag) return th;
  return th.replace(/<\/span><\/th>$/, ` <span class="qb qb-geo" title="${segEsc(notes[tag])}">${tag}</span></span></th>`);
}

function segTagNote(d, tagOf, notes){
  const tags = [...new Set(((d && d.periods) || []).map(tagOf).filter(Boolean))];
  return tags.map(t => `${t}: ${notes[t]}`).join("　");
}

const geoTag = p => GEO_MARK[p.status];
const geoHeadCell = (p, mark) => segTagHead(p, mark, geoTag(p), GEO_MARK_NOTE);
const geoNote = d => segTagNote(d, geoTag, GEO_MARK_NOTE);

function geoTableHtml(d, colors){
  const ps = d.periods || [];
  if(!ps.length) return "";
  const marks = fsColMarks(ps);
  const money = v => fsAmount(v, "money");
  const pct = v => segRatio(v, false);
  const growth = v => segRatio(v, true);
  let h = `<thead><tr><th class="l">地域</th>${ps.map((p, i) => geoHeadCell(p, marks[i])).join("")}</tr></thead><tbody>`;
  if(geoLatestParsed(d) < 0) return h + `</tbody>`;
  for(const r of d.regions || []){
    h += segSecRow(r.label, colors[r.key] || "", ps.length)
      + segRow("売上", r.values, marks, money)
      + segRow("構成比%", r.share, marks, pct)
      + segRow("前年比%", r.yoy, marks, growth);
  }
  h += segSecRow("海外・合計", "", ps.length)
    + segRow("海外売上高", d.overseas.values, marks, money, "l")
    + segRow("海外比率%", d.overseas.share, marks, pct, "l")
    + segRow("合計", d.total.values, marks, money, "l");
  return h + `</tbody>`;
}

function geoMessage(d){
  const ps = (d && d.periods) || [];
  if(!ps.length) return GEO_EMPTY;
  if(geoLatestParsed(d) >= 0) return "";
  if(ps.every(p => p.status === "omitted_domestic_90")) return GEO_ALL_OMITTED;
  return ps.every(p => p.status === "in_segments") ? GEO_ALL_SEGMENTS : GEO_NONE_READ;
}

function geoShow(d, msg){
  const m = $("#st-geo-msg");
  m.textContent = msg;
  m.hidden = !msg;
  $("#st-geo-to-seg").hidden = msg !== GEO_ALL_SEGMENTS;
  const cols = !!d && (d.periods || []).length > 0;
  const read = cols && geoLatestParsed(d) >= 0;
  const colors = cols ? geoColors(d) : {};
  const donut = read ? geoDonutHtml(d, colors) : "";
  const note = cols ? geoNote(d) : "";
  $("#st-geo-donut").innerHTML = donut;
  $("#st-geo-donut").hidden = !donut;
  $("#st-geo-meta").textContent = cols ? segMeta(d) : "";
  $("#st-geo-cap").hidden = !cols;
  $("#st-geo-tbl").innerHTML = cols ? geoTableHtml(d, colors) : "";
  $("#st-geo-wrap").hidden = !cols;
  $("#st-geo-note").textContent = note;
  $("#st-geo-note").hidden = !note;
  drawStockGeoChart();
  if(!cols) return;
  const wrap = $("#st-geo-wrap");
  wrap.scrollTop = 0;
  wrap.scrollLeft = wrap.scrollWidth;
}

function drawStockGeoChart(){
  const host = $("#st-geo-chart");
  if(!host) return;
  const d = stockGeoLast;
  const m = d ? geoChartModel(d, geoColors(d)) : null;
  if(!m){
    host.hidden = true;
    host.innerHTML = "";
    return;
  }
  fsChartMount(host, m, stockGeoOff);
}

async function renderStockRegions(){
  const code = stockCode, n = stockSegPeriods;
  const current = () => code === stockCode && stockSegKind === "regions" && n === stockSegPeriods && stockSub === "segments";
  let d;
  try {
    d = await loadStockSegments(code, "regions", n);
  } catch(e){
    if(e.name === "AbortError" || !current()) return;
    stockGeoLast = null;
    geoShow(null, "読み込めませんでした。");
    return;
  }
  if(!current()) return;
  stockGeoLast = d;
  geoShow(d, geoMessage(d));
}

const cusTag = p => CUS_MARK[p.status] || (p.unit_guessed ? CUS_GUESSED : "");
const cusHeadCell = (p, mark) => segTagHead(p, mark, cusTag(p), CUS_MARK_NOTE);
const cusNote = d => segTagNote(d, cusTag, CUS_MARK_NOTE);

function cusSecRow(c, span){
  const seg = c.segment ? ` <span class="sub">${segEsc(c.segment)}</span>` : "";
  return `<tr class="fs-sec fs-sec0"><td class="l" colspan="${span + 1}" title="${segEsc(c.name)}">`
    + `<span class="fs-sec-lbl">${segEsc(c.name)}${seg}</span></td></tr>`;
}

function cusTableHtml(d){
  const ps = d.periods || [];
  if(!ps.length) return "";
  const marks = fsColMarks(ps);
  const money = v => fsAmount(v, "money");
  const pct = v => segRatio(v, false);
  let h = `<thead><tr><th class="l">顧客</th>${ps.map((p, i) => cusHeadCell(p, marks[i])).join("")}</tr></thead><tbody>`;
  for(const c of d.customers || []){
    h += cusSecRow(c, ps.length) + segRow("売上高", c.values, marks, money) + segRow("売上比%", c.share, marks, pct);
  }
  const sales = ps.map(p => p.sales ?? null);
  if(segHas(sales)) h += segSecRow("書類の売上", "", ps.length) + segRow("売上", sales, marks, money, "l");
  return h + `</tbody>`;
}

function cusMessage(d){
  const ps = (d && d.periods) || [];
  if(!ps.length) return CUS_EMPTY;
  if(ps.some(p => p.status === "parsed")) return "";
  return ps.every(p => p.status === "none") ? CUS_ALL_NONE : CUS_NONE_READ;
}

function cusShow(d, msg){
  const m = $("#st-cus-msg");
  m.textContent = msg;
  m.hidden = !msg;
  const cols = !!d && (d.periods || []).length > 0;
  const note = cols ? cusNote(d) : "";
  $("#st-cus-meta").textContent = cols ? `${segMeta(d)} / 顧客名は有報の表記のまま` : "";
  $("#st-cus-cap").hidden = !cols;
  $("#st-cus-tbl").innerHTML = cols ? cusTableHtml(d) : "";
  $("#st-cus-wrap").hidden = !cols;
  $("#st-cus-note").textContent = note;
  $("#st-cus-note").hidden = !note;
  if(!cols) return;
  const wrap = $("#st-cus-wrap");
  wrap.scrollTop = 0;
  wrap.scrollLeft = wrap.scrollWidth;
}

async function renderStockCustomers(){
  const code = stockCode, n = stockSegPeriods;
  const current = () => code === stockCode && stockSegKind === "customers" && n === stockSegPeriods && stockSub === "segments";
  let d;
  try {
    d = await loadStockSegments(code, "customers", n);
  } catch(e){
    if(e.name === "AbortError" || !current()) return;
    cusShow(null, "読み込めませんでした。");
    return;
  }
  if(!current()) return;
  cusShow(d, cusMessage(d));
}

if(typeof document !== "undefined" && document.addEventListener){
  document.querySelectorAll("#st-seg-kind .ftab").forEach(b => b.onclick = () => {
    if(b.dataset.segkind === stockSegKind) return;
    stockSegKind = b.dataset.segkind;
    renderStockSegments();
  });
  $("#st-geo-to-seg").onclick = () => {
    stockSegKind = "segments";
    renderStockSegments();
  };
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
  const charts = [["#st-seg-chart", () => stockSegOff, () => stockSegLast, drawStockSegChart],
    ["#st-geo-chart", () => stockGeoOff, () => stockGeoLast, drawStockGeoChart]];
  document.addEventListener("change", e => {
    const k = e.target && e.target.dataset && e.target.dataset.k;
    if(!k) return;
    for(const [id, off, , draw] of charts){
      const host = $(id);
      if(!host || !host.contains(e.target)) continue;
      if(e.target.checked) off().delete(k); else off().add(k);
      draw();
    }
  });
  const widths = new Map();
  window.addEventListener("resize", () => {
    for(const [id, , last, draw] of charts){
      const host = $(id);
      if(!host || host.hidden || !last() || host.clientWidth === widths.get(id)) continue;
      widths.set(id, host.clientWidth);
      requestAnimationFrame(draw);
    }
  });
}
