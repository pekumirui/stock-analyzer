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
  n1["market/briefing_ocr.py"]:::job
  n2["market/briefing_offsite.py"]:::job
  n3["market/check_demo.py"]:::job
  n4["market/company_excel.py"]:::job
  n5["market/homepage_briefing.py"]:::job
  n6["market/homepages.py"]:::job
  n7["market/intraday_1m.py"]:::job
  n8["market/pts_snapshot.py"]:::job
  n9["market/run_batch.py"]:::job
  n10["market/tanshin_covers.py"]:::job
  n11["market/tdnet_briefing_r2.py"]:::job
  n12[("briefing_documents")]:::tbl
  n13[("company_excel_urls")]:::tbl
  n14[("company_excel_versions")]:::tbl
  n15[("daily_prices")]:::tbl
  n16[("earnings_date_fetches")]:::tbl
  n17[("earnings_date_pubs")]:::tbl
  n18[("earnings_events")]:::tbl
  n19[("homepages")]:::tbl
  n20[("index_bars")]:::tbl
  n21[("indicators")]:::tbl
  n22[("lending_fees")]:::tbl
  n23[("lending_stops")]:::tbl
  n24[("margin_alerts")]:::tbl
  n25[("margin_balances")]:::tbl
  n26[("market_breadth_daily")]:::tbl
  n27[("market_index_daily")]:::tbl
  n28[("pts_snapshots")]:::tbl
  n29[("screen_metrics")]:::tbl
  n30[("sector_short_selling")]:::tbl
  n31[("short_positions")]:::tbl
  n32[("statements")]:::tbl
  n33[("stock_class_intervals")]:::tbl
  n34[("stocks")]:::tbl
  n35[("tanshin_covers")]:::tbl
  n36[("tdnet_pdf_documents")]:::ext
  n37[("topix")]:::tbl
  n38[("xbrl_documents")]:::ext
  n39[("xbrl_element_mappings")]:::ext
  n40[("xbrl_elements")]:::ext
  n41[("xbrl_facts")]:::ext
  n42[("xbrl_filings")]:::ext
  n43[("xbrl_financials")]:::ext
  n44[("xbrl_std_items")]:::ext
  n0 -.- n12
  n1 -.- n12
  n2 --> n12
  n3 -.- n32
  n4 --> n13
  n4 --> n14
  n4 -.- n18
  n4 -.- n35
  n5 --> n12
  n5 -.- n18
  n5 -.- n35
  n6 --> n19
  n6 -.- n32
  n6 -.- n36
  n6 -.- n40
  n6 -.- n41
  n6 -.- n42
  n7 -.- n15
  n8 --> n28
  n9 --> n15
  n9 --> n16
  n9 --> n17
  n9 --> n18
  n9 --> n20
  n9 --> n21
  n9 --> n22
  n9 --> n23
  n9 --> n24
  n9 --> n25
  n9 --> n26
  n9 --> n27
  n9 --> n29
  n9 --> n30
  n9 --> n31
  n9 --> n32
  n9 --> n33
  n9 --> n34
  n9 --> n37
  n9 -.- n39
  n9 -.- n42
  n9 -.- n43
  n9 -.- n44
  n10 --> n35
  n10 -.- n36
  n10 -.- n38
  n10 -.- n42
  n11 --> n12
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| バッチ | 書き込み | 読み取りだけ |
|---|---|---|
| `jobs/market/briefing_index.py` |  | `briefing_documents` |
| `jobs/market/briefing_ocr.py` |  | `briefing_documents` |
| `jobs/market/briefing_offsite.py` | `briefing_documents` |  |
| `jobs/market/check_demo.py` |  | `statements`, `stocks` |
| `jobs/market/company_excel.py` | `company_excel_urls`, `company_excel_versions` | `earnings_events`, `tanshin_covers` |
| `jobs/market/homepage_briefing.py` | `briefing_documents` | `earnings_events`, `tanshin_covers` |
| `jobs/market/homepages.py` | `homepages` | `statements`, `tdnet_pdf_documents`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings` |
| `jobs/market/intraday_1m.py` |  | `daily_prices`, `stocks` |
| `jobs/market/pts_snapshot.py` | `pts_snapshots` |  |
| `jobs/market/run_batch.py` | `daily_prices`, `earnings_date_fetches`, `earnings_date_pubs`, `earnings_events`, `index_bars`, `indicators`, `lending_fees`, `lending_stops`, `margin_alerts`, `margin_balances`, `market_breadth_daily`, `market_index_daily`, `screen_metrics`, `sector_short_selling`, `short_positions`, `statements`, `stock_class_intervals`, `stocks`, `topix` | `xbrl_element_mappings`, `xbrl_filings`, `xbrl_financials`, `xbrl_std_items` |
| `jobs/market/tanshin_covers.py` | `tanshin_covers` | `stocks`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/market/tdnet_briefing_r2.py` | `briefing_documents` |  |

