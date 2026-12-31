# 画面設計

- 画面は `static/js/screens.js` の `ROUTES` と `SCREEN_LABELS`、画面遷移は `static/js/*.js` の画面を移る関数の呼び出しとリンクの `href`、画面が呼ぶ API は `static/js/*.js` の `/api/…` の文字列、API の引数は FastAPI の OpenAPI、読み書きする表は `docs/dataflow/entries.json` から拾う
- API の応答の形はルートの `response_model` から [API の応答](screen/gen/api.md) に作る
- 読み書きする表はテストが通った道だけなので下限。読み方は [DATA_FLOW.md](DATA_FLOW.md)

## タブごとのページ

タブの画面、画面が呼ぶ API と表の図、API の引数。API は呼んでいる JS のファイル名の頭（`stock-price.js` なら銘柄）でタブに分ける。

| タブ | 画面 | JS | 呼ぶ API |
|---|---|---|---|
| [市況](screen/gen/market.md) | 市況 | `market-breadth.js`, `market-heatmap.js`, `market.js` | 3 |
| [決算速報](screen/gen/earnings.md) | 決算速報 | `earnings.js` | 7 |
| [銘柄](screen/gen/stock.md) | 銘柄、概要、株価、業績詳細、事業別、設備、ニュース、ニュース詳細、株主、モデル、説明資料の中身 | `stock-deck.js`, `stock-facilities.js`, `stock-financials.js`, `stock-holders.js`, `stock-model-report.js`, `stock-model.js`, `stock-price.js`, `stock-segments.js`, `stock.js` | 23 |
| [スクリーナー](screen/gen/screener.md) | スクリーナー | `screener.js` | 2 |
| [月次](screen/gen/monthly.md) | 月次、月次詳細 | `monthly.js` | 3 |
| [サプライ](screen/gen/supply.md) | サプライ | `supply.js` | 4 |
| [統計](screen/gen/stats.md) | 統計、統計の詳細 | `stats.js` | 2 |
| [ランキング](screen/gen/ranking.md) | ランキング、株価ランキング、決算後パフォーマンス、PTS | `pts.js`, `ranking-move.js`, `ranking.js` | 4 |
| [大量保有報告書](screen/gen/holders.md) | 大量保有報告書、保有者 | `holders.js` | 3 |
| [論文](screen/gen/literature.md) | 論文、論文の本文 | `literature.js` | 4 |
| [共通](screen/gen/common.md) |  | `chart-core.js` | 2 |

## 画面遷移

枠はタブ、箱は画面（名前とハッシュ）。矢印は、元の画面の JS が先の画面を開く呼び出し（`gotoChart`, `gotoHolder`, `gotoHolderFromStock`, `openHolder`, `showMonthlyDetail`, `openStockNewsDeck`, `openStat`, `openLiterature`）か、先の画面のハッシュへのリンクを持っていること。元の画面は呼び出しのある JS のファイル名で決める（`stock-holders.js` なら株主、`pts.js` なら PTS、それ以外はタブの最初の画面）。タブの切り替えと、銘柄の中のタブの切り替えはどこからでもできるので線にしない。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  subgraph market["市況"]
    s0["市況<br>#market"]
  end
  subgraph earnings["決算速報"]
    s1["決算速報<br>#earnings"]
  end
  subgraph stock["銘柄"]
    s2["銘柄<br>#stock"]
    s3["概要<br>#stock/:code/summary"]
    s4["株価<br>#stock/:code/price"]
    s5["業績詳細<br>#stock/:code/financials"]
    s6["事業別<br>#stock/:code/segments"]
    s7["設備<br>#stock/:code/facilities"]
    s8["ニュース<br>#stock/:code/news"]
    s9["ニュース詳細<br>#stock/:code/news/:newsId"]
    s10["株主<br>#stock/:code/holders"]
    s11["モデル<br>#stock/:code/model"]
    s12["説明資料の中身<br>#stock/:code/decks/:deckKey"]
  end
  subgraph screener["スクリーナー"]
    s13["スクリーナー<br>#screener"]
  end
  subgraph monthly["月次"]
    s14["月次<br>#monthly"]
    s15["月次詳細<br>#monthly/:code"]
  end
  subgraph supply["サプライ"]
    s16["サプライ<br>#supply/:id?"]
  end
  subgraph stats["統計"]
    s17["統計<br>#stats"]
    s18["統計の詳細<br>#stats/:id"]
  end
  subgraph ranking["ランキング"]
    s19["ランキング<br>#ranking"]
    s20["株価ランキング<br>#ranking/low_ytd"]
    s21["決算後パフォーマンス<br>#ranking/perf"]
    s22["PTS<br>#ranking/pts"]
  end
  subgraph holders["大量保有報告書"]
    s23["大量保有報告書<br>#holders"]
    s24["保有者<br>#holders/:edinet"]
  end
  subgraph literature["論文"]
    s25["論文<br>#literature"]
    s26["論文の本文<br>#literature/:id"]
  end
  s1 --> s4
  s23 --> s24
  s23 --> s4
  s25 --> s26
  s0 --> s4
  s14 --> s15
  s19 --> s20
  s19 --> s21
  s19 --> s22
  s19 --> s4
  s20 --> s4
  s22 --> s4
  s13 --> s4
  s17 --> s18
  s2 --> s12
  s10 --> s24
  s16 --> s4
