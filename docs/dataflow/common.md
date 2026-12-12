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
  n4["corpus/timely_db.py"]:::job
  n5["fred.py"]:::job
  n6["fx_rates.py"]:::job
  n7["jmtba.py"]:::job
  n8["migrate.py"]:::job
  n9["ops/rebuild_daily_prices.py"]:::job
  n10[("daily_prices")]:::ext
  n11[("edinet_archives")]:::ext
  n12[("edinet_documents")]:::ext
  n13[("fred_observations")]:::ext
  n14[("fred_series")]:::ext
  n15[("fx_rates")]:::ext
  n16[("jmtba_releases")]:::ext
  n17[("jmtba_values")]:::ext
  n18[("monthly_element_sources")]:::ext
  n19[("monthly_elements")]:::ext
  n20[("monthly_issuers")]:::ext
  n21[("monthly_publications")]:::ext
  n22[("monthly_tables")]:::ext
  n23[("monthly_values")]:::ext
  n24[("statements")]:::ext
  n25[("tdnet_pdf_documents")]:::ext
  n26[("xbrl_documents")]:::ext
  n27[("xbrl_elements")]:::ext
  n28[("xbrl_filings")]:::ext
  n29[("xbrl_financials")]:::ext
  n0 -.- n12
  n0 -.- n28
  n1 -.- n11
  n1 -.- n12
  n1 -.- n28
  n2 -.- n26
  n2 -.- n28
  n3 -.- n25
  n3 -.- n26
  n3 -.- n28
  n4 -.- n24
  n4 -.- n25
  n4 -.- n26
  n4 -.- n28
  n5 --> n13
  n5 --> n14
  n6 --> n15
  n7 --> n16
  n7 --> n17
  n8 --> n18
  n8 --> n19
  n8 --> n20
  n8 --> n21
  n8 --> n22
  n8 --> n23
  n8 --> n27
  n8 --> n29
  n9 --> n10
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
| `jobs/corpus/timely_db.py` |  | `statements`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/fred.py` | `fred_observations`, `fred_series` |  |
| `jobs/fx_rates.py` | `fx_rates` |  |
| `jobs/jmtba.py` | `jmtba_releases`, `jmtba_values` |  |
| `jobs/migrate.py` | `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_publications`, `monthly_tables`, `monthly_values`, `xbrl_elements`, `xbrl_financials` | `stocks` |
| `jobs/ops/rebuild_daily_prices.py` | `daily_prices` |  |
