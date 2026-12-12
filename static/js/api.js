const $ = s => document.querySelector(s);
const api = (p, init) => fetch(p, init).then(r => { if(!r.ok) throw new Error(r.status); return r.json(); });
const fmtNf = {};
const fmt = (v,d=0) => v==null ? "–" : (fmtNf[d] ||= new Intl.NumberFormat("ja-JP",{maximumFractionDigits:d,minimumFractionDigits:d})).format(Number(v));
const pct = v => v==null ? "–" : `<span class="${v>=0?'pos':'neg'}">${v>0?'+':''}${fmt(v,1)}%</span>`;
const pctParen = v => v==null ? "–" : `<span class="${v>=0?'pos':'neg'}">(${v>0?'+':''}${fmt(v,1)}%)</span>`;
const under = html => `<span class="g">${html || " "}</span>`;
const shortNameLen = () => matchMedia("(min-width:721px)").matches ? 10 : 5;
const shortName = n => { const s = String(n||""), k = shortNameLen(); return s.length>k ? s.slice(0,k) : s; };
function chartTip(host, hide){
  if(host._chartTip){ host._chartTip.hide = hide; host._chartTip.at = null; return host._chartTip; }
  const ctl = {
    at: null, hide,
    hover(key){ ctl.at = key; return true; },
    tap(key){ ctl.at = ctl.at === key ? null : key; if(ctl.at === null) ctl.hide(); return ctl.at !== null; },
    press(key, e){ return e && e.pointerType === "mouse" ? ctl.hover(key) : ctl.tap(key); },
    close(){ if(ctl.at === null) return; ctl.at = null; ctl.hide(); },
  };
  host._chartTip = ctl;
  document.addEventListener("pointerdown", e => { if(!host.contains(e.target)) ctl.close(); }, true);
  document.addEventListener("keydown", e => { if(e.key === "Escape") ctl.close(); });
  return ctl;
}
function pinCols(table, n){
  if(!table) return;
  const ths = table.querySelectorAll("thead tr:first-child th");
  if(ths.length < n) return;
  const w = [...ths].slice(0, n).map(th => th.offsetWidth);
  if(w.some(x => x < 1)) return;
  const host = table.parentElement.style;
  let x = 0;
  for(let i=0; i<n; i++){
    if(host.getPropertyValue(`--pin${i}`) !== `${x}px`) host.setProperty(`--pin${i}`, `${x}px`);
    x += w[i];
  }
}
function fmtMarket(market){
  const s = String(market || "").normalize("NFKC");
  if(s.includes("プライム") || /prime/i.test(s) || s === "東P") return {cls:"mkt mkt-p", label:"東証P"};
  if(s.includes("スタンダード") || /standard/i.test(s) || s === "東S") return {cls:"mkt mkt-s", label:"東証S"};
  if(s.includes("グロース") || /growth/i.test(s) || s === "東G") return {cls:"mkt mkt-g", label:"東証G"};
  return {cls:"", label:s};
}
function fmtSector(sector){
  const s = String(sector || "").replace(/業$/, "");
  return Array.from(s).slice(0, 5).join("");
}
const PERIOD_STANDARD_MARK = {IFRS: ["I", "IFRS"], USGAAP: ["S", "米国基準"],
  FOREIGN: ["外", "外国会社の短信（XBRL が無く会計基準が分からない）"]};
const PERIOD_IRREGULAR_TIP = "変則決算: 年度の長さが前後の年度と違う（決算期変更など）";
const PERIOD_REBASED_TIP = "連結になった最初の四半期: 3か月の値は 連結の累計 − 個別の累計。年度の途中で子会社を連結したときは、子会社のそれまでの分もこの四半期に乗る";
function periodMarks(standard, irregular, rebased){
  const std = PERIOD_STANDARD_MARK[standard];
  return (std ? `<span class="qb qb-std" title="${std[1]}">${std[0]}</span>` : "")
    + (irregular ? `<span class="qb qb-irr" title="${PERIOD_IRREGULAR_TIP}">変</span>` : "")
    + (rebased ? `<span class="qb qb-rebased" title="${PERIOD_REBASED_TIP}">混</span>` : "");
}
const CHART_COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"];
const CHART_OTHER = "#b7c0bd";
function donutSvg(segs, unit, label, sub, aria){
  const R = 56, r0 = 34, C = 64;
  let a0 = -Math.PI / 2;
  const pt = (rad, a) => `${(C + rad * Math.cos(a)).toFixed(2)} ${(C + rad * Math.sin(a)).toFixed(2)}`;
  const paths = segs.map(s => {
    const a1 = a0 + s.share * 2 * Math.PI, big = a1 - a0 > Math.PI ? 1 : 0;
    const d = s.share >= 0.9999
      ? `M${pt(R, 0)}A${R} ${R} 0 1 1 ${pt(R, Math.PI)}A${R} ${R} 0 1 1 ${pt(R, 0)}M${pt(r0, 0)}A${r0} ${r0} 0 1 0 ${pt(r0, Math.PI)}A${r0} ${r0} 0 1 0 ${pt(r0, 0)}Z`
      : `M${pt(R, a0)}A${R} ${R} 0 ${big} 1 ${pt(R, a1)}L${pt(r0, a1)}A${r0} ${r0} 0 ${big} 0 ${pt(r0, a0)}Z`;
    const co = s.id ? ` data-co="${s.id}"` : "";
    a0 = a1;
    return `<path d="${d}" fill="${s.color}"${co}><title>${s.name} ${fmt(s.v)} ${unit}（${(s.share * 100).toFixed(1)}%）</title></path>`;
  }).join("");
  return `<svg class="donut" viewBox="0 0 128 128" role="img" aria-label="${aria}">${paths}
    <text x="64" y="62" text-anchor="middle" class="t1">${label}</text>
    <text x="64" y="76" text-anchor="middle" class="t2">${sub}</text></svg>`;
}
if(typeof module !== "undefined" && module.exports) module.exports = {periodMarks, donutSvg, CHART_COLORS, CHART_OTHER};

