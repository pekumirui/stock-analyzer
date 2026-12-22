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
  n2["app/corpus"]:::own
  n3["app/edinet"]:::own
  n4["app/fin_model"]:::own
  n5["app/lake"]:::own
  n6["app/market"]:::own
  n7["app/monthly"]:::own
  n8["app/paper_trade"]:::own
  n9["app/supply"]:::own
  n10["app/transcripts"]:::own
  n11["app/xbrl"]:::own
  n12["vendor"]:::own
  n0 --> n1
  n0 --> n6
  n0 --> n7
  n0 --> n11
  n1 --> n2
  n1 --> n3
  n1 --> n4
  n1 --> n6
  n1 --> n7
  n1 --> n9
  n1 --> n10
  n1 --> n11
  n2 --> n3
  n2 --> n6
  n2 --> n11
  n3 --> n11
  n3 --> n12
  n4 --> n6
  n4 --> n11
  n5 --> n2
  n6 --> n4
  n6 --> n11
  n8 --> n6
  n10 --> n2
  n11 --> n3
  n11 --> n6
  n11 --> n12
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
  n0["app/corpus"]:::ext
  n1["app/edinet"]:::ext
  n2["app/lake"]:::ext
  n3["app/market"]:::ext
  n4["app/monthly"]:::ext
  n5["app/paper_trade"]:::ext
  n6["app/supply"]:::ext
  n7["app/transcripts"]:::ext
  n8["app/xbrl"]:::ext
  n9["jobs"]:::own
  n10["jobs/corpus"]:::own
  n11["jobs/edinet"]:::own
  n12["jobs/lake"]:::own
  n13["jobs/market"]:::own
  n14["jobs/monthly"]:::own
  n15["jobs/ops"]:::own
  n16["jobs/paper_trade"]:::own
  n17["jobs/supply"]:::own
  n18["jobs/xbrl"]:::own
  n19["vendor"]:::ext
  n9 --> n4
  n10 --> n0
  n10 --> n1
  n10 --> n7
  n11 --> n1
  n11 --> n3
  n11 --> n8
  n11 --> n19
  n12 --> n0
  n12 --> n2
  n13 --> n3
  n13 --> n8
  n13 --> n14
  n13 --> n15
  n14 --> n4
  n14 --> n8
  n16 --> n5
  n17 --> n6
  n18 --> n1
  n18 --> n8
  n18 --> n19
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
  n2["app/corpus"]:::ext
  n3["app/fin_model"]:::ext
  n4["app/market"]:::ext
  n5["app/monthly"]:::ext
  n6["app/paper_trade"]:::ext
  n7["app/transcripts"]:::ext
  n8["app/xbrl"]:::ext
  n9["jobs/corpus"]:::ext
  n10["jobs/market"]:::ext
  n11["jobs/monthly"]:::ext
  n12["jobs/ops"]:::ext
  n13["jobs/xbrl"]:::ext
  n14["mcp"]:::own
  n15["tools/briefing"]:::own
  n16["tools/corpus"]:::own
  n17["tools/dataflow"]:::own
  n18["tools/jobs"]:::own
  n19["tools/logmi"]:::own
  n20["tools/market"]:::own
  n21["tools/mcp"]:::own
  n22["tools/monthly"]:::own
  n23["tools/overview"]:::own
  n24["tools/paper_trade"]:::own
  n25["tools/schema"]:::own
  n26["tools/screen"]:::own
  n27["tools/tdnet_pdf"]:::own
  n28["tools/wiki"]:::own
  n29["tools/xbrl"]:::own
  n30["vendor"]:::ext
  n0 --> n2
  n0 --> n4
  n14 --> n2
  n14 --> n3
  n14 --> n4
  n14 --> n6
  n14 --> n8
  n15 --> n4
  n15 --> n10
  n15 --> n11
  n15 --> n12
  n15 --> n13
  n16 --> n2
  n16 --> n8
  n16 --> n13
  n16 --> n15
  n17 --> n18
  n17 --> n25
  n17 --> n26
  n18 --> n17
  n18 --> n21
  n19 --> n2
  n19 --> n7
  n19 --> n9
  n20 --> n4
  n20 --> n8
  n22 --> n1
  n22 --> n5
  n22 --> n8
  n22 --> n11
  n23 --> n17
  n23 --> n18
  n24 --> n6
  n25 --> n17
  n26 --> n17
  n27 --> n8
  n27 --> n13
  n28 --> n25
  n29 --> n8
  n29 --> n30
  classDef own fill:#e3ecff,stroke:#3b5bdb
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

## パッケージごとの依存先

図で省いた共通も含む。

| パッケージ | 依存先 |
|---|---|
| `analyzer` | `app`, `app/corpus`, `app/market` |
| `app` | `app/api`, `app/market`, `app/monthly`, `app/xbrl` |
| `app/api` | `app`, `app/corpus`, `app/edinet`, `app/fin_model`, `app/market`, `app/monthly`, `app/supply`, `app/transcripts`, `app/xbrl` |
| `app/corpus` | `app`, `app/edinet`, `app/market`, `app/xbrl` |
| `app/edinet` | `app`, `app/xbrl`, `vendor` |
| `app/fin_model` | `app`, `app/market`, `app/xbrl` |
| `app/lake` | `app`, `app/corpus` |
| `app/market` | `app`, `app/fin_model`, `app/xbrl` |
| `app/monthly` | `app` |
| `app/paper_trade` | `app`, `app/market` |
| `app/supply` | `app` |
| `app/transcripts` | `app`, `app/corpus` |
| `app/xbrl` | `app`, `app/edinet`, `app/market`, `vendor` |
| `jobs` | `app`, `app/monthly` |
| `jobs/corpus` | `app`, `app/corpus`, `app/edinet`, `app/transcripts`, `jobs` |
| `jobs/edinet` | `app`, `app/edinet`, `app/market`, `app/xbrl`, `vendor` |
| `jobs/lake` | `app/corpus`, `app/lake` |
| `jobs/market` | `app`, `app/market`, `app/xbrl`, `jobs`, `jobs/monthly`, `jobs/ops` |
| `jobs/monthly` | `app`, `app/monthly`, `app/xbrl`, `jobs` |
| `jobs/ops` | `app`, `jobs` |
| `jobs/paper_trade` | `app`, `app/paper_trade` |
| `jobs/supply` | `app`, `app/supply`, `jobs` |
| `jobs/xbrl` | `app`, `app/edinet`, `app/xbrl`, `jobs`, `vendor` |
| `mcp` | `app`, `app/corpus`, `app/fin_model`, `app/market`, `app/paper_trade`, `app/xbrl` |
| `tools` |  |
| `tools/briefing` | `app`, `app/market`, `jobs`, `jobs/market`, `jobs/monthly`, `jobs/ops`, `jobs/xbrl` |
| `tools/ci` |  |
| `tools/corpus` | `app`, `app/corpus`, `app/xbrl`, `jobs`, `jobs/xbrl`, `tools/briefing` |
| `tools/dataflow` | `app`, `tools/jobs`, `tools/schema`, `tools/screen` |
| `tools/jobs` | `tools/dataflow`, `tools/mcp` |
| `tools/lint` |  |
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
