# ジョブ設計: 共通・運用

読み方と作り方は [JOBS.md](../../JOBS.md)。表との線は [データの流れ](../../dataflow/common.md)。

## ジョブ間の依存

矢印の元が書き込んだ表を、先が読み取るだけで使う（cron のジョブ同士。線の字はその表）。灰色の点線の枠はほかの機能のジョブ。`stocks` と、両方が書き込む表、ファイル（`data/`）の受け渡しは出ない。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["corpus/edinet"]:::own
  n1["corpus/tanshin"]:::own
  n2["corpus/timely"]:::own
  n3["corpus/timely_list_irbank"]:::own
  n4["corpus/timely_pdf"]:::own
  n5["corpus/timely_pdf_irbank"]:::own
  n6["edinet/edinet_archive"]:::ext
  n7["edinet/edinet_buybacks"]:::ext
  n8["edinet/edinet_codes"]:::ext
  n9["edinet/edinet_documents"]:::ext
  n10["edinet/edinet_large_holdings"]:::ext
  n11["edinet/edinet_tender_offers"]:::ext
  n12["edinet/edinet_xbrl"]:::ext
  n13["market/briefing_offsite"]:::ext
  n14["market/homepage_briefing"]:::ext
  n15["market/run_batch"]:::ext
  n16["market/tdnet_briefing_r2"]:::ext
  n17["monthly/ir_monthly_html_ingest"]:::ext
  n18["monthly/ir_monthly_json_ingest"]:::ext
  n19["monthly/ir_monthly_xls_ingest"]:::ext
  n20["monthly/tdnet_monthly_pdf_ingest"]:::ext
  n21["ops/bulk_files"]:::own
  n22["paper_trade/settle"]:::own
  n23["xbrl/tdnet_list"]:::ext
  n24["xbrl/tdnet_pdf_ingest"]:::ext
  n25["xbrl/xbrl_gap"]:::ext
  n26["xbrl/xbrl_normalize"]:::ext
  n27["xbrl/xbrl_parse"]:::ext
  n28["xbrl/xbrl_statements"]:::ext
  n3 -->|"tdnet_disclosures"| n2
  n3 -->|"tdnet_disclosures"| n4
  n3 -->|"tdnet_disclosures"| n5
  n3 -->|"tdnet_disclosures"| n21
  n3 -->|"tdnet_disclosures"| n25
  n6 -->|"edinet_archives"| n0
  n7 -->|"edinet_archives"| n0
  n7 -->|"edinet_buyback_resolutions<br>edinet_buybacks"| n21
  n8 -->|"edinet_documents"| n0
  n8 -->|"edinet_documents"| n21
  n9 -->|"edinet_documents"| n0
  n9 -->|"edinet_documents"| n21
  n10 -->|"edinet_archives"| n0
  n10 -->|"large_holding_reports<br>large_holdings"| n21
  n11 -->|"edinet_archives"| n0
  n12 -->|"edinet_archives<br>xbrl_filings"| n0
  n12 -->|"xbrl_filings"| n1
  n12 -->|"xbrl_filings"| n2
  n12 -->|"xbrl_filings"| n4
  n12 -->|"xbrl_filings"| n5
  n12 -->|"xbrl_filings<br>xbrl_financials<br>ほか 3"| n21
  n13 -->|"briefing_documents"| n2
  n13 -->|"briefing_documents"| n4
  n13 -->|"briefing_documents"| n5
  n14 -->|"briefing_documents"| n2
  n14 -->|"briefing_documents"| n4
  n14 -->|"briefing_documents"| n5
  n15 -->|"statements"| n2
  n15 -->|"statements"| n21
  n15 -->|"daily_prices<br>lending_fees<br>ほか 5"| n22
  n16 -->|"briefing_documents"| n2
  n16 -->|"briefing_documents"| n4
  n16 -->|"briefing_documents"| n5
  n17 -->|"monthly_elements<br>monthly_past_values<br>ほか 2"| n21
  n18 -->|"monthly_elements<br>monthly_past_values<br>ほか 2"| n21
  n19 -->|"monthly_elements<br>monthly_past_values<br>ほか 2"| n21
  n20 -->|"monthly_elements<br>monthly_past_values<br>ほか 2"| n21
  n23 -->|"tdnet_disclosures"| n2
  n23 -->|"tdnet_disclosures"| n4
  n23 -->|"tdnet_disclosures"| n5
  n23 -->|"tdnet_disclosures"| n21
  n24 -->|"tdnet_pdf_documents"| n2
  n24 -->|"tdnet_pdf_documents"| n4
  n24 -->|"tdnet_pdf_documents"| n5
  n26 -->|"xbrl_filings"| n0
  n26 -->|"xbrl_filings"| n1
  n26 -->|"xbrl_filings"| n2
  n26 -->|"xbrl_filings"| n4
  n26 -->|"xbrl_filings"| n5
  n26 -->|"xbrl_filings<br>xbrl_financials<br>ほか 4"| n21
  n27 -->|"xbrl_filings"| n0
  n27 -->|"xbrl_documents<br>xbrl_filings"| n1
  n27 -->|"xbrl_documents<br>xbrl_filings"| n2
  n27 -->|"xbrl_documents<br>xbrl_filings"| n4
  n27 -->|"xbrl_documents<br>xbrl_filings"| n5
  n27 -->|"xbrl_filings<br>xbrl_financials<br>ほか 4"| n21
  n28 -->|"statements"| n2
  n28 -->|"statements"| n21
  n28 -->|"statements"| n22
  classDef own fill:#e3ecff,stroke:#3b5bdb
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

