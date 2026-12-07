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
  n4["fx_rates.py"]:::job
  n5["migrate.py"]:::job
  n6["ops/rebuild_daily_prices.py"]:::job
  n7[("daily_prices")]:::ext
  n8[("edinet_archives")]:::ext
  n9[("edinet_documents")]:::ext
  n10[("fx_rates")]:::ext
  n11[("monthly_element_sources")]:::ext
  n12[("monthly_elements")]:::ext
  n13[("monthly_issuers")]:::ext
  n14[("monthly_publications")]:::ext
  n15[("monthly_tables")]:::ext
  n16[("monthly_values")]:::ext
  n17[("tdnet_pdf_documents")]:::ext
  n18[("xbrl_documents")]:::ext
  n19[("xbrl_elements")]:::ext
  n20[("xbrl_filings")]:::ext
  n21[("xbrl_financials")]:::ext
  n0 -.- n9
  n0 -.- n20
  n1 -.- n8
  n1 -.- n9
  n1 -.- n20
  n2 -.- n18
  n2 -.- n20
  n3 -.- n17
  n3 -.- n18
  n3 -.- n20
  n4 --> n10
  n5 --> n11
  n5 --> n12
  n5 --> n13
  n5 --> n14
  n5 --> n15
  n5 --> n16
  n5 --> n19
  n5 --> n21
  n6 --> n7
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
| `jobs/fx_rates.py` | `fx_rates` |  |
| `jobs/migrate.py` | `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_publications`, `monthly_tables`, `monthly_values`, `xbrl_elements`, `xbrl_financials` | `stocks` |
| `jobs/ops/rebuild_daily_prices.py` | `daily_prices` |  |