```

| 元 | 先 | 呼び出しのある JS |
|---|---|---|
| 決算速報（`earnings`） | 株価（`stock-price`） | `earnings.js` |
| 大量保有報告書（`holders`） | 保有者（`holders-detail`） | `holders.js` |
| 大量保有報告書（`holders`） | 株価（`stock-price`） | `holders.js` |
| 論文（`literature`） | 論文の本文（`literature-detail`） | `literature.js` |
| 市況（`market`） | 株価（`stock-price`） | `market-heatmap.js` |
| 月次（`monthly`） | 月次詳細（`monthly-detail`） | `monthly-public.js`, `monthly.js` |
| ランキング（`ranking`） | 株価ランキング（`ranking-move`） | `ranking.js` |
| ランキング（`ranking`） | 決算後パフォーマンス（`ranking-perf`） | `ranking.js` |
| ランキング（`ranking`） | PTS（`ranking-pts`） | `ranking.js` |
| ランキング（`ranking`） | 株価（`stock-price`） | `ranking.js` |
| 株価ランキング（`ranking-move`） | 株価（`stock-price`） | `ranking-move.js` |
| PTS（`ranking-pts`） | 株価（`stock-price`） | `pts.js` |
| スクリーナー（`screener`） | 株価（`stock-price`） | `screener.js` |
| 統計（`stats`） | 統計の詳細（`stats-detail`） | `stats.js` |
| 銘柄（`stock`） | 説明資料の中身（`stock-deck-detail`） | `stock-deck.js`, `stock.js` |
| 株主（`stock-holders`） | 保有者（`holders-detail`） | `stock-holders.js` |
| サプライ（`supply`） | 株価（`stock-price`） | `supply.js` |

## 画面の一覧

| 画面 | id | タブ | ハッシュ |
|---|---|---|---|
| 市況 | `market` | 市況 | `#market` |
| 決算速報 | `earnings` | 決算速報 | `#earnings` |
| 銘柄 | `stock` | 銘柄 | `#stock` |
| 概要 | `stock-summary` | 銘柄 | `#stock/:code`<br>`#stock/:code/summary` |
| 株価 | `stock-price` | 銘柄 | `#stock/:code/price` |
| 業績詳細 | `stock-financials` | 銘柄 | `#stock/:code/financials` |
| 事業別 | `stock-segments` | 銘柄 | `#stock/:code/segments` |
| 設備 | `stock-facilities` | 銘柄 | `#stock/:code/facilities` |
| ニュース | `stock-news` | 銘柄 | `#stock/:code/news` |
| ニュース詳細 | `stock-news-detail` | 銘柄 | `#stock/:code/news/:newsId` |
| 株主 | `stock-holders` | 銘柄 | `#stock/:code/holders` |
| モデル | `stock-model` | 銘柄 | `#stock/:code/model` |
| 説明資料の中身 | `stock-deck-detail` | 銘柄 | `#stock/:code/decks/:deckKey` |
| スクリーナー | `screener` | スクリーナー | `#screener` |
| 月次 | `monthly` | 月次 | `#monthly` |
| 月次詳細 | `monthly-detail` | 月次 | `#monthly/:code` |
| サプライ | `supply` | サプライ | `#supply`<br>`#supply/:id?` |
| 統計 | `stats` | 統計 | `#stats` |
| 統計の詳細 | `stats-detail` | 統計 | `#stats/:id` |
| ランキング | `ranking` | ランキング | `#ranking` |
| 株価ランキング | `ranking-move` | ランキング | `#ranking/up_1d`<br>`#ranking/up_wtd`<br>`#ranking/up_1w`<br>`#ranking/up_mtd`<br>`#ranking/up_1m`<br>`#ranking/up_ytd`<br>`#ranking/up_1y`<br>`#ranking/down_1d`<br>`#ranking/down_wtd`<br>`#ranking/down_1w`<br>`#ranking/down_mtd`<br>`#ranking/down_1m`<br>`#ranking/down_ytd`<br>`#ranking/down_1y`<br>`#ranking/stop_high`<br>`#ranking/stop_low`<br>`#ranking/high_52w`<br>`#ranking/low_52w`<br>`#ranking/high_ytd`<br>`#ranking/low_ytd` |
| 決算後パフォーマンス | `ranking-perf` | ランキング | `#ranking/perf` |
| PTS | `ranking-pts` | ランキング | `#ranking/pts` |
| 大量保有報告書 | `holders` | 大量保有報告書 | `#holders` |
| 保有者 | `holders-detail` | 大量保有報告書 | `#holders/:edinet` |
| 論文 | `literature` | 論文 | `#literature` |
| 論文の本文 | `literature-detail` | 論文 | `#literature/:id` |

