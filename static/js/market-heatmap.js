const MKH_URL = "/api/market/heatmap";
const MKH_FULL = 0.02;
const MKH_LIGHT = 0.15;
const MKH_WHITE_TEXT = 0.6;
const MKH_TREE_MIN_PX = 900;
const MKH_MIN_AREA = 900;
const MKH_MAX_TILES = 40;
const MKH_HEAD = 15;

const mkh = {d: null, rows: [], sectors: [], sel: null, picked: false, all: false, drawn: ""};

function mkhHeat(ret){
  const t = Math.max(-1, Math.min(1, (ret || 0) / MKH_FULL)), a = Math.abs(t);
  const share = Math.round((MKH_LIGHT + (1 - MKH_LIGHT) * a) * 100);
  return {bg: t ? `color-mix(in srgb, var(${t > 0 ? "--up" : "--down"}) ${share}%, var(--row))` : "var(--row)",
          fg: a >= MKH_WHITE_TEXT ? "#fff" : "var(--text)"};
}

function mkhSquarify(items, x, y, w, h){
  const out = [], total = items.reduce((s, i) => s + i.v, 0);
  let rest = total > 0 ? items.filter(i => i.v > 0).map(i => ({...i, a: i.v / total * w * h})) : [];
  while(rest.length){
    const short = Math.min(w, h);
    let row = [], best = Infinity;
    for(const it of rest){
      const cand = [...row, it], s = cand.reduce((p, c) => p + c.a, 0);
      const worst = Math.max(...cand.map(c => Math.max(short * short * c.a / (s * s), s * s / (short * short * c.a))));
      if(worst > best) break;
      row = cand; best = worst;
    }
    rest = rest.slice(row.length);
    const s = row.reduce((p, c) => p + c.a, 0);
    if(w >= h){
      const cw = s / h;
      let cy = y;
      for(const r of row){ const ch = r.a / cw; out.push({...r, x, y: cy, w: cw, h: ch}); cy += ch; }
      x += cw; w -= cw;
    } else {
      const ch = s / w;
      let cx = x;
      for(const r of row){ const cw = r.a / ch; out.push({...r, x: cx, y, w: cw, h: ch}); cx += cw; }
      y += ch; h -= ch;
    }
  }
  return out;
}

function mkhTiles(stocks, area){
  const total = stocks.reduce((s, r) => s + (r.cap || 0), 0);
  const items = [];
  let other = 0;
  for(const r of [...stocks].sort((a, b) => (b.cap || 0) - (a.cap || 0))){
    if(items.length < MKH_MAX_TILES && (r.cap || 0) / total * area >= MKH_MIN_AREA) items.push({r, v: r.cap});
    else other += r.cap || 0;
  }
  if(other > 0) items.push({r: null, v: other});
  return items;
}

function mkhRows(d){
  return d.stocks.map(([code, name, sec, market, ret, turnover, cap]) =>
    ({code, name, sec, market, ret: ret == null ? null : ret / MK_RET_SCALE, turnover, cap}));
}

function mkhSectors(d, rows){
  const cap = {};
  for(const r of rows) cap[r.sec] = (cap[r.sec] || 0) + (r.cap || 0);
  return Object.entries(d.sectors).map(([name, ret]) => ({name, ret: ret / MK_RET_SCALE, cap: cap[name] || 0}))
    .sort((a, b) => b.ret - a.ret);
}

function mkhPct(ret){
  return ret == null ? "–" : `${ret > 0 ? "+" : ""}${fmt(ret * 100, 1)}%`;
}

function mkhDrawTiles(el){
  el.innerHTML = `<div class="mkh-tiles">${mkh.sectors.map(s => {
    const c = mkhHeat(s.ret);
    return `<button type="button" class="mkh-tile${s.name === mkh.sel ? " on" : ""}" data-sec="${s.name}"
      style="background:${c.bg};color:${c.fg}"><b></b>${mkhPct(s.ret)}</button>`;
  }).join("")}</div>`;
  el.querySelectorAll(".mkh-tile b").forEach((b, i) => { b.textContent = MK_SECTOR_SHORT[mkh.sectors[i].name] || mkh.sectors[i].name; });
}

