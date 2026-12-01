const FS_PERIODS = [8, 20];
const FS_PT = {Q1: ["1Q", "qb-1Q"], Q2: ["2Q", "qb-2Q"], Q3: ["3Q", "qb-3Q"], FY: ["通期", "qb-fy"]};
const FS_STD = {JPGAAP: "日本基準", IFRS: "IFRS", USGAAP: "米国基準"};
const FS_SOURCE = {edinet: "有報", tdnet: "XBRL", tdnet_pdf: "PDF"};
const FS_SOURCE_NAME = {edinet: "有価証券報告書", tdnet: "短信", tdnet_pdf: "短信 PDF"};
const FS_ROLE_CLASS = {subtotal: "fs-sub", total: "fs-tot", grand: "fs-grand"};
const FS_NO_QUARTER = "3か月単独を出せない（直前の四半期の列が無い・1株当たり）";
const FS_MIXED_QUARTER = "会計基準が変わった四半期。3か月単独が新しい基準の累計 − 古い基準の累計になるので出さない";
const fsEsc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

let stockFsStatement = "BS";
let stockFsPeriods = FS_PERIODS[0];
let stockFsCache = new Map();
let stockFsScrollKey = "";
let stockFsView = {quarter: false};

function resetStockFs(){
  stockFsCache = new Map();
  stockFsScrollKey = "";
  $("#st-fs-tbl").innerHTML = "";
  $("#st-fs-meta").textContent = "";
  clearFsChart();
}

function fsAmount(v, unit){
  if(v == null) return "";
  const s = unit === "per_share" ? fmt(v, 2) : fmt(v / 1e6, 0);
  if(/^-0(\.0+)?$/.test(s)) return s.slice(1);
  return v < 0 ? `<span class="loss">${s}</span>` : s;
}

function fsSourceLabel(src){
  return FS_SOURCE[src] || src || "";
}

function fsCell(cell, period, unit, mark){
  const cls = mark ? `num ${mark}` : "num";
  if(cell && cell.gap) return `<td class="${cls}" title="${fsEsc(FS_NO_QUARTER)}"></td>`;
  if(cell && cell.mixed) return `<td class="${cls}" title="${fsEsc(FS_MIXED_QUARTER)}">–</td>`;
  if(!cell) return `<td class="${cls}"></td>`;
  const txt = fsAmount(cell.value, unit);
  if(!period || cell.source === period.source) return `<td class="${cls}">${txt}</td>`;
  const from = fsSourceLabel(cell.source), main = fsSourceLabel(period.source);
  const tip = `${main} に無く、${from} から補った値`;
  return `<td class="${cls} fill" title="${fsEsc(tip)}"><span class="qb fs-fill">${fsEsc(from)}</span>${txt}</td>`;
}

function fsEdges(ps){
  return ps.map((p, i) => i > 0 && p.consolidated !== ps[i - 1].consolidated);
}

function fsYearStarts(ps){
  return ps.map((p, i) => i > 0 && (ps[i - 1].period_type === "FY" || p.period_type === "Q1"));
}

function fsColMarks(ps){
  const edges = fsEdges(ps), starts = fsYearStarts(ps);
  return ps.map((p, i) => [p.period_type === "FY" ? "fs-fy" : "", starts[i] ? "fs-yb" : "",
    edges[i] ? "fs-edge" : ""].filter(Boolean).join(" "));
}

function fsView(d, view){
  const v = {quarter: false, ...(view || {})};
  if(!d || !(d.periods || []).length) return d;
  const quarter = v.quarter && d.statement === "PL";
  const pick = (cell, p) => {
    if(!cell || !quarter) return cell;
    if(p.mixed_quarter && "quarter" in cell) return {mixed: true};
    return cell.quarter == null ? {gap: true} : {...cell, value: cell.quarter};
  };
  const rows = (d.rows || []).map(r => ({...r, cells: d.periods.map((p, i) => pick((r.cells || [])[i], p))}));
  return {...d, rows, quarter};
}

function fsStdName(s){
  return FS_STD[s] || s || "";
}

