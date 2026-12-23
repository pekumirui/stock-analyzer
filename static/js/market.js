const MK_URL = "/api/market/indices";
const MK_RET_SCALE = 1e6;
const MK_PERIODS = [["1か月", 1], ["3か月", 3], ["6か月", 6], ["1年", 12], ["3年", 36], ["5年", 60]];
const MK_PERIOD_DEFAULT = 3;
const MK_PICK = 3;
const MK_PAL = ["#d32f2f", "#ef6c00", "#c49a00", "#2e7d32", "#00838f", "#0077b6", "#3949ab", "#8e24aa", "#c2185b", "#6d4c41", "#455a64", "#222"];
const MK_TOPIX_COLOR = "#777";
const MK_TOPIX_TR_COLOR = "#333";
const MK_SECTOR_SHORT = {
  "その他製品": "その他製", "その他金融業": "他金融", "ガラス･土石製品": "ガラス", "ゴム製品": "ゴム", "サービス業": "サービス",
  "パルプ・紙": "紙パ", "不動産業": "不動産", "保険業": "保険", "倉庫･運輸関連業": "倉庫", "化学": "化学", "医薬品": "医薬品",
  "卸売業": "卸売", "小売業": "小売", "建設業": "建設", "情報･通信業": "情報通信", "機械": "機械", "水産・農林業": "水産農林",
  "海運業": "海運", "石油･石炭製品": "石油石炭", "空運業": "空運", "精密機器": "精密", "繊維製品": "繊維",
  "証券･商品先物取引業": "証券", "輸送用機器": "輸送機", "金属製品": "金属製品", "鉄鋼": "鉄鋼", "鉱業": "鉱業", "銀行業": "銀行",
  "陸運業": "陸運", "電気機器": "電機", "電気･ガス業": "電力ガス", "非鉄金属": "非鉄", "食料品": "食料品",
};
const MK_GROUPS = [["scale", "Core30"], ["scale", "Large70"], ["scale", "Mid400"], ["scale", "Small"],
                   ["market", "プライム"], ["market", "スタンダード"], ["market", "グロース"]];

const mkCharts = {};
let mkShown = null;

function mkLevels(rets){
  let v = 100;
  return rets.map(r => (v *= 1 + (r || 0) / MK_RET_SCALE));
}

function mkFilled(values){
  const first = values.find(v => v != null);
  let last = first;
  return values.map(v => (last = v == null ? last : v));
}

function mkPoints(dates, values){
  return dates.map((time, i) => values[i] == null ? {time} : {time, value: values[i]});
}

function mkMonthsBack(iso, months){
  const n = +iso.slice(0, 4) * 12 + (+iso.slice(5, 7) - 1) - months;
  const y = Math.floor(n / 12), m = n % 12 + 1;
  const dim = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return `${y}-${String(m).padStart(2, "0")}-${String(Math.min(+iso.slice(8, 10), dim)).padStart(2, "0")}`;
}

function mkStart(dates, months){
  return Math.min(dates.length - 1, lowerBound(dates, mkMonthsBack(dates[dates.length - 1], months)));
}

function mkVisible(range, n){
  return [Math.max(0, Math.floor(range.from)), Math.min(n - 1, Math.ceil(range.to))];
}

function mkPerf(lines, i0, i1){
  return lines.map(l => ({key: l.key, p: l.levels[i1] / l.levels[i0] - 1})).sort((a, b) => b.p - a.p);
}

function mkAutoPick(perf){
  return [...perf.slice(0, MK_PICK), ...perf.slice(MK_PICK).slice(-MK_PICK)].map(o => o.key);
}

function mkLines(d, keys, label){
  return keys.map(([kind, key]) => ({key: `${kind}:${key}`, label: label(kind, key), levels: mkLevels(d.series[kind][key])}))
    .filter(l => l.levels.length === d.dates.length);
}

