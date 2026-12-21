# 画面設計: ランキング

読み方と作り方は [SCREENS.md](../../SCREENS.md)。API の応答の形は [API の応答](api.md)。

## 画面

| 画面 | id | ハッシュ |
|---|---|---|
| ランキング | `ranking` | `#ranking` |
| 株価ランキング | `ranking-move` | `#ranking/up_1d`<br>`#ranking/up_wtd`<br>`#ranking/up_1w`<br>`#ranking/up_mtd`<br>`#ranking/up_1m`<br>`#ranking/up_ytd`<br>`#ranking/up_1y`<br>`#ranking/down_1d`<br>`#ranking/down_wtd`<br>`#ranking/down_1w`<br>`#ranking/down_mtd`<br>`#ranking/down_1m`<br>`#ranking/down_ytd`<br>`#ranking/down_1y`<br>`#ranking/stop_high`<br>`#ranking/stop_low`<br>`#ranking/high_52w`<br>`#ranking/low_52w`<br>`#ranking/high_ytd`<br>`#ranking/low_ytd` |
| 決算後パフォーマンス | `ranking-perf` | `#ranking/perf` |
| PTS | `ranking-pts` | `#ranking/pts` |

## 呼ぶ API と表

左から JS のファイル、API、表。API から表への実線は書き込み、点線は読み取りだけ。`stocks` を読み取るだけの線は省く。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["pts.js"]:::js
  n1["ranking-move.js"]:::js
  n2["ranking.js"]:::js
  n3["GET /api/pts"]:::api
  n4["GET /api/ranking/dates"]:::api
  n5["GET /api/ranking/earnings-perf"]:::api
  n6["GET /api/ranking/price"]:::api
  n7[("daily_prices")]:::tbl
  n8[("earnings_events")]:::tbl
  n9[("limit_move_reasons")]:::tbl
  n10[("pts_snapshots")]:::tbl
  n11[("stock_class_intervals")]:::tbl
  n12[("topix")]:::tbl
  n0 --> n3
  n3 -.- n7
  n3 -.- n10
  n2 --> n4
  n4 -.- n7
  n2 --> n5
  n5 -.- n7
  n5 -.- n8
  n5 -.- n12
  n1 --> n6
  n6 -.- n7
  n6 -.- n9
  n6 -.- n11
  classDef js fill:#f3e8ff,stroke:#7048e8
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
```

| API | 呼ぶ JS | 書き込み | 読み取りだけ |
|---|---|---|---|
| `GET /api/pts` | `pts.js` |  | `daily_prices`, `pts_snapshots` |
| `GET /api/ranking/dates` | `ranking.js` |  | `daily_prices` |
| `GET /api/ranking/earnings-perf` | `ranking.js` |  | `daily_prices`, `earnings_events`, `stocks`, `topix` |
| `GET /api/ranking/price` | `ranking-move.js` |  | `daily_prices`, `limit_move_reasons`, `stock_class_intervals`, `stocks` |

## API の引数

### GET /api/pts

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `date` | query | string（date） |  |  |
| `ranking` | query | string |  | `night_up` |
| `at` | query | string（date-time） |  |  |

### GET /api/ranking/dates

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `date` | query | string |  |  |

### GET /api/ranking/earnings-perf

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `month` | query | string |  |  |

### GET /api/ranking/price

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `kind` | query | up_1d / up_wtd / up_1w / up_mtd / up_1m / up_ytd / up_1y / down_1d / down_wtd / down_1w / down_mtd / down_1m / down_ytd / down_1y / stop_high / stop_low / high_52w / low_52w / high_ytd / low_ytd |  | `up_1d` |
| `date` | query | string |  |  |
| `limit` | query | integer |  | `100` |
