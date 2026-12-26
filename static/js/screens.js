const ROUTES = JSON.parse(String.raw`[
  {"id":"market","tab":"market","path":""},
  {"id":"earnings","tab":"earnings","path":""},
  {"id":"stock","tab":"stock","path":""},
  {"id":"stock-summary","tab":"stock","path":":code"},
  {"id":"stock-summary","tab":"stock","path":":code/summary"},
  {"id":"stock-price","tab":"stock","path":":code/price"},
  {"id":"stock-financials","tab":"stock","path":":code/financials"},
  {"id":"stock-segments","tab":"stock","path":":code/segments"},
  {"id":"stock-facilities","tab":"stock","path":":code/facilities"},
  {"id":"stock-news","tab":"stock","path":":code/news"},
  {"id":"stock-news-detail","tab":"stock","path":":code/news/:newsId"},
  {"id":"stock-holders","tab":"stock","path":":code/holders"},
  {"id":"stock-model","tab":"stock","path":":code/model"},
  {"id":"stock-deck-detail","tab":"stock","path":":code/decks/:deckKey"},
  {"id":"screener","tab":"screener","path":""},
  {"id":"monthly","tab":"monthly","path":""},
  {"id":"monthly-detail","tab":"monthly","path":":code"},
  {"id":"supply","tab":"supply","path":""},
  {"id":"supply","tab":"supply","path":":id?"},
  {"id":"stats","tab":"stats","path":""},
  {"id":"stats-detail","tab":"stats","path":":id"},
  {"id":"ranking","tab":"ranking","path":""},
  {"id":"ranking-move","tab":"ranking","path":"up_1d"},
  {"id":"ranking-move","tab":"ranking","path":"up_wtd"},
  {"id":"ranking-move","tab":"ranking","path":"up_1w"},
  {"id":"ranking-move","tab":"ranking","path":"up_mtd"},
  {"id":"ranking-move","tab":"ranking","path":"up_1m"},
  {"id":"ranking-move","tab":"ranking","path":"up_ytd"},
  {"id":"ranking-move","tab":"ranking","path":"up_1y"},
  {"id":"ranking-move","tab":"ranking","path":"down_1d"},
  {"id":"ranking-move","tab":"ranking","path":"down_wtd"},
  {"id":"ranking-move","tab":"ranking","path":"down_1w"},
  {"id":"ranking-move","tab":"ranking","path":"down_mtd"},
  {"id":"ranking-move","tab":"ranking","path":"down_1m"},
  {"id":"ranking-move","tab":"ranking","path":"down_ytd"},
  {"id":"ranking-move","tab":"ranking","path":"down_1y"},
  {"id":"ranking-move","tab":"ranking","path":"stop_high"},
  {"id":"ranking-move","tab":"ranking","path":"stop_low"},
  {"id":"ranking-move","tab":"ranking","path":"high_52w"},
  {"id":"ranking-move","tab":"ranking","path":"low_52w"},
  {"id":"ranking-move","tab":"ranking","path":"high_ytd"},
  {"id":"ranking-move","tab":"ranking","path":"low_ytd"},
  {"id":"ranking-perf","tab":"ranking","path":"perf"},
  {"id":"ranking-pts","tab":"ranking","path":"pts"},
  {"id":"holders","tab":"holders","path":""},
  {"id":"holders-detail","tab":"holders","path":":edinet"},
  {"id":"literature","tab":"literature","path":""},
  {"id":"literature-detail","tab":"literature","path":":id"}
]`);

const SCREEN_LABELS = JSON.parse(String.raw`{
  "market":"市況",
  "earnings":"決算速報",
  "stock":"銘柄",
  "stock-summary":"概要",
  "stock-price":"株価",
  "stock-financials":"業績詳細",
  "stock-segments":"事業別",
  "stock-facilities":"設備",
  "stock-news":"ニュース",
  "stock-news-detail":"ニュース詳細",
  "stock-holders":"株主",
  "stock-model":"モデル",
  "stock-deck-detail":"説明資料の中身",
  "screener":"スクリーナー",
  "monthly":"月次",
  "monthly-detail":"月次詳細",
  "supply":"サプライ",
  "stats":"統計",
  "stats-detail":"統計の詳細",
  "ranking":"ランキング",
  "ranking-move":"株価ランキング",
  "ranking-perf":"決算後パフォーマンス",
  "ranking-pts":"PTS",
  "holders":"大量保有報告書",
  "holders-detail":"保有者",
  "literature":"論文",
  "literature-detail":"論文の本文"
}`);

function splitRouteString(raw){
  const s = String(raw || "").replace(/^#/, "").trim();
  const qi = s.indexOf("?");
  const path = qi < 0 ? s : s.slice(0, qi);
  const i = path.indexOf("/");
  return {
    path,
    tab: i < 0 ? path : path.slice(0, i),
    rest: i < 0 ? "" : path.slice(i + 1),
  };
}

if(typeof window !== "undefined") window.splitRouteString = splitRouteString;
if(typeof module !== "undefined" && module.exports) module.exports = {ROUTES, SCREEN_LABELS, splitRouteString};