## API

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["DELETE /api/ranking/limit-reasons/{reason_id}"]:::api
  n1["DELETE /api/stock/{code}/reports/{report_id}"]:::api
  n2["GET /api/chart/{code}"]:::api
  n3["GET /api/earnings-performance/{code}"]:::api
  n4["GET /api/earnings/calendar"]:::api
  n5["GET /api/market/breadth"]:::api
  n6["GET /api/market/heatmap"]:::api
  n7["GET /api/market/indices"]:::api
  n8["GET /api/models"]:::api
  n9["GET /api/pts"]:::api
  n10["GET /api/ranking/dates"]:::api
  n11["GET /api/ranking/earnings-perf"]:::api
  n12["GET /api/ranking/limit-reasons"]:::api
  n13["GET /api/ranking/price"]:::api
  n14["GET /api/screener"]:::api
  n15["GET /api/screener/dividend-raises"]:::api
  n16["GET /api/stats"]:::api
  n17["GET /api/stats/{series_id}"]:::api
  n18["GET /api/stock/transcripts/{doc_id}"]:::api
  n19["GET /api/stock/{code}/decks"]:::api
  n20["GET /api/stock/{code}/decks/search"]:::api
  n21["GET /api/stock/{code}/decks/{key}"]:::api
  n22["GET /api/stock/{code}/decks/{key}/pages/{page}"]:::api
  n23["GET /api/stock/{code}/decks/{key}/pages/{page}/image"]:::api
  n24["GET /api/stock/{code}/decks/{key}/pdf"]:::api
  n25["GET /api/stock/{code}/overview"]:::api
  n26["GET /api/stock/{code}/reports"]:::api
  n27["GET /api/stock/{code}/reports/{report_id}"]:::api
  n28["PATCH /api/stock/{code}/model"]:::api
  n29["PATCH /api/stock/{code}/reports"]:::api
  n30["POST /api/ranking/limit-reasons"]:::api
  n31["POST /api/stock/{code}/reports"]:::api
  n32["PUT /api/stock/{code}/model"]:::api
  n33[("boj_observations")]:::tbl
  n34[("boj_series")]:::tbl
  n35[("briefing_documents")]:::tbl
  n36[("daily_prices")]:::tbl
  n37[("earnings_date_pubs")]:::tbl
  n38[("earnings_events")]:::tbl
  n39[("edinet_documents")]:::ext
  n40[("fin_model_reports")]:::tbl
  n41[("fin_models")]:::tbl
  n42[("fred_observations")]:::tbl
  n43[("fred_series")]:::tbl
  n44[("index_bars")]:::tbl
  n45[("indicators")]:::tbl
  n46[("jmtba_releases")]:::tbl
  n47[("jmtba_values")]:::tbl
  n48[("lending_fees")]:::tbl
  n49[("limit_move_reasons")]:::tbl
  n50[("margin_alerts")]:::tbl
  n51[("margin_balances")]:::tbl
  n52[("market_breadth_daily")]:::tbl
  n53[("market_index_daily")]:::tbl
  n54[("monthly_publications")]:::ext
  n55[("pts_snapshots")]:::tbl
  n56[("short_positions")]:::tbl
  n57[("statements")]:::tbl
  n58[("stock_class_intervals")]:::tbl
  n59[("tdnet_disclosures")]:::ext
  n60[("topix")]:::tbl
  n61[("transcript_tags")]:::tbl
  n62[("transcripts")]:::tbl
  n63[("xbrl_contexts")]:::ext
  n64[("xbrl_element_mappings")]:::ext
  n65[("xbrl_elements")]:::ext
  n66[("xbrl_facts")]:::ext
  n67[("xbrl_filings")]:::ext
  n68[("xbrl_financials")]:::ext
  n69[("xbrl_presentation_roles")]:::ext
  n70[("xbrl_segments")]:::ext
  n71[("xbrl_std_items")]:::ext
  n0 --> n49
  n1 --> n40
  n2 -.- n36
  n2 -.- n38
  n2 -.- n54
  n2 -.- n57
  n2 -.- n67
  n3 -.- n38
  n4 -.- n37
  n4 -.- n57
  n5 -.- n44
  n5 -.- n52
  n5 -.- n60
  n6 -.- n36
  n6 -.- n53
  n7 -.- n53
  n7 -.- n60
  n8 -.- n41
  n9 -.- n36
  n9 -.- n55
  n10 -.- n36
  n11 -.- n36
  n11 -.- n38
  n11 -.- n60
  n12 -.- n36
  n12 -.- n49
  n12 -.- n58
  n12 -.- n59
  n13 -.- n36
  n13 -.- n49
  n13 -.- n58
  n14 -.- n45
  n15 -.- n36
  n15 -.- n57
  n16 -.- n33
  n16 -.- n34
  n16 -.- n42
  n16 -.- n43
  n16 -.- n46
  n16 -.- n47
  n17 -.- n33
  n17 -.- n34
  n17 -.- n42
  n17 -.- n43
  n17 -.- n46
  n17 -.- n47
  n18 -.- n61
  n18 -.- n62
  n19 -.- n35
  n20 -.- n35
  n21 -.- n35
  n22 -.- n35
  n23 -.- n35
  n24 -.- n35
  n25 -.- n36
  n25 -.- n37
  n25 -.- n48
  n25 -.- n50
  n25 -.- n51
  n25 -.- n56
  n25 -.- n57
  n25 -.- n58
  n25 -.- n60
  n26 -.- n40
  n27 -.- n40
  n28 -.- n36
  n28 -.- n39
  n28 --> n41
  n28 -.- n57
  n28 -.- n63
  n28 -.- n64
  n28 -.- n65
  n28 -.- n66
  n28 -.- n67
  n28 -.- n68
  n28 -.- n69
  n28 -.- n70
  n28 -.- n71
  n29 --> n40
  n29 -.- n41
  n30 -.- n36
  n30 --> n49
  n31 --> n40
  n31 -.- n41
  n32 -.- n36
  n32 -.- n39
  n32 --> n41
  n32 -.- n57
  n32 -.- n63
  n32 -.- n64
  n32 -.- n65
  n32 -.- n66
  n32 -.- n67
  n32 -.- n68
  n32 -.- n69
  n32 -.- n70
  n32 -.- n71
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| API | 書き込み | 読み取りだけ |
|---|---|---|
| `DELETE /api/ranking/limit-reasons/{reason_id}` | `limit_move_reasons` |  |
| `DELETE /api/stock/{code}/reports/{report_id}` | `fin_model_reports` |  |
| `GET /api/chart/{code}` |  | `daily_prices`, `earnings_events`, `monthly_publications`, `statements`, `stocks`, `xbrl_filings` |
| `GET /api/earnings-performance/{code}` |  | `earnings_events` |
| `GET /api/earnings/calendar` |  | `earnings_date_pubs`, `statements`, `stocks` |
| `GET /api/market/breadth` |  | `index_bars`, `market_breadth_daily`, `topix` |
| `GET /api/market/heatmap` |  | `daily_prices`, `market_index_daily`, `stocks` |
| `GET /api/market/indices` |  | `market_index_daily`, `topix` |
| `GET /api/models` |  | `fin_models`, `stocks` |
| `GET /api/pts` |  | `daily_prices`, `pts_snapshots` |
| `GET /api/ranking/dates` |  | `daily_prices` |
| `GET /api/ranking/earnings-perf` |  | `daily_prices`, `earnings_events`, `stocks`, `topix` |
| `GET /api/ranking/limit-reasons` |  | `daily_prices`, `limit_move_reasons`, `stock_class_intervals`, `stocks`, `tdnet_disclosures` |
| `GET /api/ranking/price` |  | `daily_prices`, `limit_move_reasons`, `stock_class_intervals`, `stocks` |
| `GET /api/screener` |  | `indicators`, `stocks` |
| `GET /api/screener/dividend-raises` |  | `daily_prices`, `statements`, `stocks` |
| `GET /api/stats` |  | `boj_observations`, `boj_series`, `fred_observations`, `fred_series`, `jmtba_releases`, `jmtba_values` |
| `GET /api/stats/{series_id}` |  | `boj_observations`, `boj_series`, `fred_observations`, `fred_series`, `jmtba_releases`, `jmtba_values` |
| `GET /api/stock/transcripts/{doc_id}` |  | `transcript_tags`, `transcripts` |
| `GET /api/stock/{code}/decks` |  | `briefing_documents`, `stocks` |
| `GET /api/stock/{code}/decks/search` |  | `briefing_documents`, `stocks` |
| `GET /api/stock/{code}/decks/{key}` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pages/{page}` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pages/{page}/image` |  | `briefing_documents` |
| `GET /api/stock/{code}/decks/{key}/pdf` |  | `briefing_documents` |
| `GET /api/stock/{code}/overview` |  | `daily_prices`, `earnings_date_pubs`, `lending_fees`, `margin_alerts`, `margin_balances`, `short_positions`, `statements`, `stock_class_intervals`, `stocks`, `topix` |
| `GET /api/stock/{code}/reports` |  | `fin_model_reports` |
| `GET /api/stock/{code}/reports/{report_id}` |  | `fin_model_reports` |
| `PATCH /api/stock/{code}/model` | `fin_models` | `daily_prices`, `edinet_documents`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_segments`, `xbrl_std_items` |
| `PATCH /api/stock/{code}/reports` | `fin_model_reports` | `fin_models` |
| `POST /api/ranking/limit-reasons` | `limit_move_reasons` | `daily_prices` |
| `POST /api/stock/{code}/reports` | `fin_model_reports` | `fin_models` |
| `PUT /api/stock/{code}/model` | `fin_models` | `daily_prices`, `edinet_documents`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_segments`, `xbrl_std_items` |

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
- 読み取りだけ: `jobs/corpus/timely.py（共通・運用）`, `jobs/corpus/timely_pdf.py（共通・運用）`, `jobs/corpus/timely_pdf_irbank.py（共通・運用）`, `jobs/market/briefing_index.py`, `jobs/market/briefing_ocr.py`, `GET /api/stock/{code}/decks`, `GET /api/stock/{code}/decks/search`, `GET /api/stock/{code}/decks/{key}`, `GET /api/stock/{code}/decks/{key}/pages/{page}`, `GET /api/stock/{code}/decks/{key}/pages/{page}/image`, `GET /api/stock/{code}/decks/{key}/pdf`

