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
  n6["market/intraday_1m.py"]:::job
  n7["market/pts_snapshot.py"]:::job
  n8["market/run_batch.py"]:::job
  n9["market/tanshin_covers.py"]:::job
  n10["market/tdnet_briefing_r2.py"]:::job
  n11[("briefing_documents")]:::tbl
  n12[("company_excel_urls")]:::tbl
  n13[("company_excel_versions")]:::tbl
  n14[("daily_prices")]:::tbl
  n15[("earnings_date_fetches")]:::tbl
  n16[("earnings_date_pubs")]:::tbl
  n17[("earnings_events")]:::tbl
  n18[("homepages")]:::tbl
  n19[("index_bars")]:::tbl
  n20[("indicators")]:::tbl
  n21[("lending_fees")]:::tbl
  n22[("lending_stops")]:::tbl
  n23[("margin_alerts")]:::tbl
  n24[("margin_balances")]:::tbl
  n25[("market_breadth_daily")]:::tbl
  n26[("market_index_daily")]:::tbl
  n27[("pts_snapshots")]:::tbl
  n28[("screen_metrics")]:::tbl
  n29[("sector_short_selling")]:::tbl
  n30[("short_positions")]:::tbl
  n31[("statements")]:::tbl
  n32[("stock_class_intervals")]:::tbl
  n33[("stocks")]:::tbl
  n34[("tanshin_covers")]:::tbl
  n35[("tdnet_pdf_documents")]:::ext
  n36[("topix")]:::tbl
  n37[("xbrl_documents")]:::ext
  n38[("xbrl_element_mappings")]:::ext
  n39[("xbrl_elements")]:::ext
  n40[("xbrl_facts")]:::ext
  n41[("xbrl_filings")]:::ext
  n42[("xbrl_financials")]:::ext
  n43[("xbrl_std_items")]:::ext
  n0 -.- n11
  n1 --> n11
  n2 -.- n31
  n3 --> n12
  n3 --> n13
  n3 -.- n17
  n3 -.- n34
  n4 --> n11
  n4 -.- n17
  n4 -.- n34
  n5 --> n18
  n5 -.- n31
  n5 -.- n35
  n5 -.- n39
  n5 -.- n40
  n5 -.- n41
  n6 -.- n14
  n7 --> n27
  n8 --> n14
  n8 --> n15
  n8 --> n16
  n8 --> n17
  n8 --> n19
  n8 --> n20
  n8 --> n21
  n8 --> n22
  n8 --> n23
  n8 --> n24
  n8 --> n25
  n8 --> n26
  n8 --> n28
  n8 --> n29
  n8 --> n30
  n8 --> n31
  n8 --> n32
  n8 --> n33
  n8 --> n36
  n8 -.- n38
  n8 -.- n41
  n8 -.- n42
  n8 -.- n43
  n9 --> n34
  n9 -.- n35
  n9 -.- n37
  n9 -.- n41
  n10 --> n11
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
  n29["POST /api/ranking/limit-reasons"]:::api
  n30["POST /api/stock/{code}/reports"]:::api
  n31["PUT /api/stock/{code}/model"]:::api
  n32[("boj_observations")]:::tbl
  n33[("boj_series")]:::tbl
  n34[("briefing_documents")]:::tbl
  n35[("daily_prices")]:::tbl
  n36[("earnings_date_pubs")]:::tbl
  n37[("earnings_events")]:::tbl
  n38[("edinet_documents")]:::ext
  n39[("fin_model_reports")]:::tbl
  n40[("fin_models")]:::tbl
  n41[("fred_observations")]:::tbl
  n42[("fred_series")]:::tbl
  n43[("index_bars")]:::tbl
  n44[("indicators")]:::tbl
  n45[("jmtba_releases")]:::tbl
  n46[("jmtba_values")]:::tbl
  n47[("lending_fees")]:::tbl
  n48[("limit_move_reasons")]:::tbl
  n49[("margin_alerts")]:::tbl
  n50[("margin_balances")]:::tbl
  n51[("market_breadth_daily")]:::tbl
  n52[("market_index_daily")]:::tbl
  n53[("monthly_publications")]:::ext
  n54[("pts_snapshots")]:::tbl
  n55[("short_positions")]:::tbl
  n56[("statements")]:::tbl
  n57[("stock_class_intervals")]:::tbl
  n58[("tdnet_disclosures")]:::ext
  n59[("topix")]:::tbl
  n60[("transcript_tags")]:::tbl
  n61[("transcripts")]:::tbl
  n62[("xbrl_contexts")]:::ext
  n63[("xbrl_element_mappings")]:::ext
  n64[("xbrl_elements")]:::ext
  n65[("xbrl_facts")]:::ext
  n66[("xbrl_filings")]:::ext
  n67[("xbrl_financials")]:::ext
  n68[("xbrl_presentation_roles")]:::ext
  n69[("xbrl_std_items")]:::ext
  n0 --> n48
  n1 --> n39
  n2 -.- n35
  n2 -.- n37
  n2 -.- n53
  n2 -.- n56
  n2 -.- n66
  n3 -.- n37
  n4 -.- n36
  n4 -.- n56
  n5 -.- n43
  n5 -.- n51
  n5 -.- n59
  n6 -.- n35
  n6 -.- n52
  n7 -.- n52
  n7 -.- n59
  n8 -.- n40
  n9 -.- n35
  n9 -.- n54
  n10 -.- n35
  n11 -.- n35
  n11 -.- n37
  n11 -.- n59
  n12 -.- n35
  n12 -.- n48
  n12 -.- n57
  n12 -.- n58
  n13 -.- n35
  n13 -.- n48
  n13 -.- n57
  n14 -.- n44
  n15 -.- n35
  n15 -.- n56
  n16 -.- n32
  n16 -.- n33
  n16 -.- n41
  n16 -.- n42
  n16 -.- n45
  n16 -.- n46
  n17 -.- n32
  n17 -.- n33
  n17 -.- n41
  n17 -.- n42
  n17 -.- n45
  n17 -.- n46
  n18 -.- n60
  n18 -.- n61
  n19 -.- n34
  n20 -.- n34
  n21 -.- n34
  n22 -.- n34
  n23 -.- n34
  n24 -.- n34
  n25 -.- n35
  n25 -.- n36
  n25 -.- n47
  n25 -.- n49
  n25 -.- n50
  n25 -.- n55
  n25 -.- n56
  n25 -.- n57
  n25 -.- n59
  n26 -.- n39
  n27 -.- n39
  n28 -.- n35
  n28 -.- n38
  n28 --> n40
  n28 -.- n56
  n28 -.- n62
  n28 -.- n63
  n28 -.- n64
  n28 -.- n65
  n28 -.- n66
  n28 -.- n67
  n28 -.- n68
  n28 -.- n69
  n29 -.- n35
  n29 --> n48
  n30 --> n39
  n30 -.- n40
  n31 -.- n35
  n31 -.- n38
  n31 --> n40
  n31 -.- n56
  n31 -.- n62
  n31 -.- n63
  n31 -.- n64
  n31 -.- n65
  n31 -.- n66
  n31 -.- n67
  n31 -.- n68
  n31 -.- n69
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
| `PATCH /api/stock/{code}/model` | `fin_models` | `daily_prices`, `edinet_documents`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_std_items` |
| `POST /api/ranking/limit-reasons` | `limit_move_reasons` | `daily_prices` |
| `POST /api/stock/{code}/reports` | `fin_model_reports` | `fin_models` |
| `PUT /api/stock/{code}/model` | `fin_models` | `daily_prices`, `edinet_documents`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_std_items` |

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
- 読み取りだけ: `jobs/corpus/timely.py（共通・運用）`, `jobs/corpus/timely_pdf.py（共通・運用）`, `jobs/corpus/timely_pdf_irbank.py（共通・運用）`, `jobs/market/briefing_index.py`, `GET /api/stock/{code}/decks`, `GET /api/stock/{code}/decks/search`, `GET /api/stock/{code}/decks/{key}`, `GET /api/stock/{code}/decks/{key}/pages/{page}`, `GET /api/stock/{code}/decks/{key}/pages/{page}/image`, `GET /api/stock/{code}/decks/{key}/pdf`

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

