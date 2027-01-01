# データの流れ: XBRL・決算書類

読み方と作り方は [DATA_FLOW.md](../DATA_FLOW.md)。全体の表と影響の調べ方は [ビューア](viewer.html)。

図の見方: 左がバッチ・API、右が表。実線の矢印は書き込み、点線は読み取りだけ。灰色の点線の枠はほかの機能の表。`stocks` はほぼ全部が読み取るので、読み取りの線は省く（表には出す。線が残らないバッチ・API は図から外す）。

## バッチ

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["xbrl/pdf_segments.py"]:::job
  n1["xbrl/tdnet_list.py"]:::job
  n2["xbrl/tdnet_pdf_ingest.py"]:::job
  n3["xbrl/xbrl_gap.py"]:::job
  n4["xbrl/xbrl_normalize.py"]:::job
  n5["xbrl/xbrl_parse.py"]:::job
  n6["xbrl/xbrl_presentation.py"]:::job
  n7["xbrl/xbrl_statements.py"]:::job
  n8[("edinet_archives")]:::ext
  n9[("edinet_documents")]:::ext
  n10[("statements")]:::ext
  n11[("tdnet_disclosures")]:::tbl
  n12[("tdnet_pdf_documents")]:::tbl
  n13[("xbrl_contexts")]:::tbl
  n14[("xbrl_documents")]:::tbl
  n15[("xbrl_element_mappings")]:::tbl
  n16[("xbrl_elements")]:::tbl
  n17[("xbrl_facts")]:::tbl
  n18[("xbrl_filings")]:::tbl
  n19[("xbrl_financials")]:::tbl
  n20[("xbrl_job_runs")]:::tbl
  n21[("xbrl_major_shareholders")]:::tbl
  n22[("xbrl_pdf_matches")]:::tbl
  n23[("xbrl_presentation_roles")]:::tbl
  n24[("xbrl_segments")]:::tbl
  n25[("xbrl_shareholder_filings")]:::tbl
  n26[("xbrl_shareholding_by_category")]:::tbl
  n27[("xbrl_std_items")]:::tbl
  n0 -.- n10
  n0 -.- n12
  n0 -.- n18
  n0 -.- n19
  n0 --> n24
  n0 -.- n27
  n1 --> n11
  n2 -.- n10
  n2 --> n12
  n2 -.- n14
  n2 -.- n18
  n3 -.- n10
  n3 -.- n11
  n3 -.- n18
  n3 -.- n19
  n3 -.- n20
  n4 -.- n9
  n4 -.- n10
  n4 -.- n12
  n4 -.- n13
  n4 --> n15
  n4 -.- n16
  n4 -.- n17
  n4 --> n18
  n4 --> n19
  n4 --> n20
  n4 --> n21
  n4 --> n24
  n4 --> n25
  n4 --> n26
  n4 --> n27
  n5 -.- n10
  n5 -.- n12
  n5 --> n13
  n5 --> n14
  n5 --> n15
  n5 --> n16
  n5 --> n17
  n5 --> n18
  n5 --> n19
  n5 --> n20
  n5 --> n21
  n5 --> n22
  n5 --> n23
  n5 --> n24
  n5 --> n25
  n5 --> n26
  n5 --> n27
  n6 --> n8
  n6 -.- n9
  n6 --> n18
  n6 --> n23
  n7 --> n10
  n7 -.- n18
  n7 -.- n19
  n7 -.- n27
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| バッチ | 書き込み | 読み取りだけ |
|---|---|---|
| `jobs/xbrl/pdf_segments.py` | `xbrl_segments` | `statements`, `tdnet_pdf_documents`, `xbrl_filings`, `xbrl_financials`, `xbrl_std_items` |
| `jobs/xbrl/tdnet_list.py` | `tdnet_disclosures` |  |
| `jobs/xbrl/tdnet_pdf_ingest.py` | `tdnet_pdf_documents` | `statements`, `stocks`, `xbrl_documents`, `xbrl_filings` |
| `jobs/xbrl/tdnet_xbrl_r2.py` |  | `stocks` |
| `jobs/xbrl/xbrl_gap.py` |  | `statements`, `stocks`, `tdnet_disclosures`, `xbrl_filings`, `xbrl_financials`, `xbrl_job_runs` |
| `jobs/xbrl/xbrl_normalize.py` | `xbrl_element_mappings`, `xbrl_filings`, `xbrl_financials`, `xbrl_job_runs`, `xbrl_major_shareholders`, `xbrl_segments`, `xbrl_shareholder_filings`, `xbrl_shareholding_by_category`, `xbrl_std_items` | `edinet_documents`, `statements`, `tdnet_pdf_documents`, `xbrl_contexts`, `xbrl_elements`, `xbrl_facts` |
| `jobs/xbrl/xbrl_parse.py` | `xbrl_contexts`, `xbrl_documents`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_job_runs`, `xbrl_major_shareholders`, `xbrl_pdf_matches`, `xbrl_presentation_roles`, `xbrl_segments`, `xbrl_shareholder_filings`, `xbrl_shareholding_by_category`, `xbrl_std_items` | `statements`, `stocks`, `tdnet_pdf_documents` |
| `jobs/xbrl/xbrl_presentation.py` | `edinet_archives`, `xbrl_filings`, `xbrl_presentation_roles` | `edinet_documents` |
| `jobs/xbrl/xbrl_statements.py` | `statements` | `xbrl_filings`, `xbrl_financials`, `xbrl_std_items` |

## API

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["GET /api/earnings"]:::api
  n1["GET /api/earnings/detail/{code}"]:::api
  n2["GET /api/stock/filings/{filing_id}/documents/{seq}"]:::api
  n3["GET /api/stock/pdf/{disclosure_no}"]:::api
  n4["GET /api/stock/{code}/customers"]:::api
  n5["GET /api/stock/{code}/filings"]:::api
  n6["GET /api/stock/{code}/financials"]:::api
  n7["GET /api/stock/{code}/model"]:::api
  n8["GET /api/stock/{code}/model/context"]:::api
  n9["GET /api/stock/{code}/models"]:::api
  n10["GET /api/stock/{code}/regions"]:::api
  n11["GET /api/stock/{code}/segments"]:::api
  n12[("daily_prices")]:::ext
  n13[("earnings_date_fetches")]:::ext
  n14[("earnings_date_pubs")]:::ext
  n15[("edinet_documents")]:::ext
  n16[("fin_models")]:::ext
  n17[("monthly_publications")]:::ext
  n18[("pts_snapshots")]:::ext
  n19[("statements")]:::ext
  n20[("tdnet_disclosures")]:::tbl
  n21[("tdnet_pdf_documents")]:::tbl
  n22[("transcript_tags")]:::ext
  n23[("transcripts")]:::ext
  n24[("xbrl_contexts")]:::tbl
  n25[("xbrl_documents")]:::tbl
  n26[("xbrl_element_mappings")]:::tbl
  n27[("xbrl_elements")]:::tbl
  n28[("xbrl_facts")]:::tbl
  n29[("xbrl_filings")]:::tbl
  n30[("xbrl_financials")]:::tbl
  n31[("xbrl_geo_regions")]:::tbl
  n32[("xbrl_geo_status")]:::tbl
  n33[("xbrl_major_customer_status")]:::tbl
  n34[("xbrl_major_customers")]:::tbl
  n35[("xbrl_presentation_roles")]:::tbl
  n36[("xbrl_segments")]:::tbl
  n37[("xbrl_std_items")]:::tbl
  n0 -.- n12
  n0 -.- n13
  n0 -.- n14
  n0 -.- n18
  n0 -.- n19
  n0 -.- n24
  n0 -.- n26
  n0 -.- n27
  n0 -.- n28
  n0 -.- n29
  n0 -.- n30
  n0 -.- n37
  n1 -.- n12
  n1 -.- n19
  n1 -.- n24
  n1 -.- n26
  n1 -.- n27
  n1 -.- n28
  n1 -.- n29
  n1 -.- n30
  n1 -.- n37
  n2 -.- n25
  n3 -.- n21
  n4 -.- n19
  n4 -.- n29
  n4 -.- n33
  n4 -.- n34
  n5 -.- n15
  n5 -.- n17
  n5 -.- n20
  n5 -.- n21
  n5 -.- n22
  n5 -.- n23
  n5 -.- n25
  n5 -.- n29
  n6 -.- n15
  n6 -.- n19
  n6 -.- n24
  n6 -.- n27
  n6 -.- n28
  n6 -.- n29
  n6 -.- n35
  n7 -.- n12
  n7 -.- n15
  n7 -.- n16
  n7 -.- n19
  n7 -.- n24
  n7 -.- n26
  n7 -.- n27
  n7 -.- n28
  n7 -.- n29
  n7 -.- n30
  n7 -.- n35
  n7 -.- n36
  n7 -.- n37
  n8 -.- n12
  n8 -.- n15
  n8 -.- n19
  n8 -.- n24
  n8 -.- n26
  n8 -.- n27
  n8 -.- n28
  n8 -.- n29
  n8 -.- n30
  n8 -.- n35
  n8 -.- n36
  n8 -.- n37
  n9 -.- n12
  n9 -.- n15
  n9 -.- n16
  n9 -.- n19
  n9 -.- n24
  n9 -.- n26
  n9 -.- n27
  n9 -.- n28
  n9 -.- n29
  n9 -.- n30
  n9 -.- n35
  n9 -.- n36
  n9 -.- n37
  n10 -.- n19
  n10 -.- n29
  n10 -.- n31
  n10 -.- n32
  n11 -.- n19
  n11 -.- n27
  n11 -.- n29
  n11 -.- n36
  n11 -.- n37
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| API | 書き込み | 読み取りだけ |
|---|---|---|
| `GET /api/earnings` |  | `daily_prices`, `earnings_date_fetches`, `earnings_date_pubs`, `pts_snapshots`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_std_items` |
| `GET /api/earnings/detail/{code}` |  | `daily_prices`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_std_items` |
| `GET /api/stock/filings/{filing_id}/documents/{seq}` |  | `xbrl_documents` |
| `GET /api/stock/pdf/{disclosure_no}` |  | `tdnet_pdf_documents` |
| `GET /api/stock/{code}/customers` |  | `statements`, `stocks`, `xbrl_filings`, `xbrl_major_customer_status`, `xbrl_major_customers` |
| `GET /api/stock/{code}/filings` |  | `edinet_documents`, `monthly_publications`, `stocks`, `tdnet_disclosures`, `tdnet_pdf_documents`, `transcript_tags`, `transcripts`, `xbrl_documents`, `xbrl_filings` |
| `GET /api/stock/{code}/financials` |  | `edinet_documents`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_presentation_roles` |
| `GET /api/stock/{code}/model` |  | `daily_prices`, `edinet_documents`, `fin_models`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_segments`, `xbrl_std_items` |
| `GET /api/stock/{code}/model/context` |  | `daily_prices`, `edinet_documents`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_segments`, `xbrl_std_items` |
| `GET /api/stock/{code}/models` |  | `daily_prices`, `edinet_documents`, `fin_models`, `statements`, `stocks`, `xbrl_contexts`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_presentation_roles`, `xbrl_segments`, `xbrl_std_items` |
| `GET /api/stock/{code}/regions` |  | `statements`, `stocks`, `xbrl_filings`, `xbrl_geo_regions`, `xbrl_geo_status` |
| `GET /api/stock/{code}/segments` |  | `statements`, `stocks`, `xbrl_elements`, `xbrl_filings`, `xbrl_segments`, `xbrl_std_items` |

## テーブル

ほかの機能のバッチ・API も含めて、その表を読み書きするバッチ・API。

### tdnet_disclosures

- 書き込み: `jobs/corpus/timely_list_irbank.py（共通・運用）`, `jobs/xbrl/tdnet_list.py`
- 読み取りだけ: `jobs/corpus/timely.py（共通・運用）`, `jobs/corpus/timely_pdf.py（共通・運用）`, `jobs/corpus/timely_pdf_irbank.py（共通・運用）`, `jobs/ops/bulk_files.py（共通・運用）`, `jobs/xbrl/xbrl_gap.py`, `GET /api/ranking/limit-reasons（株価・決算）`, `GET /api/stock/{code}/filings`

### tdnet_pdf_documents

- 書き込み: `jobs/xbrl/tdnet_pdf_ingest.py`
- 読み取りだけ: `jobs/corpus/tanshin_pdf.py（共通・運用）`, `jobs/corpus/timely.py（共通・運用）`, `jobs/corpus/timely_pdf.py（共通・運用）`, `jobs/corpus/timely_pdf_irbank.py（共通・運用）`, `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/market/homepages.py（株価・決算）`, `jobs/market/tanshin_covers.py（株価・決算）`, `jobs/xbrl/pdf_segments.py`, `jobs/xbrl/xbrl_normalize.py`, `jobs/xbrl/xbrl_parse.py`, `GET /api/stock/pdf/{disclosure_no}`, `GET /api/stock/{code}/filings`

### xbrl_contexts

- 書き込み: `jobs/edinet/edinet_shareholders.py（EDINET・大量保有）`, `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: `jobs/xbrl/xbrl_normalize.py`, `GET /api/earnings`, `GET /api/earnings/detail/{code}`, `GET /api/stock/{code}/financials`, `GET /api/stock/{code}/model`, `GET /api/stock/{code}/model/context`, `GET /api/stock/{code}/models`, `PATCH /api/stock/{code}/model（株価・決算）`, `PUT /api/stock/{code}/model（株価・決算）`

