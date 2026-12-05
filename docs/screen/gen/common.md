# 画面設計: 共通

読み方と作り方は [SCREENS.md](../../SCREENS.md)。API の応答の形は [API の応答](api.md)。

## 呼ぶ API と表

左から JS のファイル、API、表。API から表への実線は書き込み、点線は読み取りだけ。`stocks` を読み取るだけの線は省く。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["chart-core.js"]:::js
  n1["GET /api/chart/{code}"]:::api
  n2["GET /api/topix"]:::api
  n3[("daily_prices")]:::tbl
  n4[("earnings_events")]:::tbl
  n5[("monthly_publications")]:::tbl
  n6[("statements")]:::tbl
  n7[("xbrl_filings")]:::tbl
  n0 --> n1
  n1 -.- n3
  n1 -.- n4
  n1 -.- n5
  n1 -.- n6
  n1 -.- n7
  n0 --> n2
  classDef js fill:#f3e8ff,stroke:#7048e8
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
```

| API | 呼ぶ JS | 書き込み | 読み取りだけ |
|---|---|---|---|
| `GET /api/chart/{code}` | `chart-core.js` |  | `daily_prices`, `earnings_events`, `monthly_publications`, `statements`, `stocks`, `xbrl_filings` |
| `GET /api/topix` | `chart-core.js` |  |  |

## API の引数

### GET /api/chart/{code}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |

### GET /api/topix

引数: なし
