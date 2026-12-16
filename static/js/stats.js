const STATS_CHG = {daily: "前日比", monthly: "前月比", quarterly: "前期比", annual: "前年度比"};
const STATS_RANGES = {
  daily: [["3か月", 0.25], ["1年", 1], ["5年", 5], ["全部", 0]],
  monthly: [["1年", 1], ["3年", 3], ["10年", 10], ["全部", 0]],
  quarterly: [["3年", 3], ["10年", 10], ["全部", 0]],
  annual: [["5年", 5], ["10年", 10], ["全部", 0]],
};
const STATS_RANGE_DEFAULT = {daily: 1, monthly: 3, quarterly: 10, annual: 10};
const STATS_EDGE = 0.04;
const STATS_BADGE = {
  "速報": "qb-irr", "確報": "qb-std", "改定": "qb-rev",
  "3月調査": "qb-irr", "6月調査": "qb-irr", "9月調査": "qb-irr", "12月調査": "qb-irr",
  "実績見込": "qb-rev", "実績": "qb-std",
};
const STATS_NOTE = "前回比は日次が前日比、月次が前月比、四半期が前期比、年度が前年度比。"
  + "「公」の付いた比は出所の公表値で、付いていない比はいま見えている最新の値どうしから計算した値"
  + "（金利・失業率・DI は差の pt、雇用者数・想定為替レートは差、ほかは変化率）。比べる相手の値が無ければ —。";

let statsList = null;
let statsId = "";
let statsPageData = null;
let statsChart = null;
let statsAc = null;
const statsRange = {...STATS_RANGE_DEFAULT};

function statsDay(t){
  if(typeof t === "string") return t.slice(0, 10);
  if(typeof t === "number") return new Date(t * 1000).toISOString().slice(0, 10);
  if(t && typeof t === "object") return `${t.year}-${String(t.month).padStart(2, "0")}-${String(t.day).padStart(2, "0")}`;
  return "";
}

function statsPeriod(freq, iso){
  const y = iso.slice(2, 4), m = Number(iso.slice(5, 7)), d = Number(iso.slice(8, 10));
  if(freq === "daily") return `${iso.slice(0, 4) === statsThisYear() ? "" : y + "/"}${m}/${d}`;
  if(freq === "quarterly") return `${y}年${Math.floor((m - 1) / 3) + 1}Q`;
  if(freq === "annual") return `${y}年度`;
  return `${y}年${m}月`;
}

function statsThisYear(){ return String(new Date().getFullYear()); }

function statsMd(iso){
  const md = `${Number(iso.slice(5, 7))}/${Number(iso.slice(8, 10))}`;
  return iso.slice(0, 4) === statsThisYear() ? md : `${iso.slice(2, 4)}/${md}`;
}

function statsYmd(iso){ return iso.slice(0, 10).replaceAll("-", "/"); }

function statsBadge(b){ return b ? `<span class="qb ${STATS_BADGE[b] || ""}">${b}</span>` : ""; }

function statsUnit(u){ return u ? `<span class="stat-u">${u}</span>` : ""; }

function statsChg(c, digits){
  if(!c) return `<span class="sub">—</span>`;
  const d = c.unit === "%" ? 1 : c.unit === "pt" ? 2 : digits;
  const r = Number(c.value.toFixed(d)) || 0;
  const cls = r > 0 ? "pos" : r < 0 ? "neg" : "";
  return `<span class="${cls}">${r > 0 ? "+" : ""}${fmt(r, d)}${c.unit}</span>${c.published ? `<span class="stat-pub">公</span>` : ""}`;
}

function statsShowTop(){
  $("#stats-top").style.display = "";
  $("#stats-page").style.display = "none";
}

function statsShowPage(){
  $("#stats-top").style.display = "none";
  $("#stats-page").style.display = "";
}

async function loadStatsList(){
  statsId = "";
  statsDropChart();
  statsShowTop();
  writeRoute("stats");
  if(statsList){ paintStatsList(); return; }
  $("#stats-msg").hidden = false;
  $("#stats-msg").textContent = "読み込み中…";
  try { statsList = await api("/api/stats"); }
  catch(e){ $("#stats-msg").textContent = `読み込めませんでした (${e.message})`; return; }
  $("#stats-msg").hidden = true;
  if(!statsId) paintStatsList();
}

