let stockCode = "";
let stockSub = "summary";
let stockNewsId = "";
let stockOverview = null;
let stockFilings = null;
let stockFilingsReq = null;
let stockNewsShown = [];
let stockNewsDecksReq = null;
let stockDocKey = "";
let stockAc = null;

const STOCK_NEWS_CATS = [
  ["earnings", "決算"], ["revision", "修正"], ["briefing", "説明資料"], ["monthly", "月次"],
  ["edinet", "有報等"], ["timely", "適時開示"], ["transcript", "書き起こし"], ["other", "その他"],
];
const STOCK_TRANSCRIPT_SOURCES = new Set(["logmi"]);
const stockIsTranscript = f => STOCK_TRANSCRIPT_SOURCES.has(f?.source);
const stockHasDoc = f => !!f && ((f.documents || []).length > 0 || stockIsTranscript(f));
const STOCK_NEWS_CATS_KEY = "stock.newsCats";
let stockNewsCats = new Set(STOCK_NEWS_CATS.map(c => c[0]).filter(c => c !== "other"));
try {
  const saved = JSON.parse(localStorage.getItem(STOCK_NEWS_CATS_KEY) || "null");
  if(Array.isArray(saved)) stockNewsCats = new Set(saved.filter(c => STOCK_NEWS_CATS.some(x => x[0] === c)));
} catch(e) {}
const stockEsc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

function stockSuggest(rs){
  const box = $("#sym-suggest");
  box.innerHTML = "";
  for(const s of rs){
    const d = document.createElement("div");
    d.textContent = `${s.code.slice(0, 4)} ${s.name}`;
    d.onclick = () => stockPick(s);
    box.appendChild(d);
  }
  box.style.display = rs.length ? "block" : "none";
  return rs;
}

function setSymSearch(open){
  $("#sym-pop").hidden = !open;
  $("#sym-btn").setAttribute("aria-expanded", String(open));
  if(open){
    if(typeof setMenu === "function") setMenu(false);
    $("#sym-q").focus();
  } else {
    stockSuggest([]);
  }
}

let stockLastSuggest = [];
async function refreshStockSuggest(){
  const el = $("#sym-q");
  const q = el.value.trim();
  if(!q){ stockSuggest([]); stockLastSuggest = []; return; }
  const rs = await api(`/api/stocks/search?q=${encodeURIComponent(q)}`).catch(() => []);
  if(el.value.trim() !== q) return;
  stockLastSuggest = stockSuggest(rs);
}
$("#sym-btn").addEventListener("click", () => setSymSearch($("#sym-pop").hidden));
$("#sym-q").addEventListener("input", refreshStockSuggest);
$("#sym-q").addEventListener("compositionend", refreshStockSuggest);
$("#sym-q").addEventListener("keydown", e => {
  if(e.isComposing) return;
  if(e.key === "Enter" && stockLastSuggest.length) stockPick(stockLastSuggest[0]);
  if(e.key === "Escape") setSymSearch(false);
});
document.addEventListener("click", e => {
  if(!e.target.closest("#sym-pop") && !e.target.closest("#sym-btn")) setSymSearch(false);
});

function stockPick(s){
  const onStock = $("#tab-stock").style.display !== "none" && stockCode;
  $("#sym-q").value = "";
  stockLastSuggest = [];
  setSymSearch(false);
  $("#sym-q").blur();
  showTab("stock");
  showStock(s.code, onStock ? stockSub : "summary");
}

function stockRoutePath(){
  if(!stockCode) return "";
  if(stockSub === "news" && stockNewsId) return `${stockCode}/news/${stockNewsId}`;
  if(stockSub === "decks" && stockDeckKey) return `${stockCode}/decks/${stockDeckKey}`;
  return `${stockCode}/${stockSub}`;
}

function openStockRoute(path){
  const [code, sub, id] = String(path).split("/");
  showStock(code, sub || "summary", sub === "news" ? (id || "") : "", sub === "decks" ? (id || "") : "");
}

function stockMsg(text){
  const m = $("#st-msg");
  m.textContent = text || "";
  m.hidden = !text;
}