### xbrl_documents

- 書き込み: `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: `jobs/corpus/tanshin.py（共通・運用）`, `jobs/corpus/tanshin_pdf.py（共通・運用）`, `jobs/corpus/timely.py（共通・運用）`, `jobs/corpus/timely_pdf.py（共通・運用）`, `jobs/corpus/timely_pdf_irbank.py（共通・運用）`, `jobs/market/tanshin_covers.py（株価・決算）`, `jobs/xbrl/tdnet_pdf_ingest.py`, `GET /api/stock/filings/{filing_id}/documents/{seq}`, `GET /api/stock/{code}/filings`

### xbrl_element_mappings

- 書き込み: `jobs/xbrl/xbrl_normalize.py`, `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/market/run_batch.py（株価・決算）`, `GET /api/earnings`, `GET /api/earnings/detail/{code}`, `GET /api/stock/{code}/model`, `GET /api/stock/{code}/model/context`, `GET /api/stock/{code}/models`, `PATCH /api/stock/{code}/model（株価・決算）`, `PUT /api/stock/{code}/model（株価・決算）`

### xbrl_elements

- 書き込み: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: `jobs/edinet/edinet_shareholders.py（EDINET・大量保有）`, `jobs/market/homepages.py（株価・決算）`, `jobs/xbrl/xbrl_normalize.py`, `GET /api/earnings`, `GET /api/earnings/detail/{code}`, `GET /api/stock/{code}/financials`, `GET /api/stock/{code}/model`, `GET /api/stock/{code}/model/context`, `GET /api/stock/{code}/models`, `GET /api/stock/{code}/segments`, `PATCH /api/stock/{code}/model（株価・決算）`, `PUT /api/stock/{code}/model（株価・決算）`

### xbrl_facts

- 書き込み: `jobs/edinet/edinet_shareholders.py（EDINET・大量保有）`, `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: `jobs/market/homepages.py（株価・決算）`, `jobs/xbrl/xbrl_normalize.py`, `GET /api/earnings`, `GET /api/earnings/detail/{code}`, `GET /api/stock/{code}/financials`, `GET /api/stock/{code}/model`, `GET /api/stock/{code}/model/context`, `GET /api/stock/{code}/models`, `PATCH /api/stock/{code}/model（株価・決算）`, `PUT /api/stock/{code}/model（株価・決算）`