### company_excel_urls

- 書き込み: `jobs/market/company_excel.py`
- 読み取りだけ: （観測なし）

### company_excel_versions

- 書き込み: `jobs/market/company_excel.py`
- 読み取りだけ: （観測なし）

### daily_prices

- 書き込み: `jobs/market/run_batch.py`, `jobs/ops/rebuild_daily_prices.py（共通・運用）`
- 読み取りだけ: `jobs/market/intraday_1m.py`, `jobs/paper_trade/settle.py（共通・運用）`, `GET /api/chart/{code}`, `GET /api/earnings（XBRL・決算書類）`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/holders/{edinet}（EDINET・大量保有）`, `GET /api/market/heatmap`, `GET /api/pts`, `GET /api/ranking/dates`, `GET /api/ranking/earnings-perf`, `GET /api/ranking/limit-reasons`, `GET /api/ranking/price`, `GET /api/screener/dividend-raises`, `GET /api/stock/{code}/holders（EDINET・大量保有）`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/model/context（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `GET /api/stock/{code}/overview`, `PATCH /api/stock/{code}/model`, `POST /api/ranking/limit-reasons`, `PUT /api/stock/{code}/model`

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

- 書き込み: `DELETE /api/stock/{code}/reports/{report_id}`, `PATCH /api/stock/{code}/reports`, `POST /api/stock/{code}/reports`
- 読み取りだけ: `GET /api/stock/{code}/reports`, `GET /api/stock/{code}/reports/{report_id}`

### fin_models

- 書き込み: `PATCH /api/stock/{code}/model`, `PUT /api/stock/{code}/model`
- 読み取りだけ: `GET /api/models`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `PATCH /api/stock/{code}/reports`, `POST /api/stock/{code}/reports`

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

### index_bars

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/market/breadth`