async function showStock(code, sub, newsId = "", deckKey = ""){
  const changed = code !== stockCode || !stockOverview;
  stockCode = code;
  stockSub = sub;
  stockNewsId = newsId;
  if(stockSub === "decks" && !deckKey) stockSub = "news";
  if(changed) resetStockDecks();
  stockDeckKey = stockSub === "decks" ? deckKey : "";
  writeRoute("stock", stockRoutePath());
  if(changed){
    if(stockAc) stockAc.abort();
    stockAc = new AbortController();
    stockOverview = null;
    stockFilings = null;
    stockFilingsReq = null;
    stockNewsDecksReq = null;
    if(typeof resetStockHolders === "function") resetStockHolders();
    if(typeof resetStockFs === "function") resetStockFs();
    if(typeof resetStockSegments === "function") resetStockSegments();
    if(typeof resetStockFacilities === "function") resetStockFacilities();
    if(typeof resetStockModel === "function") resetStockModel();
    stockDocKey = "";
    $("#st-doc").innerHTML = "";
    $("#st-head").hidden = true;
    document.querySelectorAll(".st-sub").forEach(x => x.hidden = true);
    stockMsg("");
    let d;
    try {
      d = await api(`/api/stock/${code}/overview`, {signal: stockAc.signal});
    } catch(e){
      if(e.name === "AbortError") return;
      stockMsg(String(e.message) === "404" ? "銘柄が見つかりません。" : "読み込めませんでした。");
      return;
    }
    stockOverview = d;
    renderStockHead(d);
  }
  renderStockSub();
}

function renderStockHead(d){
  const t = $("#st-title");
  t.innerHTML = "";
  const b = document.createElement("b");
  b.textContent = d.name || d.code;
  const small = document.createElement("small");
  small.textContent = ` ${d.code.slice(0, 4)}` + [d.market, d.sector33].filter(Boolean).map(x => ` / ${x}`).join("");
  t.append(b, small);

  const q = d.quote;
  let h = "";
  if(q){
    const dec = Number.isInteger(q.close) ? 0 : 1;
    h += `<span class="px">${fmt(q.close, dec)}</span>`;
    if(q.change_pct != null){
      const cls = q.change_pct > 0 ? "pos" : q.change_pct < 0 ? "neg" : "";
      const sign = q.change > 0 ? "+" : "";
      h += `<span class="${cls}">${sign}${fmt(q.change, dec)} (${sign}${fmt(q.change_pct * 100, 2)}%)</span>`;
    }
    h += `<span class="sub">${q.date.slice(5).replace("-", "/")} 終値</span>`;
    if(q.market_cap != null) h += `<span>時価総額 ${fmt(q.market_cap / 100)}億円</span>`;
  } else {
    h += `<span class="sub">株価データなし</span>`;
  }
  const ne = d.next_earnings;
  if(ne) h += `<span>次回決算 ${ne.date ? ne.date.slice(5).replace("-", "/") : "未定"}</span>`;
  $("#st-quote").innerHTML = h;
  $("#st-head").hidden = false;
}

document.querySelectorAll("#st-tabs .ftab").forEach(b => b.onclick = () => {
  if(!stockCode) return;
  if(b.dataset.sub === stockSub && !(stockSub === "news" && stockNewsId) && !(stockSub === "decks" && stockDeckKey)) return;
  stockSub = b.dataset.sub;
  stockNewsId = "";
  stockDeckKey = "";
  writeRoute("stock", stockRoutePath());
  renderStockSub();
});

function renderStockSub(){
  if(!stockOverview) return;
  const tab = stockSub === "decks" ? "news" : stockSub;
  document.querySelectorAll("#st-tabs .ftab").forEach(b => b.classList.toggle("on", b.dataset.sub === tab));
  document.querySelectorAll(".st-sub").forEach(x => x.hidden = x.id !== `st-sub-${stockSub}`);
  stockMsg("");
  if(stockSub === "summary") renderStockSummary();
  if(stockSub === "price") showStockPrice();
  if(stockSub === "financials") renderStockFs();
  if(stockSub === "segments") renderStockSegments();
  if(stockSub === "facilities") renderStockFacilities();
  if(stockSub === "news") renderStockNews();
  if(stockSub === "holders") renderStockHoldersTab();
  if(stockSub === "model") renderStockModelTab();
  if(stockSub === "decks") renderStockDecks();
}