function fsHeadCell(p, mixed, mark){
  const [pt, cls] = FS_PT[p.period_type] || [p.period_type || "", ""];
  const single = mixed && p.consolidated === false;
  const tip = [p.period_end, pt, single ? "個別" : "", `出どころ ${p.source_label || fsSourceLabel(p.source)}`,
    p.submitted_at ? `提出 ${p.submitted_at}` : "", p.doc_id || "", fsStdName(p.accounting_standard),
    p.irregular ? "変則決算" : ""]
    .filter(Boolean).join(" / ");
  const badge = single ? `<span class="qb fs-basis">個別</span>` : "";
  return `<th${mark ? ` class="${mark}"` : ""} title="${fsEsc(tip)}">${fsEsc(p.label)}<span class="g"><span class="qb ${cls}">${fsEsc(pt)}</span>${badge}${periodMarks(p.accounting_standard, p.irregular)}</span>`
    + `<span class="g fs-src">${fsEsc(p.source_label || fsSourceLabel(p.source))}</span></th>`;
}

function fsMeta(d, view){
  const std = (d.accounting_standards || []).map(fsStdName).join("・");
  const parts = [d.basis, std, "単位: 百万円（1株当たりは円）"];
  if(d.statement === "PL" && view && view.quarter) parts.push("3か月単独（累計の差）");
  else if(d.cumulative) parts.push("期首からの累計");
  return parts.filter(Boolean).join(" / ");
}

function fsEarlierHtml(d, view){
  return (d.earlier || []).map(t => {
    const ps = t.periods || [];
    const span = ps.length ? `${ps[0].label}〜${ps[ps.length - 1].label}` : "";
    const std = (t.accounting_standards || []).map(fsStdName).join("・");
    const meta = [std ? `${std}の期` : "前の会計基準の期", span, t.basis].filter(Boolean).join(" / ");
    return `<p class="sub fs-earlier">${fsEsc(meta)}</p>`
      + `<div class="tbl-wrap"><table class="sheet fin fs">${fsTableHtml(fsView({...t, statement: d.statement, cumulative: d.cumulative}, view))}</table></div>`;
  }).join("");
}

const FS_MAX_DEPTH = 6;

function fsSecRow(name, level, span){
  const esc = fsEsc(name);
  return `<tr class="fs-sec fs-sec${Math.min(level, FS_MAX_DEPTH - 1)}"><td class="l" colspan="${span + 1}" title="${esc}"><span class="fs-sec-lbl">${esc}</span></td></tr>`;
}

function fsRowClass(r){
  return [FS_ROLE_CLASS[r.role], r.unmatched_pdf ? "pdf" : ""].filter(Boolean).join(" ");
}

const FS_REST_TIPS = {
  BS: "区分の合計から同じ区分の上の行を引いた残り（合計の無い期は空）",
  PL: "上下の利益の差（営業外損益 = 経常利益 − 営業利益 など。どちらかの無い期は空）",
};

function fsRowTip(r, statement){
  if(r.kind === "rest") return `${r.label}: ${FS_REST_TIPS[statement] || FS_REST_TIPS.BS}`;
  if(r.kind === "pick") return `${r.label}: ${(r.elements || []).join(" + ") || "要素なし"}`;
  return r.label && r.label !== r.key ? `${r.label} (${r.key})` : r.key;
}