### indicators

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/screener`

### jmtba_releases

- 書き込み: `jobs/jmtba.py（共通・運用）`
- 読み取りだけ: `GET /api/stats`, `GET /api/stats/{series_id}`

### jmtba_values

- 書き込み: `jobs/jmtba.py（共通・運用）`
- 読み取りだけ: `GET /api/stats`, `GET /api/stats/{series_id}`

### lending_fees

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `jobs/paper_trade/settle.py（共通・運用）`, `GET /api/stock/{code}/overview`

### lending_stops

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `jobs/paper_trade/settle.py（共通・運用）`

### limit_move_reasons

- 書き込み: `DELETE /api/ranking/limit-reasons/{reason_id}`, `POST /api/ranking/limit-reasons`
- 読み取りだけ: `GET /api/ranking/limit-reasons`, `GET /api/ranking/price`

### margin_alerts

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `jobs/paper_trade/settle.py（共通・運用）`, `GET /api/stock/{code}/overview`

### margin_balances

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/stock/{code}/overview`

### market_breadth_daily

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/market/breadth`

### market_index_daily

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/market/heatmap`, `GET /api/market/indices`

### pts_snapshots

- 書き込み: `jobs/market/pts_snapshot.py`
- 読み取りだけ: `GET /api/earnings（XBRL・決算書類）`, `GET /api/pts`

