# ジョブ設計: 株価・決算

読み方と作り方は [JOBS.md](../../JOBS.md)。表との線は [データの流れ](../../dataflow/market.md)。

## ジョブ間の依存

矢印の元が書き込んだ表を、先が読み取るだけで使う（cron のジョブ同士。線の字はその表）。灰色の点線の枠はほかの機能のジョブ。`stocks` と、両方が書き込む表、ファイル（`data/`）の受け渡しは出ない。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["corpus/timely"]:::ext
  n1["corpus/timely_pdf"]:::ext
  n2["corpus/timely_pdf_irbank"]:::ext
  n3["edinet/edinet_xbrl"]:::ext
  n4["market/briefing_index"]:::own
  n5["market/briefing_ocr"]:::own
  n6["market/briefing_offsite"]:::own
  n7["market/company_excel"]:::own
  n8["market/homepage_briefing"]:::own
  n9["market/intraday_1m"]:::own
  n10["market/run_batch"]:::own
  n11["market/tanshin_covers"]:::own
  n12["market/tdnet_briefing_r2"]:::own
  n13["monthly/ir_monthly_html_ingest"]:::ext
  n14["monthly/ir_monthly_html_r2"]:::ext
  n15["monthly/ir_monthly_json_ingest"]:::ext
  n16["monthly/ir_monthly_xls_ingest"]:::ext
  n17["monthly/tdnet_monthly_pdf_ingest"]:::ext
  n18["ops/bulk_files"]:::ext
  n19["paper_trade/settle"]:::ext
  n20["xbrl/tdnet_pdf_ingest"]:::ext
  n21["xbrl/xbrl_gap"]:::ext
  n22["xbrl/xbrl_normalize"]:::ext
  n23["xbrl/xbrl_parse"]:::ext
  n3 -->|"xbrl_filings<br>xbrl_financials"| n10
  n3 -->|"xbrl_filings"| n11
  n6 -->|"briefing_documents"| n0
  n6 -->|"briefing_documents"| n1
  n6 -->|"briefing_documents"| n2
  n6 -->|"briefing_documents"| n4
  n6 -->|"briefing_documents"| n5
  n8 -->|"briefing_documents"| n0
  n8 -->|"briefing_documents"| n1
  n8 -->|"briefing_documents"| n2
  n8 -->|"briefing_documents"| n4
  n8 -->|"briefing_documents"| n5
  n10 -->|"statements"| n0
  n10 -->|"statements"| n3
  n10 -->|"earnings_events"| n7
  n10 -->|"earnings_events"| n8
  n10 -->|"daily_prices"| n9
  n10 -->|"statements"| n13
  n10 -->|"statements"| n14
  n10 -->|"statements"| n15
  n10 -->|"statements"| n16
  n10 -->|"statements"| n17
  n10 -->|"statements"| n18
  n10 -->|"daily_prices<br>lending_fees<br>ほか 5"| n19
  n10 -->|"statements"| n20
  n10 -->|"statements"| n21
  n10 -->|"statements"| n22
  n10 -->|"statements"| n23
  n11 -->|"tanshin_covers"| n7
  n11 -->|"tanshin_covers"| n8
  n12 -->|"briefing_documents"| n0
  n12 -->|"briefing_documents"| n1
  n12 -->|"briefing_documents"| n2
  n12 -->|"briefing_documents"| n4
  n12 -->|"briefing_documents"| n5
  n20 -->|"tdnet_pdf_documents"| n11
  n22 -->|"xbrl_element_mappings<br>xbrl_filings<br>ほか 2"| n10
  n22 -->|"xbrl_filings"| n11
  n23 -->|"xbrl_element_mappings<br>xbrl_filings<br>ほか 2"| n10
  n23 -->|"xbrl_documents<br>xbrl_filings"| n11
  classDef own fill:#e3ecff,stroke:#3b5bdb
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

## market/briefing_index

`jobs/market/briefing_index.py`

