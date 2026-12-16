# 画面設計: 統計

読み方と作り方は [SCREENS.md](../../SCREENS.md)。API の応答の形は [API の応答](api.md)。

## 画面

| 画面 | id | ハッシュ |
|---|---|---|
| 統計 | `stats` | `#stats` |
| 統計の詳細 | `stats-detail` | `#stats/:id` |

## 呼ぶ API と表

左から JS のファイル、API、表。API から表への実線は書き込み、点線は読み取りだけ。`stocks` を読み取るだけの線は省く。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["stats.js"]:::js
  n1["GET /api/stats"]:::api
  n2["GET /api/stats/{series_id}"]:::api
  n3[("boj_observations")]:::tbl
  n4[("boj_series")]:::tbl
  n5[("fred_observations")]:::tbl
  n6[("fred_series")]:::tbl
  n7[("jmtba_releases")]:::tbl
  n8[("jmtba_values")]:::tbl
  n0 --> n1
  n1 -.- n3
  n1 -.- n4
  n1 -.- n5
  n1 -.- n6
  n1 -.- n7
  n1 -.- n8
  n0 --> n2
  n2 -.- n3
  n2 -.- n4
  n2 -.- n5
  n2 -.- n6
  n2 -.- n7
  n2 -.- n8
  classDef js fill:#f3e8ff,stroke:#7048e8
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
```

| API | 呼ぶ JS | 書き込み | 読み取りだけ |
|---|---|---|---|
| `GET /api/stats` | `stats.js` |  | `boj_observations`, `boj_series`, `fred_observations`, `fred_series`, `jmtba_releases`, `jmtba_values` |
| `GET /api/stats/{series_id}` | `stats.js` |  | `boj_observations`, `boj_series`, `fred_observations`, `fred_series`, `jmtba_releases`, `jmtba_values` |

## API の引数

### GET /api/stats

引数: なし

### GET /api/stats/{series_id}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `series_id` | path | string | ○ |  |
