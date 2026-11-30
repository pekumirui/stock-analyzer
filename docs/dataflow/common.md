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
  n0["fx_rates.py"]:::job
  n1["migrate.py"]:::job
  n2["ops/rebuild_daily_prices.py"]:::job
  n3[("daily_prices")]:::ext
  n4[("fx_rates")]:::ext
  n5[("monthly_element_sources")]:::ext
  n6[("monthly_elements")]:::ext
  n7[("monthly_issuers")]:::ext
  n8[("monthly_publications")]:::ext
  n9[("monthly_tables")]:::ext
  n10[("monthly_values")]:::ext
  n11[("xbrl_elements")]:::ext
  n12[("xbrl_financials")]:::ext
  n0 --> n4
  n1 --> n5
  n1 --> n6
  n1 --> n7
  n1 --> n8
  n1 --> n9
  n1 --> n10
  n1 -.- n11
  n1 --> n12
  n2 --> n3
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| バッチ | 書き込み | 読み取りだけ |
|---|---|---|
| `jobs/fx_rates.py` | `fx_rates` |  |
| `jobs/migrate.py` | `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_publications`, `monthly_tables`, `monthly_values`, `xbrl_financials` | `stocks`, `xbrl_elements` |
| `jobs/ops/rebuild_daily_prices.py` | `daily_prices` |  |
