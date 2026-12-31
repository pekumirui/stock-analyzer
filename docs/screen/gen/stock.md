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
  n4["stock-model-report.js"]:::js
  n5["stock-model.js"]:::js
  n6["stock-price.js"]:::js
  n7["stock-segments.js"]:::js
  n8["stock.js"]:::js
  n9["GET /api/earnings-performance/{code}"]:::api
  n10["GET /api/earnings/detail/{code}"]:::api
  n11["GET /api/models"]:::api
  n12["GET /api/stock/transcripts/{doc_id}"]:::api
  n13["GET /api/stock/{code}/customers"]:::api
  n14["GET /api/stock/{code}/decks"]:::api
  n15["GET /api/stock/{code}/decks/search"]:::api
  n16["GET /api/stock/{code}/decks/{key}"]:::api
  n17["GET /api/stock/{code}/decks/{key}/pages/{page}"]:::api
  n18["GET /api/stock/{code}/decks/{key}/pages/{page}/image"]:::api
  n19["GET /api/stock/{code}/decks/{key}/pdf"]:::api
  n20["GET /api/stock/{code}/facilities"]:::api
  n21["GET /api/stock/{code}/filings"]:::api
  n22["GET /api/stock/{code}/financials"]:::api
  n23["GET /api/stock/{code}/holders"]:::api
  n24["GET /api/stock/{code}/model"]:::api
  n25["GET /api/stock/{code}/models"]:::api
  n26["GET /api/stock/{code}/overview"]:::api
  n27["GET /api/stock/{code}/regions"]:::api
  n28["GET /api/stock/{code}/reports"]:::api
  n29["GET /api/stock/{code}/reports/{report_id}"]:::api
  n30["GET /api/stock/{code}/segments"]:::api
  n31["GET /api/stocks/search"]:::api
  n32[("briefing_documents")]:::tbl
  n33[("daily_prices")]:::tbl
  n34[("earnings_date_pubs")]:::tbl
  n35[("earnings_events")]:::tbl
  n36[("edinet_buyback_resolutions")]:::tbl
  n37[("edinet_buybacks")]:::tbl
  n38[("edinet_documents")]:::tbl
  n39[("edinet_filers")]:::tbl
  n40[("fin_model_reports")]:::tbl
  n41[("fin_models")]:::tbl
  n42[("large_holding_reports")]:::tbl
  n43[("large_holdings")]:::tbl
  n44[("lending_fees")]:::tbl
  n45[("margin_alerts")]:::tbl
  n46[("margin_balances")]:::tbl
  n47[("monthly_publications")]:::tbl
  n48[("short_positions")]:::tbl
  n49[("statements")]:::tbl
  n50[("stock_class_intervals")]:::tbl
  n51[("tdnet_disclosures")]:::tbl
  n52[("tdnet_pdf_documents")]:::tbl
  n53[("topix")]:::tbl
  n54[("transcript_tags")]:::tbl
  n55[("transcripts")]:::tbl
  n56[("xbrl_contexts")]:::tbl
  n57[("xbrl_documents")]:::tbl
  n58[("xbrl_element_mappings")]:::tbl
  n59[("xbrl_elements")]:::tbl
  n60[("xbrl_facts")]:::tbl
  n61[("xbrl_filings")]:::tbl
  n62[("xbrl_financials")]:::tbl
  n63[("xbrl_geo_regions")]:::tbl
  n64[("xbrl_geo_status")]:::tbl
  n65[("xbrl_major_customer_status")]:::tbl
  n66[("xbrl_major_customers")]:::tbl
  n67[("xbrl_major_shareholders")]:::tbl
  n68[("xbrl_presentation_roles")]:::tbl
  n69[("xbrl_segments")]:::tbl
  n70[("xbrl_shareholder_filings")]:::tbl
  n71[("xbrl_std_items")]:::tbl
  n6 --> n9
  n9 -.- n35
  n8 --> n10
  n10 -.- n33
  n10 -.- n49
  n10 -.- n56
  n10 -.- n58
  n10 -.- n59
  n10 -.- n60
  n10 -.- n61
  n10 -.- n62
  n10 -.- n71
  n5 --> n11
  n11 -.- n41
  n8 --> n12
  n12 -.- n54
  n12 -.- n55
  n7 --> n13
  n13 -.- n49
  n13 -.- n61
  n13 -.- n65
  n13 -.- n66
  n8 --> n14
  n14 -.- n32
  n0 --> n15
  n15 -.- n32
  n0 --> n16
  n16 -.- n32
  n0 --> n17
  n17 -.- n32
  n0 --> n18
  n18 -.- n32
  n0 --> n19
  n19 -.- n32
  n1 --> n20
  n20 -.- n38
  n8 --> n21
  n21 -.- n38
  n21 -.- n47
  n21 -.- n51
  n21 -.- n52
  n21 -.- n54
  n21 -.- n55
  n21 -.- n57
  n21 -.- n61
  n2 --> n22
  n22 -.- n38
  n22 -.- n49
  n22 -.- n56
  n22 -.- n59
  n22 -.- n60
  n22 -.- n61
  n22 -.- n68
  n3 --> n23
  n23 -.- n33
  n23 -.- n36
  n23 -.- n37
  n23 -.- n42
  n23 -.- n43
  n23 -.- n61
  n23 -.- n67
  n23 -.- n70
  n5 --> n24
  n24 -.- n33
  n24 -.- n38
  n24 -.- n41
  n24 -.- n49
  n24 -.- n56
  n24 -.- n58
  n24 -.- n59
  n24 -.- n60
  n24 -.- n61
  n24 -.- n62
  n24 -.- n68
  n24 -.- n69
  n24 -.- n71
  n5 --> n25
  n25 -.- n33
  n25 -.- n38
  n25 -.- n41
  n25 -.- n49
  n25 -.- n56
  n25 -.- n58
  n25 -.- n59
  n25 -.- n60
  n25 -.- n61
  n25 -.- n62
  n25 -.- n68
  n25 -.- n69
  n25 -.- n71
  n8 --> n26
  n26 -.- n33
  n26 -.- n34
  n26 -.- n44
  n26 -.- n45
  n26 -.- n46
  n26 -.- n48
  n26 -.- n49
  n26 -.- n50
  n26 -.- n53
  n7 --> n27
  n27 -.- n49
  n27 -.- n61
  n27 -.- n63
  n27 -.- n64
  n4 --> n28
  n28 -.- n40
  n4 --> n29
  n29 -.- n40
  n7 --> n30
  n30 -.- n49
  n30 -.- n59
  n30 -.- n61
  n30 -.- n69
  n30 -.- n71
  n8 --> n31
  n31 -.- n39
  classDef js fill:#f3e8ff,stroke:#7048e8
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
```

| API | 呼ぶ JS | 書き込み | 読み取りだけ |
|---|---|---|---|
| `GET /api/earnings-performance/{code}` | `stock-price.js` |  | `earnings_events` |
| `GET /api/earnings/detail/{code}` | `stock.js` |  | `daily_prices`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_std_items` |
| `GET /api/models` | `stock-model.js` |  | `fin_models`, `stocks` |
| `GET /api/stock/transcripts/{doc_id}` | `stock.js` |  | `transcript_tags`, `transcripts` |
| `GET /api/stock/{code}/customers` | `stock-segments.js` |  | `statements`, `stocks`, `xbrl_filings`, `xbrl_major_customer_status`, `xbrl_major_customers` |
| `GET /api/stock/{code}/decks` | `stock.js` |  | `briefing_documents`, `stocks` |
| `GET /api/stock/{code}/decks/search` | `stock-deck.js` |  | `briefing_documents`, `stocks` |
| `GET /api/stock/{code}/decks/{key}` | `stock-deck.js` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pages/{page}` | `stock-deck.js` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pages/{page}/image` | `stock-deck.js` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pdf` | `stock-deck.js` |  | `briefing_documents` |
| `GET /api/stock/{code}/facilities` | `stock-facilities.js` |  | `edinet_documents`, `stocks` |
| `GET /api/stock/{code}/filings` | `stock.js` |  | `edinet_documents`, `monthly_publications`, `stocks`, `tdnet_disclosures`, `tdnet_pdf_documents`, `transcript_tags`, `transcripts`, `xbrl_documents`, `xbrl_filings` |
| `GET /api/stock/{code}/financials` | `stock-financials.js` |  | `edinet_documents`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_presentation_roles` |
| `GET /api/stock/{code}/holders` | `stock-holders.js` |  | `daily_prices`, `edinet_buyback_resolutions`, `edinet_buybacks`, `large_holding_reports`, `large_holdings`, `stocks`, `xbrl_filings`, `xbrl_major_shareholders`, `xbrl_shareholder_filings` |
| `GET /api/stock/{code}/model` | `stock-model.js` |  | `daily_prices`, `edinet_documents`, `fin_models`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_segments`, `xbrl_std_items` |
| `GET /api/stock/{code}/models` | `stock-model.js` |  | `daily_prices`, `edinet_documents`, `fin_models`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_segments`, `xbrl_std_items` |
| `GET /api/stock/{code}/overview` | `stock.js` |  | `daily_prices`, `earnings_date_pubs`, `lending_fees`, `margin_alerts`, `margin_balances`, `short_positions`, `statements`, `stock_class_intervals`, `stocks`, `topix` |
| `GET /api/stock/{code}/regions` | `stock-segments.js` |  | `statements`, `stocks`, `xbrl_filings`, `xbrl_geo_regions`, `xbrl_geo_status` |
| `GET /api/stock/{code}/reports` | `stock-model-report.js` |  | `fin_model_reports` |
| `GET /api/stock/{code}/reports/{report_id}` | `stock-model-report.js` |  | `fin_model_reports` |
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
| `history` | query | recent / all |  | `recent` |

### GET /api/models

引数: なし

### GET /api/stock/transcripts/{doc_id}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `doc_id` | path | string | ○ |  |
| `as_of` | query | string |  |  |

### GET /api/stock/{code}/customers

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `periods` | query | integer |  | `8` |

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
| `limit` | query | integer |  |  |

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
| `model_key` | query | string |  |  |
| `revision` | query | integer |  |  |

### GET /api/stock/{code}/models

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |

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

### GET /api/stock/{code}/reports

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `model_key` | query | string |  |  |
| `model_revision` | query | integer |  |  |

### GET /api/stock/{code}/reports/{report_id}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `report_id` | path | integer | ○ |  |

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
