# 画面設計: 銘柄

読み方と作り方は [SCREENS.md](../../SCREENS.md)。API の応答の形は [API の応答](api.md)。

## 画面

| 画面 | id | ハッシュ |
|---|---|---|
| 銘柄 | `stock` | `#stock` |
| 概要 | `stock-summary` | `#stock/:code`<br>`#stock/:code/summary` |
| 株価 | `stock-price` | `#stock/:code/price` |
| 業績詳細 | `stock-financials` | `#stock/:code/financials` |
| 事業別 | `stock-segments` | `#stock/:code/segments` |
| ニュース | `stock-news` | `#stock/:code/news` |
| ニュース詳細 | `stock-news-detail` | `#stock/:code/news/:newsId` |
| 株主 | `stock-holders` | `#stock/:code/holders` |
| モデル | `stock-model` | `#stock/:code/model` |
| 説明資料の中身 | `stock-deck-detail` | `#stock/:code/decks/:deckKey` |

## 呼ぶ API と表

左から JS のファイル、API、表。API から表への実線は書き込み、点線は読み取りだけ。`stocks` を読み取るだけの線は省く。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["stock-deck.js"]:::js
  n1["stock-financials.js"]:::js
  n2["stock-holders.js"]:::js
  n3["stock-model.js"]:::js
  n4["stock-price.js"]:::js
  n5["stock-segments.js"]:::js
  n6["stock.js"]:::js
  n7["GET /api/earnings-performance/{code}"]:::api
  n8["GET /api/earnings/detail/{code}"]:::api
  n9["GET /api/models"]:::api
  n10["GET /api/stock/{code}/decks"]:::api
  n11["GET /api/stock/{code}/decks/search"]:::api
  n12["GET /api/stock/{code}/decks/{key}"]:::api
  n13["GET /api/stock/{code}/decks/{key}/pages/{page}"]:::api
  n14["GET /api/stock/{code}/decks/{key}/pages/{page}/image"]:::api
  n15["GET /api/stock/{code}/decks/{key}/pdf"]:::api
  n16["GET /api/stock/{code}/filings"]:::api
  n17["GET /api/stock/{code}/financials"]:::api
  n18["GET /api/stock/{code}/holders"]:::api
  n19["GET /api/stock/{code}/model"]:::api
  n20["GET /api/stock/{code}/overview"]:::api
  n21["GET /api/stock/{code}/regions"]:::api
  n22["GET /api/stock/{code}/segments"]:::api
  n23["GET /api/stocks/search"]:::api
  n24[("briefing_documents")]:::tbl
  n25[("daily_prices")]:::tbl
  n26[("earnings_date_pubs")]:::tbl
  n27[("earnings_events")]:::tbl
  n28[("edinet_buyback_resolutions")]:::tbl
  n29[("edinet_buybacks")]:::tbl
  n30[("edinet_filers")]:::tbl
  n31[("fin_models")]:::tbl
  n32[("large_holding_reports")]:::tbl
  n33[("large_holdings")]:::tbl
  n34[("statements")]:::tbl
  n35[("tdnet_pdf_documents")]:::tbl
  n36[("xbrl_contexts")]:::tbl
  n37[("xbrl_documents")]:::tbl
  n38[("xbrl_element_mappings")]:::tbl
  n39[("xbrl_elements")]:::tbl
  n40[("xbrl_facts")]:::tbl
  n41[("xbrl_filings")]:::tbl
  n42[("xbrl_financials")]:::tbl
  n43[("xbrl_geo_regions")]:::tbl
  n44[("xbrl_geo_status")]:::tbl
  n45[("xbrl_presentation_roles")]:::tbl
  n46[("xbrl_segments")]:::tbl
  n47[("xbrl_std_items")]:::tbl
  n4 --> n7
  n7 -.- n27
  n6 --> n8
  n8 -.- n25
  n8 -.- n34
  n8 -.- n36
  n8 -.- n38
  n8 -.- n39
  n8 -.- n40
  n8 -.- n41
  n8 -.- n42
  n8 -.- n47
  n3 --> n9
  n9 -.- n31
  n6 --> n10
  n10 -.- n24
  n0 --> n11
  n11 -.- n24
  n0 --> n12
  n12 -.- n24
  n0 --> n13
  n13 -.- n24
  n0 --> n14
  n14 -.- n24
  n0 --> n15
  n15 -.- n24
  n6 --> n16
  n16 -.- n35
  n16 -.- n37
  n16 -.- n41
  n1 --> n17
  n17 -.- n34
  n17 -.- n36
  n17 -.- n39
  n17 -.- n40
  n17 -.- n41
  n17 -.- n45
  n2 --> n18
  n18 -.- n28
  n18 -.- n29
  n18 -.- n32
  n18 -.- n33
  n3 --> n19
  n19 -.- n31
  n6 --> n20
  n20 -.- n25
  n20 -.- n26
  n20 -.- n34
  n5 --> n21
  n21 -.- n34
  n21 -.- n41
  n21 -.- n43
  n21 -.- n44
  n5 --> n22
  n22 -.- n34
  n22 -.- n39
  n22 -.- n41
  n22 -.- n46
  n22 -.- n47
  n6 --> n23
  n23 -.- n30
  classDef js fill:#f3e8ff,stroke:#7048e8
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
```

| API | 呼ぶ JS | 書き込み | 読み取りだけ |
|---|---|---|---|
| `GET /api/earnings-performance/{code}` | `stock-price.js` |  | `earnings_events` |
| `GET /api/earnings/detail/{code}` | `stock.js` |  | `daily_prices`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_std_items` |
| `GET /api/models` | `stock-model.js` |  | `fin_models`, `stocks` |
| `GET /api/stock/{code}/decks` | `stock.js` |  | `briefing_documents`, `stocks` |
| `GET /api/stock/{code}/decks/search` | `stock-deck.js` |  | `briefing_documents`, `stocks` |
| `GET /api/stock/{code}/decks/{key}` | `stock-deck.js` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pages/{page}` | `stock-deck.js` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pages/{page}/image` | `stock-deck.js` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pdf` | `stock-deck.js` |  | `briefing_documents` |
| `GET /api/stock/{code}/filings` | `stock.js` |  | `stocks`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `GET /api/stock/{code}/financials` | `stock-financials.js` |  | `statements`, `stocks`, `xbrl_contexts`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_presentation_roles` |
| `GET /api/stock/{code}/holders` | `stock-holders.js` |  | `edinet_buyback_resolutions`, `edinet_buybacks`, `large_holding_reports`, `large_holdings`, `stocks` |
| `GET /api/stock/{code}/model` | `stock-model.js` |  | `fin_models` |
| `GET /api/stock/{code}/overview` | `stock.js` |  | `daily_prices`, `earnings_date_pubs`, `statements`, `stocks` |
| `GET /api/stock/{code}/regions` | `stock-segments.js` |  | `statements`, `stocks`, `xbrl_filings`, `xbrl_geo_regions`, `xbrl_geo_status` |
| `GET /api/stock/{code}/segments` | `stock-segments.js` |  | `statements`, `stocks`, `xbrl_elements`, `xbrl_filings`, `xbrl_segments`, `xbrl_std_items` |
| `GET /api/stocks/search` | `stock.js` |  | `edinet_filers`, `stocks` |

