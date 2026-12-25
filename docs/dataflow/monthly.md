# データの流れ: 月次

読み方と作り方は [DATA_FLOW.md](../DATA_FLOW.md)。全体の表と影響の調べ方は [ビューア](viewer.html)。

図の見方: 左がバッチ・API、右が表。実線の矢印は書き込み、点線は読み取りだけ。灰色の点線の枠はほかの機能の表。`stocks` はほぼ全部が読み取るので、読み取りの線は省く（表には出す。線が残らないバッチ・API は図から外す）。

## バッチ

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["monthly/ir_monthly_html_ingest.py"]:::job
  n1["monthly/ir_monthly_html_r2.py"]:::job
  n2["monthly/ir_monthly_json_ingest.py"]:::job
  n3["monthly/ir_monthly_xls_ingest.py"]:::job
  n4["monthly/monthly_names.py"]:::job
  n5["monthly/tdnet_monthly_pdf_ingest.py"]:::job
  n6["monthly/tdnet_monthly_pdf_sidecar.py"]:::job
  n7[("monthly_element_sources")]:::tbl
  n8[("monthly_elements")]:::tbl
  n9[("monthly_issuers")]:::tbl
  n10[("monthly_past_values")]:::tbl
  n11[("monthly_publications")]:::tbl
  n12[("monthly_tables")]:::tbl
  n13[("monthly_values")]:::tbl
  n14[("statements")]:::ext
  n15[("xbrl_filings")]:::ext
  n0 --> n7
  n0 --> n8
  n0 --> n9
  n0 --> n10
  n0 --> n11
  n0 --> n12
  n0 --> n13
  n0 -.- n14
  n1 -.- n14
  n2 --> n7
  n2 --> n8
  n2 --> n9
  n2 --> n10
  n2 --> n11
  n2 --> n12
  n2 --> n13
  n2 -.- n14
  n3 --> n7
  n3 --> n8
  n3 --> n9
  n3 --> n10
  n3 --> n11
  n3 --> n12
  n3 --> n13
  n3 -.- n14
  n3 -.- n15
  n4 --> n7
  n4 --> n8
  n4 --> n10
  n4 --> n13
  n5 --> n7
  n5 --> n8
  n5 --> n9
  n5 --> n10
  n5 --> n11
  n5 --> n12
  n5 --> n13
  n5 -.- n14
  n6 -.- n8
  n6 -.- n13
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| バッチ | 書き込み | 読み取りだけ | 呼ぶ API |
|---|---|---|---|
| `jobs/monthly/ir_monthly_html_ingest.py` | `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_past_values`, `monthly_publications`, `monthly_tables`, `monthly_values` | `statements`, `stocks` | `GET /api/v1/tables/{code}`<br>`POST /api/v1/tables/{code}/ingest` |
| `jobs/monthly/ir_monthly_html_r2.py` |  | `statements`, `stocks` |  |
| `jobs/monthly/ir_monthly_json_ingest.py` | `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_past_values`, `monthly_publications`, `monthly_tables`, `monthly_values` | `statements`, `stocks` | `POST /api/v1/tables/{code}/ingest` |
| `jobs/monthly/ir_monthly_r2.py` |  | `stocks` |  |
| `jobs/monthly/ir_monthly_xls_ingest.py` | `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_past_values`, `monthly_publications`, `monthly_tables`, `monthly_values` | `statements`, `stocks`, `xbrl_filings` | `GET /api/v1/tables/{code}/{year}`<br>`POST /api/v1/tables/{code}/ingest` |
| `jobs/monthly/monthly_names.py` | `monthly_element_sources`, `monthly_elements`, `monthly_past_values`, `monthly_values` |  |  |
| `jobs/monthly/tdnet_monthly_pdf_ingest.py` | `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_past_values`, `monthly_publications`, `monthly_tables`, `monthly_values` | `statements`, `stocks` | `GET /api/v1/tables/{code}`<br>`POST /api/v1/tables/{code}/ingest` |
| `jobs/monthly/tdnet_monthly_pdf_sidecar.py` |  | `monthly_elements`, `monthly_values` |  |
| `jobs/monthly/tdnet_monthly_r2.py` |  | `stocks` |  |