### xbrl_filings

- 書き込み: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/xbrl/xbrl_normalize.py`, `jobs/xbrl/xbrl_parse.py`, `jobs/xbrl/xbrl_presentation.py`
- 読み取りだけ: `jobs/corpus/documents.py（共通・運用）`, `jobs/corpus/edinet.py（共通・運用）`, `jobs/corpus/tanshin.py（共通・運用）`, `jobs/corpus/tanshin_pdf.py（共通・運用）`, `jobs/corpus/timely.py（共通・運用）`, `jobs/corpus/timely_pdf.py（共通・運用）`, `jobs/corpus/timely_pdf_irbank.py（共通・運用）`, `jobs/edinet/edinet_archive.py（EDINET・大量保有）`, `jobs/edinet/edinet_shareholders.py（EDINET・大量保有）`, `jobs/edinet/geo_regions.py（EDINET・大量保有）`, `jobs/edinet/major_customers.py（EDINET・大量保有）`, `jobs/market/homepages.py（株価・決算）`, `jobs/market/run_batch.py（株価・決算）`, `jobs/market/tanshin_covers.py（株価・決算）`, `jobs/monthly/ir_monthly_xls_ingest.py（月次）`, `jobs/ops/bulk_files.py（共通・運用）`, `jobs/xbrl/pdf_segments.py`, `jobs/xbrl/tdnet_pdf_ingest.py`, `jobs/xbrl/xbrl_gap.py`, `jobs/xbrl/xbrl_statements.py`, `GET /api/chart/{code}（株価・決算）`, `GET /api/earnings`, `GET /api/earnings/detail/{code}`, `GET /api/stock/{code}/customers`, `GET /api/stock/{code}/filings`, `GET /api/stock/{code}/financials`, `GET /api/stock/{code}/holders（EDINET・大量保有）`, `GET /api/stock/{code}/model`, `GET /api/stock/{code}/model/context`, `GET /api/stock/{code}/models`, `GET /api/stock/{code}/regions`, `GET /api/stock/{code}/segments`, `GET /api/v1/tables（月次）`, `GET /api/v1/tables/{code}/{year}（月次）`, `GET /api/v1/tables/{code}/{year}/doc（月次）`, `PATCH /api/stock/{code}/model（株価・決算）`, `PUT /api/stock/{code}/model（株価・決算）`

### xbrl_financials

- 書き込み: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/xbrl/xbrl_normalize.py`, `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: `jobs/market/run_batch.py（株価・決算）`, `jobs/ops/bulk_files.py（共通・運用）`, `jobs/xbrl/pdf_segments.py`, `jobs/xbrl/xbrl_gap.py`, `jobs/xbrl/xbrl_statements.py`, `GET /api/earnings`, `GET /api/earnings/detail/{code}`, `GET /api/stock/{code}/model`, `GET /api/stock/{code}/model/context`, `GET /api/stock/{code}/models`, `PATCH /api/stock/{code}/model（株価・決算）`, `PUT /api/stock/{code}/model（株価・決算）`

### xbrl_geo_regions

- 書き込み: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/edinet/geo_regions.py（EDINET・大量保有）`
- 読み取りだけ: `GET /api/stock/{code}/regions`