## API の引数

### GET /api/earnings-performance/{code}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |

### GET /api/earnings/detail/{code}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `date` | query | string |  |  |
| `disclosure_no` | query | string |  |  |
| `rev_source` | query | string（`^(jquants\|xbrl)$`） |  |  |
| `as_of` | query | string |  |  |

### GET /api/models

引数: なし

### GET /api/stock/{code}/decks

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `as_of` | query | string |  |  |

### GET /api/stock/{code}/decks/search

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `q` | query | string | ○ |  |
| `limit` | query | integer |  | `50` |
| `as_of` | query | string |  |  |

### GET /api/stock/{code}/decks/{key}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `key` | path | string | ○ |  |
| `as_of` | query | string |  |  |

### GET /api/stock/{code}/decks/{key}/pages/{page}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `key` | path | string | ○ |  |
| `page` | path | integer | ○ |  |

### GET /api/stock/{code}/decks/{key}/pages/{page}/image

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `key` | path | string | ○ |  |
| `page` | path | integer | ○ |  |
| `dpi` | query | integer |  | `150` |

### GET /api/stock/{code}/decks/{key}/pdf

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `key` | path | string | ○ |  |

### GET /api/stock/{code}/filings

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `as_of` | query | string |  |  |

### GET /api/stock/{code}/financials

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `statement` | query | string（`^(BS\|PL\|CF)$`） |  | `BS` |
| `periods` | query | integer |  | `8` |
| `consolidated` | query | string（`^(auto\|true\|false)$`） |  | `auto` |
| `detail` | query | string（`^(summary\|full)$`） |  | `summary` |
| `as_of` | query | string |  |  |

### GET /api/stock/{code}/holders

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `today` | query | string（`^\d{4}-\d{2}-\d{2}$`） |  |  |

### GET /api/stock/{code}/model

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `revision` | query | integer |  |  |

### GET /api/stock/{code}/overview

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `today` | query | string（`^\d{4}-\d{2}-\d{2}$`） |  |  |

### GET /api/stock/{code}/regions

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `periods` | query | integer |  | `8` |

### GET /api/stock/{code}/segments

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `view` | query | string（`^(annual\|quarterly)$`） |  | `annual` |
| `periods` | query | integer |  | `8` |
| `as_of` | query | string |  |  |

### GET /api/stocks/search

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `q` | query | string | ○ |  |
