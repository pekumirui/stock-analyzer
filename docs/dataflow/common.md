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
  n7["corpus/timely_list_irbank.py"]:::job
  n8["corpus/timely_pdf.py"]:::job
  n9["corpus/timely_pdf_irbank.py"]:::job
  n10["fred.py"]:::job
  n11["fx_rates.py"]:::job
  n12["jmtba.py"]:::job
  n13["migrate.py"]:::job
  n14["ops/bulk_files.py"]:::job
  n15["ops/rebuild_daily_prices.py"]:::job
  n16["paper_trade/settle.py"]:::job
  n17[("boj_observations")]:::ext
  n18[("boj_series")]:::ext
  n19[("briefing_documents")]:::ext
  n20[("daily_prices")]:::ext
  n21[("edinet_archives")]:::ext
  n22[("edinet_buyback_resolutions")]:::ext
  n23[("edinet_buybacks")]:::ext
  n24[("edinet_documents")]:::ext
  n25[("fred_observations")]:::ext
  n26[("fred_series")]:::ext
  n27[("fx_rates")]:::ext
  n28[("jmtba_releases")]:::ext
  n29[("jmtba_values")]:::ext
  n30[("large_holding_reports")]:::ext
  n31[("large_holdings")]:::ext
  n32[("lending_fees")]:::ext
  n33[("lending_stops")]:::ext
  n34[("margin_alerts")]:::ext
  n35[("monthly_elements")]:::ext
  n36[("monthly_past_values")]:::ext
  n37[("monthly_publications")]:::ext
  n38[("monthly_values")]:::ext
  n39[("statements")]:::ext
  n40[("stock_class_intervals")]:::ext
  n41[("tdnet_disclosures")]:::ext
  n42[("tdnet_pdf_documents")]:::ext
  n43[("topix")]:::ext
  n44[("transcript_tags")]:::ext
  n45[("transcripts")]:::ext
  n46[("xbrl_documents")]:::ext
  n47[("xbrl_filings")]:::ext
  n48[("xbrl_financials")]:::ext
  n49[("xbrl_major_shareholders")]:::ext
  n50[("xbrl_segments")]:::ext
  n51[("xbrl_shareholder_filings")]:::ext
  n52[("xbrl_std_items")]:::ext
  n0 --> n17
  n0 --> n18
  n1 -.- n24
  n1 -.- n47
  n2 -.- n21
  n2 -.- n24
  n2 -.- n47
  n3 --> n44
  n3 --> n45
  n4 -.- n46
  n4 -.- n47
  n5 -.- n42
  n5 -.- n46
  n5 -.- n47
  n6 -.- n19
  n6 -.- n39
  n6 -.- n41
  n6 -.- n42
  n6 -.- n46
  n6 -.- n47
  n7 --> n41
  n8 -.- n19
  n8 -.- n41
  n8 -.- n42
  n8 -.- n46
  n8 -.- n47
  n9 -.- n19
  n9 -.- n41
  n9 -.- n42
  n9 -.- n46
  n9 -.- n47
  n10 --> n25
  n10 --> n26
  n11 --> n27
  n12 --> n28
  n12 --> n29
  n13 -.- n35
  n14 -.- n22
  n14 -.- n23
  n14 -.- n24
  n14 -.- n30
  n14 -.- n31
  n14 -.- n35
  n14 -.- n36
  n14 -.- n37
  n14 -.- n38
  n14 -.- n39
  n14 -.- n41
  n14 -.- n47
  n14 -.- n48
  n14 -.- n49
  n14 -.- n50
  n14 -.- n51
  n14 -.- n52
  n15 --> n20
  n16 -.- n20
  n16 -.- n32
  n16 -.- n33
  n16 -.- n34
  n16 -.- n39
  n16 -.- n40
  n16 -.- n43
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
| `jobs/corpus/timely_list_irbank.py` | `tdnet_disclosures` | `stocks` |
| `jobs/corpus/timely_pdf.py` |  | `briefing_documents`, `stocks`, `tdnet_disclosures`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/corpus/timely_pdf_irbank.py` |  | `briefing_documents`, `stocks`, `tdnet_disclosures`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings` |
| `jobs/fred.py` | `fred_observations`, `fred_series` |  |
| `jobs/fx_rates.py` | `fx_rates` |  |
| `jobs/jmtba.py` | `jmtba_releases`, `jmtba_values` |  |
| `jobs/migrate.py` |  | `monthly_elements` |
| `jobs/ops/bulk_files.py` |  | `edinet_buyback_resolutions`, `edinet_buybacks`, `edinet_documents`, `large_holding_reports`, `large_holdings`, `monthly_elements`, `monthly_past_values`, `monthly_publications`, `monthly_values`, `statements`, `tdnet_disclosures`, `xbrl_filings`, `xbrl_financials`, `xbrl_major_shareholders`, `xbrl_segments`, `xbrl_shareholder_filings`, `xbrl_std_items` |
| `jobs/ops/rebuild_daily_prices.py` | `daily_prices` |  |
| `jobs/paper_trade/settle.py` |  | `daily_prices`, `lending_fees`, `lending_stops`, `margin_alerts`, `statements`, `stock_class_intervals`, `stocks`, `topix` |
