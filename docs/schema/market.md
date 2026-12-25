# スキーマ: 株価・決算

正は `app/models.py`。全体は [SCHEMA.md](../SCHEMA.md)。

図は主キーと参照の列だけ。実線は外部キー、点線はモデルで宣言しただけの参照（DB の制約は無い）。親の側が `}|` の線は、親の列が一意でない（同じ値の行が親に何行もある）。ほかの機能の表は主キーと指される列だけ出す。

```mermaid
---
config:
  layout: elk
---
erDiagram
  direction LR
  boj_observations {
    String series_id PK, FK
    Date date PK
    Enum stage PK
    Date published PK
  }
  boj_series {
    String series_id PK
  }
  briefing_documents {
    Enum source PK
    String document_id PK
    String code FK
  }
  company_excel_urls {
    String code PK, FK
    String url PK
  }
  company_excel_versions {
    Integer id PK
    String code FK
  }
  daily_prices {
    String code PK, FK
    Date date PK
  }
  data_versions {
    String name PK
  }
  earnings_date_fetches {
    Date pub_date PK
  }
  earnings_date_pubs {
    String code PK, FK
    String fq_name PK
    Date pub_date PK, FK
  }
  earnings_events {
    String code PK, FK
    Date disclosed_date PK, FK
    Date base_date FK
    Date next_disclosed_date FK
    Date end_date FK
  }
  edinet_filers {
    String edinet_code PK
  }
  fin_model_reports {
    Integer id PK
    String code FK
    String model_key FK
    Integer model_revision FK
  }
  fin_models {
    Integer id PK
    String code 
    String model_key 
    Integer revision 
  }
  fred_observations {
    String series_id PK, FK
    Date date PK
    Date realtime_start PK
  }
  fred_series {
    String series_id PK
  }
  fx_rates {
    Date date PK
    String quote PK
  }
  homepages {
    String code PK, FK
  }
  index_bars {
    String code PK
    Date date PK
  }
  indicators {
    String code PK, FK
    Date date PK, FK
  }
  jmtba_releases {
    String month PK
    Enum stage PK
  }
  jmtba_values {
    String series_id PK
    String month PK, FK
    Enum stage PK
  }
  lending_fees {
    String code PK, FK
    Date app_date PK
  }
  lending_stops {
    Date taken_on PK
    String code PK, FK
  }
  limit_move_reasons {
    Integer id PK
    String code FK
    Date date FK
  }
  margin_alerts {
    String code PK, FK
    Date app_date PK
    Date pub_date PK
  }
  margin_balances {
    String code PK, FK
    Date date PK
  }
  market_breadth_daily {
    Date date PK
    String market PK
  }
  market_index_daily {
    Enum kind PK
    String key PK
    Date date PK
  }
  pts_snapshots {
    DateTime fetched_at PK
    Enum ranking PK
    String code PK, FK
  }
  screen_metrics {
    String code PK, FK
  }
  sector_short_selling {
    Date date PK
    String s33 PK
  }
  short_positions {
    Date disc_date PK
    Integer seq PK
    String code FK
  }
  statements {
    String disclosure_no PK
    String code FK
    Date disclosed_date 
  }
  stock_class_intervals {
    String code PK, FK
    Date valid_from PK
  }
  stocks {
    String code PK
    String edinet_code FK
  }
  tanshin_covers {
    String disclosure_no PK
    String code FK
  }
  topix {
    Date date PK
  }
  transcript_tags {
    Enum source PK
    String source_id PK
    String tag PK
  }
  transcripts {
    Enum source PK
    String source_id PK
    String code FK
  }
  boj_series ||..o{ boj_observations : series_id
  daily_prices |o..o{ earnings_events : "code, base_date"
  daily_prices |o..o{ earnings_events : "code, end_date"
  daily_prices ||..o{ indicators : "code, date"
  daily_prices ||..o{ limit_move_reasons : "code, date"
  earnings_date_fetches ||..o{ earnings_date_pubs : pub_date
  edinet_filers |o..o{ stocks : edinet_code
  fin_models ||..o{ fin_model_reports : "code, model_key, model_revision"
  fred_series ||..o{ fred_observations : series_id
  jmtba_releases }|..o{ jmtba_values : month
  statements }o..o{ earnings_events : "code, next_disclosed_date"
  statements }|..o{ earnings_events : "code, disclosed_date"
  stocks |o..o{ statements : code
  stocks |o..o{ transcripts : code
  stocks ||..o{ briefing_documents : code
  stocks ||..o{ company_excel_urls : code
  stocks ||..o{ company_excel_versions : code
  stocks ||..o{ daily_prices : code
  stocks ||..o{ earnings_date_pubs : code
  stocks ||..o{ homepages : code
  stocks ||..o{ lending_fees : code
  stocks ||..o{ lending_stops : code
  stocks ||..o{ margin_alerts : code
  stocks ||..o{ margin_balances : code
  stocks ||..o{ pts_snapshots : code
  stocks ||..o{ screen_metrics : code
  stocks ||..o{ short_positions : code
  stocks ||..o{ stock_class_intervals : code
  stocks ||..o{ tanshin_covers : code
```

## テーブル

見出しの下の文と「説明」の列は、モデルの `comment`（DB には出ない）。型の列は DDL の型で、括弧の中はモデルの型。

`ItemSet`: 決まった項目名の集合をカンマ区切りの文字列で持つ。知らない項目名は書き込みで弾く。 `JstDateTime`: 日本時間をタイムゾーンなしで持つ。 `UtcDateTime`: UTC をタイムゾーンなしで持つ。

### boj_observations

日銀 API の観測を版・調査回ごとに持つ。前の版と同じ値の版は持たない

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#boj_observations)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `series_id` | VARCHAR |  | PK / → `boj_series.series_id`（制約なし） |  |  |  |
| `date` | DATE |  | PK |  |  | 観測期間の始め（月次は月初、四半期は 1/4/7/10 月初、年度は 4 月初） |
| `stage` | VARCHAR |  | PK | `` 単一系列<br>`mar` 3月調査<br>`jun` 6月調査<br>`sep` 9月調査<br>`dec` 12月調査<br>`est` 実績見込<br>`act` 実績 |  |  |
| `published` | DATE |  | PK |  |  | 公表日（過去期は安全側の公表月末、直近・改定は LAST_UPDATE または取得日） |
| `readable_from` | DATETIME（`JstDateTime`） |  |  |  |  | as_of と比べる見える時刻（published の 23:59:59 JST） |
| `value` | FLOAT | 可 |  |  |  | 日銀 API の値。欠測は NULL |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_boj_observations_series_published` | series_id, published |  |

### boj_series

日本銀行の時系列統計データ検索サイト API の系列。登録は config/macro/boj_series.json

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#boj_series)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `series_id` | VARCHAR |  | PK |  |  | config/macro/boj_series.json の id |
| `db_name` | VARCHAR |  |  |  |  | 日銀 API の DB 名（MD01・MD02・PR01・PR02・CO） |
| `title` | VARCHAR |  |  |  |  |  |
| `units` | VARCHAR | 可 |  |  |  |  |
| `frequency` | VARCHAR |  |  |  |  | Monthly / Quarterly / Annual |
| `last_updated` | DATE | 可 |  |  |  | 日銀 API の LAST_UPDATE の最新日 |
| `fetched_at` | DATETIME（`JstDateTime`） |  |  |  |  |  |

### briefing_documents

決算説明資料 PDF の索引

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#briefing_documents)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `source` | VARCHAR(16) |  | PK | `tdnet` / `irbank` / `homepage` |  |  |
| `document_id` | VARCHAR(80) |  | PK |  |  |  |
| `code` | VARCHAR(5) |  | → `stocks.code`（制約なし） |  |  | 普通株の 5 桁 |
| `company_name` | VARCHAR | 可 |  |  |  |  |
| `pubdate` | VARCHAR(32) |  |  |  |  | 開示日時 YYYY-MM-DD HH:MM:SS |
| `title` | TEXT |  |  |  |  |  |
| `rel_path` | TEXT |  |  |  |  | data/briefing からの相対パス |
| `url` | TEXT | 可 |  |  |  |  |
| `sha256` | VARCHAR(64) | 可 |  |  |  |  |
| `size` | INTEGER | 可 |  |  |  |  |
| `status` | VARCHAR(16) |  |  |  |  | saved |
| `storage` | VARCHAR(16) |  |  | `local` / `onedrive` | `local`（DB） |  |
| `saved_at` | DATETIME（`JstDateTime`） |  |  |  |  |  |
| `visible_at` | VARCHAR(19) | 可 |  |  |  | as_of と比べる時刻 YYYY-MM-DD HH:MM:SS。null は pubdate を使う |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_briefing_documents_code_pubdate` | code, pubdate |  |

