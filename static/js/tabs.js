const TABS = ["market", "earnings", "stock", "screener", "monthly", "supply", "stats", "ranking", "holders", "literature"];
const UI_ROUTE_KEY = "ui.route";
const CODE_RE = /^[0-9][0-9A-Z]{3}[0-9]$/;
const SUPPLY_ID_RE = /^[a-z][a-z0-9_]*$/;
const STATS_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._]*$/;
const EDINET_RE = /^E[0-9]{5}$/;
const LITERATURE_ID_RE = /^[1-9][0-9]{0,8}$/;
const STOCK_SUBS = ["summary", "price", "financials", "segments", "facilities", "news", "holders", "model"];
const NEWS_ID_RE = /^[a-z][0-9A-Za-z-]{1,40}$/;
const DECK_KEY_RE = /^d[0-9a-f]{20}$/;
const RANKING_SUBS = ["up_1d", "up_wtd", "up_1w", "up_mtd", "up_1m", "up_ytd", "up_1y", "down_1d", "down_wtd", "down_1w", "down_mtd", "down_1m", "down_ytd", "down_1y", "stop_high", "stop_low", "high_52w", "low_52w", "high_ytd", "low_ytd", "perf", "pts"];

function stockRouteArg(raw){
  const [code, sub, id] = String(raw || "").split("/");
  if(!CODE_RE.test(code || "")) return "";
  if(sub === "decks") return DECK_KEY_RE.test(id || "") ? `${code}/decks/${id}` : `${code}/news`;
  if(!STOCK_SUBS.includes(sub)) return code;
  if(sub === "news" && NEWS_ID_RE.test(id || "")) return `${code}/news/${id}`;
  return `${code}/${sub}`;
}

function routeArg(tab, raw){
  if(tab === "stock") return stockRouteArg(raw);
  if(tab === "monthly") return CODE_RE.test(raw || "") ? raw : "";
  if(tab === "supply") return SUPPLY_ID_RE.test(raw || "") ? raw : "";
  if(tab === "stats") return STATS_ID_RE.test(raw || "") ? raw : "";
  if(tab === "ranking"){
    const sub = String(raw || "").split("/")[0];
    return RANKING_SUBS.includes(sub) ? sub : "";
  }
  if(tab === "holders") return EDINET_RE.test(raw || "") ? raw : "";
  if(tab === "literature") return LITERATURE_ID_RE.test(raw || "") ? raw : "";
  return "";
}

function parseRoute(raw){
  const {tab, rest} = splitRouteString(raw);
  if(tab === "chart"){
    const code = CODE_RE.test(rest) ? rest : "";
    return {tab: "stock", code: code ? `${code}/price` : ""};
  }
  if(tab === "pts"){
    return {tab: "ranking", code: "pts"};
  }
  if(!TABS.includes(tab)) return {tab: "market", code: ""};
  return {tab, code: routeArg(tab, rest)};
}

function currentRoute(){
  if(location.hash && location.hash.length > 1) return parseRoute(location.hash);
  try { return parseRoute(localStorage.getItem(UI_ROUTE_KEY) || ""); }
  catch(e){ return {tab: "market", code: ""}; }
}

function routeScreenKey(tab, code){
  return `${tab}/${String(code || "").split("/")[0]}`;
}

function writeRoute(tab, code, push){
  if(tab === "pts"){ tab = "ranking"; code = "pts"; }
  if(!TABS.includes(tab)) tab = "market";
  const useCode = routeArg(tab, code);
  if(push === undefined && location.hash.length > 1){
    const prev = parseRoute(location.hash);
    push = routeScreenKey(prev.tab, prev.code) !== routeScreenKey(tab, useCode);
  }
  const path = useCode ? `${tab}/${useCode}` : tab;
  const hash = `#${path}`;
  const next = location.pathname + location.search + hash;
  const cur = location.pathname + location.search + location.hash;
  if(cur !== next){
    if(push){
      history.replaceState({y: window.scrollY}, "");
      history.pushState(null, "", next);
    }
    else history.replaceState(null, "", next);
  }
  try { localStorage.setItem(UI_ROUTE_KEY, path); } catch(e) {}
}

function showTab(tab){
  if(!TABS.includes(tab)) return;
  const b = document.querySelector(`#app-nav button[data-tab="${tab}"]`);
  document.querySelectorAll("#app-nav button").forEach(x => x.classList.toggle("active", x === b));
  $("#cur-tab").textContent = b ? b.textContent : "銘柄";
  TABS.forEach(t => $("#tab-" + t).style.display = t === tab ? "" : "none");
}

function selectTab(tab){
  showTab(tab);
  if(tab === "ranking"){
    showRankingSub("");
    return;
  }
  writeRoute(tab, tab === "stock" ? stockRoutePath() : "");
  if(tab === "market") loadMarket();
  if(tab === "screener" && !$("#sc-tbl").innerHTML) loadScreener();
  if(tab === "monthly") loadMonthlyList();
  if(tab === "supply"){
    writeRoute("supply", supplySelectedId());
    loadSupply();
  }
  if(tab === "stats") loadStatsList();
  if(tab === "holders") loadHoldersHome();
  if(tab === "literature") loadLiterature();
}

async function restoreRoute(opts){
  const pop = !!(opts && opts.pop);
  const {tab, code} = currentRoute();
  showTab(tab);
  if(tab === "screener"){
    if(!pop || !$("#sc-tbl").innerHTML) loadScreener();
    writeRoute("screener");
    return;
  }
  if(tab === "ranking"){
    showRankingSub(code || "", {force: !pop});
    return;
  }
  if(tab === "stock"){
    if(code) openStockRoute(code);
    else {
      writeRoute("stock");
      if(!stockCode) stockMsg("右上の「銘柄検索」から銘柄を選んでください。");
    }
    return;
  }
  if(tab === "supply"){
    writeRoute("supply", code);
    loadSupply(code);
    return;
  }
  if(tab === "monthly"){
    await loadMonthlyList();
    if(code) showMonthlyDetail(code);
    else writeRoute("monthly");
    return;
  }
  if(tab === "stats"){
    if(code) await openStat(code);
    else await loadStatsList();
    return;
  }
  if(tab === "holders"){
    if(code) openHolder(code);
    else { writeRoute("holders"); loadHoldersHome(); }
    return;
  }
  if(tab === "literature"){
    if(code) await openLiterature(code);
    else { writeRoute("literature"); await loadLiterature({pop}); }
    return;
  }
  if(tab === "market"){
    writeRoute("market");
    loadMarket();
    return;
  }
  writeRoute("earnings");
}

function setMenu(open){
  $("#app-nav").classList.toggle("open", open);
  $("#menu-btn").setAttribute("aria-expanded", String(open));
}

document.querySelectorAll("#app-nav button").forEach(b => b.onclick = () => { setMenu(false); selectTab(b.dataset.tab); });
$("#menu-btn").onclick = () => {
  const open = !$("#app-nav").classList.contains("open");
  if(open && typeof setSymSearch === "function") setSymSearch(false);
  setMenu(open);
};
document.addEventListener("keydown", e => { if(e.key === "Escape") setMenu(false); });
window.writeRoute = writeRoute;
window.restoreRoute = restoreRoute;
window.parseRoute = parseRoute;

if("scrollRestoration" in history) history.scrollRestoration = "manual";
window.addEventListener("popstate", async ev => {
  const y = ev.state && ev.state.y;
  await restoreRoute({pop: true});
  if(typeof y === "number") requestAnimationFrame(() => window.scrollTo(0, y));
});