function statsRowHtml(r){
  const p = r.point;
  const name = `<td class="name pin0${r.depth ? " child" : ""}"><span class="stats-nm">${r.label}</span></td>`;
  if(!p) return `<tr class="stats-row" data-id="${r.id}">${name}<td class="sub l" colspan="5">まだ値がありません</td></tr>`;
  return `<tr class="stats-row" data-id="${r.id}">${name}
    <td class="num">${fmt(p.value, r.digits)}${statsUnit(r.unit)}</td>
    <td class="l stats-per">${statsPeriod(r.freq, p.period)}${statsBadge(p.badge)}</td>
    <td>${statsChg(p.change, r.digits)}</td>
    <td>${statsChg(p.yoy, r.digits)}</td>
    <td class="sub">${statsMd(p.published)}</td></tr>`;
}

function statsNewsHtml(n){
  if(n.kind === "scheduled"){
    const t = n.at.slice(11, 16);
    return `<li class="stats-ni stats-sched" data-id="${n.series_id}"><span class="stats-nd">予定 ${statsMd(n.date)}${t && t !== "23:59" ? " " + t : ""}</span>
      <b>${n.label}</b> ${statsPeriod(n.freq, n.period)}分 ${statsBadge(n.release)}</li>`;
  }
  const p = n.point;
  const revs = n.revisions.map(r => {
    const head = r.since ? `${r.since}からの改定` : `改定 ${statsPeriod(n.freq, r.period)}`;
    const diff = r.before == null || r.after == null ? "" : `（${statsChg({value: r.after - r.before, unit: "", published: false}, n.digits)}）`;
    return `<span class="stats-rv">${head}: ${r.label ? r.label + " " : ""}${fmt(r.before, n.digits)}→${fmt(r.after, n.digits)}${diff}</span>`;
  }).join("");
  return `<li class="stats-ni" data-id="${n.series_id}"><span class="stats-nd">${statsMd(n.date)}</span>
    <b>${n.label}</b> ${statsPeriod(n.freq, n.period)}${statsBadge(n.release)}
    <span class="stats-nv">${fmt(p.value, n.digits)}${statsUnit(n.unit)}</span>
    <div class="stats-nl"><span><span class="sub">${STATS_CHG[n.freq]}</span> ${statsChg(p.change, n.digits)}</span>
    <span><span class="sub">前年比</span> ${statsChg(p.yoy, n.digits)}</span></div>
    ${revs ? `<div class="stats-revs">${revs}</div>` : ""}</li>`;
}

function paintStatsList(){
  const d = statsList;
  $("#stats-news").innerHTML = d.news.length
    ? `<h3 class="stats-h">新着</h3><ul class="stats-feed">${d.news.map(statsNewsHtml).join("")}</ul>` : "";
  let h = `<thead><tr><th class="l pin0">系列</th><th>最新値</th><th class="l">対象</th><th>前回比</th><th>前年比</th><th>公表</th></tr></thead><tbody>`;
  let group = null;
  for(const r of d.rows){
    if(r.group !== group){
      group = r.group;
      h += `<tr class="stats-gh"><td class="pin0" colspan="6">${group}</td></tr>`;
    }
    h += statsRowHtml(r);
  }
  const tbl = $("#stats-tbl");
  tbl.innerHTML = h + "</tbody>";
  pinCols(tbl, 1);
  $("#stats-note").textContent = STATS_NOTE;
}

async function openStat(id){
  statsId = id;
  showTab("stats");
  writeRoute("stats", id);
  statsShowPage();
  statsDropChart();
  if(statsAc) statsAc.abort();
  statsAc = new AbortController();
  const body = $("#stats-body");
  body.innerHTML = `<p class="sub">読み込み中…</p>`;
  let p;
  try { p = await api(`/api/stats/${encodeURIComponent(id)}`, {signal: statsAc.signal}); }
  catch(e){
    if(e.name === "AbortError") return;
    body.innerHTML = `<p class="sub">${e.message === "404" ? "その統計はありません。" : `読み込めませんでした (${e.message})`}</p>`;
    return;
  }
  if(statsId !== id) return;
  statsPageData = p;
  paintStatsPage(p);
}