### company_excel_urls

company_excel が取ったことのある URL。取り直す間隔を決めるのに使う

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#company_excel_urls)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(5) |  | PK / → `stocks.code`（制約なし） |  |  | 普通株の 5 桁 |
| `url` | VARCHAR |  | PK |  |  |  |
| `first_seen_at` | DATETIME（`JstDateTime`） |  |  |  |  | この URL を初めて取った時刻 |
| `checked_at` | DATETIME（`JstDateTime`） |  |  |  |  | 最後に取って中身を確かめた時刻 |
| `sha256` | VARCHAR(64) |  |  |  |  | 最後に取った中身 |
| `link_text` | VARCHAR | 可 |  |  |  | 一覧のページでのリンクの文字。掲載日を読むのに使う |

### company_excel_versions

会社が IR ページに置く Excel（Dataset・ファクトブックなど）の版。中身（sha256）が変わるたびに 1 行。セルは持たず、原本を読む

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#company_excel_versions)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `id` | INTEGER |  | PK |  |  |  |
| `code` | VARCHAR(5) |  | → `stocks.code`（制約なし） |  |  | 普通株の 5 桁 |
| `source_url` | VARCHAR |  |  |  |  | この中身を最初に取った URL |
| `file_name` | VARCHAR |  |  |  |  | 共有置き場 company_excel/<code>/ に残した原本のファイル名 |
| `sha256` | VARCHAR(64) |  |  |  |  |  |
| `first_seen_at` | DATETIME（`JstDateTime`） |  |  |  |  | この中身を初めて取り込んだ時刻。取り直しても変えない |
| `uploaded_at` | DATETIME（`JstDateTime`） | 可 |  |  |  | HTTP の Last-Modified（JST）。会社は公表前に置くことがあるので見える時刻に使わない |
| `published` | VARCHAR(19) | 可 |  |  |  | config/market/company_excel.json の published（人が確かめた公表日時）。無ければ NULL |
| `visible_at` | DATETIME（`JstDateTime`） |  |  |  |  | as_of と比べる時刻。app/market/company_excel.py visible が決める |
| `visible_rule` | VARCHAR |  |  | `seen` 取り込んだ時刻<br>`file` config の published（人が確かめた公表日。日付だけならその日の 23:59:59）<br>`text` 一覧のリンクの文字にある掲載日の 23:59:59（取り込んだ時刻より前のときだけ）<br>`url` URL の置き場の年月（/2026/11/ など）の月末 23:59:59（取り込んだ時刻より前のときだけ） |  |  |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `uq_company_excel_versions_code_sha256` | code, sha256 | 一意 |
| `ix_company_excel_versions_code_visible` | code, visible_at |  |

### daily_prices

日足

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#daily_prices)

`WITHOUT ROWID`

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(5) |  | PK / → `stocks.code`（制約なし） |  |  |  |
| `date` | DATE |  | PK |  |  |  |
| `open` | FLOAT | 可 |  |  |  | 調整前 |
| `high` | FLOAT | 可 |  |  |  | 調整前 |
| `low` | FLOAT | 可 |  |  |  | 調整前 |
| `close` | FLOAT | 可 |  |  |  | 調整前 |
| `volume` | FLOAT | 可 |  |  |  | 調整前 |
| `turnover` | FLOAT | 可 |  |  |  | 調整前 |
| `adj_factor` | FLOAT | 可 |  |  | `1.0` |  |
| `adj_open` | FLOAT | 可 |  |  |  | 調整済 |
| `adj_high` | FLOAT | 可 |  |  |  | 調整済 |
| `adj_low` | FLOAT | 可 |  |  |  | 調整済 |
| `adj_close` | FLOAT | 可 |  |  |  | 調整済 |
| `adj_volume` | FLOAT | 可 |  |  |  | 調整済 |
| `market_cap` | FLOAT | 可 |  |  |  | 時価総額(百万円)。自己株を除く。最初の短信の前の新規上場などは自己株を含む |
| `upper_limit` | INTEGER | 可 |  |  |  | J-Quants UL。その日にストップ高を付けたら 1。取込前の行は NULL |
| `lower_limit` | INTEGER | 可 |  |  |  | J-Quants LL。ストップ安 |
| `ex_rt` | VARCHAR | 可 |  |  |  | J-Quants ExRT。権利落ち日だけ 1=分割（無償割当を含む）/ 2=併合 / 3=ライツイシュー |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_prices_date` | date |  |

### data_versions

読み取り結果を使い回すための版。対象表のトリガーが version を +1 する

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#data_versions)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `name` | VARCHAR |  | PK |  |  | 使い回す結果の名前。monthly_list は月次一覧（/monthly、/api/v1/tables、/sitemap.xml） |
| `version` | INTEGER |  |  |  | `0`（DB） |  |

### earnings_date_fetches

取り終えた発表日。空の応答も n=0 で残す。pubs の写しではない

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#earnings_date_fetches)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `pub_date` | DATE |  | PK |  |  |  |
| `n` | INTEGER |  |  |  |  |  |

### earnings_date_pubs

決算発表予定の発表履歴。発表のたびに 1 行。現在の予定は (code, fq_name) で pub_date が最新の行。移動前の日が残っている

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#earnings_date_pubs)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(5) |  | PK / → `stocks.code`（制約なし） |  |  |  |
| `fq_name` | VARCHAR(8) |  | PK |  |  | 1Q \| 2Q \| 3Q \| FY |
| `pub_date` | DATE |  | PK / → `earnings_date_fetches.pub_date`（制約なし） |  |  |  |
| `sch_date` | DATE | 可 |  |  |  | NULL は未定。欠測ではない |
| `fye` | VARCHAR(4) |  |  |  |  | MMDD。0299 は 2月末 |
| `co_name` | VARCHAR |  |  |  |  |  |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_earnings_date_pubs_sch_date` | sch_date |  |

### earnings_events