## boj

`jobs/boj.py`

- 起動: 毎日 09:10
- 書き込み: `boj_observations`, `boj_series`
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--backfill` | フラグ |  | 開始年以降をすべて取り直す（UPSERT・冪等） |
| `--since` | int | `DEFAULT_START_YEAR` | f'取り込み開始年（既定 {DEFAULT_START_YEAR}）' |
| `--series` | nargs=+ |  | config/macro/boj_series.json の ID。省略で全部 |

## corpus/documents

`jobs/corpus/documents.py`

- 起動: cron に無い
- 書き込み: （観測なし）
- 読み取りだけ: `edinet_documents`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--corpus` | Path | `None` | 既定は data/corpus/corpus.db |

## corpus/edinet

`jobs/corpus/edinet.py`

- 起動: 毎日 00:30（`--limit 0`）
- 続けて走る順: xbrl/tdnet_list → corpus/timely → corpus/tanshin → **corpus/edinet** → market/briefing_index → corpus/timely_pdf
- 書き込み: （観測なし）
- 読み取りだけ: `edinet_archives`, `edinet_documents`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--since` | date.fromisoformat |  | この日（YYYY-MM-DD、file_date）以降に出た有報・半期報だけ |
| `--doc-id` |  |  | EDINET の docID（S100…）。この 1 件だけ |
| `--limit` | int | `0` | 読む書類の数。新しい順。0 で全部 |
| `--chunk` | int | `200` | data/edinet に無い ZIP を OneDrive からまとめて取り出す数 |
| `--corpus` | Path | `None` | 既定は data/corpus/corpus.db |

## corpus/logmi

`jobs/corpus/logmi.py`

- 起動: 平日 15〜22 時の毎時 40 分
- 書き込み: `transcript_tags`, `transcripts`
- 読み取りだけ: `stocks`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--pages` | int | `PAGES` | f'タグごとに読む検索ページの上限。既定 {PAGES}（30 件/ページ）' |
| `--corpus` | Path | `None` | 既定は data/corpus/corpus.db |
| `--dest` | Path | `None` | 原本の置き場。既定は data/logmi |

## corpus/tanshin

`jobs/corpus/tanshin.py`

