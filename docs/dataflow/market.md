# データの流れ: 株価・決算

読み方と作り方は [DATA_FLOW.md](../DATA_FLOW.md)。全体の表と影響の調べ方は [ビューア](viewer.html)。

図の見方: 左がバッチ・API、右が表。実線の矢印は書き込み、点線は読み取りだけ。灰色の点線の枠はほかの機能の表。`stocks` はほぼ全部が読み取るので、読み取りの線は省く（表には出す。線が残らないバッチ・API は図から外す）。

## バッチ

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["market/briefing_extract.py"]:::job
  n1["market/briefing_offsite.py"]:::job
  n2["market/check_demo.py"]:::job
  n3["market/homepage_briefing.py"]:::job
  n4["market/homepages.py"]:::job
  n5["market/run_batch.py"]:::job
  n6["market/tanshin_covers.py"]:::job
  n7["market/tdnet_briefing_r2.py"]:::job
  n8[("briefing_documents")]:::tbl
  n9[("briefing_extracts")]:::tbl
  n10[("briefing_facts")]:::tbl
  n11[("briefing_pages")]:::tbl
  n12[("daily_prices")]:::tbl
  n13[("earnings_events")]:::tbl
  n14[("homepages")]:::tbl
  n15[("indicators")]:::tbl
  n16[("statements")]:::tbl
  n17[("stocks")]:::tbl
  n18[("tanshin_covers")]:::tbl
  n19[("tdnet_pdf_documents")]:::ext
  n20[("topix")]:::tbl
  n21[("xbrl_documents")]:::ext
  n22[("xbrl_elements")]:::ext
  n23[("xbrl_facts")]:::ext
  n24[("xbrl_filings")]:::ext
  n0 -.- n8
  n0 --> n9
  n0 --> n10
  n0 --> n11
  n1 --> n8
  n2 -.- n16
  n3 --> n8
  n4 --> n14
  n4 -.- n16
  n4 -.- n19
  n4 -.- n22
  n4 -.- n23
  n4 -.- n24
  n5 --> n12
  n5 --> n13
  n5 --> n15
  n5 --> n16
  n5 --> n17
  n5 --> n20
  n6 --> n18
  n6 -.- n19
  n6 -.- n21
  n6 -.- n24
  n7 --> n8
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| バッチ | 書き込み | 読み取りだけ |
|---|---|---|
| `jobs/market/briefing_extract.py` | `briefing_extracts`, `briefing_facts`, `briefing_pages` | `briefing_documents` |
| `jobs/market/briefing_offsite.py` | `briefing_documents` |  |
| `jobs/market/check_demo.py` |  | `statements`, `stocks` |
| `jobs/market/homepage_briefing.py` | `briefing_documents` |  |
| `jobs/market/homepages.py` | `homepages` | `statements`, `tdnet_pdf_documents`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings` |
| `jobs/market/run_batch.py` | `daily_prices`, `earnings_events`, `indicators`, `statements`, `stocks`, `topix` |  |
| `jobs/market/tanshin_covers.py` | `tanshin_covers` | `stocks`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/market/tdnet_briefing_r2.py` | `briefing_documents` |  |

## API

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["GET /api/chart/{code}"]:::api
  n1["GET /api/earnings"]:::api
  n2["GET /api/earnings-performance/{code}"]:::api
  n3["GET /api/earnings/calendar"]:::api
  n4["GET /api/screener"]:::api
  n5["GET /api/stock/{code}/decks"]:::api
  n6["GET /api/stock/{code}/decks/{key}"]:::api
  n7["GET /api/stock/{code}/overview"]:::api
  n8[("briefing_documents")]:::tbl
  n9[("briefing_extracts")]:::tbl
  n10[("briefing_facts")]:::tbl
  n11[("briefing_pages")]:::tbl
  n12[("daily_prices")]:::tbl
  n13[("earnings_date_pubs")]:::tbl
  n14[("earnings_events")]:::tbl
  n15[("indicators")]:::tbl
  n16[("monthly_publications")]:::ext
  n17[("pts_snapshots")]:::tbl
  n18[("statements")]:::tbl
  n19[("xbrl_filings")]:::ext
  n20[("xbrl_financials")]:::ext
  n21[("xbrl_std_items")]:::ext
  n0 -.- n12
  n0 -.- n14
  n0 -.- n16
  n0 -.- n18
  n1 -.- n12
  n1 -.- n13
  n1 -.- n17
  n1 -.- n18
  n1 -.- n19
  n1 -.- n20
  n1 -.- n21
  n2 -.- n14
  n3 -.- n13
  n3 -.- n18
  n4 -.- n15
  n5 -.- n8
  n5 -.- n9
  n6 -.- n8
  n6 -.- n9
  n6 -.- n10
  n6 -.- n11
  n7 -.- n12
  n7 -.- n13
  n7 -.- n18
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| API | 書き込み | 読み取りだけ |
|---|---|---|
| `GET /api/chart/{code}` |  | `daily_prices`, `earnings_events`, `monthly_publications`, `statements`, `stocks` |
| `GET /api/earnings` |  | `daily_prices`, `earnings_date_pubs`, `pts_snapshots`, `statements`, `stocks`, `xbrl_filings`, `xbrl_financials`, `xbrl_std_items` |
| `GET /api/earnings-performance/{code}` |  | `earnings_events` |
| `GET /api/earnings/calendar` |  | `earnings_date_pubs`, `statements`, `stocks` |
| `GET /api/screener` |  | `indicators`, `stocks` |
| `GET /api/stock/{code}/decks` |  | `briefing_documents`, `briefing_extracts`, `stocks` |
| `GET /api/stock/{code}/decks/{key}` |  | `briefing_documents`, `briefing_extracts`, `briefing_facts`, `briefing_pages` |
| `GET /api/stock/{code}/overview` |  | `daily_prices`, `earnings_date_pubs`, `statements`, `stocks` |
| `GET /api/stocks/search` |  | `stocks` |

