# 画面設計: 市況

読み方と作り方は [SCREENS.md](../../SCREENS.md)。API の応答の形は [API の応答](api.md)。

## 画面

| 画面 | id | ハッシュ |
|---|---|---|
| 市況 | `market` | `#market` |

## 呼ぶ API と表

左から JS のファイル、API、表。API から表への実線は書き込み、点線は読み取りだけ。`stocks` を読み取るだけの線は省く。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["market-heatmap.js"]:::js
  n1["market.js"]:::js
  n2["GET /api/market/heatmap"]:::api
  n3["GET /api/market/indices"]:::api
  n4[("daily_prices")]:::tbl
  n5[("market_index_daily")]:::tbl
  n6[("topix")]:::tbl
  n0 --> n2
  n2 -.- n4
  n2 -.- n5
  n1 --> n3
  n3 -.- n5
  n3 -.- n6
  classDef js fill:#f3e8ff,stroke:#7048e8
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
```

| API | 呼ぶ JS | 書き込み | 読み取りだけ |
|---|---|---|---|
| `GET /api/market/heatmap` | `market-heatmap.js` |  | `daily_prices`, `market_index_daily`, `stocks` |
| `GET /api/market/indices` | `market.js` |  | `market_index_daily`, `topix` |

## API の引数

### GET /api/market/heatmap

引数: なし

### GET /api/market/indices

引数: なし