決算発表イベントと発表後パフォーマンス

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#earnings_events)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(5) |  | PK / → `statements.(code, disclosed_date)`（制約なし） / → `daily_prices.(code, date)`（制約なし） |  |  |  |
| `disclosed_date` | DATE |  | PK / → `statements.(code, disclosed_date)`（制約なし） |  |  |  |
| `base_date` | DATE | 可 | → `daily_prices.(code, date)`（制約なし） |  |  | 決算後に買えた最初の値 |
| `base_price` | FLOAT | 可 |  |  |  | 決算後に買えた最初の値 |
| `return_1d` | FLOAT | 可 |  |  |  |  |
| `return_5d` | FLOAT | 可 |  |  |  |  |
| `return_20d` | FLOAT | 可 |  |  |  |  |
| `return_60d` | FLOAT | 可 |  |  |  |  |
| `return_to_date` | FLOAT | 可 |  |  |  |  |
| `alpha_1d` | FLOAT | 可 |  |  |  | 対TOPIX超過リターン |
| `alpha_5d` | FLOAT | 可 |  |  |  | 対TOPIX超過リターン |
| `alpha_20d` | FLOAT | 可 |  |  |  | 対TOPIX超過リターン |
| `alpha_60d` | FLOAT | 可 |  |  |  | 対TOPIX超過リターン |
| `alpha_to_date` | FLOAT | 可 |  |  |  | 対TOPIX超過リターン |
| `disclosed_time` | VARCHAR | 可 |  |  |  | その日の決算短信のうち一番早い発表時刻 |
| `is_first` | BOOLEAN | 可 |  |  |  | その期（決算期 × 四半期）の最初の決算短信。訂正・予想修正だけは偽 |
| `next_disclosed_date` | DATE | 可 | → `statements.(code, disclosed_date)`（制約なし） |  |  | 同じ銘柄の次の期の最初の決算短信の日。まだ無ければ NULL |
| `end_date` | DATE | 可 | → `daily_prices.(code, date)`（制約なし） |  |  | return_to_next の終点（次の決算の前営業日。無ければ株価の最終日） |
| `return_to_next` | FLOAT | 可 |  |  |  | 次の決算の前日終値まで（%） |
| `alpha_to_next` | FLOAT | 可 |  |  |  | 対TOPIX超過リターン |

### fin_model_reports

AI が書いた銘柄分析レポート（KAB-871）。財務モデルの 1 版に付く。追記のみで、行を書き換えない・消さない

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#fin_model_reports)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `id` | INTEGER |  | PK |  |  |  |
| `code` | VARCHAR(5) |  | → `fin_models.(code, model_key, revision)`（制約なし） |  |  | 5 桁の銘柄コード |
| `model_key` | VARCHAR(120) |  | → `fin_models.(code, model_key, revision)`（制約なし） |  |  | レポートが付く財務モデルの系列（fin_models.model_key） |
| `model_revision` | INTEGER |  | → `fin_models.(code, model_key, revision)`（制約なし） |  |  | レポートが付く財務モデルの版（fin_models.revision）。保存のときに版があることを確かめる。fin_models は消さないので参照は切れない |
| `ai_vendor` | VARCHAR(32) |  |  |  |  | レポートを書いた AI のブランド（GPT、Claude、Gemini、Grok） |
| `ai_model` | VARCHAR(64) | 可 |  |  |  | ブランド内のモデル名。Grok は NULL |
| `ai_version` | VARCHAR(120) | 可 |  |  |  | 番号の文字列。番号なしは NULL |
| `author_ai` | VARCHAR(120) |  |  |  |  | レポートを書いた AI（例 Claude Opus 5.5）。モデルの作成 AI と違ってよい |
| `doc_json` | TEXT |  |  |  |  | 検証を通ったレポート文書（app/fin_model/report.py の正規化後）。数値の表は持たない |
| `doc_hash` | VARCHAR(64) |  |  |  |  | doc_json の SHA-256。同じ版・同じ AI の最新のレポートと同じなら行を足さない |
| `saved_at` | DATETIME（`JstDateTime`） |  |  |  |  |  |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_fin_model_reports_model` | code, model_key, model_revision |  |

### fin_models

AI が書いた銘柄・系列ごとの財務モデル（KAB-802 / KAB-830）。追記のみで、行を書き換えない・消さない

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#fin_models)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `id` | INTEGER |  | PK |  |  |  |
| `code` | VARCHAR(5) |  |  |  |  | 5 桁の銘柄コード。stocks に無い銘柄（上場前・外部）も持てる |
| `model_key` | VARCHAR(120) |  |  |  | `default`（DB） | モデル名と番号（Gemini はモデル名のみ）。旧系列は default または社名付きのキー |
| `revision` | INTEGER |  |  |  |  | 銘柄・系列ごとに 1 から増える版 |
| `ai_vendor` | VARCHAR(32) | 可 |  |  |  | AI のブランド（GPT、Claude、Gemini、Grok） |
| `ai_model` | VARCHAR(64) | 可 |  |  |  | ブランド内のモデル名。Grok は NULL |
| `ai_version` | VARCHAR(120) | 可 |  |  |  | 番号の文字列。番号なしは NULL |
| `author_ai` | VARCHAR(120) | 可 |  |  |  | この版の作成 AI（例 Claude Opus 5.5）。過去の未記録は NULL |
| `doc_json` | TEXT |  |  |  |  | 検証を通ったモデル文書（app/fin_model の正規化後）。plan と計算結果は持たず、読むたびに文書から作る |
| `doc_hash` | VARCHAR(64) |  |  |  |  | doc_json の SHA-256。最新の版と同じなら版を足さない |
| `saved_at` | DATETIME（`JstDateTime`） |  |  |  |  |  |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `uq_fin_models_code_key_revision` | code, model_key, revision | 一意 |

### fred_observations

FRED の観測を版ごとに持つ。前の版と同じ値の版は持たない

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#fred_observations)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `series_id` | VARCHAR |  | PK / → `fred_series.series_id`（制約なし） |  |  |  |
| `date` | DATE |  | PK |  |  | 観測の期間の始め（月次なら月初） |
| `realtime_start` | DATE |  | PK |  |  | この値が出た米国の日付（ALFRED の版）。翌日の 23:59:59 JST から見える。版の記録より前の観測は記録の始まりの日 |
| `value` | FLOAT | 可 |  |  |  | FRED の「.」（値なし）は NULL |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_fred_observations_series_realtime` | series_id, realtime_start |  |

### fred_series

FRED の系列の説明（fred/series の今の版）。登録は config/macro/fred_series.json

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#fred_series)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `series_id` | VARCHAR |  | PK |  |  | FRED の系列 ID（例 DGS10） |
| `title` | VARCHAR |  |  |  |  |  |
| `units` | VARCHAR | 可 |  |  |  | 今の単位。古い版は別の基準年のことがある |
| `frequency` | VARCHAR | 可 |  |  |  |  |
| `seasonal_adjustment` | VARCHAR | 可 |  |  |  |  |
| `observation_start` | DATE | 可 |  |  |  |  |
| `observation_end` | DATE | 可 |  |  |  |  |
| `last_updated` | VARCHAR | 可 |  |  |  | FRED の表記のまま（米中部時間） |
| `fetched_at` | DATETIME（`JstDateTime`） |  |  |  |  |  |

### fx_rates

