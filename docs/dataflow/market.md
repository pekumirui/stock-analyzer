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
  n0["market/briefing_index.py"]:::job
  n1["market/briefing_offsite.py"]:::job
  n2["market/check_demo.py"]:::job
  n3["market/company_excel.py"]:::job
  n4["market/homepage_briefing.py"]:::job
  n5["market/homepages.py"]:::job
  n6["market/pts_snapshot.py"]:::job
  n7["market/run_batch.py"]:::job
  n8["market/tanshin_covers.py"]:::job
  n9["market/tdnet_briefing_r2.py"]:::job
  n10[("briefing_documents")]:::tbl
  n11[("company_excel_urls")]:::tbl
  n12[("company_excel_versions")]:::tbl
  n13[("daily_prices")]:::tbl
  n14[("earnings_date_fetches")]:::tbl
  n15[("earnings_date_pubs")]:::tbl
  n16[("earnings_events")]:::tbl
  n17[("homepages")]:::tbl
  n18[("indicators")]:::tbl
  n19[("pts_snapshots")]:::tbl
  n20[("statements")]:::tbl
  n21[("stocks")]:::tbl
  n22[("tanshin_covers")]:::tbl
  n23[("tdnet_pdf_documents")]:::ext
  n24[("topix")]:::tbl
  n25[("xbrl_documents")]:::ext
  n26[("xbrl_elements")]:::ext
  n27[("xbrl_facts")]:::ext
  n28[("xbrl_filings")]:::ext
  n0 -.- n10
  n1 --> n10
  n2 -.- n20
  n3 --> n11
  n3 --> n12
  n3 -.- n16
  n3 -.- n22
  n4 --> n10
  n4 -.- n16
  n4 -.- n22
  n5 --> n17
  n5 -.- n20
  n5 -.- n23
  n5 -.- n26
  n5 -.- n27
  n5 -.- n28
  n6 --> n19
  n7 --> n13
  n7 --> n14
  n7 --> n15
  n7 --> n16
  n7 --> n18
  n7 --> n20
  n7 --> n21
  n7 --> n24
  n8 --> n22
  n8 -.- n23
  n8 -.- n25
  n8 -.- n28
  n9 --> n10
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| バッチ | 書き込み | 読み取りだけ |
|---|---|---|
| `jobs/market/briefing_index.py` |  | `briefing_documents` |
| `jobs/market/briefing_offsite.py` | `briefing_documents` |  |
| `jobs/market/check_demo.py` |  | `statements`, `stocks` |
| `jobs/market/company_excel.py` | `company_excel_urls`, `company_excel_versions` | `earnings_events`, `tanshin_covers` |
| `jobs/market/homepage_briefing.py` | `briefing_documents` | `earnings_events`, `tanshin_covers` |
| `jobs/market/homepages.py` | `homepages` | `statements`, `tdnet_pdf_documents`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings` |
| `jobs/market/pts_snapshot.py` | `pts_snapshots` |  |
| `jobs/market/run_batch.py` | `daily_prices`, `earnings_date_fetches`, `earnings_date_pubs`, `earnings_events`, `indicators`, `statements`, `stocks`, `topix` |  |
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
  n1["GET /api/earnings-performance/{code}"]:::api
  n2["GET /api/earnings/calendar"]:::api
  n3["GET /api/models"]:::api
  n4["GET /api/pts"]:::api
  n5["GET /api/ranking/earnings-perf"]:::api
  n6["GET /api/screener"]:::api
  n7["GET /api/stats"]:::api
  n8["GET /api/stats/{series_id}"]:::api
  n9["GET /api/stock/transcripts/{doc_id}"]:::api
  n10["GET /api/stock/{code}/decks"]:::api
  n11["GET /api/stock/{code}/decks/search"]:::api
  n12["GET /api/stock/{code}/decks/{key}"]:::api
  n13["GET /api/stock/{code}/decks/{key}/pages/{page}"]:::api
  n14["GET /api/stock/{code}/decks/{key}/pages/{page}/image"]:::api
  n15["GET /api/stock/{code}/decks/{key}/pdf"]:::api
  n16["GET /api/stock/{code}/overview"]:::api
  n17["PATCH /api/stock/{code}/model"]:::api
  n18["PUT /api/stock/{code}/model"]:::api
  n19[("briefing_documents")]:::tbl
  n20[("daily_prices")]:::tbl
  n21[("earnings_date_pubs")]:::tbl
  n22[("earnings_events")]:::tbl
  n23[("fin_models")]:::tbl
  n24[("fred_observations")]:::tbl
  n25[("fred_series")]:::tbl
  n26[("indicators")]:::tbl
  n27[("jmtba_releases")]:::tbl
  n28[("jmtba_values")]:::tbl
  n29[("monthly_publications")]:::ext
  n30[("pts_snapshots")]:::tbl
  n31[("statements")]:::tbl
  n32[("topix")]:::tbl
  n33[("transcript_tags")]:::tbl
  n34[("transcripts")]:::tbl
  n35[("xbrl_contexts")]:::ext
  n36[("xbrl_element_mappings")]:::ext
  n37[("xbrl_elements")]:::ext
  n38[("xbrl_facts")]:::ext
  n39[("xbrl_filings")]:::ext
  n40[("xbrl_financials")]:::ext
  n41[("xbrl_presentation_roles")]:::ext
  n42[("xbrl_std_items")]:::ext
  n0 -.- n20
  n0 -.- n22
  n0 -.- n29
  n0 -.- n31
  n0 -.- n39
  n1 -.- n22
  n2 -.- n21
  n2 -.- n31
  n3 -.- n23
  n4 -.- n20
  n4 -.- n30
  n5 -.- n20
  n5 -.- n22
  n5 -.- n32
  n6 -.- n26
  n7 -.- n24
  n7 -.- n25
  n7 -.- n27
  n7 -.- n28
  n8 -.- n24
  n8 -.- n25
  n8 -.- n27
  n8 -.- n28
  n9 -.- n33
  n9 -.- n34
  n10 -.- n19
  n11 -.- n19
  n12 -.- n19
  n13 -.- n19
  n14 -.- n19
  n15 -.- n19
  n16 -.- n20
  n16 -.- n21
  n16 -.- n31
  n17 -.- n20
  n17 --> n23
  n17 -.- n31
  n17 -.- n35
  n17 -.- n36
  n17 -.- n37
  n17 -.- n38
  n17 -.- n39
  n17 -.- n40
  n17 -.- n41
  n17 -.- n42
  n18 -.- n20
  n18 --> n23
  n18 -.- n31
  n18 -.- n35
  n18 -.- n36
  n18 -.- n37
  n18 -.- n38
  n18 -.- n39
  n18 -.- n40
  n18 -.- n41
  n18 -.- n42
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| API | 書き込み | 読み取りだけ |
|---|---|---|
| `GET /api/chart/{code}` |  | `daily_prices`, `earnings_events`, `monthly_publications`, `statements`, `stocks`, `xbrl_filings` |
| `GET /api/earnings-performance/{code}` |  | `earnings_events` |
| `GET /api/earnings/calendar` |  | `earnings_date_pubs`, `statements`, `stocks` |
| `GET /api/models` |  | `fin_models`, `stocks` |
| `GET /api/pts` |  | `daily_prices`, `pts_snapshots` |
| `GET /api/ranking/earnings-perf` |  | `daily_prices`, `earnings_events`, `stocks`, `topix` |
| `GET /api/screener` |  | `indicators`, `stocks` |
| `GET /api/stats` |  | `fred_observations`, `fred_series`, `jmtba_releases`, `jmtba_values` |
| `GET /api/stats/{series_id}` |  | `fred_observations`, `fred_series`, `jmtba_releases`, `jmtba_values` |
| `GET /api/stock/transcripts/{doc_id}` |  | `transcript_tags`, `transcripts` |
| `GET /api/stock/{code}/decks` |  | `briefing_documents`, `stocks` |
| `GET /api/stock/{code}/decks/search` |  | `briefing_documents`, `stocks` |
| `GET /api/stock/{code}/decks/{key}` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pages/{page}` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pages/{page}/image` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pdf` |  | `briefing_documents` |
| `GET /api/stock/{code}/overview` |  | `daily_prices`, `earnings_date_pubs`, `statements`, `stocks` |
| `PATCH /api/stock/{code}/model` | `fin_models` | `daily_prices`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_std_items` |
| `PUT /api/stock/{code}/model` | `fin_models` | `daily_prices`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_std_items` |

