# 画面設計: 論文

読み方と作り方は [SCREENS.md](../../SCREENS.md)。API の応答の形は [API の応答](api.md)。

## 画面

| 画面 | id | ハッシュ |
|---|---|---|
| 論文 | `literature` | `#literature` |
| 論文の本文 | `literature-detail` | `#literature/:id` |

## 呼ぶ API と表

左から JS のファイル、API、表。API から表への実線は書き込み、点線は読み取りだけ。`stocks` を読み取るだけの線は省く。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["literature.js"]:::js
  n1["GET /api/literature"]:::api
  n2["GET /api/literature/{work_id}"]:::api
  n3["GET /api/literature/{work_id}/sections/{seq}"]:::api
  n4["PUT /api/literature/{work_id}/upload"]:::api
  n0 --> n1
  n0 --> n2
  n0 --> n3
  n0 --> n4
  classDef js fill:#f3e8ff,stroke:#7048e8
  classDef api fill:#e6f7ec,stroke:#2b8a3e
  classDef tbl fill:#fff4e0,stroke:#e8590c
```

| API | 呼ぶ JS | 書き込み | 読み取りだけ |
|---|---|---|---|
| `GET /api/literature` | `literature.js` |  |  |
| `GET /api/literature/{work_id}` | `literature.js` |  |  |
| `GET /api/literature/{work_id}/sections/{seq}` | `literature.js` |  |  |
| `PUT /api/literature/{work_id}/upload` | `literature.js` |  |  |

## API の引数

### GET /api/literature

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `q` | query | string |  | `` |
| `view` | query | listed / borderline |  | `listed` |
| `target` | query | string |  | `` |
| `material` | query | string |  | `` |
| `method` | query | string |  | `` |
| `country` | query | string |  | `` |
| `venue` | query | string |  | `` |
| `year` | query | string（`^(\d{4})?$`） |  | `` |
| `text` | query |  / yes / no |  | `` |
| `sort` | query | published / added / relevance |  | `published` |
| `limit` | query | integer |  | `50` |
| `offset` | query | integer |  | `0` |

### GET /api/literature/{work_id}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `work_id` | path | integer | ○ |  |

### GET /api/literature/{work_id}/sections/{seq}

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `work_id` | path | integer | ○ |  |
| `seq` | path | integer | ○ |  |

### PUT /api/literature/{work_id}/upload

| 引数 | 場所 | 型 | 必須 | 既定 |
|---|---|---|---|---|
| `work_id` | path | integer | ○ |  |
| `other_title` | query | boolean |  | `False` |