ECB 対EUR 日次レート。EUR 自身は持たない

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#fx_rates)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `date` | DATE |  | PK |  |  |  |
| `quote` | VARCHAR(3) |  | PK |  |  | ISO 4217（USD / JPY 等） |
| `rate` | FLOAT |  |  |  |  | 1 EUR = rate 単位の quote |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_fx_rates_quote_date` | quote, date |  |

### homepages

上場会社のホームページ URL

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#homepages)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(5) |  | PK / → `stocks.code`（制約なし） |  |  | 普通株（末尾 0） |
| `url` | TEXT |  |  |  |  | 選んだ 1 本（会社ホームページ） |
| `host` | VARCHAR(255) |  |  |  |  | 小文字。先頭 www. を除く |
| `source` | VARCHAR(32) |  |  | `manual` / `xbrl_url` / `tanshin_html` |  |  |
| `origin` | TEXT |  |  |  |  | manual / xbrl:{doc_id} / tanshin:{disclosure_no} |
| `changed_at` | DATETIME（`JstDateTime`） |  |  |  |  | url / source / origin / host が変わった時刻 |
| `checked_at` | DATETIME（`JstDateTime`） |  |  |  |  | 最後に確認した時刻。値が同じでも進む |

### index_bars

東証などが公表する指数の日足（J-Quants）。自前で計算する業種別の指数は market_index_daily。日経平均は無い

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#index_bars)

`WITHOUT ROWID`

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(4) |  | PK |  |  | J-Quants の指数コード。0000=TOPIX, 0070=グロース 250, 0075=REIT |
| `date` | DATE |  | PK |  |  |  |
| `name` | VARCHAR | 可 |  |  |  | 指数の名前。app/market/jquants_names.py に無いコードは NULL |
| `open` | FLOAT | 可 |  |  |  | 終値だけの指数（配当込み）は NULL。高値・安値も同じ |
| `high` | FLOAT | 可 |  |  |  |  |
| `low` | FLOAT | 可 |  |  |  |  |
| `close` | FLOAT | 可 |  |  |  |  |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_index_bars_date` | date |  |

### indicators

日次算出テクニカル

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#indicators)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(5) |  | PK / → `daily_prices.(code, date)`（制約なし） |  |  |  |
| `date` | DATE |  | PK / → `daily_prices.(code, date)`（制約なし） |  |  |  |
| `close` | FLOAT | 可 |  |  |  |  |
| `ma50` | FLOAT | 可 |  |  |  |  |
| `ma150` | FLOAT | 可 |  |  |  |  |
| `ma200` | FLOAT | 可 |  |  |  |  |
| `ma200_slope_1m` | FLOAT | 可 |  |  |  | 200日線の1ヶ月変化率 |
| `high_52w` | FLOAT | 可 |  |  |  | 52 週高値。当日を含む date − 364 日 以降の adj_high の最大 |
| `low_52w` | FLOAT | 可 |  |  |  | 52 週安値。同じ期間の adj_low の最小 |
| `rs_raw` | FLOAT | 可 |  |  |  | RS生値 |
| `rs_rank` | INTEGER | 可 |  |  |  | 1-99ランク |
| `stage` | INTEGER | 可 |  |  |  | 1/2/3/4 (判定不能はNULL) |
| `avg_volume_50` | FLOAT | 可 |  |  |  |  |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_ind_date_stage` | date, stage |  |

### jmtba_releases

日本工作機械工業会の受注統計の号（速報・確報の PDF 1 つ）。見える時刻は app/jmtba.py readable_from

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#jmtba_releases)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `month` | VARCHAR(7) |  | PK |  |  | 対象月 YYYY-MM |
| `stage` | VARCHAR |  | PK | `sokuhou` 速報<br>`kakuhou` 確報 |  |  |
| `source_url` | VARCHAR |  |  |  |  |  |
| `sha256` | VARCHAR(64) |  |  |  |  |  |
| `pdf_created_at` | DATETIME（`JstDateTime`） | 可 |  |  |  | PDF の CreationDate（JST） |
| `next_scheduled_at` | DATETIME（`JstDateTime`） | 可 |  |  |  | この号に書かれた次の号の掲示予定。「15時以降」は 15:00、日だけなら 23:59:59、「下旬」は月末の 23:59:59 |
| `first_seen_at` | DATETIME（`JstDateTime`） |  |  |  |  | この号を初めて取り込んだ時刻。取り直しても変えない |
| `uploaded_at` | DATETIME（`JstDateTime`） | 可 |  |  |  | この号の PDF がサイトに上がった時刻（HTTP の Last-Modified を JST に）。初めて分かった値を変えない |

### jmtba_values

受注統計の値を系列・月・号（速報・確報）ごとに持つ

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#jmtba_values)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `series_id` | VARCHAR |  | PK |  |  | config/macro/jmtba_series.json の id |
| `month` | VARCHAR(7) |  | PK / → `jmtba_releases.month`（制約なし） |  |  |  |
| `stage` | VARCHAR |  | PK | `sokuhou` 速報<br>`kakuhou` 確報 |  |  |
| `value` | FLOAT |  |  |  |  | 百万円。△ は負 |
| `mom` | FLOAT | 可 |  |  |  | 前月比（%。印字のまま。「-」は NULL） |
| `yoy` | FLOAT | 可 |  |  |  | 前年同月比（%。印字のまま。「-」は NULL） |

### lending_fees

日証金の品貸料（逆日歩。東証。1 株あたりの円）。制度信用の売り方が払い、買い方が受け取る。配布は直近の申込日だけなので、取り損ねた日は後から埋まらない。申込日の料率は app/market/margin.py の lending_fees_for で引く

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#lending_fees)

`WITHOUT ROWID`

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(5) |  | PK / → `stocks.code`（制約なし） |  |  |  |
| `app_date` | DATE |  | PK |  |  | 貸借申込日。料率が出るのは翌営業日の午前 |
| `settle_date` | DATE |  |  |  |  | 決済日 |
| `over_lent` | INTEGER |  |  |  |  | 貸株超過株数。東証と PTS の合算 |
| `max_fee` | FLOAT |  |  |  |  | 最高料率（円）。1 日 1 株 |
| `fee` | FLOAT | 可 |  |  |  | 当日品貸料率（円）。1 株・品貸日数の合計で、days を掛けた後の値。NULL=満額（株不足が無く料率の決定が無い）, 0=入札の結果 0 円 |
| `days` | INTEGER | 可 |  |  |  | 当日品貸日数。満額は NULL |
| `restriction` | VARCHAR | 可 |  |  |  | 日証金の制限。注意 / 停止。無ければ NULL |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_lending_fees_app_date` | app_date |  |

### lending_stops

日証金が貸借取引の申込を止めている銘柄。取った日ごとに一覧を丸ごと持つ。配布は今の一覧だけなので、取り損ねた日は後から埋まらない。現引きが止まる銘柄は app/market/margin.py の genbiki_stops_for で引く

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#lending_stops)

`WITHOUT ROWID`

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `taken_on` | DATE |  | PK |  |  | 一覧を取った日（JST） |
| `code` | VARCHAR(5) |  | PK / → `stocks.code`（制約なし） |  |  |  |
| `effective_on` | DATE |  |  |  |  | 当初実施日。停止の範囲が後から現引きまで広がっても変わらない |
| `blocks_genbiki` | BOOLEAN |  |  |  |  | 1=新規売りと現引きの停止, 0=新規売りだけの停止 |
| `afternoon` | BOOLEAN |  |  |  |  | 1=実施日は午後立会分から停止 |

### limit_move_reasons

