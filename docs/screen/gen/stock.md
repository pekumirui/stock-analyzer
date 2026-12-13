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
| 設備 | `stock-facilities` | `#stock/:code/facilities` |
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
  n1["stock-facilities.js"]:::js
  n2["stock-financials.js"]:::js
  n3["stock-holders.js"]:::js
  n4["stock-model.js"]:::js
  n5["stock-price.js"]:::js
  n6["stock-segments.js"]:::js
  n7["stock.js"]:::js
  n8["GET /api/earnings-performance/{code}"]:::api
  n9["GET /api/earnings/detail/{code}"]:::api
  n10["GET /api/models"]:::api
  n11["GET /api/stock/{code}/decks"]:::api
  n12["GET /api/stock/{code}/decks/search"]:::api
  n13["GET /api/stock/{code}/decks/{key}"]:::api
  n14["GET /api/stock/{code}/decks/{key}/pages/{page}"]:::api
  n15["GET /api/stock/{code}/decks/{key}/pages/{page}/image"]:::api
  n16["GET /api/stock/{code}/decks/{key}/pdf"]:::api
  n17["GET /api/stock/{code}/facilities"]:::api
  n18["GET /api/stock/{code}/filings"]:::api
  n19["GET /api/stock/{code}/financials"]:::api
  n20["GET /api/stock/{code}/holders"]:::api
  n21["GET /api/stock/{code}/model"]:::api
  n22["GET /api/stock/{code}/overview"]:::api
  n23["GET /api/stock/{code}/regions"]:::api
  n24["GET /api/stock/{code}/segments"]:::api
  n25["GET /api/stocks/search"]:::api
  n26[("briefing_documents")]:::tbl
  n27[("daily_prices")]:::tbl
  n28[("earnings_date_pubs")]:::tbl
  n29[("earnings_events")]:::tbl
  n30[("edinet_buyback_resolutions")]:::tbl
  n31[("edinet_buybacks")]:::tbl
  n32[("edinet_documents")]:::tbl
  n33[("edinet_filers")]:::tbl
  n34[("fin_models")]:::tbl
  n35[("large_holding_reports")]:::tbl
  n36[("large_holdings")]:::tbl
  n37[("statements")]:::tbl
  n38[("tdnet_pdf_documents")]:::tbl
  n39[("xbrl_contexts")]:::tbl
  n40[("xbrl_documents")]:::tbl
  n41[("xbrl_element_mappings")]:::tbl
  n42[("xbrl_elements")]:::tbl
  n43[("xbrl_facts")]:::tbl
  n44[("xbrl_filings")]:::tbl
  n45[("xbrl_financials")]:::tbl
  n46[("xbrl_geo_regions")]:::tbl
  n47[("xbrl_geo_status")]:::tbl
  n48[("xbrl_presentation_roles")]:::tbl
  n49[("xbrl_segments")]:::tbl
  n50[("xbrl_std_items")]:::tbl
  n5 --> n8
  n8 -.- n29
  n7 --> n9
  n9 -.- n27
  n9 -.- n37
  n9 -.- n39
  n9 -.- n41
  n9 -.- n42
  n9 -.- n43
  n9 -.- n44
  n9 -.- n45
  n9 -.- n50
  n4 --> n10
  n10 -.- n34
  n7 --> n11
  n11 -.- n26
  n0 --> n12
  n12 -.- n26
  n0 --> n13
  n13 -.- n26
  n0 --> n14
  n14 -.- n26
  n0 --> n15
  n15 -.- n26
  n0 --> n16
  n16 -.- n26
  n1 --> n17
  n17 -.- n32
  n7 --> n18
  n18 -.- n38
  n18 -.- n40
  n18 -.- n44
  n2 --> n19
  n19 -.- n37
  n19 -.- n39
  n19 -.- n42
  n19 -.- n43
  n19 -.- n44
  n19 -.- n48
  n3 --> n20
  n20 -.- n30
  n20 -.- n31
  n20 -.- n35
  n20 -.- n36
  n4 --> n21
  n21 -.- n27
  n21 -.- n34
  n21 -.- n37
  n21 -.- n39
  n21 -.- n41
  n21 -.- n42
  n21 -.- n43
  n21 -.- n44
  n21 -.- n45
  n21 -.- n48
  n21 -.- n50
  n7 --> n22
  n22 -.- n27
  n22 -.- n28
  n22 -.- n37
  n6 --> n23
  n23 -.- n37
  n23 -.- n44
  n23 -.- n46
  n23 -.- n47
  n6 --> n24
  n24 -.- n37
  n24 -.- n42
  n24 -.- n44
  n24 -.- n49
  n24 -.- n50
  n7 --> n25
  n25 -.- n33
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
| `GET /api/stock/{code}/facilities` | `stock-facilities.js` |  | `edinet_documents`, `stocks` |
| `GET /api/stock/{code}/filings` | `stock.js` |  | `stocks`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `GET /api/stock/{code}/financials` | `stock-financials.js` |  | `statements`, `stocks`, `xbrl_contexts`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_presentation_roles` |
| `GET /api/stock/{code}/holders` | `stock-holders.js` |  | `edinet_buyback_resolutions`, `edinet_buybacks`, `large_holding_reports`, `large_holdings`, `stocks` |
| `GET /api/stock/{code}/model` | `stock-model.js` |  | `daily_prices`, `fin_models`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_std_items` |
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

### GET /api/stock/{code}/facilities

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |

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