function fsTableHtml(d){
  if(!d || !(d.periods || []).length || !(d.rows || []).length){
    const tip = d && d.empty && d.empty.message ? ` title="${fsEsc(d.empty.message)}"` : "";
    return `<tr><td class="l sub"${tip}>データなし</td></tr>`;
  }
  const ps = d.periods;
  const mixed = d.consolidated == null;
  const marks = fsColMarks(ps);
  const head = d.quarter ? "科目（3か月単独）" : d.cumulative ? "科目（累計）" : "科目";
  let h = `<thead><tr><th class="l">${head}</th>`
    + `${ps.map((p, i) => fsHeadCell(p, mixed, marks[i])).join("")}</tr></thead><tbody>`;
  let at = [];
  for(const r of d.rows){
    const heads = r.heads || [];
    let same = 0;
    while(same < heads.length && same < at.length && heads[same].key === at[same].key && heads[same].name === at[same].name) same++;
    for(let i = same; i < heads.length; i++) h += fsSecRow(heads[i].name, i, ps.length);
    at = heads;
    const depth = Math.min(heads.length + (r.indent || 0), FS_MAX_DEPTH);
    const mark = r.unmatched_pdf
      ? `<span class="qb fs-pdf" title="XBRL の科目に対応が付かなかった短信 PDF の行">PDFのみ</span>` : "";
    const unit = r.unit === "per_share" ? `<span class="sub">（円）</span>` : "";
    const cls = depth ? `l d${depth}` : "l";
    const trCls = fsRowClass(r);
    const tip = fsRowTip(r, d.statement);
    h += `<tr${trCls ? ` class="${trCls}"` : ""}><td class="${cls}" title="${fsEsc(tip)}"><span class="fs-lbl">${fsEsc(r.label)}${unit}${mark}</span></td>`
      + ps.map((p, i) => fsCell((r.cells || [])[i], p, r.unit, marks[i])).join("") + `</tr>`;
  }
  return h + `</tbody>`;
}

function fsLegendHtml(d){
  const tables = [d, ...((d && d.earlier) || [])].filter(t => t && (t.periods || []).length && (t.rows || []).length);
  const fills = new Set();
  let pdf = false, single = false;
  for(const t of tables){
    const ps = t.periods;
    if(t.consolidated == null && ps.some(p => p.consolidated === false)) single = true;
    for(const r of t.rows){
      if(r.unmatched_pdf) pdf = true;
      (r.cells || []).forEach((c, i) => { if(c && !c.gap && c.source && ps[i] && c.source !== ps[i].source) fills.add(c.source); });
    }
  }
  const items = [];
  if(fills.size){
    const srcs = [...fills];
    const names = srcs.filter(s => FS_SOURCE_NAME[s]).map(s => `${fsSourceLabel(s)} = ${FS_SOURCE_NAME[s]}`).join("、");
    items.push(srcs.map(s => `<span class="qb fs-fill">${fsEsc(fsSourceLabel(s))}</span>`).join("")
      + ` = 列の出どころ（見出しの下）に無く、その書類から補った値${names ? `（${fsEsc(names)}）` : ""}`);
  }
  if(pdf) items.push(`<span class="qb fs-pdf">PDFのみ</span> = XBRL の科目に対応が付かなかった短信 PDF の行`);
  if(single) items.push(`<span class="qb fs-basis">個別</span> = 連結の無い期を個別で出した列（縦線が連結との境目）`);
  const ps = tables.flatMap(t => t.periods);
  for(const std of ["IFRS", "USGAAP"]){
    if(ps.some(p => p.accounting_standard === std)) items.push(`${periodMarks(std, false)} = ${fsStdName(std)}の期`);
  }
  if(ps.some(p => p.irregular)) items.push(`${periodMarks(null, true)} = 決算期変更などで、年度の長さが前後の年度と違う期`);
  return items.map(h => `<span class="fs-lg">${h}</span>`).join("");
}

function syncStockFsButtons(){
  document.querySelectorAll("#st-fs-tabs .ftab").forEach(b => b.classList.toggle("on", b.dataset.fs === stockFsStatement));
  document.querySelectorAll("#st-fs-periods .ftab").forEach(b => b.classList.toggle("on", Number(b.dataset.periods) === stockFsPeriods));
  document.querySelectorAll("#st-sub-financials .fs-view .ftab").forEach(b => b.classList.toggle("on", stockFsView[b.dataset.view] === fsViewValue(b.dataset.value)));
  const pq = $("#st-fs-pq");
  if(pq) pq.hidden = stockFsStatement !== "PL";
}

function fsViewValue(v){
  return v === "true" ? true : v === "false" ? false : v;
}

function loadStockFs(code, statement, periods){
  const key = `${code}|${statement}|${periods}`;
  if(stockFsCache.has(key)) return stockFsCache.get(key);
  const req = api(`/api/stock/${code}/financials?statement=${statement}&periods=${periods}&consolidated=auto`,
    {signal: stockAc.signal});
  stockFsCache.set(key, req);
  req.catch(() => { if(stockFsCache.get(key) === req) stockFsCache.delete(key); });
  return req;
}

