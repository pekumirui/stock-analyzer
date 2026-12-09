# データの流れ: 共通・運用

読み方と作り方は [DATA_FLOW.md](../DATA_FLOW.md)。全体の表と影響の調べ方は [ビューア](viewer.html)。

図の見方: 左がバッチ・API、右が表。実線の矢印は書き込み、点線は読み取りだけ。灰色の点線の枠はほかの機能の表。`stocks` はほぼ全部が読み取るので、読み取りの線は省く（表には出す。線が残らないバッチ・API は図から外す）。

## バッチ

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["corpus/documents.py"]:::job
  n1["corpus/edinet.py"]:::job
  n2["corpus/tanshin.py"]:::job
  n3["corpus/tanshin_pdf.py"]:::job
  n4["fred.py"]:::job
  n5["fx_rates.py"]:::job
  n6["migrate.py"]:::job
  n7["ops/rebuild_daily_prices.py"]:::job
  n8[("daily_prices")]:::ext
  n9[("edinet_archives")]:::ext
  n10[("edinet_documents")]:::ext
  n11[("fred_observations")]:::ext
  n12[("fred_series")]:::ext
  n13[("fx_rates")]:::ext
  n14[("monthly_element_sources")]:::ext
  n15[("monthly_elements")]:::ext
  n16[("monthly_issuers")]:::ext
  n17[("monthly_publications")]:::ext
  n18[("monthly_tables")]:::ext
  n19[("monthly_values")]:::ext
  n20[("tdnet_pdf_documents")]:::ext
  n21[("xbrl_documents")]:::ext
  n22[("xbrl_elements")]:::ext
  n23[("xbrl_filings")]:::ext
  n24[("xbrl_financials")]:::ext
  n0 -.- n10
  n0 -.- n23
  n1 -.- n9
  n1 -.- n10
  n1 -.- n23
  n2 -.- n21
  n2 -.- n23
  n3 -.- n20
  n3 -.- n21
  n3 -.- n23
  n4 --> n11
  n4 --> n12
  n5 --> n13
  n6 --> n14
  n6 --> n15
  n6 --> n16
  n6 --> n17
  n6 --> n18
  n6 --> n19
  n6 --> n22
  n6 --> n24
  n7 --> n8
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| バッチ | 書き込み | 読み取りだけ |
|---|---|---|
| `jobs/corpus/documents.py` |  | `edinet_documents`, `xbrl_filings` |
| `jobs/corpus/edinet.py` |  | `edinet_archives`, `edinet_documents`, `xbrl_filings` |
| `jobs/corpus/tanshin.py` |  | `xbrl_documents`, `xbrl_filings` |
| `jobs/corpus/tanshin_pdf.py` |  | `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/fred.py` | `fred_observations`, `fred_series` |  |
| `jobs/fx_rates.py` | `fx_rates` |  |
| `jobs/migrate.py` | `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_publications`, `monthly_tables`, `monthly_values`, `xbrl_elements`, `xbrl_financials` | `stocks` |
| `jobs/ops/rebuild_daily_prices.py` | `daily_prices` |  |