## API

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["DELETE /api/v1/tables/{code}/{year}/elements"]:::api
  n1["GET /api/v1/tables"]:::api
  n2["GET /api/v1/tables/publications"]:::api
  n3["GET /api/v1/tables/{code}"]:::api
  n4["GET /api/v1/tables/{code}/{year}"]:::api
  n5["GET /api/v1/tables/{code}/{year}/doc"]:::api
  n6["POST /api/v1/tables/{code}/ingest"]:::api
  n7["POST /api/v1/tables/{code}/{year}/elements"]:::api
  n8["PUT /api/v1/tables/publications/{code}/{year}/{month}"]:::api
  n9["PUT /api/v1/tables/{code}/industry"]:::api
  n10["PUT /api/v1/tables/{code}/{year}/doc"]:::api
  n11["PUT /api/v1/tables/{code}/{year}/elements"]:::api
  n12["PUT /api/v1/tables/{code}/{year}/values"]:::api
  n13["PUT /api/v1/tables/{code}/{year}/values/batch"]:::api
  n14[("data_versions")]:::ext
  n15[("monthly_element_sources")]:::tbl
  n16[("monthly_elements")]:::tbl
  n17[("monthly_issuers")]:::tbl
  n18[("monthly_past_values")]:::tbl
  n19[("monthly_publications")]:::tbl
  n20[("monthly_tables")]:::tbl
  n21[("monthly_values")]:::tbl
  n22[("statements")]:::ext
  n23[("xbrl_filings")]:::ext
  n0 --> n15
  n0 --> n16
  n0 --> n18
  n0 -.- n20
  n0 -.- n21
  n1 -.- n14
  n1 -.- n16
  n1 -.- n17
  n1 -.- n18
  n1 -.- n19
  n1 -.- n20
  n1 -.- n21
  n1 -.- n23
  n2 -.- n19
  n3 -.- n20
  n4 -.- n16
  n4 -.- n18
  n4 -.- n19
  n4 -.- n20
  n4 -.- n21
  n4 -.- n23
  n5 -.- n16
  n5 -.- n19
  n5 -.- n20
  n5 -.- n21
  n5 -.- n23
  n6 --> n15
  n6 --> n16
  n6 --> n17
  n6 --> n18
  n6 --> n19
  n6 --> n20
  n6 --> n21
  n6 -.- n22
  n7 --> n15
  n7 --> n16
  n7 --> n20
  n8 --> n19
  n8 -.- n21
  n9 --> n17
  n9 -.- n20
  n10 --> n15
  n10 --> n16
  n10 --> n18
  n10 --> n19
  n10 -.- n20
  n10 --> n21
  n11 --> n15
  n11 --> n16
  n11 --> n18
  n11 -.- n20
  n11 --> n21
  n12 -.- n16
  n12 --> n18
  n12 --> n19
  n12 -.- n20
  n12 --> n21
  n13 -.- n16
  n13 --> n18
  n13 --> n19
  n13 -.- n20
  n13 --> n21
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| API | 書き込み | 読み取りだけ |
|---|---|---|
| `DELETE /api/v1/tables/{code}/{year}/elements` | `monthly_element_sources`, `monthly_elements`, `monthly_past_values` | `monthly_tables`, `monthly_values`, `stocks` |
| `GET /api/v1/tables` |  | `data_versions`, `monthly_elements`, `monthly_issuers`, `monthly_past_values`, `monthly_publications`, `monthly_tables`, `monthly_values`, `stocks`, `xbrl_filings` |
| `GET /api/v1/tables/publications` |  | `monthly_publications` |
| `GET /api/v1/tables/{code}` |  | `monthly_tables` |
| `GET /api/v1/tables/{code}/{year}` |  | `monthly_elements`, `monthly_past_values`, `monthly_publications`, `monthly_tables`, `monthly_values`, `xbrl_filings` |
| `GET /api/v1/tables/{code}/{year}/doc` |  | `monthly_elements`, `monthly_publications`, `monthly_tables`, `monthly_values`, `xbrl_filings` |
| `POST /api/v1/tables/{code}/ingest` | `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_past_values`, `monthly_publications`, `monthly_tables`, `monthly_values` | `statements`, `stocks` |
| `POST /api/v1/tables/{code}/{year}/elements` | `monthly_element_sources`, `monthly_elements`, `monthly_tables` | `stocks` |
| `PUT /api/v1/tables/publications/{code}/{year}/{month}` | `monthly_publications` | `monthly_values` |
| `PUT /api/v1/tables/{code}/industry` | `monthly_issuers` | `monthly_tables`, `stocks` |
| `PUT /api/v1/tables/{code}/{year}/doc` | `monthly_element_sources`, `monthly_elements`, `monthly_past_values`, `monthly_publications`, `monthly_values` | `monthly_tables`, `stocks` |
| `PUT /api/v1/tables/{code}/{year}/elements` | `monthly_element_sources`, `monthly_elements`, `monthly_past_values`, `monthly_values` | `monthly_tables`, `stocks` |
| `PUT /api/v1/tables/{code}/{year}/values` | `monthly_past_values`, `monthly_publications`, `monthly_values` | `monthly_elements`, `monthly_tables`, `stocks` |
| `PUT /api/v1/tables/{code}/{year}/values/batch` | `monthly_past_values`, `monthly_publications`, `monthly_values` | `monthly_elements`, `monthly_tables`, `stocks` |