## テーブル

ほかの機能のバッチ・API も含めて、その表を読み書きするバッチ・API。

### briefing_documents

- 書き込み: `jobs/market/briefing_offsite.py`, `jobs/market/homepage_briefing.py`, `jobs/market/tdnet_briefing_r2.py`
- 読み取りだけ: `jobs/market/briefing_index.py`, `GET /api/stock/{code}/decks`, `GET /api/stock/{code}/decks/search`, `GET /api/stock/{code}/decks/{key}`, `GET /api/stock/{code}/decks/{key}/pages/{page}`, `GET /api/stock/{code}/decks/{key}/pages/{page}/image`, `GET /api/stock/{code}/decks/{key}/pdf`

### company_excel_urls

- 書き込み: `jobs/market/company_excel.py`
- 読み取りだけ: （観測なし）

### company_excel_versions

- 書き込み: `jobs/market/company_excel.py`
- 読み取りだけ: （観測なし）

### daily_prices

- 書き込み: `jobs/market/run_batch.py`, `jobs/ops/rebuild_daily_prices.py（共通・運用）`
- 読み取りだけ: `jobs/paper_trade/settle.py（共通・運用）`, `GET /api/chart/{code}`, `GET /api/earnings（XBRL・決算書類）`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/holders/{edinet}（EDINET・大量保有）`, `GET /api/pts`, `GET /api/ranking/earnings-perf`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/model/context（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `GET /api/stock/{code}/overview`, `PATCH /api/stock/{code}/model`, `PUT /api/stock/{code}/model`

### data_versions

- 書き込み: （観測なし）
- 読み取りだけ: `GET /api/v1/tables（月次）`

### earnings_date_fetches

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/earnings（XBRL・決算書類）`

