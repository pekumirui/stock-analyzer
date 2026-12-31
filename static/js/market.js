const MK_URL = "/api/market/indices";
const MK_RET_SCALE = 1e6;
const MK_PERIODS = [["1か月", 1], ["3か月", 3], ["6か月", 6], ["1年", 12], ["3年", 36], ["5年", 60]];
const MK_PERIOD_DEFAULT = 3;
const MK_PICK = 3;
const MK_TOPIX_KEY = "topix";
const MK_TOPIX_COLOR = "#777";
const MK_SECTOR_COLOR = {
  "その他製品": "#db423f", "その他金融業": "#6f4f07", "ガラス･土石製品": "#1cc1ca", "ゴム製品": "#bead08", "サービス業": "#ed78e0",
  "パルプ・紙": "#17b9fa", "不動産業": "#9b7d03", "保険業": "#7426a2", "倉庫･運輸関連業": "#565a05", "化学": "#016456",
  "医薬品": "#d04189", "卸売業": "#035a8d", "小売業": "#6e8e0b", "建設業": "#84a8fd", "情報･通信業": "#078eaf",
  "機械": "#01606e", "水産・農林業": "#a00434", "海運業": "#71c437", "石油･石炭製品": "#940671", "空運業": "#086820",
  "精密機器": "#fd835f", "繊維製品": "#0b938d", "証券･商品先物取引業": "#b151c4", "輸送用機器": "#fe799e", "金属製品": "#05995c",
  "鉄鋼": "#137eee", "鉱業": "#413ebb", "銀行業": "#00c898", "陸運業": "#e9960e", "電気機器": "#7e66e9",
  "電気･ガス業": "#b893fe", "非鉄金属": "#893b02", "食料品": "#bd6702",
};
const MK_SECTOR_SHORT = {
  "その他製品": "その他製", "その他金融業": "他金融", "ガラス･土石製品": "ガラス", "ゴム製品": "ゴム", "サービス業": "サービス",
  "パルプ・紙": "紙パ", "不動産業": "不動産", "保険業": "保険", "倉庫･運輸関連業": "倉庫", "化学": "化学", "医薬品": "医薬品",
  "卸売業": "卸売", "小売業": "小売", "建設業": "建設", "情報･通信業": "情報通信", "機械": "機械", "水産・農林業": "水産農林",
  "海運業": "海運", "石油･石炭製品": "石油石炭", "空運業": "空運", "精密機器": "精密", "繊維製品": "繊維",
  "証券･商品先物取引業": "証券", "輸送用機器": "輸送機", "金属製品": "金属製品", "鉄鋼": "鉄鋼", "鉱業": "鉱業", "銀行業": "銀行",
  "陸運業": "陸運", "電気機器": "電機", "電気･ガス業": "電力ガス", "非鉄金属": "非鉄", "食料品": "食料品",
};
const MK_GROUPS = [["scale", "Core30", "#d32f2f"], ["scale", "Large70", "#ef6c00"], ["scale", "Mid400", "#c49a00"],
                   ["scale", "Small", "#2e7d32"], ["market", "プライム", "#00838f"], ["market", "スタンダード", "#0077b6"],
                   ["market", "グロース", "#8e24aa"]];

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
  return keys.map(([kind, key, color]) =>
    ({key: `${kind}:${key}`, label: label(kind, key), color, levels: mkLevels(d.series[kind][key])}))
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
  chart.addSeries(LW.LineSeries, {color: MK_TOPIX_COLOR, lineWidth: 2, lineStyle: LW.LineStyle.Dashed,
    lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false})
    .setData(d.dates.map((time, i) => ({time, value: topix[i]})));
  for(const l of lines){
    l.series = chart.addSeries(LW.LineSeries, {color: l.color, lineWidth: 2, visible: false,
      lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false});
    l.series.setData(d.dates.map((time, i) => ({time, value: l.levels[i]})));
  }
  const ch = mkCharts[id] = {id, chart, lines, topix: {key: MK_TOPIX_KEY, label: "TOPIX", color: MK_TOPIX_COLOR, levels: topix},
                             auto, n: d.dates.length, sel: new Set(), manual: false,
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
    mkToggle(ch, b.dataset.key);
    mkButtons(ch);
  };
  if(auto) $("#mk-clear").onclick = () => {
    ch.manual = true;
    [...ch.sel].forEach(k => mkToggle(ch, k));
    mkButtons(ch);
  };
  if(!auto) lines.forEach(l => mkToggle(ch, l.key));
  mkSetPeriod(ch, ch.months);
}

function mkSetPeriod(ch, months){
  ch.months = months;
  ch.span = [mkStart(ch.dates, months), ch.n - 1];
  if(ch.auto && !ch.manual){
    [...ch.sel].forEach(k => mkToggle(ch, k));
    mkAutoPick(mkPerf(ch.lines, ...ch.span)).forEach(k => mkToggle(ch, k));
  }
  ch.chart.timeScale().setVisibleLogicalRange({from: ch.span[0], to: ch.span[1]});
  mkButtons(ch);
}

function mkToggle(ch, key){
  const l = ch.lines.find(x => x.key === key);
  if(!l) return;
  const visible = !ch.sel.delete(key);
  if(visible) ch.sel.add(key);
  l.series.applyOptions({visible});
}

function mkButtons(ch){
  const lines = [ch.topix, ...ch.lines], byKey = new Map(lines.map(l => [l.key, l]));
  const btn = o => {
    const l = byKey.get(o.key), topix = l === ch.topix, on = ch.sel.has(o.key);
    const b = document.createElement(topix ? "div" : "button");
    b.className = topix ? "mk-btn mk-topix" : on ? "mk-btn on" : "mk-btn";
    if(!topix){ b.type = "button"; b.dataset.key = o.key; }
    if(!topix) b.setAttribute("aria-pressed", String(on));
    b.innerHTML = `<i></i><span></span>${pct(o.p * 100)}`;
    if(!topix) b.children[0].style.background = on ? l.color : "var(--border)";
    b.children[1].textContent = l.label;
    return b;
  };
  const buttons = mkPerf(lines, ...ch.span).map(btn);
  if(ch.auto){
    $("#mk-clear").disabled = !ch.sel.size;
    const legend = [ch.topix, ...Array.from(ch.sel, key => byKey.get(key))];
    $("#mk-legend").replaceChildren(...legend.map(l => {
      const item = document.createElement("span");
      item.style.setProperty("--line", l.color);
      item.textContent = l.label;
      return item;
    }));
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
  $("#mk-indices").hidden = $("#mk-groups").hidden = !d.dates.length;
  if(!d.dates.length) return;
  const sectors = Object.keys(d.series.sector33).sort().map(k => ["sector33", k, MK_SECTOR_COLOR[k] || MK_TOPIX_COLOR]);
  mkCreate("sector", d, mkLines(d, sectors, (_, key) => MK_SECTOR_SHORT[key] || key), true);
  mkCreate("group", d, mkLines(d, MK_GROUPS.filter(([kind, key]) => d.series[kind][key]),
    (kind, key) => kind === "market" ? fmtMarket(key).label : key), false);
}

if(typeof module !== "undefined" && module.exports){
  module.exports = {mkLevels, mkFilled, mkMonthsBack, mkStart, mkVisible, mkPerf, mkAutoPick,
                    MK_SECTOR_SHORT, MK_SECTOR_COLOR, MK_GROUPS};
}