## テーブル

ほかの機能のバッチ・API も含めて、その表を読み書きするバッチ・API。

### monthly_element_sources

- 書き込み: `jobs/monthly/ir_monthly_html_ingest.py`, `jobs/monthly/ir_monthly_json_ingest.py`, `jobs/monthly/ir_monthly_xls_ingest.py`, `jobs/monthly/monthly_names.py`, `jobs/monthly/tdnet_monthly_pdf_ingest.py`, `DELETE /api/v1/tables/{code}/{year}/elements`, `POST /api/v1/tables/{code}/ingest`, `POST /api/v1/tables/{code}/{year}/elements`, `PUT /api/v1/tables/{code}/{year}/doc`, `PUT /api/v1/tables/{code}/{year}/elements`
- 読み取りだけ: （観測なし）

### monthly_elements

- 書き込み: `jobs/monthly/ir_monthly_html_ingest.py`, `jobs/monthly/ir_monthly_json_ingest.py`, `jobs/monthly/ir_monthly_xls_ingest.py`, `jobs/monthly/monthly_names.py`, `jobs/monthly/tdnet_monthly_pdf_ingest.py`, `DELETE /api/v1/tables/{code}/{year}/elements`, `POST /api/v1/tables/{code}/ingest`, `POST /api/v1/tables/{code}/{year}/elements`, `PUT /api/v1/tables/{code}/{year}/doc`, `PUT /api/v1/tables/{code}/{year}/elements`
- 読み取りだけ: `jobs/migrate.py（共通・運用）`, `jobs/monthly/tdnet_monthly_pdf_sidecar.py`, `jobs/ops/bulk_files.py（共通・運用）`, `GET /api/v1/tables`, `GET /api/v1/tables/{code}/{year}`, `GET /api/v1/tables/{code}/{year}/doc`, `PUT /api/v1/tables/{code}/{year}/values`, `PUT /api/v1/tables/{code}/{year}/values/batch`

### monthly_issuers

- 書き込み: `jobs/monthly/ir_monthly_html_ingest.py`, `jobs/monthly/ir_monthly_json_ingest.py`, `jobs/monthly/ir_monthly_xls_ingest.py`, `jobs/monthly/tdnet_monthly_pdf_ingest.py`, `POST /api/v1/tables/{code}/ingest`, `PUT /api/v1/tables/{code}/industry`
- 読み取りだけ: `GET /api/v1/tables`