function mkCreate(id, d, lines, auto){
  const LW = LightweightCharts, th = chartTheme(), el = $(`#mk-${id}-chart`);
  el.innerHTML = "";
  const chart = LW.createChart(el, {
    autoSize: true,
    layout: {background: {color: "#fff"}, textColor: th.text, fontSize: 11, attributionLogo: false},
    localization: {locale: "ja-JP", dateFormat: "yyyy/MM/dd"},
    grid: {vertLines: {visible: false}, horzLines: {color: th.grid}},
    rightPriceScale: {mode: LW.PriceScaleMode.IndexedTo100, borderVisible: false},
    timeScale: {borderVisible: false, rightOffset: 0, minBarSpacing: 0.05, fixLeftEdge: true, fixRightEdge: true,
                lockVisibleTimeRangeOnResize: true},
    crosshair: {mode: LW.CrosshairMode.Normal},
    handleScroll: {vertTouchDrag: false},
  });
  const topix = mkFilled(d.topix);
  chart.addSeries(LW.LineSeries, {color: MK_TOPIX_COLOR, lineWidth: 2, lineStyle: LW.LineStyle.Dashed, title: "TOPIX",
    priceLineVisible: false, crosshairMarkerVisible: false})
    .setData(d.dates.map((time, i) => ({time, value: topix[i]})));
  chart.addSeries(LW.LineSeries, {color: MK_TOPIX_TR_COLOR, lineWidth: 2, lineStyle: LW.LineStyle.Dotted, title: "TOPIX配当込",
    priceLineVisible: false, crosshairMarkerVisible: false})
    .setData(mkPoints(d.dates, d.topix_tr));
  for(const l of lines){
    l.series = chart.addSeries(LW.LineSeries, {lineWidth: 2, title: l.label, visible: false,
      priceLineVisible: false, crosshairMarkerVisible: false});
    l.series.setData(d.dates.map((time, i) => ({time, value: l.levels[i]})));
  }
  const ch = mkCharts[id] = {id, chart, lines, auto, n: d.dates.length, sel: new Map(), manual: false,
                             months: MK_PERIOD_DEFAULT, dates: d.dates, span: [0, d.dates.length - 1]};
  chart.timeScale().subscribeVisibleLogicalRangeChange(r => {
    if(!r) return;
    const span = mkVisible(r, ch.n);
    if(span[0] === ch.span[0] && span[1] === ch.span[1]) return;
    ch.span = span;
    mkButtons(ch);
  });
  $(`#mk-${id}-range`).innerHTML = MK_PERIODS.map(([label, m]) =>
    `<button type="button" class="ftab${m === ch.months ? " on" : ""}" data-months="${m}">${label}</button>`).join("");
  $(`#mk-${id}-range`).onclick = e => {
    const b = e.target.closest("button[data-months]");
    if(!b) return;
    document.querySelectorAll(`#mk-${id}-range .ftab`).forEach(x => x.classList.toggle("on", x === b));
    mkSetPeriod(ch, +b.dataset.months);
  };
  $(`#mk-${id}-btns`).onclick = e => {
    const b = e.target.closest("button");
    if(!b) return;
    ch.manual = true;
    if(b.dataset.clear) [...ch.sel.keys()].forEach(k => mkToggle(ch, k));
    else mkToggle(ch, b.dataset.key);
    mkButtons(ch);
  };
  if(!auto) lines.forEach(l => mkToggle(ch, l.key));
  mkSetPeriod(ch, ch.months);
}

function mkSetPeriod(ch, months){
  ch.months = months;
  ch.span = [mkStart(ch.dates, months), ch.n - 1];
  if(ch.auto && !ch.manual){
    [...ch.sel.keys()].forEach(k => mkToggle(ch, k));
    mkAutoPick(mkPerf(ch.lines, ...ch.span)).forEach(k => mkToggle(ch, k));
  }
  ch.chart.timeScale().setVisibleLogicalRange({from: ch.span[0], to: ch.span[1]});
  mkButtons(ch);
}

function mkToggle(ch, key){
  const l = ch.lines.find(x => x.key === key);
  if(!l) return;
  if(ch.sel.has(key)){
    ch.sel.delete(key);
    l.series.applyOptions({visible: false});
    return;
  }
  const used = new Set(ch.sel.values());
  const color = MK_PAL.find(c => !used.has(c)) || MK_TOPIX_COLOR;
  ch.sel.set(key, color);
  l.series.applyOptions({visible: true, color});
}

function mkButtons(ch){
  const byKey = new Map(ch.lines.map(l => [l.key, l]));
  const btn = o => {
    const c = ch.sel.get(o.key), b = document.createElement("button");
    b.type = "button";
    b.className = c ? "mk-btn on" : "mk-btn";
    b.dataset.key = o.key;
    if(c) b.style.borderColor = c;
    b.innerHTML = `<i></i><span></span>${pct(o.p * 100)}`;
    b.children[0].style.background = c || "var(--border)";
    b.children[1].textContent = byKey.get(o.key).label;
    return b;
  };
  const buttons = mkPerf(ch.lines, ...ch.span).map(btn);
  if(ch.auto){
    const clear = document.createElement("button");
    clear.type = "button";
    clear.className = "mk-btn mk-clear";
    clear.dataset.clear = "1";
    clear.textContent = "外す";
    buttons.push(clear);
  }
  $(`#mk-${ch.id}-btns`).replaceChildren(...buttons);
}

async function loadMarket(){
  loadMarketBreadth();
  loadMarketHeatmap();
  let d;
  try { d = await chartGet(MK_URL); }
  catch(e){
    $("#mk-msg").hidden = false;
    $("#mk-msg").textContent = "読み込めませんでした。";
    return;
  }
  if(d === mkShown) return;
  mkShown = d;
  $("#mk-msg").hidden = !!d.dates.length;
  $("#mk-msg").textContent = d.dates.length ? "" : "まだ集計がありません。";
  Object.values(mkCharts).forEach(ch => ch.chart.remove());
  if(!d.dates.length) return;
  const sectors = Object.keys(d.series.sector33).sort().map(k => ["sector33", k]);
  mkCreate("sector", d, mkLines(d, sectors, (_, key) => MK_SECTOR_SHORT[key] || key), true);
  mkCreate("group", d, mkLines(d, MK_GROUPS.filter(([kind, key]) => d.series[kind][key]),
    (kind, key) => kind === "market" ? fmtMarket(key).label : key), false);
}

if(typeof module !== "undefined" && module.exports){
  module.exports = {mkLevels, mkFilled, mkPoints, mkMonthsBack, mkStart, mkVisible, mkPerf, mkAutoPick};
}