### earnings_date_pubs

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/earnings（XBRL・決算書類）`, `GET /api/earnings/calendar`, `GET /api/stock/{code}/overview`

### earnings_events

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `jobs/market/company_excel.py`, `jobs/market/homepage_briefing.py`, `GET /api/chart/{code}`, `GET /api/earnings-performance/{code}`, `GET /api/ranking/earnings-perf`

### fin_models

- 書き込み: `jobs/migrate.py（共通・運用）`, `PATCH /api/stock/{code}/model`, `PUT /api/stock/{code}/model`
- 読み取りだけ: `GET /api/models`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`

### fred_observations

- 書き込み: `jobs/fred.py（共通・運用）`
- 読み取りだけ: `GET /api/stats`, `GET /api/stats/{series_id}`

### fred_series

- 書き込み: `jobs/fred.py（共通・運用）`
- 読み取りだけ: `GET /api/stats`, `GET /api/stats/{series_id}`

### fx_rates

- 書き込み: `jobs/fx_rates.py（共通・運用）`
- 読み取りだけ: （観測なし）

### homepages

- 書き込み: `jobs/market/homepages.py`
- 読み取りだけ: （観測なし）

### indicators

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/screener`

### jmtba_releases

- 書き込み: `jobs/jmtba.py（共通・運用）`
- 読み取りだけ: `GET /api/stats`, `GET /api/stats/{series_id}`

### jmtba_values

- 書き込み: `jobs/jmtba.py（共通・運用）`
- 読み取りだけ: `GET /api/stats`, `GET /api/stats/{series_id}`

### pts_snapshots

- 書き込み: `jobs/market/pts_snapshot.py`
- 読み取りだけ: `GET /api/earnings（XBRL・決算書類）`, `GET /api/pts`

### statements

- 書き込み: `jobs/market/run_batch.py`, `jobs/xbrl/xbrl_statements.py（XBRL・決算書類）`
- 読み取りだけ: `jobs/corpus/timely.py（共通・運用）`, `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/market/check_demo.py`, `jobs/market/homepages.py`, `jobs/monthly/ir_monthly_html_ingest.py（月次）`, `jobs/monthly/ir_monthly_json_ingest.py（月次）`, `jobs/monthly/ir_monthly_xls_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_pdf_ingest.py（月次）`, `jobs/paper_trade/settle.py（共通・運用）`, `jobs/xbrl/pdf_segments.py（XBRL・決算書類）`, `jobs/xbrl/tdnet_pdf_ingest.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_normalize.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_parse.py（XBRL・決算書類）`, `GET /api/chart/{code}`, `GET /api/earnings（XBRL・決算書類）`, `GET /api/earnings/calendar`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/stock/{code}/customers（XBRL・決算書類）`, `GET /api/stock/{code}/financials（XBRL・決算書類）`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/model/context（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `GET /api/stock/{code}/overview`, `GET /api/stock/{code}/regions（XBRL・決算書類）`, `GET /api/stock/{code}/segments（XBRL・決算書類）`, `PATCH /api/stock/{code}/model`, `POST /api/v1/tables/{code}/ingest（月次）`, `PUT /api/stock/{code}/model`

