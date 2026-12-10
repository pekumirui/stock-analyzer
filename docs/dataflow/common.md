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
  n6["jmtba.py"]:::job
  n7["migrate.py"]:::job
  n8["ops/rebuild_daily_prices.py"]:::job
  n9[("daily_prices")]:::ext
  n10[("edinet_archives")]:::ext
  n11[("edinet_documents")]:::ext
  n12[("fred_observations")]:::ext
  n13[("fred_series")]:::ext
  n14[("fx_rates")]:::ext
  n15[("jmtba_releases")]:::ext
  n16[("jmtba_values")]:::ext
  n17[("monthly_element_sources")]:::ext
  n18[("monthly_elements")]:::ext
  n19[("monthly_issuers")]:::ext
  n20[("monthly_publications")]:::ext
  n21[("monthly_tables")]:::ext
  n22[("monthly_values")]:::ext
  n23[("tdnet_pdf_documents")]:::ext
  n24[("xbrl_documents")]:::ext
  n25[("xbrl_elements")]:::ext
  n26[("xbrl_filings")]:::ext
  n27[("xbrl_financials")]:::ext
  n0 -.- n11
  n0 -.- n26
  n1 -.- n10
  n1 -.- n11
  n1 -.- n26
  n2 -.- n24
  n2 -.- n26
  n3 -.- n23
  n3 -.- n24
  n3 -.- n26
  n4 --> n12
  n4 --> n13
  n5 --> n14
  n6 --> n15
  n6 --> n16
  n7 --> n17
  n7 --> n18
  n7 --> n19
  n7 --> n20
  n7 --> n21
  n7 --> n22
  n7 --> n25
  n7 --> n27
  n8 --> n9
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
| `jobs/jmtba.py` | `jmtba_releases`, `jmtba_values` |  |
| `jobs/migrate.py` | `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_publications`, `monthly_tables`, `monthly_values`, `xbrl_elements`, `xbrl_financials` | `stocks` |
| `jobs/ops/rebuild_daily_prices.py` | `daily_prices` |  |