AI が調べたストップ高・ストップ安の理由（KAB-883）。追記のみで、同じ銘柄・日・方向では最新の行を出す

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#limit_move_reasons)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `id` | INTEGER |  | PK |  |  |  |
| `code` | VARCHAR(5) |  | → `daily_prices.(code, date)`（制約なし） |  |  | 5 桁の銘柄コード |
| `date` | DATE |  | → `daily_prices.(code, date)`（制約なし） |  |  | ストップ高・ストップ安を付けた取引日 |
| `side` | VARCHAR(8) |  |  | `upper` ストップ高<br>`lower` ストップ安 |  |  |
| `reason` | TEXT |  |  |  |  | ストップ高・ストップ安の理由の要約（200 字まで） |
| `sources_json` | TEXT |  |  |  |  | 根拠（開示・報道の title・url・date・note）の JSON 配列 |
| `doc_hash` | VARCHAR(64) |  |  |  |  | 正規化した理由文書の SHA-256。同じ銘柄・日・方向の最新の行と同じなら行を足さない |
| `saved_at` | DATETIME（`JstDateTime`） |  |  |  |  |  |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_limit_move_reasons_date_code` | date, code |  |

### margin_alerts

日々公表信用取引残高と信用規制（J-Quants margin-alert）。訂正は同じ (code, app_date) に新しい pub_date の行が足され、訂正前の行も残る。その日に有効な行は app/market/margin.py の alerts_on で引く

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#margin_alerts)

`WITHOUT ROWID`

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(5) |  | PK / → `stocks.code`（制約なし） |  |  |  |
| `app_date` | DATE |  | PK |  |  | 申込日。残高の時点 |
| `pub_date` | DATE |  | PK |  |  | 公表日 |
| `reg_class` | VARCHAR(3) |  |  |  |  | 東証信用貸借規制区分。001=日証金の注意喚起・申込制限, 002=日々公表, 003〜006=東証の規制（1〜4次）, 101=規制解除, 102=監理 |
| `restricted` | INTEGER |  |  |  |  | 1=東証の信用取引の規制措置 |
| `daily_publication` | INTEGER |  |  |  |  | 1=東証の日々公表銘柄 |
| `monitoring` | INTEGER |  |  |  |  | 1=東証の特別注意銘柄 |
| `restricted_by_jsf` | INTEGER |  |  |  |  | 1=日証金の貸株申込制限（売り禁） |
| `precaution_by_jsf` | INTEGER |  |  |  |  | 1=日証金の貸株注意喚起 |
| `unclear_or_sec_on_alert` | INTEGER |  |  |  |  | 1=不明確情報等の注意喚起 |
| `short_out` | FLOAT | 可 |  |  |  | 売残の合計（株）。一般と制度の和 |
| `short_out_chg` | FLOAT | 可 |  |  |  | 前日比（株）。前日に公表されていない銘柄は NULL |
| `short_out_ratio` | FLOAT | 可 |  |  |  | 上場比（%）。ETF は NULL |
| `long_out` | FLOAT | 可 |  |  |  | 買残の合計（株）。一般と制度の和 |
| `long_out_chg` | FLOAT | 可 |  |  |  | 前日比（株） |
| `long_out_ratio` | FLOAT | 可 |  |  |  | 上場比（%）。ETF は NULL |
| `sl_ratio` | FLOAT | 可 |  |  |  | 取組比率（%）。売残 ÷ 買残 × 100 |
| `short_neg_out` | FLOAT | 可 |  |  |  | 一般信用の売残（株） |
| `short_neg_out_chg` | FLOAT | 可 |  |  |  | 前日比（株） |
| `short_std_out` | FLOAT | 可 |  |  |  | 制度信用の売残（株） |
| `short_std_out_chg` | FLOAT | 可 |  |  |  | 前日比（株） |
| `long_neg_out` | FLOAT | 可 |  |  |  | 一般信用の買残（株） |
| `long_neg_out_chg` | FLOAT | 可 |  |  |  | 前日比（株） |
| `long_std_out` | FLOAT | 可 |  |  |  | 制度信用の買残（株） |
| `long_std_out_chg` | FLOAT | 可 |  |  |  | 前日比（株） |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_margin_alerts_app_date` | app_date, pub_date |  |

### margin_balances

全銘柄の信用取引残高（J-Quants margin-interest）。申込日 2026-09-25 からは毎営業日、それより前は週末の分だけ

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#margin_balances)

`WITHOUT ROWID`

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(5) |  | PK / → `stocks.code`（制約なし） |  |  |  |
| `date` | DATE |  | PK |  |  | 申込日。残高の時点 |
| `pub_date` | DATE | 可 |  |  |  | 公表日。申込日 2026-09-24 以前は NULL（見え始めは app/market/margin.py の balances_on） |
| `iss_type` | VARCHAR(1) |  |  |  |  | 1=信用銘柄, 2=貸借銘柄, 3=その他 |
| `short_vol` | FLOAT | 可 |  |  |  | 売残の合計（株） |
| `long_vol` | FLOAT | 可 |  |  |  | 買残の合計（株） |
| `short_neg_vol` | FLOAT | 可 |  |  |  | 一般信用の売残（株） |
| `long_neg_vol` | FLOAT | 可 |  |  |  | 一般信用の買残（株） |
| `short_std_vol` | FLOAT | 可 |  |  |  | 制度信用の売残（株） |
| `long_std_vol` | FLOAT | 可 |  |  |  | 制度信用の買残（株） |
| `short_val` | FLOAT | 可 |  |  |  | 売残の合計（円）。金額は申込日 2026-09-24 以前は NULL |
| `long_val` | FLOAT | 可 |  |  |  | 買残の合計（円） |
| `short_neg_val` | FLOAT | 可 |  |  |  | 一般信用の売残（円） |
| `long_neg_val` | FLOAT | 可 |  |  |  | 一般信用の買残（円） |
| `short_std_val` | FLOAT | 可 |  |  |  | 制度信用の売残（円） |
| `long_std_val` | FLOAT | 可 |  |  |  | 制度信用の買残（円） |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_margin_balances_date` | date |  |

### market_breadth_daily

市場区分ごとの騰落数・新高値・新安値・出来高・売買代金。日次バッチが全期間を作り直す

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#market_breadth_daily)

`WITHOUT ROWID`

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `date` | DATE |  | PK |  |  |  |
| `market` | VARCHAR |  | PK |  |  | プライム / スタンダード / グロース |
| `up` | INTEGER |  |  |  |  | adj_close が前日より高い銘柄数 |
| `down` | INTEGER |  |  |  |  |  |
| `flat` | INTEGER |  |  |  |  |  |
| `new_high` | INTEGER | 可 |  |  |  | adj_high が前日までの 52 週高値（date − 364 日 以降の adj_high の最大）を上回った銘柄数。indicators の最初の日より前は NULL |
| `new_low` | INTEGER | 可 |  |  |  | adj_low が前日までの 52 週安値（同じ期間の adj_low の最小）を下回った銘柄数。indicators の最初の日より前は NULL |
| `volume` | FLOAT |  |  |  |  | 調整前の出来高の合計 |
| `turnover` | FLOAT |  |  |  |  | 売買代金の合計（円） |

### market_index_daily

業種・規模・市場区分ごとの日次騰落率。日次バッチが全期間を作り直す（app/market/market_index.py）。主キーを系列・日付の順にして、API が系列ごとに日付順で読む

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#market_index_daily)

`WITHOUT ROWID`

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `kind` | VARCHAR |  | PK | `sector33` 33 業種（key は業種名）<br>`scale` 規模区分（key は Core30 / Large70 / Mid400 / Small）<br>`market` 市場区分（key はプライム / スタンダード / グロース） |  |  |
| `key` | VARCHAR |  | PK |  |  |  |
| `date` | DATE |  | PK |  |  |  |
| `ret` | FLOAT |  |  |  |  | 前日の market_cap で加重した adj_close の前日比（0.01 が +1%） |
| `n` | INTEGER |  |  |  |  | 数えた銘柄数 |

### pts_snapshots

株探の PTS ナイトタイムセッションのランキング。取得 1 回ごとにランキング全行を残す

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#pts_snapshots)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `fetched_at` | DATETIME（`JstDateTime`） |  | PK |  |  | 取得時刻 |
| `ranking` | VARCHAR |  | PK | `night_up` / `night_down` / `night_volume` |  |  |
| `code` | VARCHAR(5) |  | PK / → `stocks.code`（制約なし） |  |  |  |
| `session_date` | DATE |  |  |  |  | 比べている通常取引の終値の日（株探の見出し「D日終値」から。取得日ではない） |
| `as_of` | VARCHAR(5) | 可 |  |  |  | 株探の「HH:MM現在」（15 分ディレイ） |
| `rank` | INTEGER |  |  |  |  |  |
| `name` | VARCHAR | 可 |  |  |  |  |
| `market` | VARCHAR | 可 |  |  |  |  |
| `base_close` | FLOAT | 可 |  |  |  |  |
| `pts_price` | FLOAT | 可 |  |  |  |  |
| `pts_chg_pct` | FLOAT | 可 |  |  |  |  |
| `volume` | INTEGER | 可 |  |  |  |  |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_pts_session_ranking` | session_date, ranking |  |

