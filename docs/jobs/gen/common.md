# ジョブ設計: 共通・運用

読み方と作り方は [JOBS.md](../../JOBS.md)。表との線は [データの流れ](../../dataflow/common.md)。

## corpus/edinet

`jobs/corpus/edinet.py`

- 起動: cron に無い
- 書き込み: （観測なし）
- 読み取りだけ: `edinet_archives`, `edinet_documents`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--since` | date.fromisoformat |  | この日（YYYY-MM-DD、file_date）以降に出た有報だけ |
| `--doc-id` |  |  | EDINET の docID（S100…）。この 1 件だけ |
| `--limit` | int | `0` | 読む書類の数。新しい順。0 で全部 |
| `--chunk` | int | `200` | data/edinet に無い ZIP を OneDrive からまとめて取り出す数 |
| `--corpus` | Path | `None` | 既定は data/corpus/corpus.db |

## corpus/tanshin

`jobs/corpus/tanshin.py`

- 起動: cron に無い
- 書き込み: （観測なし）
- 読み取りだけ: `xbrl_documents`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--since` | date.fromisoformat |  | この日（YYYY-MM-DD）以降に出た短信だけ |
| `--limit` | int | `0` | 入れる書類の数。新しい順。0 で全部 |
| `--corpus` | Path | `None` | 既定は data/corpus/corpus.db |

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

## migrate

`jobs/migrate.py`

- 起動: cron に無い
- 書き込み: `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_publications`, `monthly_tables`, `monthly_values`, `xbrl_elements`, `xbrl_financials`
- 読み取りだけ: `stocks`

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
