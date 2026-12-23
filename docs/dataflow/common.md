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
  n0["boj.py"]:::job
  n1["corpus/documents.py"]:::job
  n2["corpus/edinet.py"]:::job
  n3["corpus/logmi.py"]:::job
  n4["corpus/tanshin.py"]:::job
  n5["corpus/tanshin_pdf.py"]:::job
  n6["corpus/timely.py"]:::job
  n7["corpus/timely_pdf.py"]:::job
  n8["fred.py"]:::job
  n9["fx_rates.py"]:::job
  n10["jmtba.py"]:::job
  n11["migrate.py"]:::job
  n12["ops/rebuild_daily_prices.py"]:::job
  n13["paper_trade/settle.py"]:::job
  n14[("boj_observations")]:::ext
  n15[("boj_series")]:::ext
  n16[("briefing_documents")]:::ext
  n17[("daily_prices")]:::ext
  n18[("edinet_archives")]:::ext
  n19[("edinet_documents")]:::ext
  n20[("fred_observations")]:::ext
  n21[("fred_series")]:::ext
  n22[("fx_rates")]:::ext
  n23[("jmtba_releases")]:::ext
  n24[("jmtba_values")]:::ext
  n25[("lending_fees")]:::ext
  n26[("margin_alerts")]:::ext
  n27[("monthly_elements")]:::ext
  n28[("statements")]:::ext
  n29[("stock_class_intervals")]:::ext
  n30[("tdnet_disclosures")]:::ext
  n31[("tdnet_pdf_documents")]:::ext
  n32[("topix")]:::ext
  n33[("transcript_tags")]:::ext
  n34[("transcripts")]:::ext
  n35[("xbrl_documents")]:::ext
  n36[("xbrl_filings")]:::ext
  n0 --> n14
  n0 --> n15
  n1 -.- n19
  n1 -.- n36
  n2 -.- n18
  n2 -.- n19
  n2 -.- n36
  n3 --> n33
  n3 --> n34
  n4 -.- n35
  n4 -.- n36
  n5 -.- n31
  n5 -.- n35
  n5 -.- n36
  n6 -.- n16
  n6 -.- n28
  n6 -.- n30
  n6 -.- n31
  n6 -.- n35
  n6 -.- n36
  n7 -.- n16
  n7 -.- n30
  n7 -.- n31
  n7 -.- n35
  n7 -.- n36
  n8 --> n20
  n8 --> n21
  n9 --> n22
  n10 --> n23
  n10 --> n24
  n11 -.- n27
  n12 --> n17
  n13 -.- n17
  n13 -.- n25
  n13 -.- n26
  n13 -.- n28
  n13 -.- n29
  n13 -.- n32
  classDef job fill:#e3ecff,stroke:#3b5bdb
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

| バッチ | 書き込み | 読み取りだけ |
|---|---|---|
| `jobs/boj.py` | `boj_observations`, `boj_series` |  |
| `jobs/corpus/documents.py` |  | `edinet_documents`, `xbrl_filings` |
| `jobs/corpus/edinet.py` |  | `edinet_archives`, `edinet_documents`, `xbrl_filings` |
| `jobs/corpus/logmi.py` | `transcript_tags`, `transcripts` | `stocks` |
| `jobs/corpus/tanshin.py` |  | `xbrl_documents`, `xbrl_filings` |
| `jobs/corpus/tanshin_pdf.py` |  | `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/corpus/timely.py` |  | `briefing_documents`, `statements`, `tdnet_disclosures`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/corpus/timely_pdf.py` |  | `briefing_documents`, `stocks`, `tdnet_disclosures`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/fred.py` | `fred_observations`, `fred_series` |  |
| `jobs/fx_rates.py` | `fx_rates` |  |
| `jobs/jmtba.py` | `jmtba_releases`, `jmtba_values` |  |
| `jobs/migrate.py` |  | `monthly_elements` |
| `jobs/ops/rebuild_daily_prices.py` | `daily_prices` |  |
| `jobs/paper_trade/settle.py` |  | `daily_prices`, `lending_fees`, `margin_alerts`, `statements`, `stock_class_intervals`, `stocks`, `topix` |
