# 画面設計: 月次

読み方と作り方は [SCREENS.md](../../SCREENS.md)。API の応答の形は [API の応答](api.md)。

## 画面

| 画面 | id | ハッシュ |
|---|---|---|
| 月次 | `monthly` | `#monthly` |
| 月次詳細 | `monthly-detail` | `#monthly/:code` |

## 呼ぶ API と表

左から JS のファイル、API、表。API から表への実線は書き込み、点線は読み取りだけ。`stocks` を読み取るだけの線は省く。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["monthly.js"]:::js
  n1["GET /api/v1/tables"]:::api
  n2["GET /api/v1/tables/{code}"]:::api
  n3["GET /api/v1/tables/{code}/{year}"]:::api
  n4[("data_versions")]:::tbl
  n5[("monthly_elements")]:::tbl
  n6[("monthly_issuers")]:::tbl
  n7[("monthly_past_values")]:::tbl
  n8[("monthly_publications")]:::tbl
  n9[("monthly_tables")]:::tbl
  n10[("monthly_values")]:::tbl
  n11[("xbrl_filings")]:::tbl
  n0 --> n1
  n1 -.- n4
  n1 -.- n5
  n1 -.- n6
  n1 -.- n7
  n1 -.- n8
  n1 -.- n9
  n1 -.- n10
  n1 -.- n11
  n0 --> n2
  n2 -.- n9
  n0 --> n3
  n3 -.- n5
  n3 -.- n7
  n3 -.- n8
  n3 -.- n9
  n3 -.- n10
  n3 -.- n11
  classDef js fill:#f3e8ff,stroke:#7048e8
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
```

| API | 呼ぶ JS | 書き込み | 読み取りだけ |
|---|---|---|---|
| `GET /api/v1/tables` | `monthly.js` |  | `data_versions`, `monthly_elements`, `monthly_issuers`, `monthly_past_values`, `monthly_publications`, `monthly_tables`, `monthly_values`, `stocks`, `xbrl_filings` |
| `GET /api/v1/tables/{code}` | `monthly.js` |  | `monthly_tables` |
| `GET /api/v1/tables/{code}/{year}` | `monthly.js` |  | `monthly_elements`, `monthly_past_values`, `monthly_publications`, `monthly_tables`, `monthly_values`, `xbrl_filings` |

## API の引数

### GET /api/v1/tables

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | query | string |  |  |
| `as_of` | query | string |  |  |

### GET /api/v1/tables/{code}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |

### GET /api/v1/tables/{code}/{year}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `code` | path | string | ○ |  |
| `year` | path | string | ○ |  |
| `as_of` | query | string |  |  |
