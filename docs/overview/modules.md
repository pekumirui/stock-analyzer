# モジュールの依存

入口は [OVERVIEW.md](../OVERVIEW.md)。

`app`・`jobs`・`mcp`・`tools`・`analyzer` の Python の `import` を AST で読み、パッケージ単位にまとめた。関数の中の `import` も数える。

- パッケージは `app/<機能>`・`jobs/<機能>`・`tools/<名前>`・`mcp`・`analyzer`。各フォルダの直下のファイルは `app`・`jobs`・`tools` の名前で 1 つにする
- `vendor` は `app/xbrlp` と `app/edinet_wrapper` をまとめた 1 つの箱
- ほぼ全部が使う共通（`app` 直下の db・models・config など、`jobs` 直下）へ向かう線は図から省く。表には出す
- 青い枠はその図の主役、灰色の点線の枠はそれ以外。点線の矢印は `app` が `jobs` を使っている線（「jobs と app」の図）
- `import` があるだけで、実行時に呼ぶかは見ない。テストは数えない

## app の中

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["app"]:::own
  n1["app/api"]:::own
  n2["app/bulk"]:::own
  n3["app/corpus"]:::own
  n4["app/edinet"]:::own
  n5["app/fin_model"]:::own
  n6["app/lake"]:::own
  n7["app/literature"]:::own
  n8["app/market"]:::own
  n9["app/monthly"]:::own
  n10["app/paper_trade"]:::own
  n11["app/research"]:::own
  n12["app/supply"]:::own
  n13["app/transcripts"]:::own
  n14["app/xbrl"]:::own
  n15["vendor"]:::own
  n0 --> n1
  n0 --> n8
  n0 --> n9
  n0 --> n14
  n1 --> n3
  n1 --> n4
  n1 --> n5
  n1 --> n7
  n1 --> n8
  n1 --> n9
  n1 --> n12
  n1 --> n13
  n1 --> n14
  n2 --> n8
  n2 --> n9
  n2 --> n14
  n3 --> n4
  n3 --> n8
  n3 --> n14
  n4 --> n14
  n4 --> n15
  n5 --> n8
  n5 --> n14
  n6 --> n3
  n7 --> n6
  n8 --> n5
  n8 --> n10
  n8 --> n14
  n10 --> n8
  n11 --> n8
  n13 --> n3
  n14 --> n4
  n14 --> n8
  n14 --> n15
  classDef own fill:#e3ecff,stroke:#3b5bdb
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

## jobs と app

矢印は `import` する側から、される側へ。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["app/bulk"]:::ext
  n1["app/corpus"]:::ext
  n2["app/edinet"]:::ext
  n3["app/lake"]:::ext
  n4["app/literature"]:::ext
  n5["app/market"]:::ext
  n6["app/monthly"]:::ext
  n7["app/paper_trade"]:::ext
  n8["app/supply"]:::ext
  n9["app/transcripts"]:::ext
  n10["app/xbrl"]:::ext
  n11["jobs"]:::own
  n12["jobs/corpus"]:::own
  n13["jobs/edinet"]:::own
  n14["jobs/lake"]:::own
  n15["jobs/literature"]:::own
  n16["jobs/market"]:::own
  n17["jobs/monthly"]:::own
  n18["jobs/ops"]:::own
  n19["jobs/paper_trade"]:::own
  n20["jobs/supply"]:::own
  n21["jobs/xbrl"]:::own
  n22["vendor"]:::ext
  n11 --> n6
  n12 --> n1
  n12 --> n2
  n12 --> n9
  n12 --> n21
  n13 --> n2
  n13 --> n5
  n13 --> n10
  n13 --> n22
  n14 --> n1
  n14 --> n3
  n15 --> n3
  n15 --> n4
  n16 --> n5
  n16 --> n10
  n16 --> n17
  n16 --> n18
  n17 --> n6
  n17 --> n10
  n18 --> n0
  n19 --> n7
  n20 --> n8
  n21 --> n2
  n21 --> n10
  n21 --> n22
  classDef own fill:#e3ecff,stroke:#3b5bdb
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

## tools・mcp・analyzer