### screen_metrics

銘柄を条件で探すための指標。上場中の普通株を 1 銘柄 1 行で持ち、日次バッチ（夕方と夜）が全部を入れ替える。値を出せないところは NULL（app/market/screen_metrics.py）

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#screen_metrics)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(5) |  | PK / → `stocks.code`（制約なし） |  |  |  |
| `price_date` | DATE |  |  |  |  | 株価の項目に使った最後の日足の日 |
| `computed_at` | DATETIME（`JstDateTime`） |  |  |  |  |  |
| `sales_growth_1y` | FLOAT | 可 |  |  |  | 売上の増加率%。直近の本決算 |
| `sales_growth_min_2y` | FLOAT | 可 |  |  |  | 売上の 2 年の毎年の増加率の最低値% |
| `sales_growth_avg_2y` | FLOAT | 可 |  |  |  | 売上の 2 年の年平均の増加率% |
| `sales_growth_min_3y` | FLOAT | 可 |  |  |  | 売上の 3 年の毎年の増加率の最低値% |
| `sales_growth_avg_3y` | FLOAT | 可 |  |  |  | 売上の 3 年の年平均の増加率% |
| `sales_growth_min_5y` | FLOAT | 可 |  |  |  | 売上の 5 年の毎年の増加率の最低値% |
| `sales_growth_avg_5y` | FLOAT | 可 |  |  |  | 売上の 5 年の年平均の増加率% |
| `gp_growth_1y` | FLOAT | 可 |  |  |  | 粗利益の増加率%。直近の本決算 |
| `gp_growth_min_2y` | FLOAT | 可 |  |  |  | 粗利益の 2 年の毎年の増加率の最低値% |
| `gp_growth_avg_2y` | FLOAT | 可 |  |  |  | 粗利益の 2 年の年平均の増加率% |
| `gp_growth_min_3y` | FLOAT | 可 |  |  |  | 粗利益の 3 年の毎年の増加率の最低値% |
| `gp_growth_avg_3y` | FLOAT | 可 |  |  |  | 粗利益の 3 年の年平均の増加率% |
| `gp_growth_min_5y` | FLOAT | 可 |  |  |  | 粗利益の 5 年の毎年の増加率の最低値% |
| `gp_growth_avg_5y` | FLOAT | 可 |  |  |  | 粗利益の 5 年の年平均の増加率% |
| `op_growth_1y` | FLOAT | 可 |  |  |  | 営業利益の増加率%。直近の本決算 |
| `op_growth_min_2y` | FLOAT | 可 |  |  |  | 営業利益の 2 年の毎年の増加率の最低値% |
| `op_growth_avg_2y` | FLOAT | 可 |  |  |  | 営業利益の 2 年の年平均の増加率% |
| `op_growth_min_3y` | FLOAT | 可 |  |  |  | 営業利益の 3 年の毎年の増加率の最低値% |
| `op_growth_avg_3y` | FLOAT | 可 |  |  |  | 営業利益の 3 年の年平均の増加率% |
| `op_growth_min_5y` | FLOAT | 可 |  |  |  | 営業利益の 5 年の毎年の増加率の最低値% |
| `op_growth_avg_5y` | FLOAT | 可 |  |  |  | 営業利益の 5 年の年平均の増加率% |
| `np_growth_1y` | FLOAT | 可 |  |  |  | 純利益の増加率%。直近の本決算 |
| `np_growth_min_2y` | FLOAT | 可 |  |  |  | 純利益の 2 年の毎年の増加率の最低値% |
| `np_growth_avg_2y` | FLOAT | 可 |  |  |  | 純利益の 2 年の年平均の増加率% |
| `np_growth_min_3y` | FLOAT | 可 |  |  |  | 純利益の 3 年の毎年の増加率の最低値% |
| `np_growth_avg_3y` | FLOAT | 可 |  |  |  | 純利益の 3 年の年平均の増加率% |
| `np_growth_min_5y` | FLOAT | 可 |  |  |  | 純利益の 5 年の毎年の増加率の最低値% |
| `np_growth_avg_5y` | FLOAT | 可 |  |  |  | 純利益の 5 年の年平均の増加率% |
| `eps_growth_1y` | FLOAT | 可 |  |  |  | EPSの増加率%。直近の本決算 |
| `eps_growth_min_2y` | FLOAT | 可 |  |  |  | EPSの 2 年の毎年の増加率の最低値% |
| `eps_growth_avg_2y` | FLOAT | 可 |  |  |  | EPSの 2 年の年平均の増加率% |
| `eps_growth_min_3y` | FLOAT | 可 |  |  |  | EPSの 3 年の毎年の増加率の最低値% |
| `eps_growth_avg_3y` | FLOAT | 可 |  |  |  | EPSの 3 年の年平均の増加率% |
| `eps_growth_min_5y` | FLOAT | 可 |  |  |  | EPSの 5 年の毎年の増加率の最低値% |
| `eps_growth_avg_5y` | FLOAT | 可 |  |  |  | EPSの 5 年の年平均の増加率% |
| `sales_yoy_q` | FLOAT | 可 |  |  |  | 売上の前年同期比%。直近の 3 か月 |
| `sales_yoy_cum` | FLOAT | 可 |  |  |  | 売上の前年同期比%。直近の累計 |
| `gp_yoy_q` | FLOAT | 可 |  |  |  | 粗利益の前年同期比%。直近の 3 か月 |
| `gp_yoy_cum` | FLOAT | 可 |  |  |  | 粗利益の前年同期比%。直近の累計 |
| `op_yoy_q` | FLOAT | 可 |  |  |  | 営業利益の前年同期比%。直近の 3 か月 |
| `op_yoy_cum` | FLOAT | 可 |  |  |  | 営業利益の前年同期比%。直近の累計 |
| `np_yoy_q` | FLOAT | 可 |  |  |  | 純利益の前年同期比%。直近の 3 か月 |
| `np_yoy_cum` | FLOAT | 可 |  |  |  | 純利益の前年同期比%。直近の累計 |
| `eps_yoy_q` | FLOAT | 可 |  |  |  | EPSの前年同期比%。直近の 3 か月 |
| `eps_yoy_cum` | FLOAT | 可 |  |  |  | EPSの前年同期比%。直近の累計 |
| `fc_sales_growth` | FLOAT | 可 |  |  |  | 売上の通期予想の増加率%。前期の実績と比べる |
| `fc_op_growth` | FLOAT | 可 |  |  |  | 営業利益の通期予想の増加率%。前期の実績と比べる |
| `fc_np_growth` | FLOAT | 可 |  |  |  | 純利益の通期予想の増加率%。前期の実績と比べる |
| `fc_eps_growth` | FLOAT | 可 |  |  |  | EPSの通期予想の増加率%。前期の実績と比べる |
| `fc_op_revision` | FLOAT | 可 |  |  |  | 営業利益の通期予想の、期初の予想からの修正率%。上方がプラス、修正が無ければ 0 |
| `op_progress` | FLOAT | 可 |  |  |  | 営業利益の進捗率%。1Q〜3Q だけ |
| `op_progress_diff` | FLOAT | 可 |  |  |  | 営業利益の進捗率の前年同期との差（ポイント） |
| `per` | FLOAT | 可 |  |  |  | 予想 PER |
| `pbr` | FLOAT | 可 |  |  |  | PBR |
| `dividend_yield` | FLOAT | 可 |  |  |  | 予想配当利回り% |
| `peg_3y` | FLOAT | 可 |  |  |  | 予想 PER ÷ eps_growth_avg_3y |
| `peg_fc` | FLOAT | 可 |  |  |  | 予想 PER ÷ fc_eps_growth |
| `roe` | FLOAT | 可 |  |  |  | ROE%。直近の本決算 |
| `equity_ratio` | FLOAT | 可 |  |  |  | 自己資本比率% |
| `op_margin` | FLOAT | 可 |  |  |  | 営業利益率%。直近の本決算 |
| `payout_fc` | FLOAT | 可 |  |  |  | 予想配当性向%。予想の年間配当 ÷ 予想 EPS |
| `div_up_years` | INTEGER | 可 |  |  |  | 連続増配の年数。実績だけ |
| `div_up_from_start` | BOOLEAN | 可 |  |  |  | div_up_years がデータの始まりまで続いた印。本当の年数はもっと長いかもしれない |
| `market_cap` | FLOAT | 可 |  |  |  | 時価総額（億円）。自己株を除く |
| `turnover_20d` | FLOAT | 可 |  |  |  | 売買代金の 20 営業日の平均（億円）。売買の無い日は 0 と数える |
| `ret_20d` | FLOAT | 可 |  |  |  | 20 日の騰落率% |
| `ret_60d` | FLOAT | 可 |  |  |  | 60 日の騰落率% |
| `from_high_52w` | FLOAT | 可 |  |  |  | 52 週高値からの距離%。高値と同じなら 0 |
| `rs_rank` | INTEGER | 可 |  |  |  | RS。1〜99 |
| `last_earnings_date` | DATE | 可 |  |  |  | 直近の決算短信の発表日 |
| `op_turned_profit` | BOOLEAN | 可 |  |  |  | 累計の営業利益が前年同期の赤字から黒字になった |
| `margin_type` | VARCHAR | 可 |  |  |  | 貸借 / 信用 / その他。NULL は区分の記録が無い |
| `margin_ratio` | FLOAT | 可 |  |  |  | 信用倍率。信用買残 ÷ 信用売残。売残が 0 なら NULL |
| `margin_long_days` | FLOAT | 可 |  |  |  | 信用買残 ÷ 20 営業日の平均出来高（日）。分割の前後は株数をそろえる |
| `margin_short_days` | FLOAT | 可 |  |  |  | 信用売残 ÷ 20 営業日の平均出来高（日） |