## 画面の JS が呼ばない API

ジョブや MCP、リンクの URL から使う。

| API | 呼ぶジョブ |
|---|---|
| `DELETE /api/ranking/limit-reasons/{reason_id}` |  |
| `DELETE /api/stock/{code}/reports/{report_id}` |  |
| `DELETE /api/v1/tables/{code}/{year}/elements` |  |
| `GET /api/literature/{work_id}/figures/{name}` |  |
| `GET /api/literature/{work_id}/pdf` |  |
| `GET /api/ranking/limit-reasons` |  |
| `GET /api/stock/filings/{filing_id}/documents/{seq}` |  |
| `GET /api/stock/pdf/{disclosure_no}` |  |
| `GET /api/stock/{code}/model/context` |  |
| `GET /api/v1/tables/publications` |  |
| `GET /api/v1/tables/{code}/{year}/doc` |  |
| `PATCH /api/stock/{code}/model` |  |
| `PATCH /api/stock/{code}/reports` |  |
| `POST /api/literature/requests` |  |
| `POST /api/ranking/limit-reasons` |  |
| `POST /api/stock/{code}/reports` |  |
| `POST /api/v1/tables/{code}/ingest` | `jobs/monthly/ir_monthly_html_ingest.py`, `jobs/monthly/ir_monthly_json_ingest.py`, `jobs/monthly/ir_monthly_xls_ingest.py`, `jobs/monthly/tdnet_monthly_pdf_ingest.py` |
| `POST /api/v1/tables/{code}/{year}/elements` |  |
| `PUT /api/stock/{code}/model` |  |
| `PUT /api/v1/tables/publications/{code}/{year}/{month}` |  |
| `PUT /api/v1/tables/{code}/industry` |  |
| `PUT /api/v1/tables/{code}/{year}/doc` |  |
| `PUT /api/v1/tables/{code}/{year}/elements` |  |
| `PUT /api/v1/tables/{code}/{year}/values` |  |
| `PUT /api/v1/tables/{code}/{year}/values/batch` |  |