これらを向く線・これらから出る線。`app`・`jobs` 直下（共通）への線は省く。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["analyzer"]:::own
  n1["app/api"]:::ext
  n2["app/bulk"]:::ext
  n3["app/corpus"]:::ext
  n4["app/fin_model"]:::ext
  n5["app/lake"]:::ext
  n6["app/literature"]:::ext
  n7["app/market"]:::ext
  n8["app/monthly"]:::ext
  n9["app/paper_trade"]:::ext
  n10["app/transcripts"]:::ext
  n11["app/xbrl"]:::ext
  n12["jobs/corpus"]:::ext
  n13["jobs/monthly"]:::ext
  n14["jobs/xbrl"]:::ext
  n15["mcp"]:::own
  n16["tools/ci"]:::own
  n17["tools/corpus"]:::own
  n18["tools/dataflow"]:::own
  n19["tools/jobs"]:::own
  n20["tools/literature"]:::own
  n21["tools/logmi"]:::own
  n22["tools/market"]:::own
  n23["tools/mcp"]:::own
  n24["tools/monthly"]:::own
  n25["tools/overview"]:::own
  n26["tools/paper_trade"]:::own
  n27["tools/schema"]:::own
  n28["tools/screen"]:::own
  n29["tools/settings"]:::own
  n30["tools/tdnet_pdf"]:::own
  n31["tools/wiki"]:::own
  n32["tools/xbrl"]:::own
  n33["vendor"]:::ext
  n0 --> n3
  n0 --> n7
  n15 --> n2
  n15 --> n3
  n15 --> n4
  n15 --> n5
  n15 --> n6
  n15 --> n7
  n15 --> n9
  n15 --> n11
  n16 --> n18
  n16 --> n19
  n16 --> n23
  n16 --> n25
  n16 --> n27
  n16 --> n28
  n16 --> n29
  n17 --> n3
  n17 --> n7
  n17 --> n11
  n19 --> n18
  n19 --> n23
  n20 --> n6
  n21 --> n3
  n21 --> n10
  n21 --> n12
  n22 --> n7
  n22 --> n11
  n24 --> n1
  n24 --> n8
  n24 --> n11
  n24 --> n13
  n25 --> n18
  n25 --> n19
  n26 --> n9
  n27 --> n18
  n28 --> n18
  n30 --> n11
  n30 --> n14
  n31 --> n27
  n32 --> n11
  n32 --> n33
  classDef own fill:#e3ecff,stroke:#3b5bdb
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

## パッケージごとの依存先

図で省いた共通も含む。

| パッケージ | 依存先 |
|---|---|
| `analyzer` | `app`, `app/corpus`, `app/market` |
| `app` | `app/api`, `app/market`, `app/monthly`, `app/xbrl` |
| `app/api` | `app`, `app/corpus`, `app/edinet`, `app/fin_model`, `app/literature`, `app/market`, `app/monthly`, `app/supply`, `app/transcripts`, `app/xbrl` |
| `app/bulk` | `app`, `app/market`, `app/monthly`, `app/xbrl` |
| `app/corpus` | `app`, `app/edinet`, `app/market`, `app/xbrl` |
| `app/edinet` | `app`, `app/xbrl`, `vendor` |
| `app/fin_model` | `app`, `app/market`, `app/xbrl` |
| `app/lake` | `app`, `app/corpus` |
| `app/literature` | `app`, `app/lake` |
| `app/market` | `app`, `app/fin_model`, `app/paper_trade`, `app/xbrl` |
| `app/monthly` | `app` |
| `app/paper_trade` | `app`, `app/market` |
| `app/research` | `app/market` |
| `app/supply` | `app` |
| `app/transcripts` | `app`, `app/corpus` |
| `app/xbrl` | `app`, `app/edinet`, `app/market`, `vendor` |
| `jobs` | `app`, `app/monthly` |
| `jobs/corpus` | `app`, `app/corpus`, `app/edinet`, `app/transcripts`, `jobs`, `jobs/xbrl` |
| `jobs/edinet` | `app`, `app/edinet`, `app/market`, `app/xbrl`, `vendor` |
| `jobs/lake` | `app/corpus`, `app/lake` |
| `jobs/literature` | `app`, `app/lake`, `app/literature` |
| `jobs/market` | `app`, `app/market`, `app/xbrl`, `jobs`, `jobs/monthly`, `jobs/ops` |
| `jobs/monthly` | `app`, `app/monthly`, `app/xbrl`, `jobs` |
| `jobs/ops` | `app`, `app/bulk`, `jobs` |
| `jobs/paper_trade` | `app`, `app/paper_trade` |
| `jobs/supply` | `app`, `app/supply`, `jobs` |
| `jobs/xbrl` | `app`, `app/edinet`, `app/xbrl`, `jobs`, `vendor` |
| `mcp` | `app`, `app/bulk`, `app/corpus`, `app/fin_model`, `app/lake`, `app/literature`, `app/market`, `app/paper_trade`, `app/xbrl` |
| `tools` |  |
| `tools/ci` | `tools/dataflow`, `tools/jobs`, `tools/mcp`, `tools/overview`, `tools/schema`, `tools/screen`, `tools/settings` |
| `tools/corpus` | `app`, `app/corpus`, `app/market`, `app/xbrl`, `jobs` |
| `tools/dataflow` | `app` |
| `tools/jobs` | `tools/dataflow`, `tools/mcp` |
| `tools/lint` |  |
| `tools/literature` | `app/literature` |
| `tools/logmi` | `app`, `app/corpus`, `app/transcripts`, `jobs/corpus` |
| `tools/market` | `app`, `app/market`, `app/xbrl` |
| `tools/mcp` |  |
| `tools/monthly` | `app`, `app/api`, `app/monthly`, `app/xbrl`, `jobs`, `jobs/monthly` |
| `tools/ops` |  |
| `tools/overview` | `tools/dataflow`, `tools/jobs` |
| `tools/paper_trade` | `app`, `app/paper_trade` |
| `tools/prodslice` | `app` |
| `tools/schema` | `app`, `tools/dataflow` |
| `tools/screen` | `app`, `tools/dataflow` |
| `tools/settings` |  |
| `tools/tdnet_pdf` | `app`, `app/xbrl`, `jobs/xbrl` |
| `tools/wiki` | `tools/schema` |
| `tools/xbrl` | `app`, `app/xbrl`, `vendor` |
| `vendor` |  |