- 書き込み: `DELETE /api/stock/{code}/reports/{report_id}`, `POST /api/stock/{code}/reports`
- 読み取りだけ: `GET /api/stock/{code}/reports`, `GET /api/stock/{code}/reports/{report_id}`

### fin_models

- 書き込み: `PATCH /api/stock/{code}/model`, `PUT /api/stock/{code}/model`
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
- 読み取りだけ: `jobs/corpus/logmi.py（共通・運用）`, `jobs/corpus/timely_pdf.py（共通・運用）`, `jobs/corpus/timely_pdf_irbank.py（共通・運用）`, `jobs/edinet/edinet_buybacks.py（EDINET・大量保有）`, `jobs/edinet/edinet_documents.py（EDINET・大量保有）`, `jobs/edinet/edinet_large_holdings.py（EDINET・大量保有）`, `jobs/edinet/edinet_tender_offers.py（EDINET・大量保有）`, `jobs/market/check_demo.py`, `jobs/market/intraday_1m.py`, `jobs/market/tanshin_covers.py`, `jobs/monthly/ir_monthly_html_ingest.py（月次）`, `jobs/monthly/ir_monthly_html_r2.py（月次）`, `jobs/monthly/ir_monthly_json_ingest.py（月次）`, `jobs/monthly/ir_monthly_r2.py（月次）`, `jobs/monthly/ir_monthly_xls_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_pdf_ingest.py（月次）`, `jobs/monthly/tdnet_monthly_r2.py（月次）`, `jobs/paper_trade/settle.py（共通・運用）`, `jobs/xbrl/tdnet_pdf_ingest.py（XBRL・決算書類）`, `jobs/xbrl/tdnet_xbrl_r2.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_gap.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_parse.py（XBRL・決算書類）`, `DELETE /api/v1/tables/{code}/{year}/elements（月次）`, `GET /api/chart/{code}`, `GET /api/earnings（XBRL・決算書類）`, `GET /api/earnings/calendar`, `GET /api/earnings/detail/{code}（XBRL・決算書類）`, `GET /api/holders/activity（EDINET・大量保有）`, `GET /api/holders/search（EDINET・大量保有）`, `GET /api/holders/{edinet}（EDINET・大量保有）`, `GET /api/market/heatmap`, `GET /api/models`, `GET /api/ranking/earnings-perf`, `GET /api/ranking/limit-reasons`, `GET /api/ranking/price`, `GET /api/screener`, `GET /api/screener/dividend-raises`, `GET /api/stock/{code}/customers（XBRL・決算書類）`, `GET /api/stock/{code}/decks`, `GET /api/stock/{code}/decks/search`, `GET /api/stock/{code}/facilities（EDINET・大量保有）`, `GET /api/stock/{code}/filings（XBRL・決算書類）`, `GET /api/stock/{code}/financials（XBRL・決算書類）`, `GET /api/stock/{code}/holders（EDINET・大量保有）`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/model/context（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `GET /api/stock/{code}/overview`, `GET /api/stock/{code}/regions（XBRL・決算書類）`, `GET /api/stock/{code}/segments（XBRL・決算書類）`, `GET /api/stocks/search（EDINET・大量保有）`, `GET /api/v1/tables（月次）`, `PATCH /api/stock/{code}/model`, `POST /api/v1/tables/{code}/ingest（月次）`, `POST /api/v1/tables/{code}/{year}/elements（月次）`, `PUT /api/stock/{code}/model`, `PUT /api/v1/tables/{code}/industry（月次）`, `PUT /api/v1/tables/{code}/{year}/doc（月次）`, `PUT /api/v1/tables/{code}/{year}/elements（月次）`, `PUT /api/v1/tables/{code}/{year}/values（月次）`, `PUT /api/v1/tables/{code}/{year}/values/batch（月次）`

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