function renderStockSummary(){
  const m = stockOverview.metrics || {};
  const val = (v, f) => v == null ? "–" : f(v);
  const items = [
    ["PER（予想）", val(m.per, v => `${fmt(v, 1)}倍`)],
    ["PBR（実績）", val(m.pbr, v => `${fmt(v, 2)}倍`)],
    ["配当利回り（予想）", val(m.dividend_yield, v => `${fmt(v * 100, 2)}%`)],
    ["ROE（実績）", val(m.roe, v => `${fmt(v * 100, 1)}%`)],
    ["自己資本比率", val(m.equity_ratio, v => `${fmt(v * 100, 1)}%`)],
  ];
  $("#st-metrics").innerHTML = items.map(([k, v]) => `<div><div class="k">${k}</div><div class="v">${v}</div></div>`).join("");
  loadStockFin();
}

let stockFinCode = "";
async function loadStockFin(){
  const code = stockCode;
  if(stockFinCode === code) return;
  stockFinCode = code;
  const tbls = ["#st-cum-tbl", "#st-q-tbl", "#st-prog-tbl", "#st-rev-tbl"];
  tbls.forEach(s => { $(s).innerHTML = ""; });
  let d = null;
  try {
    d = await api(`/api/earnings/detail/${code}?history=all`, {signal: stockAc.signal});
  } catch(e){
    if(e.name === "AbortError") return;
    if(code !== stockCode) return;
    if(String(e.message) !== "404"){
      stockFinCode = "";
      tbls.forEach(s => { $(s).innerHTML = `<tr><td class="l sub">読み込めませんでした。</td></tr>`; });
      return;
    }
  }
  if(code !== stockCode) return;
  renderFin($("#st-cum-tbl"), d && d.cumulative, d, FIN_SHOWN.years);
  renderFin($("#st-q-tbl"), d && d.quarterly, d, FIN_SHOWN.quarters);
  renderProg($("#st-prog-tbl"), d && d.progress, d);
  renderRev($("#st-rev-tbl"), d && d.revisions, d && d.disclosed_date);
}

document.querySelectorAll("#st-fin-tabs .ftab").forEach(b => b.onclick = () => {
  document.querySelectorAll("#st-fin-tabs .ftab").forEach(x => x.classList.toggle("on", x === b));
  document.querySelectorAll("[data-stfin-wrap]").forEach(w => {
    w.hidden = w.dataset.stfinWrap !== b.dataset.stfin;
    if(!w.hidden && b.dataset.stfin !== "rev") finBottom(w.firstElementChild);
  });
});

function loadStockFilings(){
  if(stockFilings) return Promise.resolve(stockFilings);
  if(stockFilingsReq) return stockFilingsReq;
  const code = stockCode;
  stockFilingsReq = api(`/api/stock/${code}/filings`, {signal: stockAc.signal}).then(d => {
    if(code === stockCode) stockFilings = d.filings;
    return d.filings;
  }).finally(() => { if(code === stockCode) stockFilingsReq = null; });
  return stockFilingsReq;
}

function loadStockNewsDecks(){
  if(typeof stockDecks !== "undefined" && stockDecks) return Promise.resolve(stockDecks);
  if(stockNewsDecksReq) return stockNewsDecksReq;
  const code = stockCode;
  stockNewsDecksReq = api(`/api/stock/${code}/decks`, {signal: stockAc.signal}).then(d => {
    const rows = d.decks || [];
    if(code === stockCode && typeof stockDecks !== "undefined") stockDecks = rows;
    return rows;
  }).finally(() => { if(code === stockCode) stockNewsDecksReq = null; });
  return stockNewsDecksReq;
}

const stockAt = s => (s || "").slice(2).replace(/-/g, "/");
const stockTitle = f => `${f.title || ""}${(f.documents || [])[0]?.part === "pdf" ? "（PDF から変換）" : ""}`;

function stockNewsAt(s){
  const m = String(s || "").trim().replace("T", " ").match(/^(\d{4}-\d{2}-\d{2})(?: (\d{2}:\d{2}))?/);
  if(!m) return "";
  return m[2] ? `${m[1]} ${m[2]}` : m[1];
}

