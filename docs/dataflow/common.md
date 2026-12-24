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
  n8["corpus/timely_pdf_irbank.py"]:::job
  n9["fred.py"]:::job
  n10["fx_rates.py"]:::job
  n11["jmtba.py"]:::job
  n12["migrate.py"]:::job
  n13["ops/rebuild_daily_prices.py"]:::job
  n14["paper_trade/settle.py"]:::job
  n15[("boj_observations")]:::ext
  n16[("boj_series")]:::ext
  n17[("briefing_documents")]:::ext
  n18[("daily_prices")]:::ext
  n19[("edinet_archives")]:::ext
  n20[("edinet_documents")]:::ext
  n21[("fred_observations")]:::ext
  n22[("fred_series")]:::ext
  n23[("fx_rates")]:::ext
  n24[("jmtba_releases")]:::ext
  n25[("jmtba_values")]:::ext
  n26[("lending_fees")]:::ext
  n27[("margin_alerts")]:::ext
  n28[("monthly_elements")]:::ext
  n29[("statements")]:::ext
  n30[("stock_class_intervals")]:::ext
  n31[("tdnet_disclosures")]:::ext
  n32[("tdnet_pdf_documents")]:::ext
  n33[("topix")]:::ext
  n34[("transcript_tags")]:::ext
  n35[("transcripts")]:::ext
  n36[("xbrl_documents")]:::ext
  n37[("xbrl_filings")]:::ext
  n0 --> n15
  n0 --> n16
  n1 -.- n20
  n1 -.- n37
  n2 -.- n19
  n2 -.- n20
  n2 -.- n37
  n3 --> n34
  n3 --> n35
  n4 -.- n36
  n4 -.- n37
  n5 -.- n32
  n5 -.- n36
  n5 -.- n37
  n6 -.- n17
  n6 -.- n29
  n6 -.- n31
  n6 -.- n32
  n6 -.- n36
  n6 -.- n37
  n7 -.- n17
  n7 -.- n31
  n7 -.- n32
  n7 -.- n36
  n7 -.- n37
  n8 -.- n17
  n8 -.- n31
  n8 -.- n32
  n8 -.- n36
  n8 -.- n37
  n9 --> n21
  n9 --> n22
  n10 --> n23
  n11 --> n24
  n11 --> n25
  n12 -.- n28
  n13 --> n18
  n14 -.- n18
  n14 -.- n26
  n14 -.- n27
  n14 -.- n29
  n14 -.- n30
  n14 -.- n33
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
| `jobs/corpus/timely_pdf_irbank.py` |  | `briefing_documents`, `stocks`, `tdnet_disclosures`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/fred.py` | `fred_observations`, `fred_series` |  |
| `jobs/fx_rates.py` | `fx_rates` |  |
| `jobs/jmtba.py` | `jmtba_releases`, `jmtba_values` |  |
| `jobs/migrate.py` |  | `monthly_elements` |
| `jobs/ops/rebuild_daily_prices.py` | `daily_prices` |  |
| `jobs/paper_trade/settle.py` |  | `daily_prices`, `lending_fees`, `margin_alerts`, `statements`, `stock_class_intervals`, `stocks`, `topix` |