### stocks

- 書き込み: `jobs/edinet/edinet_codes.py（EDINET・大量保有）`, `jobs/market/run_batch.py`
- 読み取りだけ: `jobs/corpus/logmi.py（共通・運用）`, `jobs/edinet/edinet_buybacks.py（EDINET・大量保有）`, `jobs/edinet/edinet_documents.py（EDINET・大量保有）`, `jobs/edinet/edinet_large_holdings.py（EDINET・大量保有）`, `jobs/edinet/edinet_tender_offers.py（EDINET・大量保有）`, `jobs/market/check_demo.py`, `jobs/market/tanshin_covers.py`, `jobs/migrate.py（共通・運用）`, `jobs/monthly/ir_monthly_html_ingest.py（月次）`, `jobs/monthly/ir_monthly_html_r2.py（月次）`, `jobs/monthly/ir_monthly_json_ingest.py（月次）`, `jobs/monthly/ir_monthly_r2.py（月次）`, `jobs/monthly/ir_monthly_xls_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_pdf_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_r2.py（月次）`, `jobs/xbrl/tdnet_pdf_ingest.py（XBRL・決算書類）`, `jobs/xbrl/tdnet_xbrl_r2.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_parse.py（XBRL・決算書類）`, `DELETE /api/v1/tables/{code}/{year}/elements（月次）`, `GET /api/chart/{code}`, `GET /api/earnings（XBRL・決算書類）`, `GET /api/earnings/calendar`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/holders/activity（EDINET・大量保有）`, `GET /api/holders/search（EDINET・大量保有）`, `GET /api/holders/{edinet}（EDINET・大量保有）`, `GET /api/models`, `GET /api/ranking/earnings-perf`, `GET /api/screener`, `GET /api/stock/{code}/customers（XBRL・決算書類）`, `GET /api/stock/{code}/decks`, `GET /api/stock/{code}/decks/search`, `GET /api/stock/{code}/facilities（EDINET・大量保有）`, `GET /api/stock/{code}/filings（XBRL・決算書類）`, `GET /api/stock/{code}/financials（XBRL・決算書類）`, `GET /api/stock/{code}/holders（EDINET・大量保有）`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/model/context（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `GET /api/stock/{code}/overview`, `GET /api/stock/{code}/regions（XBRL・決算書類）`, `GET /api/stock/{code}/segments（XBRL・決算書類）`, `GET /api/stocks/search（EDINET・大量保有）`, `GET /api/v1/tables（月次）`, `PATCH /api/stock/{code}/model`, `POST /api/v1/tables/{code}/ingest（月次）`, `POST /api/v1/tables/{code}/{year}/elements（月次）`, `PUT /api/stock/{code}/model`, `PUT /api/v1/tables/{code}/industry（月次）`, `PUT /api/v1/tables/{code}/{year}/doc（月次）`, `PUT /api/v1/tables/{code}/{year}/elements（月次）`, `PUT /api/v1/tables/{code}/{year}/values（月次）`, `PUT /api/v1/tables/{code}/{year}/values/batch（月次）`

### tanshin_covers

- 書き込み: `jobs/market/tanshin_covers.py`
- 読み取りだけ: `jobs/market/company_excel.py`, `jobs/market/homepage_briefing.py`

### topix

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `jobs/paper_trade/settle.py（共通・運用）`, `GET /api/ranking/earnings-perf`

### transcript_tags

- 書き込み: `jobs/corpus/logmi.py（共通・運用）`
- 読み取りだけ: `GET /api/stock/transcripts/{doc_id}`, `GET /api/stock/{code}/filings（XBRL・決算書類）`

### transcripts

- 書き込み: `jobs/corpus/logmi.py（共通・運用）`
- 読み取りだけ: `GET /api/stock/transcripts/{doc_id}`, `GET /api/stock/{code}/filings（XBRL・決算書類）`