### sector_short_selling

業種別の空売り代金（J-Quants short-ratio。円）。空売り比率は (short_restricted_value + short_unrestricted_value) ÷ 3 つの和

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#sector_short_selling)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `date` | DATE |  | PK |  |  |  |
| `s33` | VARCHAR(4) |  | PK |  |  | 33 業種コード。9999=その他 |
| `sector33` | VARCHAR | 可 |  |  |  | 業種名。stocks.sector33 と同じ表記 |
| `sell_ex_short_value` | FLOAT | 可 |  |  |  | 空売りを除く売り（実注文）の代金 |
| `short_restricted_value` | FLOAT | 可 |  |  |  | 価格規制ありの空売りの代金 |
| `short_unrestricted_value` | FLOAT | 可 |  |  |  | 価格規制なしの空売りの代金 |

### short_positions

空売り残高の報告（J-Quants short-sale-report。残高割合 0.5% 以上と、下回ったときの報告）。行が無いことは残高 0 を意味しない

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#short_positions)

`WITHOUT ROWID`

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `disc_date` | DATE |  | PK |  |  | 公表日 |
| `seq` | INTEGER |  | PK |  |  | その公表日の応答の中の順番。報告に一意なキーが無いため |
| `code` | VARCHAR(5) |  | → `stocks.code`（制約なし） |  |  |  |
| `calc_date` | DATE | 可 |  |  |  | 計算日。残高の時点 |
| `seller` | VARCHAR | 可 |  |  |  | 空売りをした者の名前。報告のまま（日本語と英語が混じる） |
| `client` | VARCHAR | 可 |  |  |  | 委託者・投資一任契約の相手方 |
| `fund` | VARCHAR | 可 |  |  |  | 信託財産・運用財産の名前 |
| `ratio` | FLOAT | 可 |  |  |  | 残高割合。0.0054 は 0.54% |
| `shares` | FLOAT | 可 |  |  |  | 残高（株） |
| `units` | FLOAT | 可 |  |  |  | 残高（売買単位） |
| `prev_calc_date` | DATE | 可 |  |  |  | 直近の計算日 |
| `prev_ratio` | FLOAT | 可 |  |  |  | 直近の残高割合 |
| `notes` | TEXT | 可 |  |  |  | 備考。重複した報告の取り消しもここに書かれる |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_short_positions_code` | code, calc_date |  |

### statements

決算短信 (J-Quants /fins/summary ほぼ生保存。短信 XBRL から作った行も入る)

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#statements)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `disclosure_no` | VARCHAR |  | PK |  |  |  |
| `code` | VARCHAR(5) | 可 | → `stocks.code`（制約なし） |  |  |  |
| `disclosed_date` | DATE | 可 |  |  |  |  |
| `disclosed_time` | VARCHAR | 可 |  |  |  |  |
| `type_of_period` | VARCHAR | 可 |  |  |  | 1Q/2Q/3Q/4Q/5Q/FY |
| `type_of_document` | VARCHAR | 可 |  |  |  |  |
| `period_start` | DATE | 可 |  |  |  |  |
| `period_end` | DATE | 可 |  |  |  |  |
| `fiscal_year_start` | DATE | 可 |  |  |  |  |
| `fiscal_year_end` | DATE | 可 |  |  |  |  |
| `net_sales` | FLOAT | 可 |  |  |  | 累計実績 |
| `operating_profit` | FLOAT | 可 |  |  |  | 累計実績 |
| `ordinary_profit` | FLOAT | 可 |  |  |  | 累計実績 |
| `profit` | FLOAT | 可 |  |  |  | 累計実績 |
| `eps` | FLOAT | 可 |  |  |  | 累計実績 |
| `f2_net_sales` | FLOAT | 可 |  |  |  | 半期(2Q)会社予想 |
| `f2_operating_profit` | FLOAT | 可 |  |  |  | 半期(2Q)会社予想 |
| `f2_ordinary_profit` | FLOAT | 可 |  |  |  | 半期(2Q)会社予想 |
| `f2_profit` | FLOAT | 可 |  |  |  | 半期(2Q)会社予想 |
| `f2_eps` | FLOAT | 可 |  |  |  | 半期(2Q)会社予想 |
| `fy_net_sales` | FLOAT | 可 |  |  |  | 通期会社予想 |
| `fy_operating_profit` | FLOAT | 可 |  |  |  | 通期会社予想 |
| `fy_ordinary_profit` | FLOAT | 可 |  |  |  | 通期会社予想 |
| `fy_profit` | FLOAT | 可 |  |  |  | 通期会社予想 |
| `fy_eps` | FLOAT | 可 |  |  |  | 通期会社予想 |
| `is_revision` | BOOLEAN | 可 |  |  | `False` | 予想修正開示フラグ |
| `raw_json` | TEXT | 可 |  |  |  | 元データ全項目 |
| `source` | VARCHAR(16) | 可 |  | `jquants` / `xbrl` |  | NULL は J-Quants |
| `withdrawn_forecasts` | VARCHAR(80)（`ItemSet`） | 可 |  | `net_sales` / `operating_profit` / `ordinary_profit` / `profit` / `eps` / `div_annual` |  | この開示で取り下げた（未定にした）予想。業績は通期、div_annual は年間配当。短信 XBRL で修正前の行だけある項目から付ける。NULL は印なし |
| `forecast_ranges` | JSON | 可 |  |  |  | レンジで出た予想。raw_json のキー（FSales・NxFNp2Q・FDivAnn など）→ [下限, 上限]。数値列には中央値を入れ、raw_json が空のキーは parse_raw が中央値で埋める。短信 XBRL だけが書く。NULL はレンジなし |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_statements_code` | code |  |
| `ix_statements_disclosed_date` | disclosed_date |  |
| `ix_statements_earnings_cover` | code, disclosed_date, disclosure_no, disclosed_time, type_of_period, type_of_document, period_start, period_end, fiscal_year_start, fiscal_year_end, net_sales, operating_profit, ordinary_profit, profit, eps, f2_net_sales, f2_operating_profit, f2_ordinary_profit, f2_profit, f2_eps, fy_net_sales, fy_operating_profit, fy_ordinary_profit, fy_profit, fy_eps, is_revision |  |