function mkhDrawTree(el){
  el.innerHTML = `<div class="mkh-tree"></div>`;
  const tm = el.firstChild, W = tm.clientWidth, H = tm.clientHeight;
  const bySec = {};
  for(const r of mkh.rows) (bySec[r.sec] ||= []).push(r);
  const boxes = mkhSquarify([...mkh.sectors].sort((a, b) => b.cap - a.cap).map(s => ({...s, v: s.cap})), 0, 0, W, H);
  tm.innerHTML = boxes.map(b => {
    const inner = mkhSquarify(mkhTiles(bySec[b.name] || [], b.w * b.h), 0, 0, b.w, b.h).map(t => {
      const pos = `left:${t.x}px;top:${t.y}px;width:${t.w}px;height:${t.h}px`;
      if(!t.r) return `<div class="mkh-st mkh-other" style="${pos}">${t.w > 34 && t.h > 14 ? "他" : ""}</div>`;
      const c = mkhHeat(t.r.ret), big = t.w > 46 && t.h > 26;
      return `<div class="mkh-st" data-code="${t.r.code}" style="${pos};background:${c.bg};color:${c.fg}">${big
        ? `<span data-n="${Math.max(2, Math.floor(t.w / 11))}"></span><span>${mkhPct(t.r.ret)}</span>` : ""}</div>`;
    }).join("");
    return `<div class="mkh-sec${b.name === mkh.sel ? " on" : ""}" data-sec="${b.name}"
      style="left:${b.x}px;top:${b.y}px;width:${b.w}px;height:${b.h}px"><span class="mkh-sec-h" data-w="${b.w}"></span>${inner}</div>`;
  }).join("");
  const byCode = new Map(mkh.rows.map(r => [r.code, r]));
  tm.querySelectorAll(".mkh-st[data-code]").forEach(n => {
    const r = byCode.get(n.dataset.code);
    n.title = `${r.name} ${mkhPct(r.ret)}`;
    const name = n.querySelector("span[data-n]");
    if(name) name.textContent = r.name.slice(0, +name.dataset.n);
  });
  const secs = new Map(mkh.sectors.map(s => [s.name, s]));
  tm.querySelectorAll(".mkh-sec").forEach(n => {
    const s = secs.get(n.dataset.sec), w = +n.firstChild.dataset.w;
    n.firstChild.textContent = w > 40 ? `${MK_SECTOR_SHORT[s.name] || s.name}${w > 90 ? ` ${mkhPct(s.ret)}` : ""}` : "";
  });
}

function mkhDraw(){
  const el = $("#mkh-map"), tree = innerWidth >= MKH_TREE_MIN_PX, key = `${tree}:${el.clientWidth}:${mkh.sel}`;
  if(!mkh.d || !el.clientWidth || key === mkh.drawn) return;
  mkh.drawn = key;
  if(tree) mkhDrawTree(el);
  else mkhDrawTiles(el);
}

function mkhTable(){
  const rows = mkh.rows.filter(r => r.sec === mkh.sel)
    .sort((a, b) => (b.ret ?? -Infinity) - (a.ret ?? -Infinity));
  const cut = !mkh.all && rows.length > MKH_HEAD * 2;
  const show = cut ? [...rows.slice(0, MKH_HEAD), null, ...rows.slice(-MKH_HEAD)] : rows;
  const oku = mn => mn == null ? "–" : fmt(mn / 100, mn < 1000 ? 1 : 0);
  $("#mkh-sec-h").textContent = `${MK_SECTOR_SHORT[mkh.sel] || mkh.sel || ""}の銘柄`;
  $("#mkh-tbl").innerHTML = "<thead><tr><th class='l pin0'>コード</th><th class='l name pin1'>銘柄名</th><th class='l'>市場</th>"
    + "<th>騰落率</th><th>売買代金<br>億円</th><th>時価総額<br>億円</th></tr></thead><tbody>"
    + show.map(r => {
      if(!r) return `<tr><td colspan="6" class="mkh-more"><button type="button" class="clicky" data-all="1">…（${rows.length - MKH_HEAD * 2} 銘柄）…</button></td></tr>`;
      const m = fmtMarket(r.market);
      return `<tr><td class="l pin0">${r.code.slice(0, 4)}</td>`
        + `<td class="l name pin1"><span class="clicky" data-code="${r.code}"></span></td>`
        + `<td class="l ${m.cls}">${m.label}</td><td class="num">${pct(r.ret == null ? null : r.ret * 100)}</td>`
        + `<td class="num">${oku(r.turnover)}</td><td class="num">${oku(r.cap)}</td></tr>`;
    }).join("") + "</tbody>";
  const byCode = new Map(rows.map(r => [r.code, r]));
  $("#mkh-tbl").querySelectorAll("span[data-code]").forEach(n => {
    const name = byCode.get(n.dataset.code).name;
    n.textContent = shortName(name);
    n.title = name;
  });
  pinCols($("#mkh-tbl"), 2);
}

function mkhSelect(sec){
  mkh.sel = sec;
  mkh.all = false;
  mkhDraw();
  mkhTable();
}

async function loadMarketHeatmap(){
  let d;
  try { d = await chartGet(MKH_URL); }
  catch(e){ return; }
  $("#mkh").hidden = !d.date;
  if(d === mkh.d || !d.date){ mkhDraw(); return; }
  mkh.d = d;
  mkh.drawn = "";
  mkh.rows = mkhRows(d);
  mkh.sectors = mkhSectors(d, mkh.rows);
  $("#mkh-h").textContent = `業種の騰落率 ${+d.date.slice(5, 7)}/${+d.date.slice(8, 10)}`;
  if(!mkh.picked || !(mkh.sel in d.sectors)) mkh.sel = mkh.sectors[0].name;
  mkhSelect(mkh.sel);
}

function mkhInit(){
  $("#mkh-map").onclick = e => {
    const n = e.target.closest("[data-sec]");
    if(!n) return;
    mkh.picked = true;
    mkhSelect(n.dataset.sec);
  };
  $("#mkh-tbl").onclick = e => {
    const n = e.target.closest("[data-code], [data-all]");
    if(!n) return;
    if(n.dataset.all){ mkh.all = true; mkhTable(); }
    else gotoChart(n.dataset.code);
  };
  addEventListener("resize", mkhDraw);
}

if(typeof module !== "undefined" && module.exports){
  module.exports = {mkhHeat, mkhSquarify, mkhTiles, mkhRows, mkhSectors};
} else mkhInit();