- 起動: 毎日 00:30<br>毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分（`--limit 0`）
- 続けて走る順: xbrl/tdnet_list → corpus/timely → **corpus/tanshin** → corpus/edinet → market/briefing_index → corpus/timely_pdf
- 続けて走る順: xbrl/tdnet_list → xbrl/tdnet_xbrl_r2 → xbrl/xbrl_parse → xbrl/xbrl_normalize → xbrl/xbrl_statements → market/tanshin_covers → market/company_excel → market/tdnet_briefing_r2 → market/homepage_briefing → market/briefing_index → corpus/timely → **corpus/tanshin**
- 書き込み: （観測なし）
- 読み取りだけ: `xbrl_documents`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--since` | date.fromisoformat |  | この日（YYYY-MM-DD）以降に出た短信だけ |
| `--limit` | int | `0` | 入れる書類の数。新しい順。0 で全部 |
| `--corpus` | Path | `None` | 既定は data/corpus/corpus.db |

## corpus/tanshin_pdf

`jobs/corpus/tanshin_pdf.py`

- 起動: cron に無い
- 書き込み: （観測なし）
- 読み取りだけ: `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--since` | date.fromisoformat |  | この日（YYYY-MM-DD）以降に出た短信だけ |
| `--limit` | int | `0` | 読む書類の数。新しい順。0 で全部 |
| `--corpus` | Path | `None` | 既定は data/corpus/corpus.db |

## corpus/timely

`jobs/corpus/timely.py`

- 起動: 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分（`1`）
- 起動: 毎日 00:30（`7`）
- 続けて走る順: xbrl/tdnet_list → **corpus/timely** → corpus/tanshin → corpus/edinet → market/briefing_index → corpus/timely_pdf
- 続けて走る順: xbrl/tdnet_list → xbrl/tdnet_xbrl_r2 → xbrl/xbrl_parse → xbrl/xbrl_normalize → xbrl/xbrl_statements → market/tanshin_covers → market/company_excel → market/tdnet_briefing_r2 → market/homepage_briefing → market/briefing_index → **corpus/timely** → corpus/tanshin
- 書き込み: （観測なし）
- 読み取りだけ: `briefing_documents`, `statements`, `tdnet_disclosures`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `days`（位置） | int |  | TDnet から PDF を取るのは今日（JST）から遡るこの日数の開示だけ（今日を含む）。TDnet は約 30 日しか残さない |
| `--corpus` | Path | `None` | 既定は data/corpus/corpus.db |
| `--dest` | Path | `None` | PDF の置き場。既定は data/timely |
| `--limit` | int | `MAX_PER_RUN` | 1 回に入れる件数の上限。残りは次の回が入れる。corpus.db の排他ロックを長く持たないため |
| `--dry-run` | フラグ |  | 入れていない開示と本文の在りかを数えるだけ。corpus.db に書かず、PDF も取らない |

## corpus/timely_list_irbank

`jobs/corpus/timely_list_irbank.py`

- 起動: 毎日 00:50（`--since 2021-08-01 --until 2026-11-20 --limit 2110 --min-remaining 1890`）
- 書き込み: `tdnet_disclosures`
- 読み取りだけ: `stocks`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--since` | date.fromisoformat |  | この日（YYYY-MM-DD）以降に公表された開示だけ |
| `--until` | date.fromisoformat | `None` | この日（YYYY-MM-DD）までに公表された開示だけ。既定は今日（JST） |
| `--limit` | int | `0` | この実行で使う API 請求回数の上限。0 で上限まで |
| `--min-remaining` | int | `0` | 日次残枠がこの回数以下になったら次の社へ進まず止まる。0 で無効 |
| `--sleep` | float | `1.1` | 請求の間隔（秒）。API は 1 分 60 回まで。既定 1.1 |
| `--retry-empty` | フラグ |  | 0 件だった社の記録を捨てて、もう一度取りにいく |
| `--dest` | Path | `None` | 0 件記録 JSON の置き場。既定は data/timely |
| `--dry-run` | フラグ |  | 対象の社数を数えるだけ。IRBANK に求めず DB にも書かない |

## corpus/timely_pdf