### xbrl_geo_status

- 書き込み: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/edinet/geo_regions.py（EDINET・大量保有）`
- 読み取りだけ: `GET /api/stock/{code}/regions`

### xbrl_job_runs

- 書き込み: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/xbrl/xbrl_normalize.py`, `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: `jobs/xbrl/xbrl_gap.py`

### xbrl_major_customer_status

- 書き込み: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/edinet/major_customers.py（EDINET・大量保有）`
- 読み取りだけ: `GET /api/stock/{code}/customers`

### xbrl_major_customers

- 書き込み: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/edinet/major_customers.py（EDINET・大量保有）`
- 読み取りだけ: `GET /api/stock/{code}/customers`

### xbrl_major_shareholders

- 書き込み: `jobs/edinet/edinet_shareholders.py（EDINET・大量保有）`, `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/xbrl/xbrl_normalize.py`, `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: `jobs/ops/bulk_files.py（共通・運用）`, `GET /api/stock/{code}/holders（EDINET・大量保有）`

### xbrl_pdf_matches

- 書き込み: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: （観測なし）

### xbrl_presentation_roles

- 書き込み: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/xbrl/xbrl_parse.py`, `jobs/xbrl/xbrl_presentation.py`
- 読み取りだけ: `GET /api/stock/{code}/financials`, `GET /api/stock/{code}/model`, `GET /api/stock/{code}/model/context`, `GET /api/stock/{code}/models`, `PATCH /api/stock/{code}/model（株価・決算）`, `PUT /api/stock/{code}/model（株価・決算）`

### xbrl_segments

- 書き込み: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/xbrl/pdf_segments.py`, `jobs/xbrl/xbrl_normalize.py`, `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: `jobs/ops/bulk_files.py（共通・運用）`, `GET /api/stock/{code}/model`, `GET /api/stock/{code}/model/context`, `GET /api/stock/{code}/models`, `GET /api/stock/{code}/segments`, `PATCH /api/stock/{code}/model（株価・決算）`, `PUT /api/stock/{code}/model（株価・決算）`

### xbrl_shareholder_filings

- 書き込み: `jobs/edinet/edinet_shareholders.py（EDINET・大量保有）`, `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/xbrl/xbrl_normalize.py`, `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: `jobs/ops/bulk_files.py（共通・運用）`, `GET /api/stock/{code}/holders（EDINET・大量保有）`

### xbrl_shareholding_by_category

- 書き込み: `jobs/edinet/edinet_shareholders.py（EDINET・大量保有）`, `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/xbrl/xbrl_normalize.py`, `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: （観測なし）

### xbrl_std_items

- 書き込み: `jobs/xbrl/xbrl_normalize.py`, `jobs/xbrl/xbrl_parse.py`
- 読み取りだけ: `jobs/edinet/edinet_xbrl.py（EDINET・大量保有）`, `jobs/market/run_batch.py（株価・決算）`, `jobs/ops/bulk_files.py（共通・運用）`, `jobs/xbrl/pdf_segments.py`, `jobs/xbrl/xbrl_statements.py`, `GET /api/earnings`, `GET /api/earnings/detail/{code}`, `GET /api/stock/{code}/model`, `GET /api/stock/{code}/model/context`, `GET /api/stock/{code}/models`, `GET /api/stock/{code}/segments`, `PATCH /api/stock/{code}/model（株価・決算）`, `PUT /api/stock/{code}/model（株価・決算）`