### screen_metrics

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: （観測なし）

### sector_short_selling

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: （観測なし）

### short_positions

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `GET /api/stock/{code}/overview`

### statements

- 書き込み: `jobs/market/run_batch.py`, `jobs/xbrl/xbrl_statements.py（XBRL・決算書類）`
- 読み取りだけ: `jobs/corpus/timely.py（共通・運用）`, `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/market/check_demo.py`, `jobs/market/homepages.py`, `jobs/monthly/ir_monthly_html_ingest.py（月次）`, `jobs/monthly/ir_monthly_html_r2.py（月次）`, `jobs/monthly/ir_monthly_json_ingest.py（月次）`, `jobs/monthly/ir_monthly_xls_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_pdf_ingest.py（月次）`, `jobs/ops/bulk_files.py（共通・運用）`, `jobs/paper_trade/settle.py（共通・運用）`, `jobs/xbrl/pdf_segments.py（XBRL・決算書類）`, `jobs/xbrl/tdnet_pdf_ingest.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_gap.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_normalize.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_parse.py（XBRL・決算書類）`, `GET /api/chart/{code}`, `GET /api/earnings（XBRL・決算書類）`, `GET /api/earnings/calendar`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/screener/dividend-raises`, `GET /api/stock/{code}/customers（XBRL・決算書類）`, `GET /api/stock/{code}/financials（XBRL・決算書類）`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/model/context（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `GET /api/stock/{code}/overview`, `GET /api/stock/{code}/regions（XBRL・決算書類）`, `GET /api/stock/{code}/segments（XBRL・決算書類）`, `PATCH /api/stock/{code}/model`, `POST /api/v1/tables/{code}/ingest（月次）`, `PUT /api/stock/{code}/model`

### stock_class_intervals

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `jobs/paper_trade/settle.py（共通・運用）`, `GET /api/ranking/limit-reasons`, `GET /api/ranking/price`, `GET /api/stock/{code}/overview`

### stocks

- 書き込み: `jobs/edinet/edinet_codes.py（EDINET・大量保有）`, `jobs/market/run_batch.py`
- 読み取りだけ: `jobs/corpus/logmi.py（共通・運用）`, `jobs/corpus/timely_list_irbank.py（共通・運用）`, `jobs/corpus/timely_pdf.py（共通・運用）`, `jobs/corpus/timely_pdf_irbank.py（共通・運用）`, `jobs/edinet/edinet_buybacks.py（EDINET・大量保有）`, `jobs/edinet/edinet_documents.py（EDINET・大量保有）`, `jobs/edinet/edinet_large_holdings.py（EDINET・大量保有）`, `jobs/edinet/edinet_tender_offers.py（EDINET・大量保有）`, `jobs/market/check_demo.py`, `jobs/market/intraday_1m.py`, `jobs/market/tanshin_covers.py`, `jobs/monthly/ir_monthly_html_ingest.py（月次）`, `jobs/monthly/ir_monthly_html_r2.py（月次）`, `jobs/monthly/ir_monthly_json_ingest.py（月次）`, `jobs/monthly/ir_monthly_r2.py（月次）`, `jobs/monthly/ir_monthly_xls_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_pdf_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_r2.py（月次）`, `jobs/paper_trade/settle.py（共通・運用）`, `jobs/xbrl/tdnet_pdf_ingest.py（XBRL・決算書類）`, `jobs/xbrl/tdnet_xbrl_r2.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_gap.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_parse.py（XBRL・決算書類）`, `DELETE /api/v1/tables/{code}/{year}/elements（月次）`, `GET /api/chart/{code}`, `GET /api/earnings（XBRL・決算書類）`, `GET /api/earnings/calendar`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/holders/activity（EDINET・大量保有）`, `GET /api/holders/search（EDINET・大量保有）`, `GET /api/holders/{edinet}（EDINET・大量保有）`, `GET /api/market/heatmap`, `GET /api/models`, `GET /api/ranking/earnings-perf`, `GET /api/ranking/limit-reasons`, `GET /api/ranking/price`, `GET /api/screener`, `GET /api/screener/dividend-raises`, `GET /api/stock/{code}/customers（XBRL・決算書類）`, `GET /api/stock/{code}/decks`, `GET /api/stock/{code}/decks/search`, `GET /api/stock/{code}/facilities（EDINET・大量保有）`, `GET /api/stock/{code}/filings（XBRL・決算書類）`, `GET /api/stock/{code}/financials（XBRL・決算書類）`, `GET /api/stock/{code}/holders（EDINET・大量保有）`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/model/context（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `GET /api/stock/{code}/overview`, `GET /api/stock/{code}/regions（XBRL・決算書類）`, `GET /api/stock/{code}/segments（XBRL・決算書類）`, `GET /api/stocks/search（EDINET・大量保有）`, `GET /api/v1/tables（月次）`, `PATCH /api/stock/{code}/model`, `POST /api/v1/tables/{code}/ingest（月次）`, `POST /api/v1/tables/{code}/{year}/elements（月次）`, `PUT /api/stock/{code}/model`, `PUT /api/v1/tables/{code}/industry（月次）`, `PUT /api/v1/tables/{code}/{year}/doc（月次）`, `PUT /api/v1/tables/{code}/{year}/elements（月次）`, `PUT /api/v1/tables/{code}/{year}/values（月次）`, `PUT /api/v1/tables/{code}/{year}/values/batch（月次）`

### tanshin_covers

- 書き込み: `jobs/market/tanshin_covers.py`
- 読み取りだけ: `jobs/market/company_excel.py`, `jobs/market/homepage_briefing.py`

### topix

- 書き込み: `jobs/market/run_batch.py`
- 読み取りだけ: `jobs/paper_trade/settle.py（共通・運用）`, `GET /api/market/breadth`, `GET /api/market/indices`, `GET /api/ranking/earnings-perf`, `GET /api/stock/{code}/overview`

### transcript_tags

- 書き込み: `jobs/corpus/logmi.py（共通・運用）`
- 読み取りだけ: `GET /api/stock/transcripts/{doc_id}`, `GET /api/stock/{code}/filings（XBRL・決算書類）`

### transcripts

- 書き込み: `jobs/corpus/logmi.py（共通・運用）`
- 読み取りだけ: `GET /api/stock/transcripts/{doc_id}`, `GET /api/stock/{code}/filings（XBRL・決算書類）`