`jobs/corpus/timely_pdf.py`

- 起動: 毎日 00:30（`7`）
- 続けて走る順: xbrl/tdnet_list → corpus/timely → corpus/tanshin → corpus/edinet → market/briefing_index → **corpus/timely_pdf**
- 書き込み: （観測なし）
- 読み取りだけ: `briefing_documents`, `stocks`, `tdnet_disclosures`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `days`（位置） | int |  | 今日（JST）から遡るこの日数の開示だけ（今日を含む）。TDnet は約 30 日しか残さない |
| `--dest` | Path | `None` | PDF の置き場。既定は data/timely |
| `--dry-run` | フラグ |  | 取る開示を数えるだけ |

## corpus/timely_pdf_irbank

`jobs/corpus/timely_pdf_irbank.py`

- 起動: 毎日 02:35（`--since 2021-08-01 --limit 1500`）
- 書き込み: （観測なし）
- 読み取りだけ: `briefing_documents`, `stocks`, `tdnet_disclosures`, `tdnet_pdf_documents`, `xbrl_documents`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--since` | date.fromisoformat |  | この日（YYYY-MM-DD）以降に公表された開示だけ |
| `--limit` | int | `0` | この実行で求める PDF の数。1 日の上限をほかのツールに残すために使う。0 で上限まで |
| `--sleep` | float | `1.1` | 請求の間隔（秒）。API は 1 分 60 回まで。既定 1.1 |
| `--retry-misses` | フラグ |  | 取れなかった開示の記録を捨てて、もう一度取りにいく |
| `--dest` | Path | `None` | PDF の置き場。既定は data/timely |
| `--dry-run` | フラグ |  | 取る開示を数えるだけ。IRBANK に求めない |

## fred

`jobs/fred.py`

- 起動: 毎日 08:10
- 書き込み: `fred_observations`, `fred_series`
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--backfill` | フラグ |  | 全期間の版を取り直す（UPSERT・冪等） |
| `--series` | nargs=+ |  | config/macro/fred_series.json の ID。省略で全部 |

## fx_rates

`jobs/fx_rates.py`

- 起動: 毎日 08:00
- 書き込み: `fx_rates`
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--backfill` | フラグ |  | 1999-01-04 から再取得（UPSERT・冪等） |
| `--from` |  |  | YYYY-MM-DD |
| `--to` |  |  | YYYY-MM-DD |

## jmtba

`jobs/jmtba.py`

- 起動: 毎日 16:25
- 書き込み: `jmtba_releases`, `jmtba_values`
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--backfill` | フラグ |  | 一覧の全 PDF と、一覧に無い直近 24 か月の速報を読み直す（UPSERT・冪等） |

## lake/tanshin_decisions

`jobs/lake/tanshin_decisions.py`

