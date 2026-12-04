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
  n9["GET /api/stock/{code}/decks/{key}"]:::api
  n10["GET /api/stock/{code}/filings"]:::api
  n11["GET /api/stock/{code}/financials"]:::api
  n12["GET /api/stock/{code}/holders"]:::api
  n13["GET /api/stock/{code}/overview"]:::api
  n14["GET /api/stock/{code}/regions"]:::api
  n15["GET /api/stock/{code}/segments"]:::api
  n16["GET /api/stocks/search"]:::api
  n17[("briefing_documents")]:::tbl
  n18[("briefing_extracts")]:::tbl
  n19[("briefing_facts")]:::tbl
  n20[("briefing_pages")]:::tbl
  n21[("daily_prices")]:::tbl
  n22[("earnings_date_pubs")]:::tbl
  n23[("earnings_events")]:::tbl
  n24[("edinet_buyback_resolutions")]:::tbl
  n25[("edinet_buybacks")]:::tbl
  n26[("edinet_filers")]:::tbl
  n27[("large_holding_reports")]:::tbl
  n28[("large_holdings")]:::tbl
  n29[("statements")]:::tbl
  n30[("tdnet_pdf_documents")]:::tbl
  n31[("xbrl_contexts")]:::tbl
  n32[("xbrl_documents")]:::tbl
  n33[("xbrl_element_mappings")]:::tbl
  n34[("xbrl_elements")]:::tbl
  n35[("xbrl_facts")]:::tbl
  n36[("xbrl_filings")]:::tbl
  n37[("xbrl_financials")]:::tbl
  n38[("xbrl_geo_regions")]:::tbl
  n39[("xbrl_geo_status")]:::tbl
  n40[("xbrl_presentation_roles")]:::tbl
  n41[("xbrl_segments")]:::tbl
  n42[("xbrl_std_items")]:::tbl
  n3 --> n6
  n6 -.- n23
  n5 --> n7
  n7 -.- n21
  n7 -.- n29
  n7 -.- n31
  n7 -.- n33
  n7 -.- n34
  n7 -.- n35
  n7 -.- n36
  n7 -.- n37
  n7 -.- n42
  n5 --> n8
  n8 -.- n17
  n8 -.- n18
  n0 --> n9
  n9 -.- n17
  n9 -.- n18
  n9 -.- n19
  n9 -.- n20
  n5 --> n10
  n10 -.- n30
  n10 -.- n32
  n10 -.- n36
  n1 --> n11
  n11 -.- n29
  n11 -.- n31
  n11 -.- n34
  n11 -.- n35
  n11 -.- n36
  n11 -.- n40
  n2 --> n12
  n12 -.- n24
  n12 -.- n25
  n12 -.- n27
  n12 -.- n28
  n5 --> n13
  n13 -.- n21
  n13 -.- n22
  n13 -.- n29
  n4 --> n14
  n14 -.- n29
  n14 -.- n36
  n14 -.- n38
  n14 -.- n39
  n4 --> n15
  n15 -.- n29
  n15 -.- n34
  n15 -.- n36
  n15 -.- n41
  n15 -.- n42
  n5 --> n16
  n16 -.- n26
  classDef js fill:#f3e8ff,stroke:#7048e8
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
```

| API | 呼ぶ JS | 書き込み | 読み取りだけ |
|---|---|---|---|
| `GET /api/earnings-performance/{code}` | `stock-price.js` |  | `earnings_events` |
| `GET /api/earnings/detail/{code}` | `stock.js` |  | `daily_prices`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_std_items` |
| `GET /api/stock/{code}/decks` | `stock.js` |  | `briefing_documents`, `briefing_extracts`, `stocks` |
| `GET /api/stock/{code}/decks/{key}` | `stock-deck.js` |  | `briefing_documents`, `briefing_extracts`, `briefing_facts`, `briefing_pages` |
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

### GET /api/stock/{code}/decks

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |

### GET /api/stock/{code}/decks/{key}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `key` | path | string | ○ |  |

### GET /api/stock/{code}/filings

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |

### GET /api/stock/{code}/financials

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `statement` | query | string（`^(BS\|PL\|CF)$`） |  | `BS` |
| `periods` | query | integer |  | `8` |
| `consolidated` | query | string（`^(auto\|true\|false)$`） |  | `auto` |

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

### GET /api/stocks/search

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `q` | query | string | ○ |  |