## テーブル

ほかの機能のバッチ・API も含めて、その表を読み書きするバッチ・API。

### briefing_documents

- 書き込み: `jobs/market/briefing_offsite.py`, `jobs/market/homepage_briefing.py`, `jobs/market/tdnet_briefing_r2.py`
- 読み取りだけ: `jobs/market/briefing_extract.py`, `GET /api/stock/{code}/decks`, `GET /api/stock/{code}/decks/{key}`

### briefing_extracts

- 書き込み: `jobs/market/briefing_extract.py`
- 読み取りだけ: `GET /api/stock/{code}/decks`, `GET /api/stock/{code}/decks/{key}`

### briefing_facts

- 書き込み: `jobs/market/briefing_extract.py`
- 読み取りだけ: `GET /api/stock/{code}/decks/{key}`

### briefing_pages

- 書き込み: `jobs/market/briefing_extract.py`
- 読み取りだけ: `GET /api/stock/{code}/decks/{key}`

### daily_prices

- 書き込み: `jobs/market/run_batch.py`, `jobs/ops/rebuild_daily_prices.py（共通・運用）`
- 読み取りだけ: `GET /api/chart/{code}`, `GET /api/earnings`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/holders/{edinet}（EDINET・大量保有）`, `GET /api/stock/{code}/overview`

### data_versions

- 書き込み: （観測なし）
- 読み取りだけ: `GET /api/v1/tables（月次）`

### earnings_date_pubs

- 書き込み: （観測なし）
- 読み取りだけ: `GET /api/earnings`, `GET /api/earnings/calendar`, `GET /api/stock/{code}/overview`

### earnings_events

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/chart/{code}`, `GET /api/earnings-performance/{code}`

### fx_rates

- 書き込み: `jobs/fx_rates.py（共通・運用）`
- 読み取りだけ: （観測なし）

### homepages

- 書き込み: `jobs/market/homepages.py`
- 読み取りだけ: （観測なし）

### indicators

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/screener`

### pts_snapshots

- 書き込み: （観測なし）
- 読み取りだけ: `GET /api/earnings`

### statements

- 書き込み: `jobs/market/run_batch.py`, `jobs/xbrl/xbrl_statements.py（XBRL・決算書類）`
- 読み取りだけ: `jobs/market/check_demo.py`, `jobs/market/homepages.py`, `jobs/monthly/ir_monthly_html_ingest.py（月次）`, `jobs/monthly/ir_monthly_json_ingest.py（月次）`, `jobs/monthly/ir_monthly_xls_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_pdf_ingest.py（月次）`, `jobs/xbrl/tdnet_pdf_ingest.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_parse.py（XBRL・決算書類）`, `GET /api/chart/{code}`, `GET /api/earnings`, `GET /api/earnings/calendar`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/stock/{code}/overview`, `POST /api/v1/tables/{code}/ingest（月次）`

### stocks

- 書き込み: `jobs/edinet/edinet_codes.py（EDINET・大量保有）`, `jobs/market/run_batch.py`
- 読み取りだけ: `jobs/edinet/edinet_buybacks.py（EDINET・大量保有）`, `jobs/edinet/edinet_documents.py（EDINET・大量保有）`, `jobs/edinet/edinet_large_holdings.py（EDINET・大量保有）`, `jobs/edinet/edinet_tender_offers.py（EDINET・大量保有）`, `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/market/check_demo.py`, `jobs/market/tanshin_covers.py`, `jobs/migrate.py（共通・運用）`, `jobs/monthly/ir_monthly_html_ingest.py（月次）`, `jobs/monthly/ir_monthly_json_ingest.py（月次）`, `jobs/monthly/ir_monthly_xls_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_pdf_ingest.py（月次）`, `jobs/xbrl/tdnet_pdf_ingest.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_parse.py（XBRL・決算書類）`, `DELETE /api/v1/tables/{code}/{year}/elements（月次）`, `GET /api/chart/{code}`, `GET /api/earnings`, `GET /api/earnings/calendar`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/holders/activity（EDINET・大量保有）`, `GET /api/holders/search（EDINET・大量保有）`, `GET /api/holders/{edinet}（EDINET・大量保有）`, `GET /api/screener`, `GET /api/stock/{code}/decks`, `GET /api/stock/{code}/filings（XBRL・決算書類）`, `GET /api/stock/{code}/financials（XBRL・決算書類）`, `GET /api/stock/{code}/holders（EDINET・大量保有）`, `GET /api/stock/{code}/overview`, `GET /api/stocks/search`, `GET /api/v1/tables（月次）`, `POST /api/v1/tables/{code}/ingest（月次）`, `POST /api/v1/tables/{code}/{year}/elements（月次）`, `PUT /api/v1/tables/{code}/industry（月次）`, `PUT /api/v1/tables/{code}/{year}/doc（月次）`, `PUT /api/v1/tables/{code}/{year}/elements（月次）`, `PUT /api/v1/tables/{code}/{year}/values（月次）`, `PUT /api/v1/tables/{code}/{year}/values/batch（月次）`

### tanshin_covers

- 書き込み: `jobs/market/tanshin_covers.py`
- 読み取りだけ: （観測なし）

### topix

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: （観測なし）