- 起動: cron に無い
- 書き込み: （観測なし）
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--since` | date.fromisoformat |  | この日（YYYY-MM-DD）以降に出た短信だけ |
| `--limit` | int | `20` | 採点する書類の数。新しい順。0 で全部 |
| `--dry-run` | フラグ |  | API を呼ばず、件数と推定トークンだけ出す |
| `--dest` | Path | `None` | 既定は data/lake |
| `--corpus` | Path | `None` | 読む corpus.db。既定は data/corpus/corpus.db |

## literature/literature

`jobs/literature/literature.py`

- 起動: 毎日 0〜10・12〜23 時の毎時 05 分（`--steps add,fetch,figures --minutes 50`）
- 起動: 毎日 02:47（`--steps jstage --minutes 40`）
- 起動: 毎日 17:12・23:12（`--steps judge`）
- 起動: 毎日 17:41・20:41（`--steps pdf`）
- 起動: 毎日 12:47・18:47（`--steps relate`）
- 起動: 毎日 11:33（`--venues arxiv --steps collect,judge`）
- 起動: 日曜 06:17（`--venues openalex,jalc --steps collect,judge,cite`）
- 書き込み: （観測なし）
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--steps` |  | `','.join((s for s in STEPS if s not in ONLY_WHEN_NAMED))` | 流す手順。カンマ区切りで add, collect, judge, cite, fetch（arXiv の本文）, pdf（OpenAlex の PDF）, jstage（J-STAGE の PDF）, figures（arXiv の図）, convert, relate。相手ごとのロックをほかの回が持っていれば、その手順だけ飛ばす。jstage は OpenAlex に無い論文だけを、1 日 25 本まで取る。convert は従量課金の Batch に PDF を送り、前の回の結果を受け取る。省略では、jstage と convert を流さない |
| `--venues` |  |  | collect が読む場所。venues.json の key か取り方（arxiv, openalex, jalc）をカンマ区切りで。省略で全部 |
| `--limit` | int | `0` | judge・fetch・pdf・jstage・figures・convert・relate がそれぞれ新しく扱う論文の数。0 で全部 |
| `--minutes` | int | `0` | fetch・pdf・jstage・figures は、始めてからこの分数を過ぎたら残りを次の回に任せる。0 で終わるまで |
| `--since` | date.fromisoformat |  | collect がこの日（YYYY-MM-DD）以降に出た・直った論文を取る。省略すると arXiv は前回の続き、ほかは 2024 年以降を全部読み直す |

## migrate

`jobs/migrate.py`

- 起動: cron に無い
- 書き込み: （観測なし）
- 読み取りだけ: `monthly_elements`

引数: なし

## ops/backup_data

`jobs/ops/backup_data.py`

- 起動: 毎日 03:30
- 書き込み: （観測なし）
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--only` | KINDS、append |  | copy only this kind |

## ops/backup_db

`jobs/ops/backup_db.py`

- 起動: 毎日 05:00
- 書き込み: （観測なし）
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--db` |  | `str(default_db_path())` | source SQLite path |
| `--dest` |  | `str(DEFAULT_DEST)` | backup directory |
| `--no-offsite` | フラグ |  | skip OneDrive copy (keep the new gzip and any older local files) |

## ops/bulk_files

`jobs/ops/bulk_files.py`

- 起動: 毎日 00:12
- 書き込み: （観測なし）
- 読み取りだけ: `edinet_buyback_resolutions`, `edinet_buybacks`, `edinet_documents`, `large_holding_reports`, `large_holdings`, `monthly_elements`, `monthly_past_values`, `monthly_publications`, `monthly_values`, `statements`, `tdnet_disclosures`, `xbrl_filings`, `xbrl_financials`, `xbrl_major_shareholders`, `xbrl_segments`, `xbrl_shareholder_filings`, `xbrl_std_items`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--only` | list(DATASETS)、append |  | この dataset だけ作り直す（繰り返し可） |
| `--dest` | Path | `share_path('bulk')` | 置き場 |

## ops/rebuild_daily_prices

`jobs/ops/rebuild_daily_prices.py`

- 起動: cron に無い
- 書き込み: `daily_prices`
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--yes` | フラグ |  | 作り直す（無ければ見積もりだけ） |

## ops/vps_packages_r2

`jobs/ops/vps_packages_r2.py`

- 起動: 毎日 06:40
- 書き込み: （観測なし）
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--dest` |  | `DEFAULT_DEST` | destination directory |

## paper_trade/settle

`jobs/paper_trade/settle.py`

- 起動: 平日 20:30
- 続けて走る順: market/intraday_1m → **paper_trade/settle**
- 書き込み: （観測なし）
- 読み取りだけ: `daily_prices`, `lending_fees`, `lending_stops`, `margin_alerts`, `statements`, `stock_class_intervals`, `stocks`, `topix`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--date` |  | `None` | この営業日まで精算する（YYYY-MM-DD）。省略すると今日（JST） |
| `--db` | Path | `None` | paper_trade.db。省略すると PAPER_TRADE_DB か data/paper_trade/paper_trade.db |
| `--intraday` | Path | `None` | 1 分足の置き場。省略すると data/intraday/1m |