- 起動: 毎日 00:30<br>毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分（`--limit 0`）
- 続けて走る順: xbrl/tdnet_list → corpus/timely → corpus/tanshin → corpus/edinet → **market/briefing_index** → corpus/timely_pdf
- 続けて走る順: xbrl/tdnet_list → xbrl/tdnet_xbrl_r2 → xbrl/xbrl_parse → xbrl/xbrl_normalize → xbrl/xbrl_statements → market/tanshin_covers → market/company_excel → market/tdnet_briefing_r2 → market/homepage_briefing → **market/briefing_index** → corpus/timely → corpus/tanshin
- 書き込み: （観測なし）
- 読み取りだけ: `briefing_documents`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--code` | append | `[]` | 4 or 5 digit code (repeatable) |
| `--since` | date.fromisoformat |  | この日（YYYY-MM-DD）以降に開示された資料だけ |
| `--limit` | int | `0` | 処理する資料の上限（新しい順。0 で全件） |
| `--redo` | フラグ |  | 索引済みの資料も読み直す |
| `--index` | Path | `None` | 既定は data/corpus/briefings.db |
| `--dry-run` | フラグ |  | 対象件数を数えるだけで索引を書かない |
| `--progress` | int | `PROGRESS_EVERY` | 進捗を出す間隔（資料数。0 で出さない） |

## market/briefing_ocr

`jobs/market/briefing_ocr.py`

- 起動: 毎日 0〜23 時の毎時 12・42 分（`--days 7 --pages 60`）
- 書き込み: （観測なし）
- 読み取りだけ: `briefing_documents`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--pages` | int | `60` | 今回認識するページ数の上限 |
| `--days` | int | `7` | 索引作成からの日数。0で過去分も対象 |

## market/briefing_offsite

`jobs/market/briefing_offsite.py`

- 起動: 毎日 01:40
- 書き込み: `briefing_documents`
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--dest` |  | `None` | data/briefing の代わり |
| `--dry-run` | フラグ |  | 対象を出すだけ。コピーも索引も削除もしない |
| `--limit` | int | `None` | この実行で手を付ける最大件数 |

## market/check_api

`jobs/market/check_api.py`

- 起動: cron に無い
- 書き込み: （観測なし）
- 読み取りだけ: （観測なし）

引数: なし

## market/check_demo

`jobs/market/check_demo.py`

- 起動: cron に無い
- 書き込み: （観測なし）
- 読み取りだけ: `statements`, `stocks`

引数: なし

## market/company_excel

`jobs/market/company_excel.py`

- 起動: 日曜 22:40
- 起動: 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分（`--pending 7`）
- 続けて走る順: xbrl/tdnet_list → xbrl/tdnet_xbrl_r2 → xbrl/xbrl_parse → xbrl/xbrl_normalize → xbrl/xbrl_statements → market/tanshin_covers → **market/company_excel** → market/tdnet_briefing_r2 → market/homepage_briefing → market/briefing_index → corpus/timely → corpus/tanshin
- 書き込み: `company_excel_urls`, `company_excel_versions`
- 読み取りだけ: `earnings_events`, `tanshin_covers`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--only` |  |  | この銘柄だけ（4〜5 字のコード） |
| `--pending` | int |  | この日数のうちに短信が出た銘柄だけ見る。取ったことのある URL は 20 時間に 1 回だけ取り直す。省くと全銘柄を見て、取ったことのある URL は 6 日に 1 回だけ取り直す |
| `--revisit-visible` | フラグ |  | 取り込んだ時刻を見える時刻にした版に、一覧のリンクの文字と URL の年月から掲載日を当て直す（取り直さない）。--apply が無ければ変わる版を出すだけ |
| `--apply` | フラグ |  | --revisit-visible の結果を DB に書く |

## market/homepage_briefing

`jobs/market/homepage_briefing.py`

- 起動: 日曜 22:25（`--years 5 --ledger /var/log/app/homepage_briefing_ledger.json`）
- 起動: 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分（`--years 5 --pending 7 --ledger /var/log/app/homepage_briefing_ledger.json`）
- 続けて走る順: xbrl/tdnet_list → xbrl/tdnet_xbrl_r2 → xbrl/xbrl_parse → xbrl/xbrl_normalize → xbrl/xbrl_statements → market/tanshin_covers → market/company_excel → market/tdnet_briefing_r2 → **market/homepage_briefing** → market/briefing_index → corpus/timely → corpus/tanshin
- 書き込み: `briefing_documents`
- 読み取りだけ: `earnings_events`, `tanshin_covers`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--dest` |  | `DEFAULT_DEST` | destination directory |
| `--config` |  | `str(DEFAULT_CONFIG)` | issuer list JSON |
| `--only` | append |  | stock code in the config (repeatable) |
| `--limit` | int |  | new PDFs per issuer in this run, from the top of the page |
| `--years` | int |  | skip documents older than N years from today |
| `--ledger` |  |  | JSON of old documents and --pending checks (not under dest) |
| `--pending` | int |  | only issuers with a material-flagged tanshin in the last N days |
| `--dry-run` | フラグ |  | list new PDFs, do not download |

## market/homepages

`jobs/market/homepages.py`

- 起動: cron に無い
- 書き込み: `homepages`
- 読み取りだけ: `statements`, `tdnet_pdf_documents`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--code` | append | `[]` | 4 or 5 digit code (repeatable) |
| `--all` | フラグ |  | every ordinary stocks.code |
| `--dry-run` | フラグ |  | print plan, do not write |
| `--refresh` | フラグ |  | re-pick auto sources; never overwrites manual |
| `--set` | nargs=2 |  | store a manual URL |
| `--set-file` |  |  | store manual URLs from a JSON file (entries: code, url) |
| `--compare-hosts` | フラグ |  | XBRL vs 短信 host match (read only) |