function statsKpi(label, value, extra){
  return `<div class="stats-kpi"><div class="sub">${label}</div><div class="stats-kv">${value}</div>${extra || ""}</div>`;
}

function statsHeadHtml(p){
  const l = p.latest;
  const meta = [
    `<span>${p.group}</span>`,
    `<span>出所 ${p.source}</span>`,
    l ? `<span>公表 ${statsYmd(l.published)}</span>` : "",
    p.next ? `<span>次回 ${statsYmd(p.next.at)} ${p.next.at.slice(11, 16)}（${statsPeriod(p.freq, p.next.period)}分 ${p.next.release}）</span>` : "",
  ].join("");
  let kpis = "";
  if(l){
    kpis += statsKpi(`${statsPeriod(p.freq, l.period)} ${statsBadge(l.badge)}`,
      `<span class="stats-big">${fmt(l.value, p.digits)}</span>${statsUnit(p.unit)}`);
    kpis += statsKpi(STATS_CHG[p.freq], statsChg(l.change, p.digits));
    kpis += statsKpi("前年比", statsChg(l.yoy, p.digits));
    for(const part of p.parts){
      if(!part.point) continue;
      kpis += `<button type="button" class="stats-kpi stats-part" data-id="${part.id}"><div class="sub">${part.label}</div>
        <div class="stats-kv">${fmt(part.point.value, p.digits)}</div>
        <div class="stats-kr"><span class="sub">前年比</span> ${statsChg(part.point.yoy, p.digits)}</div></button>`;
    }
  }
  return `<h2 class="stats-title">${p.label}</h2>${p.name !== p.label ? `<div class="stats-sub">${p.name}</div>` : ""}
    <div class="stats-meta">${meta}</div>
    ${l ? `<div class="stats-kpis">${kpis}</div>` : `<p class="sub">まだ値がありません。</p>`}`;
}

function statsChartHtml(p){
  if(!p.chart[0].points.length) return "";
  const ranges = STATS_RANGES[p.freq].map(([label, y]) =>
    `<button type="button" class="ftab${statsRange[p.freq] === y ? " on" : ""}" data-years="${y}">${label}</button>`).join("");
  const keys = p.chart.length > 1
    ? `<span class="stats-keys">${p.chart.slice(1).map((c, i) => `<span><i class="stats-key k${i}"></i>${c.label}</span>`).join("")}`
      + (p.chart[0].provisional.length ? `<span><i class="stats-key kp"></i>速報</span>` : "") + `</span>` : "";
  return `<div class="stats-sec"><h3>推移</h3>${keys}<div class="fin-tabs stats-range" id="stats-range">${ranges}</div></div>
    <div class="stats-legend" id="stats-legend"></div><div id="stats-chart"></div>`;
}

function statsBreakdownHtml(p, b){
  const max = Math.max(...b.rows.map(r => r.point.value), 0) || 1;
  const rows = b.rows.map(r => `<tr class="stats-row" data-id="${r.id}"><td class="l">${r.label}</td>
    <td class="num">${fmt(r.point.value, p.digits)}</td>
    <td class="l stats-barcell"><div class="stats-bar" style="width:${Math.max(0.5, r.point.value / max * 100).toFixed(1)}%"></div></td>
    <td>${statsChg(r.point.yoy, p.digits)}</td></tr>`).join("");
  return `<div class="stats-sec"><h3>${b.title}</h3><span class="sub">${statsPeriod(p.freq, b.period)} ${b.badge || ""}・${p.unit}・前年比</span></div>
    <div class="tbl-wrap"><table class="sheet stats-bars"><tbody>${rows}</tbody></table></div>`;
}

