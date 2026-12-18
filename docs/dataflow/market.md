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
  n19[("market_breadth_daily")]:::tbl
  n20[("market_index_daily")]:::tbl
  n21[("pts_snapshots")]:::tbl
  n22[("statements")]:::tbl
  n23[("stock_class_intervals")]:::tbl
  n24[("stocks")]:::tbl
  n25[("tanshin_covers")]:::tbl
  n26[("tdnet_pdf_documents")]:::ext
  n27[("topix")]:::tbl
  n28[("xbrl_documents")]:::ext
  n29[("xbrl_elements")]:::ext
  n30[("xbrl_facts")]:::ext
  n31[("xbrl_filings")]:::ext
  n0 -.- n10
  n1 --> n10
  n2 -.- n22
  n3 --> n11
  n3 --> n12
  n3 -.- n16
  n3 -.- n25
  n4 --> n10
  n4 -.- n16
  n4 -.- n25
  n5 --> n17
  n5 -.- n22
  n5 -.- n26
  n5 -.- n29
  n5 -.- n30
  n5 -.- n31
  n6 --> n21
  n7 --> n13
  n7 --> n14
  n7 --> n15
  n7 --> n16
  n7 --> n18
  n7 --> n19
  n7 --> n20
  n7 --> n22
  n7 --> n23
  n7 --> n24
  n7 --> n27
  n8 --> n25
  n8 -.- n26
  n8 -.- n28
  n8 -.- n31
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
| `jobs/market/run_batch.py` | `daily_prices`, `earnings_date_fetches`, `earnings_date_pubs`, `earnings_events`, `indicators`, `market_breadth_daily`, `market_index_daily`, `statements`, `stock_class_intervals`, `stocks`, `topix` |  |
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
  n3["GET /api/market/breadth"]:::api
  n4["GET /api/market/heatmap"]:::api
  n5["GET /api/market/indices"]:::api
  n6["GET /api/models"]:::api
  n7["GET /api/pts"]:::api
  n8["GET /api/ranking/earnings-perf"]:::api
  n9["GET /api/screener"]:::api
  n10["GET /api/stats"]:::api
  n11["GET /api/stats/{series_id}"]:::api
  n12["GET /api/stock/transcripts/{doc_id}"]:::api
  n13["GET /api/stock/{code}/decks"]:::api
  n14["GET /api/stock/{code}/decks/search"]:::api
  n15["GET /api/stock/{code}/decks/{key}"]:::api
  n16["GET /api/stock/{code}/decks/{key}/pages/{page}"]:::api
  n17["GET /api/stock/{code}/decks/{key}/pages/{page}/image"]:::api
  n18["GET /api/stock/{code}/decks/{key}/pdf"]:::api
  n19["GET /api/stock/{code}/overview"]:::api
  n20["GET /api/stock/{code}/reports"]:::api
  n21["GET /api/stock/{code}/reports/{report_id}"]:::api
  n22["PATCH /api/stock/{code}/model"]:::api
  n23["POST /api/stock/{code}/reports"]:::api
  n24["PUT /api/stock/{code}/model"]:::api
  n25[("boj_observations")]:::tbl
  n26[("boj_series")]:::tbl
  n27[("briefing_documents")]:::tbl
  n28[("daily_prices")]:::tbl
  n29[("earnings_date_pubs")]:::tbl
  n30[("earnings_events")]:::tbl
  n31[("fin_model_reports")]:::tbl
  n32[("fin_models")]:::tbl
  n33[("fred_observations")]:::tbl
  n34[("fred_series")]:::tbl
  n35[("indicators")]:::tbl
  n36[("jmtba_releases")]:::tbl
  n37[("jmtba_values")]:::tbl
  n38[("market_breadth_daily")]:::tbl
  n39[("market_index_daily")]:::tbl
  n40[("monthly_publications")]:::ext
  n41[("pts_snapshots")]:::tbl
  n42[("statements")]:::tbl
  n43[("topix")]:::tbl
  n44[("transcript_tags")]:::tbl
  n45[("transcripts")]:::tbl
  n46[("xbrl_contexts")]:::ext
  n47[("xbrl_element_mappings")]:::ext
  n48[("xbrl_elements")]:::ext
  n49[("xbrl_facts")]:::ext
  n50[("xbrl_filings")]:::ext
  n51[("xbrl_financials")]:::ext
  n52[("xbrl_presentation_roles")]:::ext
  n53[("xbrl_std_items")]:::ext
  n0 -.- n28
  n0 -.- n30
  n0 -.- n40
  n0 -.- n42
  n0 -.- n50
  n1 -.- n30
  n2 -.- n29
  n2 -.- n42
  n3 -.- n38
  n3 -.- n43
  n4 -.- n28
  n4 -.- n39
  n5 -.- n39
  n5 -.- n43
  n6 -.- n32
  n7 -.- n28
  n7 -.- n41
  n8 -.- n28
  n8 -.- n30
  n8 -.- n43
  n9 -.- n35
  n10 -.- n25
  n10 -.- n26
  n10 -.- n33
  n10 -.- n34
  n10 -.- n36
  n10 -.- n37
  n11 -.- n25
  n11 -.- n26
  n11 -.- n33
  n11 -.- n34
  n11 -.- n36
  n11 -.- n37
  n12 -.- n44
  n12 -.- n45
  n13 -.- n27
  n14 -.- n27
  n15 -.- n27
  n16 -.- n27
  n17 -.- n27
  n18 -.- n27
  n19 -.- n28
  n19 -.- n29
  n19 -.- n42
  n20 -.- n31
  n21 -.- n31
  n22 -.- n28
  n22 --> n32
  n22 -.- n42
  n22 -.- n46
  n22 -.- n47
  n22 -.- n48
  n22 -.- n49
  n22 -.- n50
  n22 -.- n51
  n22 -.- n52
  n22 -.- n53
  n23 --> n31
  n23 -.- n32
  n24 -.- n28
  n24 --> n32
  n24 -.- n42
  n24 -.- n46
  n24 -.- n47
  n24 -.- n48
  n24 -.- n49
  n24 -.- n50
  n24 -.- n51
  n24 -.- n52
  n24 -.- n53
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
| `GET /api/market/breadth` |  | `market_breadth_daily`, `topix` |
| `GET /api/market/heatmap` |  | `daily_prices`, `market_index_daily`, `stocks` |
| `GET /api/market/indices` |  | `market_index_daily`, `topix` |
| `GET /api/models` |  | `fin_models`, `stocks` |
| `GET /api/pts` |  | `daily_prices`, `pts_snapshots` |
| `GET /api/ranking/earnings-perf` |  | `daily_prices`, `earnings_events`, `stocks`, `topix` |
| `GET /api/screener` |  | `indicators`, `stocks` |
| `GET /api/stats` |  | `boj_observations`, `boj_series`, `fred_observations`, `fred_series`, `jmtba_releases`, `jmtba_values` |
| `GET /api/stats/{series_id}` |  | `boj_observations`, `boj_series`, `fred_observations`, `fred_series`, `jmtba_releases`, `jmtba_values` |
| `GET /api/stock/transcripts/{doc_id}` |  | `transcript_tags`, `transcripts` |
| `GET /api/stock/{code}/decks` |  | `briefing_documents`, `stocks` |
| `GET /api/stock/{code}/decks/search` |  | `briefing_documents`, `stocks` |
| `GET /api/stock/{code}/decks/{key}` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pages/{page}` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pages/{page}/image` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pdf` |  | `briefing_documents` |
| `GET /api/stock/{code}/overview` |  | `daily_prices`, `earnings_date_pubs`, `statements`, `stocks` |
| `GET /api/stock/{code}/reports` |  | `fin_model_reports` |
| `GET /api/stock/{code}/reports/{report_id}` |  | `fin_model_reports` |
| `PATCH /api/stock/{code}/model` | `fin_models` | `daily_prices`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_std_items` |
| `POST /api/stock/{code}/reports` | `fin_model_reports` | `fin_models` |
| `PUT /api/stock/{code}/model` | `fin_models` | `daily_prices`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_std_items` |

## テーブル

ほかの機能のバッチ・API も含めて、その表を読み書きするバッチ・API。

### boj_observations

- 書き込み: `jobs/boj.py（共通・運用）`
- 読み取りだけ: `GET /api/stats`, `GET /api/stats/{series_id}`

### boj_series

- 書き込み: `jobs/boj.py（共通・運用）`
- 読み取りだけ: `GET /api/stats`, `GET /api/stats/{series_id}`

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
- 読み取りだけ: `jobs/paper_trade/settle.py（共通・運用）`, `GET /api/chart/{code}`, `GET /api/earnings（XBRL・決算書類）`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/holders/{edinet}（EDINET・大量保有）`, `GET /api/market/heatmap`, `GET /api/pts`, `GET /api/ranking/earnings-perf`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/model/context（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `GET /api/stock/{code}/overview`, `PATCH /api/stock/{code}/model`, `PUT /api/stock/{code}/model`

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