function fsScrollLeft(keepOffset, nextScrollWidth){
  if(keepOffset == null) return nextScrollWidth;
  return Math.max(0, nextScrollWidth - keepOffset);
}

async function renderStockFs(){
  syncStockFsButtons();
  const code = stockCode, st = stockFsStatement, n = stockFsPeriods;
  const current = () => code === stockCode && st === stockFsStatement && n === stockFsPeriods && stockSub === "financials";
  let d;
  try {
    d = await loadStockFs(code, st, n);
  } catch(e){
    if(e.name === "AbortError" || !current()) return;
    $("#st-fs-meta").textContent = "";
    $("#st-fs-legend").hidden = true;
    $("#st-fs-tbl").innerHTML = `<tr><td class="l sub">読み込めませんでした。</td></tr>`;
    $("#st-fs-earlier").innerHTML = "";
    clearFsChart();
    return;
  }
  if(!current()) return;
  const has = (d.periods || []).length > 0;
  const tbl = $("#st-fs-tbl");
  const wrap = tbl && tbl.parentElement;
  const scrollKey = `${code}|${n}`;
  const keepOffset = wrap && stockFsScrollKey === scrollKey && tbl.rows && tbl.rows.length > 0
    ? Math.max(0, wrap.scrollWidth - wrap.scrollLeft) : null;
  $("#st-fs-meta").textContent = has ? fsMeta(d, stockFsView) : "";
  const shown = fsView(d, stockFsView);
  const legend = has ? fsLegendHtml({...shown, earlier: (d.earlier || []).map(t => fsView({...t, statement: d.statement}, stockFsView))}) : "";
  $("#st-fs-legend").innerHTML = legend;
  $("#st-fs-legend").hidden = !legend;
  tbl.innerHTML = fsTableHtml(shown);
  $("#st-fs-earlier").innerHTML = fsEarlierHtml(d, stockFsView);
  if(has && wrap){
    stockFsScrollKey = scrollKey;
    wrap.scrollTop = 0;
    wrap.scrollLeft = fsScrollLeft(keepOffset, wrap.scrollWidth);
    const applyScroll = () => {
      if(!current()) return;
      wrap.scrollLeft = fsScrollLeft(keepOffset, wrap.scrollWidth);
      document.querySelectorAll("#st-fs-earlier .tbl-wrap").forEach(w => { w.scrollLeft = w.scrollWidth; });
    };
    if(typeof requestAnimationFrame === "function") requestAnimationFrame(applyScroll);
  }
  renderFsChart(d);
}

document.querySelectorAll("#st-fs-tabs .ftab").forEach(b => b.onclick = () => {
  if(b.dataset.fs === stockFsStatement) return;
  stockFsStatement = b.dataset.fs;
  renderStockFs();
});
document.querySelectorAll("#st-fs-periods .ftab").forEach(b => b.onclick = () => {
  const n = Number(b.dataset.periods);
  if(n === stockFsPeriods) return;
  stockFsPeriods = n;
  renderStockFs();
});

function fsPinRow(tr){
  if(!tr || tr.classList.contains("fs-sec")) return;
  const on = !tr.classList.contains("on");
  document.querySelectorAll("#st-sub-financials .fs tbody tr.on").forEach(r => r.classList.remove("on"));
  tr.classList.toggle("on", on);
}

if(typeof document !== "undefined" && document.addEventListener){
  document.addEventListener("click", e => {
    const tr = e.target && e.target.closest && e.target.closest("#st-sub-financials .fs tbody tr");
    if(!tr) return;
    if(typeof getSelection === "function" && String(getSelection())) return;
    fsPinRow(tr);
  });
}

document.querySelectorAll("#st-sub-financials .fs-view .ftab").forEach(b => b.onclick = () => {
  const key = b.dataset.view, value = fsViewValue(b.dataset.value);
  if(stockFsView[key] === value) return;
  stockFsView = {...stockFsView, [key]: value};
  renderStockFs();
});

if(typeof module !== "undefined" && module.exports){
  module.exports = {fsLegendHtml, fsAmount, fsCell, fsRowTip, fsTableHtml, fsEarlierHtml, fsMeta, fsScrollLeft, fsView, FS_PERIODS};
}
