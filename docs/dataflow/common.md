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
  n7["fred.py"]:::job
  n8["fx_rates.py"]:::job
  n9["jmtba.py"]:::job
  n10["migrate.py"]:::job
  n11["ops/rebuild_daily_prices.py"]:::job
  n12["paper_trade/settle.py"]:::job
  n13[("boj_observations")]:::ext
  n14[("boj_series")]:::ext
  n15[("daily_prices")]:::ext
  n16[("edinet_archives")]:::ext
  n17[("edinet_documents")]:::ext
  n18[("fred_observations")]:::ext
  n19[("fred_series")]:::ext
  n20[("fx_rates")]:::ext
  n21[("jmtba_releases")]:::ext
  n22[("jmtba_values")]:::ext
  n23[("monthly_elements")]:::ext
  n24[("statements")]:::ext
  n25[("tdnet_disclosures")]:::ext
  n26[("tdnet_pdf_documents")]:::ext
  n27[("topix")]:::ext
  n28[("transcript_tags")]:::ext
  n29[("transcripts")]:::ext
  n30[("xbrl_documents")]:::ext
  n31[("xbrl_filings")]:::ext
  n0 --> n13
  n0 --> n14
  n1 -.- n17
  n1 -.- n31
  n2 -.- n16
  n2 -.- n17
  n2 -.- n31
  n3 --> n28
  n3 --> n29
  n4 -.- n30
  n4 -.- n31
  n5 -.- n26
  n5 -.- n30
  n5 -.- n31
  n6 -.- n24
  n6 -.- n25
  n6 -.- n26
  n6 -.- n30
  n6 -.- n31
  n7 --> n18
  n7 --> n19
  n8 --> n20
  n9 --> n21
  n9 --> n22
  n10 -.- n23
  n11 --> n15
  n12 -.- n15
  n12 -.- n24
  n12 -.- n27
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
| `jobs/corpus/timely.py` |  | `statements`, `tdnet_disclosures`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/fred.py` | `fred_observations`, `fred_series` |  |
| `jobs/fx_rates.py` | `fx_rates` |  |
| `jobs/jmtba.py` | `jmtba_releases`, `jmtba_values` |  |
| `jobs/migrate.py` |  | `monthly_elements` |
| `jobs/ops/rebuild_daily_prices.py` | `daily_prices` |  |
| `jobs/paper_trade/settle.py` |  | `daily_prices`, `statements`, `topix` |
