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
  n2["corpus/logmi.py"]:::job
  n3["corpus/tanshin.py"]:::job
  n4["corpus/tanshin_pdf.py"]:::job
  n5["corpus/timely.py"]:::job
  n6["fred.py"]:::job
  n7["fx_rates.py"]:::job
  n8["jmtba.py"]:::job
  n9["migrate.py"]:::job
  n10["ops/rebuild_daily_prices.py"]:::job
  n11[("daily_prices")]:::ext
  n12[("edinet_archives")]:::ext
  n13[("edinet_documents")]:::ext
  n14[("fin_models")]:::ext
  n15[("fred_observations")]:::ext
  n16[("fred_series")]:::ext
  n17[("fx_rates")]:::ext
  n18[("jmtba_releases")]:::ext
  n19[("jmtba_values")]:::ext
  n20[("monthly_element_sources")]:::ext
  n21[("monthly_elements")]:::ext
  n22[("monthly_issuers")]:::ext
  n23[("monthly_publications")]:::ext
  n24[("monthly_tables")]:::ext
  n25[("monthly_values")]:::ext
  n26[("statements")]:::ext
  n27[("tdnet_disclosures")]:::ext
  n28[("tdnet_pdf_documents")]:::ext
  n29[("transcript_tags")]:::ext
  n30[("transcripts")]:::ext
  n31[("xbrl_documents")]:::ext
  n32[("xbrl_elements")]:::ext
  n33[("xbrl_filings")]:::ext
  n34[("xbrl_financials")]:::ext
  n0 -.- n13
  n0 -.- n33
  n1 -.- n12
  n1 -.- n13
  n1 -.- n33
  n2 --> n29
  n2 --> n30
  n3 -.- n31
  n3 -.- n33
  n4 -.- n28
  n4 -.- n31
  n4 -.- n33
  n5 -.- n26
  n5 -.- n27
  n5 -.- n28
  n5 -.- n31
  n5 -.- n33
  n6 --> n15
  n6 --> n16
  n7 --> n17
  n8 --> n18
  n8 --> n19
  n9 --> n14
  n9 --> n20
  n9 --> n21
  n9 --> n22
  n9 --> n23
  n9 --> n24
  n9 --> n25
  n9 --> n32
  n9 --> n33
  n9 --> n34
  n10 --> n11
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| バッチ | 書き込み | 読み取りだけ |
|---|---|---|
| `jobs/corpus/documents.py` |  | `edinet_documents`, `xbrl_filings` |
| `jobs/corpus/edinet.py` |  | `edinet_archives`, `edinet_documents`, `xbrl_filings` |
| `jobs/corpus/logmi.py` | `transcript_tags`, `transcripts` | `stocks` |
| `jobs/corpus/tanshin.py` |  | `xbrl_documents`, `xbrl_filings` |
| `jobs/corpus/tanshin_pdf.py` |  | `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/corpus/timely.py` |  | `statements`, `tdnet_disclosures`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/fred.py` | `fred_observations`, `fred_series` |  |
| `jobs/fx_rates.py` | `fx_rates` |  |
| `jobs/jmtba.py` | `jmtba_releases`, `jmtba_values` |  |
| `jobs/migrate.py` | `fin_models`, `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_publications`, `monthly_tables`, `monthly_values`, `xbrl_elements`, `xbrl_filings`, `xbrl_financials` | `stocks` |
| `jobs/ops/rebuild_daily_prices.py` | `daily_prices` |  |