function statsRevisionsHtml(p){
  if(!p.revisions.length) return "";
  const rel = r => `${fmt(r.value, p.digits)} <span class="stat-u">${r.label} ${statsMd(r.published)}</span>`;
  const rows = p.revisions.map(r => `<tr><td class="l">${statsPeriod(p.freq, r.period)}</td>
    <td>${rel(r.first)}</td><td>${rel(r.latest)}</td>
    <td>${r.diff == null ? `<span class="sub">—</span>` : statsChg({value: r.diff, unit: "", published: false}, p.digits)}</td>
    <td>${r.count}</td></tr>`).join("");
  return `<div class="stats-sec"><h3>改定の履歴（初回→いま）</h3><span class="sub">${p.unit}</span></div>
    <div class="tbl-wrap"><table class="sheet stats-tbl2"><thead><tr><th class="l">対象</th><th>初回</th><th>いま</th><th>差</th><th>改定回数</th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}

function statsRecentHtml(p){
  if(!p.recent.length) return "";
  const rows = p.recent.map(r => `<tr><td class="l">${statsPeriod(p.freq, r.period)}</td>
    <td class="num">${fmt(r.value, p.digits)}</td>
    <td>${r.first ? `<span class="stat-u">${r.first.label}</span> ${fmt(r.first.value, p.digits)}` : ""}</td>
    <td>${statsChg(r.change, p.digits)}</td><td>${statsChg(r.yoy, p.digits)}</td>
    <td class="l">${statsBadge(r.badge)}</td><td class="sub">${statsMd(r.published)}</td></tr>`).join("");
  return `<div class="stats-sec"><h3>直近の値</h3><span class="sub">${p.unit}</span></div>
    <div class="tbl-wrap"><table class="sheet stats-tbl2"><thead><tr><th class="l">対象</th><th>値</th><th>初回</th>
    <th>${STATS_CHG[p.freq]}</th><th>前年比</th><th class="l">版</th><th>公表</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}

function paintStatsPage(p){
  const body = $("#stats-body");
  body.innerHTML = statsHeadHtml(p) + statsChartHtml(p)
    + p.breakdowns.map(b => statsBreakdownHtml(p, b)).join("")
    + statsRevisionsHtml(p) + statsRecentHtml(p)
    + `<p class="sub stats-foot">${STATS_NOTE}</p>`;
  body.querySelectorAll("[data-id]").forEach(el => el.onclick = () => openStat(el.dataset.id));
  body.querySelectorAll("#stats-range .ftab").forEach(b => b.onclick = () => {
    statsRange[p.freq] = Number(b.dataset.years);
    body.querySelectorAll("#stats-range .ftab").forEach(x => x.classList.toggle("on", x === b));
    statsSetRange(p);
  });
  window.scrollTo(0, 0);
  statsDrawChart(p);
}

function statsDropChart(){
  if(statsChart){ statsChart.remove(); statsChart = null; }
}

function statsTick(t, type){
  const iso = statsDay(t);
  if(!iso) return "";
  if(type === 0) return `${iso.slice(0, 4)}年`;
  if(type === 1) return `${Number(iso.slice(5, 7))}月`;
  return `${Number(iso.slice(5, 7))}/${Number(iso.slice(8, 10))}`;
}

function statsStack(p){
  const [main, ...parts] = p.chart;
  const pending = new Set(main.provisional);
  const theme = chartTheme();
  const soft = getComputedStyle(document.documentElement);
  const colors = [
    [theme.accent, theme.warn],
    [soft.getPropertyValue("--accent-soft").trim(), soft.getPropertyValue("--warn-soft").trim()],
    [soft.getPropertyValue("--monthly-est").trim(), soft.getPropertyValue("--warn-soft").trim()],
  ];
  const byDay = parts.map(c => new Map(c.points));
  const out = [];
  let below = main.points.map(() => 0);
  parts.forEach((c, k) => {
    below = main.points.map(([day], i) => below[i] + (byDay[k].get(day) ?? 0));
    const [base, pend] = colors[Math.min(k, colors.length - 1)];
    out.push(below.map((v, i) => ({time: main.points[i][0], value: v, color: pending.has(main.points[i][0]) ? pend : base})));
  });
  return out.reverse();
}

