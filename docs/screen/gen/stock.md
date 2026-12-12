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
  n3["stock-price.js"]:::js
  n4["stock-segments.js"]:::js
  n5["stock.js"]:::js
  n6["GET /api/earnings-performance/{code}"]:::api
  n7["GET /api/earnings/detail/{code}"]:::api
  n8["GET /api/stock/{code}/decks"]:::api
  n9["GET /api/stock/{code}/decks/search"]:::api
  n10["GET /api/stock/{code}/decks/{key}"]:::api
  n11["GET /api/stock/{code}/decks/{key}/pages/{page}"]:::api
  n12["GET /api/stock/{code}/decks/{key}/pages/{page}/image"]:::api
  n13["GET /api/stock/{code}/decks/{key}/pdf"]:::api
  n14["GET /api/stock/{code}/filings"]:::api
  n15["GET /api/stock/{code}/financials"]:::api
  n16["GET /api/stock/{code}/holders"]:::api
  n17["GET /api/stock/{code}/overview"]:::api
  n18["GET /api/stock/{code}/regions"]:::api
  n19["GET /api/stock/{code}/segments"]:::api
  n20["GET /api/stocks/search"]:::api
  n21[("briefing_documents")]:::tbl
  n22[("daily_prices")]:::tbl
  n23[("earnings_date_pubs")]:::tbl
  n24[("earnings_events")]:::tbl
  n25[("edinet_buyback_resolutions")]:::tbl
  n26[("edinet_buybacks")]:::tbl
  n27[("edinet_filers")]:::tbl
  n28[("large_holding_reports")]:::tbl
  n29[("large_holdings")]:::tbl
  n30[("statements")]:::tbl
  n31[("tdnet_pdf_documents")]:::tbl
  n32[("xbrl_contexts")]:::tbl
  n33[("xbrl_documents")]:::tbl
  n34[("xbrl_element_mappings")]:::tbl
  n35[("xbrl_elements")]:::tbl
  n36[("xbrl_facts")]:::tbl
  n37[("xbrl_filings")]:::tbl
  n38[("xbrl_financials")]:::tbl
  n39[("xbrl_geo_regions")]:::tbl
  n40[("xbrl_geo_status")]:::tbl
  n41[("xbrl_presentation_roles")]:::tbl
  n42[("xbrl_segments")]:::tbl
  n43[("xbrl_std_items")]:::tbl
  n3 --> n6
  n6 -.- n24
  n5 --> n7
  n7 -.- n22
  n7 -.- n30
  n7 -.- n32
  n7 -.- n34
  n7 -.- n35
  n7 -.- n36
  n7 -.- n37
  n7 -.- n38
  n7 -.- n43
  n5 --> n8
  n8 -.- n21
  n0 --> n9
  n9 -.- n21
  n0 --> n10
  n10 -.- n21
  n0 --> n11
  n11 -.- n21
  n0 --> n12
  n12 -.- n21
  n0 --> n13
  n13 -.- n21
  n5 --> n14
  n14 -.- n31
  n14 -.- n33
  n14 -.- n37
  n1 --> n15
  n15 -.- n30
  n15 -.- n32
  n15 -.- n35
  n15 -.- n36
  n15 -.- n37
  n15 -.- n41
  n2 --> n16
  n16 -.- n25
  n16 -.- n26
  n16 -.- n28
  n16 -.- n29
  n5 --> n17
  n17 -.- n22
  n17 -.- n23
  n17 -.- n30
  n4 --> n18
  n18 -.- n30
  n18 -.- n37
  n18 -.- n39
  n18 -.- n40
  n4 --> n19
  n19 -.- n30
  n19 -.- n35
  n19 -.- n37
  n19 -.- n42
  n19 -.- n43
  n5 --> n20
  n20 -.- n27
  classDef js fill:#f3e8ff,stroke:#7048e8
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
```

| API | 呼ぶ JS | 書き込み | 読み取りだけ |
|---|---|---|---|
| `GET /api/earnings-performance/{code}` | `stock-price.js` |  | `earnings_events` |
| `GET /api/earnings/detail/{code}` | `stock.js` |  | `daily_prices`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_std_items` |
| `GET /api/stock/{code}/decks` | `stock.js` |  | `briefing_documents`, `stocks` |
| `GET /api/stock/{code}/decks/search` | `stock-deck.js` |  | `briefing_documents`, `stocks` |
| `GET /api/stock/{code}/decks/{key}` | `stock-deck.js` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pages/{page}` | `stock-deck.js` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pages/{page}/image` | `stock-deck.js` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pdf` | `stock-deck.js` |  | `briefing_documents` |
| `GET /api/stock/{code}/filings` | `stock.js` |  | `stocks`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `GET /api/stock/{code}/financials` | `stock-financials.js` |  | `statements`, `stocks`, `xbrl_contexts`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_presentation_roles` |
| `GET /api/stock/{code}/holders` | `stock-holders.js` |  | `edinet_buyback_resolutions`, `edinet_buybacks`, `large_holding_reports`, `large_holdings`, `stocks` |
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