function stockNewsRows(filings, decks){
  const rows = [];
  const deckNos = new Set((decks || []).map(d => String(d?.document_id || "").slice(-14)).filter(Boolean));
  for(const f of filings || []){
    if(f.disclosure_no && deckNos.has(f.disclosure_no)) continue;
    const open = stockHasDoc(f) ? "news" : f.link ? "link" : "";
    rows.push({
      at: stockNewsAt(f.submitted_at), cat: f.category, kind: f.label, title: stockTitle(f), amend: !!f.is_amendment,
      key: f.key, open, link: open === "link" ? f.link : "",
    });
  }
  for(const d of decks || []){
    if(!d || d.key == null || d.key === "") continue;
    rows.push({
      at: stockNewsAt(d.pubdate), cat: "briefing", kind: "説明資料", title: d.title || "", amend: false,
      key: `d${d.key}`, open: "deck", deckKey: d.key,
    });
  }
  rows.sort((a, b) => (b.at || "").localeCompare(a.at || "") || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
  return rows;
}

function stockNewsCatsHtml(rows){
  const n = {};
  for(const r of rows) n[r.cat] = (n[r.cat] || 0) + 1;
  return STOCK_NEWS_CATS.filter(([cat]) => n[cat]).map(([cat, name]) =>
    `<button type="button" class="ftab${stockNewsCats.has(cat) ? " on" : ""}" data-cat="${cat}" aria-pressed="${stockNewsCats.has(cat)}">${name} ${n[cat]}</button>`
  ).join("");
}

function stockNewsTableHtml(rows){
  return "<thead><tr><th class='l'>日時</th><th class='l'>種類</th><th class='l'>題名</th></tr></thead><tbody>" + rows.map(r => {
    const amend = r.amend ? ' <span class="kind">訂正</span>' : "";
    const data = r.open === "deck" ? ` data-open="deck" data-deck="${stockEsc(r.deckKey)}"`
      : r.open === "link" ? ` data-open="link" data-link="${stockEsc(r.link)}"` : "";
    const out = r.open === "link" && !r.link.startsWith("#") ? ' <span class="sub">↗</span>' : "";
    return `<tr${r.open ? ` class="go" data-id="${stockEsc(r.key)}"${data}` : ""}>
      <td class="l">${stockEsc(stockAt(r.at))}</td>
      <td class="l"><span class="kind">${stockEsc(r.kind)}</span>${amend}</td>
      <td class="l t">${stockEsc(r.title)}${out}</td></tr>`;
  }).join("") + "</tbody>";
}

function showStockNewsTable(table, cats, msg, rows){
  cats.innerHTML = stockNewsCatsHtml(rows);
  const shown = rows.filter(r => stockNewsCats.has(r.cat));
  table.innerHTML = shown.length ? stockNewsTableHtml(shown) : "";
  msg(rows.length && !shown.length ? "選んだ種類のニュースはありません。" : "");
}

function toggleStockNewsCat(e, redraw){
  const b = e.target.closest("button[data-cat]");
  if(!b) return;
  const cat = b.dataset.cat;
  if(stockNewsCats.has(cat)) stockNewsCats.delete(cat);
  else stockNewsCats.add(cat);
  try { localStorage.setItem(STOCK_NEWS_CATS_KEY, JSON.stringify([...stockNewsCats])); } catch(err) {}
  redraw();
}

function openStockNewsLink(link){
  if(link.startsWith("#")) location.hash = link;
  else window.open(link, "_blank", "noopener,noreferrer");
}

async function renderStockNews(){
  const code = stockCode;
  let fs;
  try {
    fs = await loadStockFilings();
  } catch(e){
    if(e.name === "AbortError" || code !== stockCode) return;
    stockMsg("読み込めませんでした。");
    return;
  }
  if(code !== stockCode || stockSub !== "news") return;
  const list = $("#st-news-list"), detail = $("#st-news-detail");
  if(stockNewsId){
    list.hidden = true;
    detail.hidden = false;
    showStockNewsDetail(fs.find(f => f.key === stockNewsId));
    return;
  }
  let decks = [];
  try {
    decks = await loadStockNewsDecks();
  } catch(e){
    if(e.name === "AbortError" || code !== stockCode) return;
    stockMsg("読み込めませんでした。");
    return;
  }
  if(code !== stockCode || stockSub !== "news" || stockNewsId) return;
  detail.hidden = true;
  list.hidden = false;
  stockNewsShown = stockNewsRows(fs, decks);
  if(!stockNewsShown.length){
    $("#st-news").innerHTML = "";
    $("#st-news-cats").innerHTML = "";
    stockMsg("ニュースがありません。");
    return;
  }
  showStockNewsTable($("#st-news"), $("#st-news-cats"), stockMsg, stockNewsShown);
}

$("#st-news-cats").addEventListener("click", e => toggleStockNewsCat(e, () =>
  showStockNewsTable($("#st-news"), $("#st-news-cats"), stockMsg, stockNewsShown)));

function openStockNewsDeck(key, page = 1){
  stockNewsId = "";
  stockSub = "decks";
  stockDeckKey = key;
  if(typeof stockDeckPage !== "undefined") stockDeckPage = Number(page) || 1;
  writeRoute("stock", stockRoutePath(), true);
  renderStockSub();
}

$("#st-news").addEventListener("click", e => {
  const tr = e.target.closest("tr.go");
  if(!tr) return;
  if(tr.dataset.open === "deck"){
    openStockNewsDeck(tr.dataset.deck);
    return;
  }
  if(tr.dataset.open === "link"){
    openStockNewsLink(tr.dataset.link);
    return;
  }
  stockNewsId = tr.dataset.id;
  writeRoute("stock", stockRoutePath(), true);
  renderStockNews();
});

$("#st-back").onclick = e => {
  e.preventDefault();
  stockNewsId = "";
  writeRoute("stock", stockRoutePath());
  renderStockNews();
};

function showStockNewsDetail(f){
  const head = $("#st-news-head");
  $("#st-zoom").style.display = stockIsTranscript(f) ? "none" : "";
  if(!stockHasDoc(f)){
    head.textContent = "書類が見つかりません。";
    $("#st-doc").innerHTML = "";
    $("#st-src").hidden = true;
    stockDocKey = "";
    return;
  }
  head.innerHTML = `<span class="sub">${stockEsc(stockAt(f.submitted_at))}</span> <span class="kind">${stockEsc(f.label)}</span>${f.is_amendment ? ' <span class="kind">訂正</span>' : ""} <b>${stockEsc(stockTitle(f))}</b>`;
  const key = f.key;
  if(key === stockDocKey) return;
  stockDocKey = key;
  showStockFiling(f);
}

const STOCK_ZOOM_KEY = "stock.zoom";
const STOCK_ZOOMS = ["fit", "mid", "actual"];
const STOCK_MID_SCALE = 0.75;
let stockZoom = "fit";
try {
  const z = localStorage.getItem(STOCK_ZOOM_KEY);
  if(STOCK_ZOOMS.includes(z)) stockZoom = z;
} catch(e) {}

function syncStockZoomButtons(){
  document.querySelectorAll("#st-zoom .ftab").forEach(b => b.classList.toggle("on", b.dataset.zoom === stockZoom));
}
syncStockZoomButtons();
document.querySelectorAll("#st-zoom .ftab").forEach(b => b.onclick = () => {
  stockZoom = b.dataset.zoom;
  try { localStorage.setItem(STOCK_ZOOM_KEY, stockZoom); } catch(e) {}
  syncStockZoomButtons();
  fitAllStockFrames();
});

function fitAllStockFrames(){
  document.querySelectorAll("#st-doc iframe").forEach(fitStockFrame);
}

function fitStockFrame(frame){
  const page = frame.parentElement;
  try {
    const doc = frame.contentDocument;
    const de = doc.documentElement;
    de.style.overflow = "hidden";
    frame.style.width = "";
    frame.style.transform = "";
    page.style.width = "";
    const avail = page.clientWidth;
    const w = Math.max(de.scrollWidth, doc.body ? doc.body.scrollWidth : 0, avail);
    frame.style.width = w + "px";
    const h = Math.max(de.scrollHeight, doc.body ? doc.body.scrollHeight : 0);
    frame.style.height = h + "px";
    const fit = w > avail ? avail / w : 1;
    const scale = stockZoom === "fit" ? fit : stockZoom === "mid" ? Math.max(fit, STOCK_MID_SCALE) : 1;
    if(scale < 1) frame.style.transform = `scale(${scale})`;
    if(w * scale > avail) page.style.width = Math.ceil(w * scale) + "px";
    page.style.height = Math.ceil(h * scale) + "px";
  } catch(e){
    frame.style.height = "80vh";
    page.style.height = "80vh";
  }
}

function showStockFiling(f){
  mountFilingFrames($("#st-doc"), $("#st-src"), f);
}

function stockTranscriptHead(name){
  const m = /^(pres|qa)-\d+ ?(.*)$/.exec(name);
  if(!m) return name;
  return m[1] === "qa" ? `質疑応答：${m[2]}` : m[2];
}

function stockTranscriptHtml(d){
  const when = [d.held_on ? `開催日 ${d.held_on}` : "", `公開 ${String(d.published_at || "").slice(0, 16)}`].filter(Boolean).join("・");
  const head = `<p class="sub st-tr-meta">${stockEsc(d.company_name || "")}${d.subtitle ? ` ${stockEsc(d.subtitle)}` : ""}（${stockEsc(when)}）</p>`;
  return head + (d.sections || []).map(s => `<section class="st-tr"><h3>${stockEsc(stockTranscriptHead(s.name))}</h3>`
    + String(s.text || "").split("\n").filter(Boolean).map(p => `<p>${stockEsc(p)}</p>`).join("") + "</section>").join("");
}

async function mountTranscript(host, src, f){
  host.innerHTML = '<p class="sub">読み込み中…</p>';
  src.innerHTML = `出典: ${stockEsc(f.attribution || "")}（<a href="${stockEsc(f.link || "")}" target="_blank" rel="noopener noreferrer">元の記事 ↗</a>）`;
  src.hidden = false;
  let d;
  try {
    d = await api(`/api/stock/transcripts/${encodeURIComponent(f.doc_id)}`);
  } catch(e){
    if(host.dataset.doc === f.key) host.innerHTML = '<p class="sub">読み込めませんでした。</p>';
    return;
  }
  if(host.dataset.doc === f.key) host.innerHTML = stockTranscriptHtml(d);
}

function mountFilingFrames(host, src, f){
  host.dataset.doc = f.key;
  if(stockIsTranscript(f)) return mountTranscript(host, src, f);
  host.innerHTML = "";
  src.textContent = f.attribution ? `出典: ${f.attribution}。PDF から変換した原文（画像は出ません）` : "";
  src.hidden = !f.attribution;
  for(const doc of f.documents){
    const frame = document.createElement("iframe");
    frame.className = "st-frame";
    frame.setAttribute("sandbox", "allow-same-origin");
    frame.setAttribute("referrerpolicy", "no-referrer");
    frame.setAttribute("scrolling", "no");
    frame.title = doc.part === "summary" ? "サマリー" : doc.part === "pdf" ? "PDF から変換" : "添付資料";
    frame.onload = () => {
      fitStockFrame(frame);
      requestAnimationFrame(() => fitStockFrame(frame));
    };
    frame.src = doc.url;
    const page = document.createElement("div");
    page.className = "st-page";
    page.appendChild(frame);
    host.appendChild(page);
  }
}

let stockFitWidth = window.innerWidth;
let stockFitPending = false;
window.addEventListener("resize", () => {
  if(window.innerWidth === stockFitWidth || stockFitPending) return;
  if($("#tab-stock").style.display === "none") return;
  stockFitPending = true;
  requestAnimationFrame(() => {
    stockFitPending = false;
    stockFitWidth = window.innerWidth;
    fitAllStockFrames();
  });
});

const stDoc = $("#st-doc");
let stockDocWidth = stDoc.clientWidth;
let stockDocFitPending = false;
if(typeof ResizeObserver === "function"){
  new ResizeObserver(() => {
    if(stockDocFitPending) return;
    if($("#tab-stock").style.display === "none") return;
    stockDocFitPending = true;
    requestAnimationFrame(() => {
      stockDocFitPending = false;
      const w = stDoc.clientWidth;
      if(w === 0 || w === stockDocWidth) return;
      stockDocWidth = w;
      fitAllStockFrames();
    });
  }).observe(stDoc);
}

if(typeof module !== "undefined" && module.exports){
  module.exports = {stockNewsRows, stockNewsAt, stockRoutePath, renderStockNews, showStock, openStockNewsDeck, mountFilingFrames, stockNewsTableHtml, stockTranscriptHtml};
}
