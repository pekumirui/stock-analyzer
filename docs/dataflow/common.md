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
  n13["ops/bulk_files.py"]:::job
  n14["ops/rebuild_daily_prices.py"]:::job
  n15["paper_trade/settle.py"]:::job
  n16[("boj_observations")]:::ext
  n17[("boj_series")]:::ext
  n18[("briefing_documents")]:::ext
  n19[("daily_prices")]:::ext
  n20[("edinet_archives")]:::ext
  n21[("edinet_buyback_resolutions")]:::ext
  n22[("edinet_buybacks")]:::ext
  n23[("edinet_documents")]:::ext
  n24[("fred_observations")]:::ext
  n25[("fred_series")]:::ext
  n26[("fx_rates")]:::ext
  n27[("jmtba_releases")]:::ext
  n28[("jmtba_values")]:::ext
  n29[("large_holding_reports")]:::ext
  n30[("large_holdings")]:::ext
  n31[("lending_fees")]:::ext
  n32[("lending_stops")]:::ext
  n33[("margin_alerts")]:::ext
  n34[("monthly_elements")]:::ext
  n35[("monthly_past_values")]:::ext
  n36[("monthly_publications")]:::ext
  n37[("monthly_values")]:::ext
  n38[("statements")]:::ext
  n39[("stock_class_intervals")]:::ext
  n40[("tdnet_disclosures")]:::ext
  n41[("tdnet_pdf_documents")]:::ext
  n42[("topix")]:::ext
  n43[("transcript_tags")]:::ext
  n44[("transcripts")]:::ext
  n45[("xbrl_documents")]:::ext
  n46[("xbrl_filings")]:::ext
  n47[("xbrl_financials")]:::ext
  n48[("xbrl_major_shareholders")]:::ext
  n49[("xbrl_segments")]:::ext
  n50[("xbrl_shareholder_filings")]:::ext
  n51[("xbrl_std_items")]:::ext
  n0 --> n16
  n0 --> n17
  n1 -.- n23
  n1 -.- n46
  n2 -.- n20
  n2 -.- n23
  n2 -.- n46
  n3 --> n43
  n3 --> n44
  n4 -.- n45
  n4 -.- n46
  n5 -.- n41
  n5 -.- n45
  n5 -.- n46
  n6 -.- n18
  n6 -.- n38
  n6 -.- n40
  n6 -.- n41
  n6 -.- n45
  n6 -.- n46
  n7 -.- n18
  n7 -.- n40
  n7 -.- n41
  n7 -.- n45
  n7 -.- n46
  n8 -.- n18
  n8 -.- n40
  n8 -.- n41
  n8 -.- n45
  n8 -.- n46
  n9 --> n24
  n9 --> n25
  n10 --> n26
  n11 --> n27
  n11 --> n28
  n12 -.- n34
  n13 -.- n21
  n13 -.- n22
  n13 -.- n23
  n13 -.- n29
  n13 -.- n30
  n13 -.- n34
  n13 -.- n35
  n13 -.- n36
  n13 -.- n37
  n13 -.- n38
  n13 -.- n40
  n13 -.- n46
  n13 -.- n47
  n13 -.- n48
  n13 -.- n49
  n13 -.- n50
  n13 -.- n51
  n14 --> n19
  n15 -.- n19
  n15 -.- n31
  n15 -.- n32
  n15 -.- n33
  n15 -.- n38
  n15 -.- n39
  n15 -.- n42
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
| `jobs/ops/bulk_files.py` |  | `edinet_buyback_resolutions`, `edinet_buybacks`, `edinet_documents`, `large_holding_reports`, `large_holdings`, `monthly_elements`, `monthly_past_values`, `monthly_publications`, `monthly_values`, `statements`, `tdnet_disclosures`, `xbrl_filings`, `xbrl_financials`, `xbrl_major_shareholders`, `xbrl_segments`, `xbrl_shareholder_filings`, `xbrl_std_items` |
| `jobs/ops/rebuild_daily_prices.py` | `daily_prices` |  |
| `jobs/paper_trade/settle.py` |  | `daily_prices`, `lending_fees`, `lending_stops`, `margin_alerts`, `statements`, `stock_class_intervals`, `stocks`, `topix` |