### fin_model_reports

- 書き込み: `POST /api/stock/{code}/reports`
- 読み取りだけ: `GET /api/stock/{code}/reports`, `GET /api/stock/{code}/reports/{report_id}`

### fin_models

- 書き込み: `jobs/migrate.py（共通・運用）`, `PATCH /api/stock/{code}/model`, `PUT /api/stock/{code}/model`
- 読み取りだけ: `GET /api/models`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `POST /api/stock/{code}/reports`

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

### market_breadth_daily

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/market/breadth`

### market_index_daily

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/market/heatmap`, `GET /api/market/indices`

### pts_snapshots

- 書き込み: `jobs/market/pts_snapshot.py`
- 読み取りだけ: `GET /api/earnings（XBRL・決算書類）`, `GET /api/pts`

### statements

- 書き込み: `jobs/market/run_batch.py`, `jobs/xbrl/xbrl_statements.py（XBRL・決算書類）`
- 読み取りだけ: `jobs/corpus/timely.py（共通・運用）`, `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/market/check_demo.py`, `jobs/market/homepages.py`, `jobs/monthly/ir_monthly_html_ingest.py（月次）`, `jobs/monthly/ir_monthly_json_ingest.py（月次）`, `jobs/monthly/ir_monthly_xls_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_pdf_ingest.py（月次）`, `jobs/paper_trade/settle.py（共通・運用）`, `jobs/xbrl/pdf_segments.py（XBRL・決算書類）`, `jobs/xbrl/tdnet_pdf_ingest.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_normalize.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_parse.py（XBRL・決算書類）`, `GET /api/chart/{code}`, `GET /api/earnings（XBRL・決算書類）`, `GET /api/earnings/calendar`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/stock/{code}/customers（XBRL・決算書類）`, `GET /api/stock/{code}/financials（XBRL・決算書類）`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/model/context（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `GET /api/stock/{code}/overview`, `GET /api/stock/{code}/regions（XBRL・決算書類）`, `GET /api/stock/{code}/segments（XBRL・決算書類）`, `PATCH /api/stock/{code}/model`, `POST /api/v1/tables/{code}/ingest（月次）`, `PUT /api/stock/{code}/model`

### stock_class_intervals

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: （観測なし）

### stocks

- 書き込み: `jobs/edinet/edinet_codes.py（EDINET・大量保有）`, `jobs/market/run_batch.py`
- 読み取りだけ: `jobs/corpus/logmi.py（共通・運用）`, `jobs/edinet/edinet_buybacks.py（EDINET・大量保有）`, `jobs/edinet/edinet_documents.py（EDINET・大量保有）`, `jobs/edinet/edinet_large_holdings.py（EDINET・大量保有）`, `jobs/edinet/edinet_tender_offers.py（EDINET・大量保有）`, `jobs/market/check_demo.py`, `jobs/market/tanshin_covers.py`, `jobs/migrate.py（共通・運用）`, `jobs/monthly/ir_monthly_html_ingest.py（月次）`, `jobs/monthly/ir_monthly_html_r2.py（月次）`, `jobs/monthly/ir_monthly_json_ingest.py（月次）`, `jobs/monthly/ir_monthly_r2.py（月次）`, `jobs/monthly/ir_monthly_xls_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_pdf_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_r2.py（月次）`, `jobs/xbrl/tdnet_pdf_ingest.py（XBRL・決算書類）`, `jobs/xbrl/tdnet_xbrl_r2.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_parse.py（XBRL・決算書類）`, `DELETE /api/v1/tables/{code}/{year}/elements（月次）`, `GET /api/chart/{code}`, `GET /api/earnings（XBRL・決算書類）`, `GET /api/earnings/calendar`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/holders/activity（EDINET・大量保有）`, `GET /api/holders/search（EDINET・大量保有）`, `GET /api/holders/{edinet}（EDINET・大量保有）`, `GET /api/market/heatmap`, `GET /api/models`, `GET /api/ranking/earnings-perf`, `GET /api/screener`, `GET /api/stock/{code}/customers（XBRL・決算書類）`, `GET /api/stock/{code}/decks`, `GET /api/stock/{code}/decks/search`, `GET /api/stock/{code}/facilities（EDINET・大量保有）`, `GET /api/stock/{code}/filings（XBRL・決算書類）`, `GET /api/stock/{code}/financials（XBRL・決算書類）`, `GET /api/stock/{code}/holders（EDINET・大量保有）`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/model/context（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `GET /api/stock/{code}/overview`, `GET /api/stock/{code}/regions（XBRL・決算書類）`, `GET /api/stock/{code}/segments（XBRL・決算書類）`, `GET /api/stocks/search（EDINET・大量保有）`, `GET /api/v1/tables（月次）`, `PATCH /api/stock/{code}/model`, `POST /api/v1/tables/{code}/ingest（月次）`, `POST /api/v1/tables/{code}/{year}/elements（月次）`, `PUT /api/stock/{code}/model`, `PUT /api/v1/tables/{code}/industry（月次）`, `PUT /api/v1/tables/{code}/{year}/doc（月次）`, `PUT /api/v1/tables/{code}/{year}/elements（月次）`, `PUT /api/v1/tables/{code}/{year}/values（月次）`, `PUT /api/v1/tables/{code}/{year}/values/batch（月次）`

### tanshin_covers

- 書き込み: `jobs/market/tanshin_covers.py`
- 読み取りだけ: `jobs/market/company_excel.py`, `jobs/market/homepage_briefing.py`

### topix

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `jobs/paper_trade/settle.py（共通・運用）`, `GET /api/market/breadth`, `GET /api/market/indices`, `GET /api/ranking/earnings-perf`

### transcript_tags

- 書き込み: `jobs/corpus/logmi.py（共通・運用）`
- 読み取りだけ: `GET /api/stock/transcripts/{doc_id}`, `GET /api/stock/{code}/filings（XBRL・決算書類）`

### transcripts

- 書き込み: `jobs/corpus/logmi.py（共通・運用）`
- 読み取りだけ: `GET /api/stock/transcripts/{doc_id}`, `GET /api/stock/{code}/filings（XBRL・決算書類）`