### stock_class_intervals

J-Quants の銘柄一覧の業種・市場区分・規模区分・商品区分・貸借区分が続いた区間 [valid_from, valid_to)。廃止銘柄も残す。市況の指数がその日の区分で数えるのに使う（app/market/stock_classes.py）

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#stock_class_intervals)

`WITHOUT ROWID`

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(5) |  | PK / → `stocks.code`（制約なし） |  |  |  |
| `valid_from` | DATE |  | PK |  |  | 一覧の Date。表に最初に入れた一覧に載っていた区間は 0001-01-01（それより前もこの区分で数える） |
| `valid_to` | DATE |  |  |  |  | 区分が変わった日か一覧から消えた日。開いている区間は 9999-12-31 |
| `sector33` | VARCHAR | 可 |  |  |  |  |
| `market` | VARCHAR | 可 |  |  |  | J-Quants の MktNm のまま（再編前の東証一部・マザーズなども） |
| `scale_category` | VARCHAR | 可 |  |  |  |  |
| `product_category` | VARCHAR | 可 |  |  |  |  |
| `margin_type` | VARCHAR | 可 |  |  |  | 貸借 / 信用 / その他。NULL は記録を始める前（KAB-891） |

### stocks

銘柄マスタ

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#stocks)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `code` | VARCHAR(5) |  | PK |  |  | 5桁コード (例 "72030", "262A0")。先頭・末尾は数字、途中は 0-9A-Z |
| `name` | VARCHAR | 可 |  |  |  |  |
| `sector17` | VARCHAR | 可 |  |  |  |  |
| `sector33` | VARCHAR | 可 |  |  |  |  |
| `market` | VARCHAR | 可 |  |  |  |  |
| `scale_category` | VARCHAR | 可 |  |  |  |  |
| `margin_type` | VARCHAR | 可 |  |  |  |  |
| `product_category` | VARCHAR | 可 |  |  |  | J-Quants ProdCat。011=内国株券, 013=REIT, 014=ETF 等 |
| `edinet_code` | VARCHAR(6) | 可 | → `edinet_filers.edinet_code`（制約なし） |  |  | EDINET コードリストの証券コードで付ける。無い銘柄は NULL |

### tanshin_covers

決算短信の表紙。短信ごとに1行

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#tanshin_covers)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `disclosure_no` | VARCHAR(32) |  | PK |  |  | TDnet の書類 ID（PDF/ZIP の stem） |
| `code` | VARCHAR(5) |  | → `stocks.code`（制約なし） |  |  | 普通株の 5 桁 |
| `disclosed_at` | DATETIME（`JstDateTime`） | 可 |  |  |  |  |
| `title` | TEXT | 可 |  |  |  |  |
| `source` | VARCHAR(16) |  |  | `xbrl_summary` / `tdnet_pdf` |  |  |
| `has_material` | BOOLEAN | 可 |  |  |  | 決算補足説明資料作成の有無。表紙から読めなければ NULL |
| `material_note` | VARCHAR(80) | 可 |  |  |  |  |
| `has_briefing` | BOOLEAN | 可 |  |  |  | 決算説明会開催の有無。表紙から読めなければ NULL |
| `briefing_note` | VARCHAR(80) | 可 |  |  |  |  |
| `checked_at` | DATETIME（`JstDateTime`） |  |  |  |  |  |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `ix_tanshin_covers_code` | code |  |

### topix

TOPIX日足

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#topix)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `date` | DATE |  | PK |  |  |  |
| `open` | FLOAT | 可 |  |  |  |  |
| `high` | FLOAT | 可 |  |  |  |  |
| `low` | FLOAT | 可 |  |  |  |  |
| `close` | FLOAT | 可 |  |  |  |  |

### transcript_tags

書き起こしの記事に付いたタグ（決算説明会・個人投資家向け説明会・質疑応答あり など）

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#transcript_tags)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `source` | VARCHAR(8) |  | PK | `logmi` ログミーファイナンス（finance.logmi.jp） |  |  |
| `source_id` | VARCHAR(32) |  | PK |  |  |  |
| `tag` | VARCHAR(64) |  | PK |  |  |  |

### transcripts

説明会の書き起こし 1 本に 1 行（KAB-846）。本文は corpus.db の sections（doc_id は <source>-<source_id>）

読み書きするバッチ・API: [データの流れ](../dataflow/market.md#transcripts)

| 列 | 型 | NULL | キー | 値 | 既定 | 説明 |
|---|---|---|---|---|---|---|
| `source` | VARCHAR(8) |  | PK | `logmi` ログミーファイナンス（finance.logmi.jp） |  |  |
| `source_id` | VARCHAR(32) |  | PK |  |  | 元の記事番号 |
| `code` | VARCHAR(5) | 可 | → `stocks.code`（制約なし） |  |  | 記事の提供元の 5 桁。証券コードが無い記事は NULL |
| `company_name` | TEXT | 可 |  |  |  | 記事の提供元 |
| `title` | TEXT |  |  |  |  |  |
| `subtitle` | TEXT | 可 |  |  |  | 「2027年3月期第2四半期決算説明」など。期には直さない |
| `held_on` | DATE | 可 |  |  |  | 説明会の開催日 |
| `published_at` | DATETIME（`JstDateTime`） |  |  |  |  | 記事の公開日時（秒まで）。corpus の available_at |
| `url` | TEXT |  |  |  |  |  |
| `status` | VARCHAR(16) |  |  | `ok` 全文を取れ、code が stocks にある。corpus に入れた。取り直さない<br>`truncated` 会員の壁で本文が切れた。corpus に入れず、次の回に取り直す<br>`no_code` 証券コードが無いか stocks に無い。台帳と原本だけ。取り直さない |  |  |
| `fetched_at` | DATETIME（`UtcDateTime`） |  |  |  |  |  |
| `raw_sha256` | VARCHAR(64) |  |  |  |  | data/<source>/<source_id>.html.gz の中身（展開後）の |

| 索引・一意 | 列 | 一意 |
|---|---|---|
| `idx_transcripts_code_at` | code, published_at |  |
