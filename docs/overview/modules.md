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
  n8["app/supply"]:::own
  n9["app/xbrl"]:::own
  n10["vendor"]:::own
  n0 --> n1
  n0 --> n6
  n0 --> n7
  n0 --> n9
  n1 --> n2
  n1 --> n3
  n1 --> n4
  n1 --> n6
  n1 --> n7
  n1 --> n8
  n1 --> n9
  n2 --> n3
  n2 --> n6
  n2 --> n9
  n3 --> n9
  n3 --> n10
  n4 --> n6
  n4 --> n9
  n5 --> n2
  n6 --> n9
  n9 --> n3
  n9 --> n6
  n9 --> n10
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
  n5["app/supply"]:::ext
  n6["app/xbrl"]:::ext
  n7["jobs"]:::own
  n8["jobs/corpus"]:::own
  n9["jobs/edinet"]:::own
  n10["jobs/lake"]:::own
  n11["jobs/market"]:::own
  n12["jobs/monthly"]:::own
  n13["jobs/ops"]:::own
  n14["jobs/supply"]:::own
  n15["jobs/xbrl"]:::own
  n16["vendor"]:::ext
  n7 --> n4
  n8 --> n0
  n8 --> n1
  n8 --> n6
  n8 --> n12
  n9 --> n1
  n9 --> n3
  n9 --> n6
  n9 --> n16
  n10 --> n0
  n10 --> n2
  n11 --> n3
  n11 --> n6
  n11 --> n12
  n11 --> n13
  n12 --> n4
  n12 --> n6
  n14 --> n5
  n15 --> n1
  n15 --> n6
  n15 --> n16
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
  n6["app/xbrl"]:::ext
  n7["jobs/market"]:::ext
  n8["jobs/monthly"]:::ext
  n9["jobs/ops"]:::ext
  n10["mcp"]:::own
  n11["tools/briefing"]:::own
  n12["tools/corpus"]:::own
  n13["tools/dataflow"]:::own
  n14["tools/geo_regions"]:::own
  n15["tools/jobs"]:::own
  n16["tools/market"]:::own
  n17["tools/mcp"]:::own
  n18["tools/mcp_bench"]:::own
  n19["tools/monthly"]:::own
  n20["tools/overview"]:::own
  n21["tools/schema"]:::own
  n22["tools/screen"]:::own
  n23["tools/segments_pdf"]:::own
  n24["tools/tdnet_pdf"]:::own
  n25["tools/wiki"]:::own
  n26["tools/xbrl"]:::own
  n27["vendor"]:::ext
  n0 --> n2
  n0 --> n4
  n10 --> n2
  n10 --> n3
  n10 --> n4
  n10 --> n6
  n11 --> n4
  n11 --> n6
  n11 --> n7
  n11 --> n8
  n11 --> n9
  n12 --> n2
  n12 --> n11
  n13 --> n15
  n13 --> n21
  n13 --> n22
  n14 --> n6
  n15 --> n13
  n15 --> n17
  n16 --> n1
  n16 --> n4
  n16 --> n6
  n18 --> n4
  n19 --> n1
  n19 --> n5
  n19 --> n6
  n19 --> n8
  n20 --> n13
  n20 --> n15
  n21 --> n13
  n22 --> n13
  n23 --> n6
  n24 --> n6
  n25 --> n21
  n26 --> n1
  n26 --> n2
  n26 --> n6
  n26 --> n27
  classDef own fill:#e3ecff,stroke:#3b5bdb
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

## パッケージごとの依存先

図で省いた共通も含む。

| パッケージ | 依存先 |
|---|---|
| `analyzer` | `app`, `app/corpus`, `app/market` |
| `app` | `app/api`, `app/market`, `app/monthly`, `app/xbrl` |
| `app/api` | `app`, `app/corpus`, `app/edinet`, `app/fin_model`, `app/market`, `app/monthly`, `app/supply`, `app/xbrl` |
| `app/corpus` | `app`, `app/edinet`, `app/market`, `app/xbrl` |
| `app/edinet` | `app`, `app/xbrl`, `vendor` |
| `app/fin_model` | `app`, `app/market`, `app/xbrl` |
| `app/lake` | `app`, `app/corpus` |
| `app/market` | `app`, `app/xbrl` |
| `app/monthly` | `app` |
| `app/supply` | `app` |
| `app/xbrl` | `app`, `app/edinet`, `app/market`, `vendor` |
| `jobs` | `app`, `app/monthly` |
| `jobs/corpus` | `app`, `app/corpus`, `app/edinet`, `app/xbrl`, `jobs`, `jobs/monthly` |
| `jobs/edinet` | `app`, `app/edinet`, `app/market`, `app/xbrl`, `vendor` |
| `jobs/lake` | `app/corpus`, `app/lake` |
| `jobs/market` | `app`, `app/market`, `app/xbrl`, `jobs`, `jobs/monthly`, `jobs/ops` |
| `jobs/monthly` | `app`, `app/monthly`, `app/xbrl`, `jobs` |
| `jobs/ops` | `app`, `jobs` |
| `jobs/supply` | `app`, `app/supply`, `jobs` |
| `jobs/xbrl` | `app`, `app/edinet`, `app/xbrl`, `jobs`, `vendor` |
| `mcp` | `app`, `app/corpus`, `app/fin_model`, `app/market`, `app/xbrl` |
| `tools` |  |
| `tools/briefing` | `app`, `app/market`, `app/xbrl`, `jobs`, `jobs/market`, `jobs/monthly`, `jobs/ops` |
| `tools/ci` |  |
| `tools/corpus` | `app`, `app/corpus`, `jobs`, `tools/briefing` |
| `tools/dataflow` | `app`, `tools/jobs`, `tools/schema`, `tools/screen` |
| `tools/geo_regions` | `app/xbrl` |
| `tools/jobs` | `tools/dataflow`, `tools/mcp` |
| `tools/lint` |  |
| `tools/market` | `app`, `app/api`, `app/market`, `app/xbrl` |
| `tools/mcp` |  |
| `tools/mcp_bench` | `app/market` |
| `tools/monthly` | `app`, `app/api`, `app/monthly`, `app/xbrl`, `jobs`, `jobs/monthly` |
| `tools/ops` |  |
| `tools/overview` | `tools/dataflow`, `tools/jobs` |
| `tools/perf` |  |
| `tools/prodslice` | `app` |
| `tools/schema` | `app`, `tools/dataflow` |
| `tools/screen` | `app`, `tools/dataflow` |
| `tools/segments_pdf` | `app`, `app/xbrl` |
| `tools/settings` |  |
| `tools/supply` |  |
| `tools/tdnet_pdf` | `app`, `app/xbrl` |
| `tools/wiki` | `tools/schema` |
| `tools/xbrl` | `app`, `app/api`, `app/corpus`, `app/xbrl`, `vendor` |
| `vendor` |  |