### monthly_past_values

- 書き込み: `jobs/monthly/ir_monthly_html_ingest.py`, `jobs/monthly/ir_monthly_json_ingest.py`, `jobs/monthly/ir_monthly_xls_ingest.py`, `jobs/monthly/monthly_names.py`, `jobs/monthly/tdnet_monthly_pdf_ingest.py`, `DELETE /api/v1/tables/{code}/{year}/elements`, `POST /api/v1/tables/{code}/ingest`, `PUT /api/v1/tables/{code}/{year}/doc`, `PUT /api/v1/tables/{code}/{year}/elements`, `PUT /api/v1/tables/{code}/{year}/values`, `PUT /api/v1/tables/{code}/{year}/values/batch`
- 読み取りだけ: `jobs/ops/bulk_files.py（共通・運用）`, `GET /api/v1/tables`, `GET /api/v1/tables/{code}/{year}`

### monthly_publications

- 書き込み: `jobs/monthly/ir_monthly_html_ingest.py`, `jobs/monthly/ir_monthly_json_ingest.py`, `jobs/monthly/ir_monthly_xls_ingest.py`, `jobs/monthly/tdnet_monthly_pdf_ingest.py`, `POST /api/v1/tables/{code}/ingest`, `PUT /api/v1/tables/publications/{code}/{year}/{month}`, `PUT /api/v1/tables/{code}/{year}/doc`, `PUT /api/v1/tables/{code}/{year}/values`, `PUT /api/v1/tables/{code}/{year}/values/batch`
- 読み取りだけ: `jobs/ops/bulk_files.py（共通・運用）`, `GET /api/chart/{code}（株価・決算）`, `GET /api/stock/{code}/filings（XBRL・決算書類）`, `GET /api/v1/tables`, `GET /api/v1/tables/publications`, `GET /api/v1/tables/{code}/{year}`, `GET /api/v1/tables/{code}/{year}/doc`

### monthly_tables

- 書き込み: `jobs/monthly/ir_monthly_html_ingest.py`, `jobs/monthly/ir_monthly_json_ingest.py`, `jobs/monthly/ir_monthly_xls_ingest.py`, `jobs/monthly/tdnet_monthly_pdf_ingest.py`, `POST /api/v1/tables/{code}/ingest`, `POST /api/v1/tables/{code}/{year}/elements`
- 読み取りだけ: `DELETE /api/v1/tables/{code}/{year}/elements`, `GET /api/v1/tables`, `GET /api/v1/tables/{code}`, `GET /api/v1/tables/{code}/{year}`, `GET /api/v1/tables/{code}/{year}/doc`, `PUT /api/v1/tables/{code}/industry`, `PUT /api/v1/tables/{code}/{year}/doc`, `PUT /api/v1/tables/{code}/{year}/elements`, `PUT /api/v1/tables/{code}/{year}/values`, `PUT /api/v1/tables/{code}/{year}/values/batch`

### monthly_values

- 書き込み: `jobs/monthly/ir_monthly_html_ingest.py`, `jobs/monthly/ir_monthly_json_ingest.py`, `jobs/monthly/ir_monthly_xls_ingest.py`, `jobs/monthly/monthly_names.py`, `jobs/monthly/tdnet_monthly_pdf_ingest.py`, `POST /api/v1/tables/{code}/ingest`, `PUT /api/v1/tables/{code}/{year}/doc`, `PUT /api/v1/tables/{code}/{year}/elements`, `PUT /api/v1/tables/{code}/{year}/values`, `PUT /api/v1/tables/{code}/{year}/values/batch`
- 読み取りだけ: `jobs/monthly/tdnet_monthly_pdf_sidecar.py`, `jobs/ops/bulk_files.py（共通・運用）`, `DELETE /api/v1/tables/{code}/{year}/elements`, `GET /api/v1/tables`, `GET /api/v1/tables/{code}/{year}`, `GET /api/v1/tables/{code}/{year}/doc`, `PUT /api/v1/tables/publications/{code}/{year}/{month}`