function statsLegend(p, day){
  const el = $("#stats-legend");
  if(!el) return;
  const [main, ...parts] = p.chart;
  const i = day ? main.points.findIndex(x => x[0] === day) : main.points.length - 1;
  if(i < 0){ el.innerHTML = ""; return; }
  const [d, v] = main.points[i];
  const rec = p.recent.find(r => r.period === d);
  const badge = rec ? rec.badge : (main.provisional.includes(d) ? "速報" : "");
  const head = `${statsPeriod(p.freq, d)}${statsBadge(badge)}`;
  const partsHtml = parts.map((c, k) => {
    const q = c.points.find(x => x[0] === d);
    return `<span><i class="stats-key k${k}"></i>${c.label} ${q ? fmt(q[1], p.digits) : "–"}</span>`;
  }).join("");
  el.innerHTML = `<span>${head}</span>${partsHtml}<span>${parts.length ? "計 " : ""}<b>${fmt(v, p.digits)}</b>${statsUnit(p.unit)}</span>`;
}

function statsSetRange(p){
  if(!statsChart) return;
  const years = statsRange[p.freq];
  const pts = p.chart[0].points;
  const last = pts[pts.length - 1][0];
  const from = new Date(`${last}T00:00:00Z`);
  from.setUTCMonth(from.getUTCMonth() - Math.round(years * 12) + (p.freq === "daily" ? 0 : 1));
  const start = years ? from.toISOString().slice(0, 10) : "";
  const i0 = Math.max(0, pts.findIndex(x => x[0] >= start));
  const n = pts.length - 1 - i0;
  const pad = Math.max(0.6, n * STATS_EDGE);
  statsChart.timeScale().setVisibleLogicalRange({from: i0 - pad, to: pts.length - 1 + pad});
}

function statsDrawChart(p){
  const el = $("#stats-chart");
  if(!el || !window.LightweightCharts || !p.chart[0].points.length) return;
  const theme = chartTheme();
  statsChart = LightweightCharts.createChart(el, {
    height: 220, autoSize: true,
    layout: {background: {color: "#fff"}, textColor: theme.text, fontSize: 11, attributionLogo: false},
    grid: {vertLines: {visible: false}, horzLines: {color: theme.grid}},
    rightPriceScale: {borderVisible: false},
    timeScale: {borderVisible: false, tickMarkFormatter: statsTick},
    crosshair: {horzLine: {visible: false, labelVisible: false}},
    handleScroll: false, handleScale: false,
    localization: {priceFormatter: v => fmt(v, p.digits), timeFormatter: t => statsPeriod(p.freq, statsDay(t))},
  });
  let lead;
  if(p.chart.length > 1){
    const layers = statsStack(p).map(data => {
      const s = statsChart.addSeries(LightweightCharts.HistogramSeries, {priceLineVisible: false, lastValueVisible: false, base: 0});
      s.setData(data);
      return s;
    });
    lead = layers[0];
  } else {
    lead = statsChart.addSeries(LightweightCharts.LineSeries, {color: theme.accent, lineWidth: 2, priceLineVisible: false,
      lastValueVisible: true, pointMarkersVisible: p.freq !== "daily" && p.chart[0].points.length <= 60});
    lead.setData(p.chart[0].points.map(([time, value]) => ({time, value})));
  }
  statsChart.subscribeCrosshairMove(param => statsLegend(p, param && param.time ? statsDay(param.time) : null));
  el.addEventListener("pointerdown", e => {
    if(e.pointerType !== "touch" || !statsChart) return;
    const time = statsChart.timeScale().coordinateToTime(e.clientX - el.getBoundingClientRect().left);
    if(time == null) return;
    const day = statsDay(time);
    const pt = p.chart[0].points.find(x => x[0] === day);
    if(pt) statsChart.setCrosshairPosition(pt[1], time, lead);
    statsLegend(p, day);
  });
  statsLegend(p, null);
  statsSetRange(p);
}

$("#stats-back").onclick = () => loadStatsList();
$("#stats-tbl").onclick = e => {
  const tr = e.target.closest("tr[data-id]");
  if(tr) openStat(tr.dataset.id);
};
$("#stats-news").onclick = e => {
  const li = e.target.closest("[data-id]");
  if(li) openStat(li.dataset.id);
};

window.loadStatsList = loadStatsList;
window.openStat = openStat;
