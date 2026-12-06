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
  n0["corpus/edinet.py"]:::job
  n1["corpus/tanshin.py"]:::job
  n2["fx_rates.py"]:::job
  n3["migrate.py"]:::job
  n4["ops/rebuild_daily_prices.py"]:::job
  n5[("daily_prices")]:::ext
  n6[("edinet_archives")]:::ext
  n7[("edinet_documents")]:::ext
  n8[("fx_rates")]:::ext
  n9[("monthly_element_sources")]:::ext
  n10[("monthly_elements")]:::ext
  n11[("monthly_issuers")]:::ext
  n12[("monthly_publications")]:::ext
  n13[("monthly_tables")]:::ext
  n14[("monthly_values")]:::ext
  n15[("xbrl_documents")]:::ext
  n16[("xbrl_elements")]:::ext
  n17[("xbrl_filings")]:::ext
  n18[("xbrl_financials")]:::ext
  n0 -.- n6
  n0 -.- n7
  n0 -.- n17
  n1 -.- n15
  n1 -.- n17
  n2 --> n8
  n3 --> n9
  n3 --> n10
  n3 --> n11
  n3 --> n12
  n3 --> n13
  n3 --> n14
  n3 --> n16
  n3 --> n18
  n4 --> n5
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| バッチ | 書き込み | 読み取りだけ |
|---|---|---|
| `jobs/corpus/edinet.py` |  | `edinet_archives`, `edinet_documents`, `xbrl_filings` |
| `jobs/corpus/tanshin.py` |  | `xbrl_documents`, `xbrl_filings` |
| `jobs/fx_rates.py` | `fx_rates` |  |
| `jobs/migrate.py` | `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_publications`, `monthly_tables`, `monthly_values`, `xbrl_elements`, `xbrl_financials` | `stocks` |
| `jobs/ops/rebuild_daily_prices.py` | `daily_prices` |  |