## market/intraday_1m

`jobs/market/intraday_1m.py`

- 起動: 平日 20:30
- 続けて走る順: **market/intraday_1m** → paper_trade/settle
- 書き込み: （観測なし）
- 読み取りだけ: `daily_prices`, `stocks`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--codes` | nargs=* |  | J-Quants 5 桁コード。省略で内国株の普通株全銘柄 |
| `--limit` | int | `0` |  |
| `--sleep` | float | `0.5` | 1 銘柄ごとの待ち（秒） |
| `--dest` | Path | `None` | 既定は data/intraday/1m |

## market/pts_snapshot

`jobs/market/pts_snapshot.py`

- 起動: 火〜土曜 00:00<br>平日 15:30<br>平日 16〜23 時の毎時 00・30 分
- 書き込み: `pts_snapshots`
- 読み取りだけ: （観測なし）

引数: なし

## market/run_batch

`jobs/market/run_batch.py`

- 起動: 毎日 19:30
- 起動: 平日 16:45（`--prices-only`）
- 書き込み: `daily_prices`, `earnings_date_fetches`, `earnings_date_pubs`, `earnings_events`, `index_bars`, `indicators`, `lending_fees`, `lending_stops`, `margin_alerts`, `margin_balances`, `market_breadth_daily`, `market_index_daily`, `screen_metrics`, `sector_short_selling`, `short_positions`, `statements`, `stock_class_intervals`, `stocks`, `topix`
- 読み取りだけ: `xbrl_element_mappings`, `xbrl_filings`, `xbrl_financials`, `xbrl_std_items`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--date` |  |  | 取得日 YYYY-MM-DD (省略時は今日) |
| `--backfill` | int |  | 年数を指定して初回バックフィル |
| `--backfill-feeds` | int |  | 信用規制・信用残高・指数・空売りの過去分だけを年数を指定して取る。取ってある日は飛ばす |
| `--refetch-prices` | フラグ |  | DB にある日足を全部取り直して指標を計算し直す |
| `--readjust-prices` | フラグ |  | 調整後株価を DB の調整前の値と調整係数から全銘柄計算し直して指標も計算し直す |
| `--prices-only` | フラグ |  | 株価・TOPIX・信用データだけ取って指標を計算し直す。株価が揃っていなければ何も入れずに終わる |
| `--no-recompute` | フラグ |  | 指標の再計算をスキップ |

## market/tanshin_covers

`jobs/market/tanshin_covers.py`

- 起動: 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分（`--days 1`）
- 起動: 毎日 23:35（`--days 3`）
- 続けて走る順: xbrl/tdnet_list → xbrl/tdnet_xbrl_r2 → xbrl/xbrl_parse → xbrl/xbrl_normalize → xbrl/xbrl_statements → **market/tanshin_covers** → market/company_excel → market/tdnet_briefing_r2 → market/homepage_briefing → market/briefing_index → corpus/timely → corpus/tanshin
- 書き込み: `tanshin_covers`
- 読み取りだけ: `stocks`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--code` | append | `[]` | 4 or 5 digit code (repeatable) |
| `--limit` | int |  | how many companies, newest filings first |
| `--days` | int |  | companies that filed in the last N days JST (inclusive) |
| `--dry-run` | フラグ |  |  |

## market/tdnet_briefing_r2

`jobs/market/tdnet_briefing_r2.py`

- 起動: 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分（`1`）
- 起動: 毎日 22:10（`7`）
- 続けて走る順: xbrl/tdnet_list → xbrl/tdnet_xbrl_r2 → xbrl/xbrl_parse → xbrl/xbrl_normalize → xbrl/xbrl_statements → market/tanshin_covers → market/company_excel → **market/tdnet_briefing_r2** → market/homepage_briefing → market/briefing_index → corpus/timely → corpus/tanshin
- 書き込み: `briefing_documents`
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `days`（位置） | int |  | days back from today JST (inclusive) |
| `--dest` |  | `DEFAULT_DEST` | destination directory |
| `--dry-run` | フラグ |  | list matches, do not download |
