const MKB_URL = "/api/market/breadth";
const MKB_MARKETS = ["プライム", "スタンダード", "グロース"];
const MKB_SHORT = 10;
const MKB_HOT = 120, MKB_HOT_FULL = 180;
const MKB_COLD = 80, MKB_COLD_FULL = 40;

const mkb = {d: null, mkt: MKB_MARKETS[0], open: false};

function mkbShade(v){
  if(v == null || (v > MKB_COLD && v < MKB_HOT)) return "";
  const hot = v >= MKB_HOT;
  const t = Math.min(1, hot ? (v - MKB_HOT) / (MKB_HOT_FULL - MKB_HOT) : (MKB_COLD - v) / (MKB_COLD - MKB_COLD_FULL));
  return `background:color-mix(in srgb, var(${hot ? "--up" : "--accent"}) ${Math.round(10 + 35 * t)}%, var(--panel))`;
}

function mkbDay(iso){
  const wd = "日月火水木金土"[new Date(`${iso}T00:00:00Z`).getUTCDay()];
  return `${iso.slice(5, 7)}/${iso.slice(8, 10)}（${wd}）`;
}

function mkbRows(d, mkt, open){
  return (d.markets[mkt] || []).slice(0, open ? undefined : MKB_SHORT);
}

const mkbSign = v => v > 0 ? "pos" : v < 0 ? "neg" : "";
const mkbSigned = (v, digits) => v == null ? "–" : `${v > 0 ? "+" : ""}${fmt(v, digits)}`;

function mkbClose(name, close, chg){
  if(close == null) return "";
  const p = chg == null ? null : chg / (close - chg) * 100;
  return `<span>${name} <b>${close.toFixed(2)}</b> <span class="${mkbSign(p)}">${mkbSigned(p, 2)}${p == null ? "" : "%"}</span></span>`;
}

function mkbTop(r){
  if(!r || r.topix == null) return "";
  return `<span>${mkbDay(r.date)}終値</span>${mkbClose("TOPIX", r.topix, r.topix_chg)}${mkbClose("配当込", r.topix_tr, r.topix_tr_chg)}`;
}

function mkbHead(days){
  return `<thead><tr><th class="l pin0" rowspan="2">日付</th><th class="grp" rowspan="2">値上がり</th><th rowspan="2">値下がり</th>`
    + `<th class="grp mkb-span" colspan="${days.length}">騰落レシオ</th>`
    + `<th class="grp" rowspan="2">新高値</th><th rowspan="2">新安値</th>`
    + `<th class="grp" rowspan="2">TOPIX</th><th rowspan="2">前日比</th>`
    + `<th class="grp" rowspan="2">出来高<br>百万株</th><th rowspan="2">売買代金<br>億円</th></tr>`
    + `<tr>${days.map((n, i) => `<th${i ? "" : ' class="grp"'}>${n}日</th>`).join("")}</tr></thead>`;
}

function mkbRow(r){
  return `<tr><td class="l pin0">${mkbDay(r.date)}</td>`
    + `<td class="num grp pos">${fmt(r.up)}</td><td class="num neg">${fmt(r.down)}</td>`
    + r.ratios.map((v, i) => {
      const bg = mkbShade(v);
      return `<td class="num${i ? "" : " grp"}"${bg ? ` style="${bg}"` : ""}>${fmt(v, 2)}</td>`;
    }).join("")
    + `<td class="num grp">${r.new_high ?? ""}</td><td class="num">${r.new_low ?? ""}</td>`
    + `<td class="num grp">${r.topix == null ? "–" : r.topix.toFixed(2)}</td>`
    + `<td class="num ${mkbSign(r.topix_chg)}">${mkbSigned(r.topix_chg, 2)}</td>`
    + `<td class="num grp sub">${fmt(r.volume)}</td><td class="num sub">${fmt(r.turnover)}</td></tr>`;
}

function mkbDraw(){
  const all = mkb.d.markets[mkb.mkt] || [];
  $("#mkb-tbl").innerHTML = mkbHead(mkb.d.days) + `<tbody>${mkbRows(mkb.d, mkb.mkt, mkb.open).map(mkbRow).join("")}</tbody>`;
  $("#mkb-more").hidden = all.length <= MKB_SHORT;
  $("#mkb-more").textContent = mkb.open ? "閉じる" : `もっと見る（${all.length} 営業日）`;
}

async function loadMarketBreadth(){
  let d;
  try { d = await chartGet(MKB_URL); }
  catch(e){ return; }
  if(d === mkb.d) return;
  mkb.d = d;
  const latest = MKB_MARKETS.map(m => (d.markets[m] || [])[0]).find(Boolean);
  $("#mk-top").innerHTML = mkbTop(latest);
  $("#mk-top").hidden = !$("#mk-top").innerHTML;
  $("#mkb").hidden = !latest;
  if(latest) mkbDraw();
}

function mkbInit(){
  $("#mkb-mkt").innerHTML = MKB_MARKETS.map(m =>
    `<button type="button" class="ftab${m === mkb.mkt ? " on" : ""}" data-mkt="${m}">${m}</button>`).join("");
  $("#mkb-mkt").onclick = e => {
    const b = e.target.closest("button[data-mkt]");
    if(!b || !mkb.d) return;
    document.querySelectorAll("#mkb-mkt .ftab").forEach(x => x.classList.toggle("on", x === b));
    mkb.mkt = b.dataset.mkt;
    mkbDraw();
  };
  $("#mkb-more").onclick = () => {
    mkb.open = !mkb.open;
    mkbDraw();
  };
}

if(typeof module !== "undefined" && module.exports){
  module.exports = {mkbShade, mkbDay, mkbRows, mkbTop};
} else mkbInit();
