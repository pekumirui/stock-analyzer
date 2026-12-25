# データの流れ: EDINET・大量保有

読み方と作り方は [DATA_FLOW.md](../DATA_FLOW.md)。全体の表と影響の調べ方は [ビューア](viewer.html)。

図の見方: 左がバッチ・API、右が表。実線の矢印は書き込み、点線は読み取りだけ。灰色の点線の枠はほかの機能の表。`stocks` はほぼ全部が読み取るので、読み取りの線は省く（表には出す。線が残らないバッチ・API は図から外す）。

## バッチ

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["edinet/edinet_archive.py"]:::job
  n1["edinet/edinet_buybacks.py"]:::job
  n2["edinet/edinet_codes.py"]:::job
  n3["edinet/edinet_documents.py"]:::job
  n4["edinet/edinet_large_holdings.py"]:::job
  n5["edinet/edinet_shareholders.py"]:::job
  n6["edinet/edinet_tender_offers.py"]:::job
  n7["edinet/edinet_xbrl.py"]:::job
  n8["edinet/geo_regions.py"]:::job
  n9["edinet/major_customers.py"]:::job
  n10[("edinet_archives")]:::tbl
  n11[("edinet_buyback_resolutions")]:::tbl
  n12[("edinet_buybacks")]:::tbl
  n13[("edinet_documents")]:::tbl
  n14[("edinet_filers")]:::tbl
  n15[("edinet_list_days")]:::tbl
  n16[("edinet_tender_offer_docs")]:::tbl
  n17[("edinet_tender_offers")]:::tbl
  n18[("large_holding_reports")]:::tbl
  n19[("large_holdings")]:::tbl
  n20[("statements")]:::ext
  n21[("stocks")]:::ext
  n22[("tdnet_pdf_documents")]:::ext
  n23[("xbrl_contexts")]:::ext
  n24[("xbrl_element_mappings")]:::ext
  n25[("xbrl_elements")]:::ext
  n26[("xbrl_facts")]:::ext
  n27[("xbrl_filings")]:::ext
  n28[("xbrl_financials")]:::ext
  n29[("xbrl_geo_regions")]:::ext
  n30[("xbrl_geo_status")]:::ext
  n31[("xbrl_job_runs")]:::ext
  n32[("xbrl_major_customer_status")]:::ext
  n33[("xbrl_major_customers")]:::ext
  n34[("xbrl_major_shareholders")]:::ext
  n35[("xbrl_pdf_matches")]:::ext
  n36[("xbrl_presentation_roles")]:::ext
  n37[("xbrl_segments")]:::ext
  n38[("xbrl_shareholder_filings")]:::ext
  n39[("xbrl_shareholding_by_category")]:::ext
  n40[("xbrl_std_items")]:::ext
  n0 --> n10
  n0 -.- n12
  n0 -.- n13
  n0 -.- n16
  n0 -.- n18
  n0 -.- n27
  n1 --> n10
  n1 --> n11
  n1 --> n12
  n1 -.- n13
  n1 -.- n14
  n2 --> n13
  n2 --> n14
  n2 --> n21
  n3 --> n13
  n3 -.- n14
  n3 --> n15
  n4 --> n10
  n4 -.- n13
  n4 -.- n14
  n4 --> n18
  n4 --> n19
  n5 --> n10
  n5 -.- n13
  n5 --> n23
  n5 -.- n25
  n5 --> n26
  n5 -.- n27
  n5 --> n34
  n5 --> n38
  n5 --> n39
  n6 --> n10
  n6 -.- n13
  n6 -.- n14
  n6 --> n16
  n6 --> n17
  n7 --> n10
  n7 -.- n13
  n7 -.- n20
  n7 -.- n22
  n7 --> n23
  n7 -.- n24
  n7 --> n25
  n7 --> n26
  n7 --> n27
  n7 --> n28
  n7 --> n29
  n7 --> n30
  n7 --> n31
  n7 --> n32
  n7 --> n33
  n7 --> n34
  n7 --> n35
  n7 --> n36
  n7 --> n37
  n7 --> n38
  n7 --> n39
  n7 -.- n40
  n8 -.- n27
  n8 --> n29
  n8 --> n30
  n9 -.- n27
  n9 --> n32
  n9 --> n33
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| バッチ | 書き込み | 読み取りだけ |
|---|---|---|
| `jobs/edinet/edinet_archive.py` | `edinet_archives` | `edinet_buybacks`, `edinet_documents`, `edinet_tender_offer_docs`, `large_holding_reports`, `xbrl_filings` |
| `jobs/edinet/edinet_buybacks.py` | `edinet_archives`, `edinet_buyback_resolutions`, `edinet_buybacks` | `edinet_documents`, `edinet_filers`, `stocks` |
| `jobs/edinet/edinet_codes.py` | `edinet_documents`, `edinet_filers`, `stocks` |  |
| `jobs/edinet/edinet_documents.py` | `edinet_documents`, `edinet_list_days` | `edinet_filers`, `stocks` |
| `jobs/edinet/edinet_large_holdings.py` | `edinet_archives`, `large_holding_reports`, `large_holdings` | `edinet_documents`, `edinet_filers`, `stocks` |
| `jobs/edinet/edinet_shareholders.py` | `edinet_archives`, `xbrl_contexts`, `xbrl_facts`, `xbrl_major_shareholders`, `xbrl_shareholder_filings`, `xbrl_shareholding_by_category` | `edinet_documents`, `xbrl_elements`, `xbrl_filings` |
| `jobs/edinet/edinet_tender_offers.py` | `edinet_archives`, `edinet_tender_offer_docs`, `edinet_tender_offers` | `edinet_documents`, `edinet_filers`, `stocks` |
| `jobs/edinet/edinet_xbrl.py` | `edinet_archives`, `xbrl_contexts`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_geo_regions`, `xbrl_geo_status`, `xbrl_job_runs`, `xbrl_major_customer_status`, `xbrl_major_customers`, `xbrl_major_shareholders`, `xbrl_pdf_matches`, `xbrl_presentation_roles`, `xbrl_segments`, `xbrl_shareholder_filings`, `xbrl_shareholding_by_category` | `edinet_documents`, `statements`, `tdnet_pdf_documents`, `xbrl_element_mappings`, `xbrl_std_items` |
| `jobs/edinet/geo_regions.py` | `xbrl_geo_regions`, `xbrl_geo_status` | `xbrl_filings` |
| `jobs/edinet/major_customers.py` | `xbrl_major_customer_status`, `xbrl_major_customers` | `xbrl_filings` |

## API

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["GET /api/holders/activity"]:::api
  n1["GET /api/holders/search"]:::api
  n2["GET /api/holders/{edinet}"]:::api
  n3["GET /api/stock/{code}/facilities"]:::api
  n4["GET /api/stock/{code}/holders"]:::api
  n5["GET /api/stocks/search"]:::api
  n6[("daily_prices")]:::ext
  n7[("edinet_buyback_resolutions")]:::tbl
  n8[("edinet_buybacks")]:::tbl
  n9[("edinet_documents")]:::tbl
  n10[("edinet_filers")]:::tbl
  n11[("large_holding_reports")]:::tbl
  n12[("large_holdings")]:::tbl
  n13[("xbrl_filings")]:::ext
  n14[("xbrl_major_shareholders")]:::ext
  n15[("xbrl_shareholder_filings")]:::ext
  n0 -.- n11
  n0 -.- n12
  n1 -.- n11
  n1 -.- n12
  n2 -.- n6
  n2 -.- n11
  n2 -.- n12
  n3 -.- n9
  n4 -.- n6
  n4 -.- n7
  n4 -.- n8
  n4 -.- n11
  n4 -.- n12
  n4 -.- n13
  n4 -.- n14
  n4 -.- n15
  n5 -.- n10
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| API | 書き込み | 読み取りだけ |
|---|---|---|
| `GET /api/holders/activity` |  | `large_holding_reports`, `large_holdings`, `stocks` |
| `GET /api/holders/search` |  | `large_holding_reports`, `large_holdings`, `stocks` |
| `GET /api/holders/{edinet}` |  | `daily_prices`, `large_holding_reports`, `large_holdings`, `stocks` |
| `GET /api/stock/{code}/facilities` |  | `edinet_documents`, `stocks` |
| `GET /api/stock/{code}/holders` |  | `daily_prices`, `edinet_buyback_resolutions`, `edinet_buybacks`, `large_holding_reports`, `large_holdings`, `stocks`, `xbrl_filings`, `xbrl_major_shareholders`, `xbrl_shareholder_filings` |
| `GET /api/stocks/search` |  | `edinet_filers`, `stocks` |

## テーブル

ほかの機能のバッチ・API も含めて、その表を読み書きするバッチ・API。

### edinet_archives

- 書き込み: `jobs/edinet/edinet_archive.py`, `jobs/edinet/edinet_buybacks.py`, `jobs/edinet/edinet_large_holdings.py`, `jobs/edinet/edinet_shareholders.py`, `jobs/edinet/edinet_tender_offers.py`, `jobs/edinet/edinet_xbrl.py`, `jobs/xbrl/xbrl_presentation.py（XBRL・決算書類）`
- 読み取りだけ: `jobs/corpus/edinet.py（共通・運用）`

### edinet_buyback_resolutions

- 書き込み: `jobs/edinet/edinet_buybacks.py`
- 読み取りだけ: `jobs/ops/bulk_files.py（共通・運用）`, `GET /api/stock/{code}/holders`

### edinet_buybacks

- 書き込み: `jobs/edinet/edinet_buybacks.py`
- 読み取りだけ: `jobs/edinet/edinet_archive.py`, `jobs/ops/bulk_files.py（共通・運用）`, `GET /api/stock/{code}/holders`

### edinet_documents

- 書き込み: `jobs/edinet/edinet_codes.py`, `jobs/edinet/edinet_documents.py`
- 読み取りだけ: `jobs/corpus/documents.py（共通・運用）`, `jobs/corpus/edinet.py（共通・運用）`, `jobs/edinet/edinet_archive.py`, `jobs/edinet/edinet_buybacks.py`, `jobs/edinet/edinet_large_holdings.py`, `jobs/edinet/edinet_shareholders.py`, `jobs/edinet/edinet_tender_offers.py`, `jobs/edinet/edinet_xbrl.py`, `jobs/ops/bulk_files.py（共通・運用）`, `jobs/xbrl/xbrl_normalize.py（XBRL・決算書類）`, `jobs/xbrl/xbrl_presentation.py（XBRL・決算書類）`, `GET /api/stock/{code}/facilities`, `GET /api/stock/{code}/filings（XBRL・決算書類）`, `GET /api/stock/{code}/financials（XBRL・決算書類）`, `GET /api/stock/{code}/model（XBRL・決算書類）`, `GET /api/stock/{code}/model/context（XBRL・決算書類）`, `GET /api/stock/{code}/models（XBRL・決算書類）`, `PATCH /api/stock/{code}/model（株価・決算）`, `PUT /api/stock/{code}/model（株価・決算）`

### edinet_filers

- 書き込み: `jobs/edinet/edinet_codes.py`
- 読み取りだけ: `jobs/edinet/edinet_buybacks.py`, `jobs/edinet/edinet_documents.py`, `jobs/edinet/edinet_large_holdings.py`, `jobs/edinet/edinet_tender_offers.py`, `GET /api/stocks/search`

### edinet_list_days

- 書き込み: `jobs/edinet/edinet_documents.py`
- 読み取りだけ: （観測なし）

### edinet_tender_offer_docs

- 書き込み: `jobs/edinet/edinet_tender_offers.py`
- 読み取りだけ: `jobs/edinet/edinet_archive.py`

### edinet_tender_offers

- 書き込み: `jobs/edinet/edinet_tender_offers.py`
- 読み取りだけ: （観測なし）

### large_holding_reports

- 書き込み: `jobs/edinet/edinet_large_holdings.py`
- 読み取りだけ: `jobs/edinet/edinet_archive.py`, `jobs/ops/bulk_files.py（共通・運用）`, `GET /api/holders/activity`, `GET /api/holders/search`, `GET /api/holders/{edinet}`, `GET /api/stock/{code}/holders`

### large_holdings

- 書き込み: `jobs/edinet/edinet_large_holdings.py`
- 読み取りだけ: `jobs/ops/bulk_files.py（共通・運用）`, `GET /api/holders/activity`, `GET /api/holders/search`, `GET /api/holders/{edinet}`, `GET /api/stock/{code}/holders`
