# ジョブ設計: EDINET・大量保有

読み方と作り方は [JOBS.md](../../JOBS.md)。表との線は [データの流れ](../../dataflow/edinet.md)。

## ジョブ間の依存

矢印の元が書き込んだ表を、先が読み取るだけで使う（cron のジョブ同士。線の字はその表）。灰色の点線の枠はほかの機能のジョブ。`stocks` と、両方が書き込む表、ファイル（`data/`）の受け渡しは出ない。

```mermaid
---
config:
  layout: elk
---
flowchart LR
  n0["corpus/edinet"]:::ext
  n1["corpus/tanshin"]:::ext
  n2["corpus/timely"]:::ext
  n3["corpus/timely_pdf"]:::ext
  n4["corpus/timely_pdf_irbank"]:::ext
  n5["edinet/edinet_archive"]:::own
  n6["edinet/edinet_buybacks"]:::own
  n7["edinet/edinet_codes"]:::own
  n8["edinet/edinet_documents"]:::own
  n9["edinet/edinet_large_holdings"]:::own
  n10["edinet/edinet_tender_offers"]:::own
  n11["edinet/edinet_xbrl"]:::own
  n12["market/run_batch"]:::ext
  n13["market/tanshin_covers"]:::ext
  n14["monthly/ir_monthly_xls_ingest"]:::ext
  n15["ops/bulk_files"]:::ext
  n16["xbrl/tdnet_pdf_ingest"]:::ext
  n17["xbrl/xbrl_gap"]:::ext
  n18["xbrl/xbrl_normalize"]:::ext
  n19["xbrl/xbrl_parse"]:::ext
  n20["xbrl/xbrl_statements"]:::ext
  n5 -->|"edinet_archives"| n0
  n6 -->|"edinet_archives"| n0
  n6 -->|"edinet_buybacks"| n5
  n6 -->|"edinet_buyback_resolutions<br>edinet_buybacks"| n15
  n7 -->|"edinet_documents"| n0
  n7 -->|"edinet_documents"| n5
  n7 -->|"edinet_documents<br>edinet_filers"| n6
  n7 -->|"edinet_filers"| n8
  n7 -->|"edinet_documents<br>edinet_filers"| n9
  n7 -->|"edinet_documents<br>edinet_filers"| n10
  n7 -->|"edinet_documents"| n11
  n7 -->|"edinet_documents"| n15
  n7 -->|"edinet_documents"| n18
  n8 -->|"edinet_documents"| n0
  n8 -->|"edinet_documents"| n5
  n8 -->|"edinet_documents"| n6
  n8 -->|"edinet_documents"| n9
  n8 -->|"edinet_documents"| n10
  n8 -->|"edinet_documents"| n11
  n8 -->|"edinet_documents"| n15
  n8 -->|"edinet_documents"| n18
  n9 -->|"edinet_archives"| n0
  n9 -->|"large_holding_reports"| n5
  n9 -->|"large_holding_reports<br>large_holdings"| n15
  n10 -->|"edinet_archives"| n0
  n10 -->|"edinet_tender_offer_docs"| n5
  n11 -->|"edinet_archives<br>xbrl_filings"| n0
  n11 -->|"xbrl_filings"| n1
  n11 -->|"xbrl_filings"| n2
  n11 -->|"xbrl_filings"| n3
  n11 -->|"xbrl_filings"| n4
  n11 -->|"xbrl_filings"| n5
  n11 -->|"xbrl_filings<br>xbrl_financials"| n12
  n11 -->|"xbrl_filings"| n13
  n11 -->|"xbrl_filings"| n14
  n11 -->|"xbrl_filings<br>xbrl_financials<br>ほか 3"| n15
  n11 -->|"xbrl_filings"| n16
  n11 -->|"xbrl_filings<br>xbrl_financials<br>ほか 1"| n17
  n11 -->|"xbrl_contexts<br>xbrl_elements<br>ほか 1"| n18
  n11 -->|"xbrl_filings<br>xbrl_financials"| n20
  n12 -->|"statements"| n11
  n16 -->|"tdnet_pdf_documents"| n11
  n18 -->|"xbrl_filings"| n5
  n18 -->|"xbrl_element_mappings<br>xbrl_std_items"| n11
  n19 -->|"xbrl_filings"| n5
  n19 -->|"xbrl_element_mappings<br>xbrl_std_items"| n11
  n20 -->|"statements"| n11
  classDef own fill:#e3ecff,stroke:#3b5bdb
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

## edinet/edinet_archive

`jobs/edinet/edinet_archive.py`

- 起動: 毎日 0〜6 時の毎時 15 分（`--limit 1000`）
- 書き込み: `edinet_archives`
- 読み取りだけ: `edinet_buybacks`, `edinet_documents`, `edinet_tender_offer_docs`, `large_holding_reports`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--limit` | int | `1000` | 最大件数（0 以下は無制限） |
| `--dry-run` | フラグ |  | 対象の件数と先頭 10 件だけ |

## edinet/edinet_buybacks

`jobs/edinet/edinet_buybacks.py`

- 起動: 毎日 9〜23 時の毎時 25 分（`--limit 500`）
- 書き込み: `edinet_archives`, `edinet_buyback_resolutions`, `edinet_buybacks`
- 読み取りだけ: `edinet_documents`, `edinet_filers`, `stocks`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--from` |  |  | file_date YYYY-MM-DD |
| `--to` |  |  | file_date YYYY-MM-DD |
| `--retry-failed` | フラグ |  |  |
| `--reparse` | フラグ |  | 取り込み済みもダウンロードし直す |
| `--limit` | int |  | 最大件数（0 以下は無制限） |
| `--refresh-only` | フラグ |  | ダウンロードせず、訂正・取下げ・最新だけ付け直す |

## edinet/edinet_codes

`jobs/edinet/edinet_codes.py`

- 起動: 毎日 07:30
- 書き込み: `edinet_documents`, `edinet_filers`, `stocks`
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--zip` |  |  | Edinetcode.zip のパス（省略時はダウンロード） |

## edinet/edinet_documents

`jobs/edinet/edinet_documents.py`

- 起動: 毎日 8〜23 時の毎時 40 分
- 書き込み: `edinet_documents`, `edinet_list_days`
- 読み取りだけ: `edinet_filers`, `stocks`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--from` |  |  | YYYY-MM-DD |
| `--to` |  |  | YYYY-MM-DD（省略時は今日） |
| `--backfill-years` | int |  | N 年前から（最大 10） |
| `--force` | フラグ |  | 確定済みの日も取り直す |

## edinet/edinet_large_holdings

`jobs/edinet/edinet_large_holdings.py`

- 起動: 毎日 9〜23 時の毎時 05 分（`--limit 1000`）
- 書き込み: `edinet_archives`, `large_holding_reports`, `large_holdings`
- 読み取りだけ: `edinet_documents`, `edinet_filers`, `stocks`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--from` |  |  | file_date YYYY-MM-DD |
| `--to` |  |  | file_date YYYY-MM-DD |
| `--retry-failed` | フラグ |  |  |
| `--reparse` | フラグ |  | 取り込み済みもダウンロードし直す |
| `--doc-id` | append |  | 指定した docID だけ（繰り返し可） |
| `--reparse-fixes` | フラグ |  | config/large_holding_date_fixes.json の docID を取り直す |
| `--limit` | int |  | 最大件数（0 以下は無制限） |
| `--refresh-only` | フラグ |  | ダウンロードせず、訂正・取下げ・最新だけ付け直す |

## edinet/edinet_shareholders

`jobs/edinet/edinet_shareholders.py`

- 起動: cron に無い
- 書き込み: `edinet_archives`, `xbrl_contexts`, `xbrl_facts`, `xbrl_major_shareholders`, `xbrl_shareholder_filings`, `xbrl_shareholding_by_category`
- 読み取りだけ: `edinet_documents`, `xbrl_elements`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--rebuild` | フラグ |  | parsed の EDINET filing から大株主・所有者別を作り直す |
| `--refresh-only` | フラグ |  | ダウンロードせず、訂正・取下げ・最新だけ付け直す |
| `--fill-missing` | フラグ |  | 大株主が未収録の有報・半期報・2Q の四半期報告書に、手元の ZIP から大株主の行だけを足す。ほかの行は変えない。止めても同じコマンドで続きから |
| `--code` |  |  | stocks.code 5 桁 |

## edinet/edinet_tender_offers

`jobs/edinet/edinet_tender_offers.py`

- 起動: 毎日 9〜23 時の毎時 20 分（`--limit 100`）
- 書き込み: `edinet_archives`, `edinet_tender_offer_docs`, `edinet_tender_offers`
- 読み取りだけ: `edinet_documents`, `edinet_filers`, `stocks`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--from` |  |  | file_date YYYY-MM-DD |
| `--to` |  |  | file_date YYYY-MM-DD |
| `--retry-failed` | フラグ |  |  |
| `--reparse` | フラグ |  | 取り込み済みもダウンロードし直す |
| `--limit` | int |  | 最大件数（0 以下は無制限） |
| `--refresh-only` | フラグ |  | ダウンロードせず、案件の表だけ作り直す |

## edinet/edinet_xbrl

`jobs/edinet/edinet_xbrl.py`

- 起動: 毎日 8〜23 時の毎時 50 分（`--limit 300`）
- 書き込み: `edinet_archives`, `xbrl_contexts`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_geo_regions`, `xbrl_geo_status`, `xbrl_job_runs`, `xbrl_major_customer_status`, `xbrl_major_customers`, `xbrl_major_shareholders`, `xbrl_pdf_matches`, `xbrl_presentation_roles`, `xbrl_segments`, `xbrl_shareholder_filings`, `xbrl_shareholding_by_category`
- 読み取りだけ: `edinet_documents`, `statements`, `tdnet_pdf_documents`, `xbrl_element_mappings`, `xbrl_std_items`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--from` |  |  | file_date YYYY-MM-DD |
| `--to` |  |  | file_date YYYY-MM-DD |
| `--code` |  |  | stocks.code 5 桁 |
| `--doc-id` |  |  | EDINET の書類管理番号（S100…）。この 1 件だけ |
| `--no-quarterly` | フラグ |  | 四半期報告書（140/150）を除く |
| `--retry-failed` | フラグ |  |  |
| `--reparse` | フラグ |  | 取り込み済みもダウンロードし直す |
| `--restating` | フラグ |  | 1 年前の期と会計基準が違う書類だけ読み直す（前年度欄の BS・PL・CF を残す。--reparse を含む） |
| `--limit` | int |  | 最大件数（0 以下は無制限） |

## edinet/geo_regions

`jobs/edinet/geo_regions.py`

- 起動: cron に無い
- 書き込み: `xbrl_geo_regions`, `xbrl_geo_status`
- 読み取りだけ: `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--zips` | Path |  | EDINET の ZIP（<doc_id>_type1.zip）を置いたフォルダ。下の階層も読む。ダウンロードはしない |
| `--codes` | nargs=+ |  | 銘柄コード（4 桁か 5 桁）に限る |
| `--dry-run` | フラグ |  | DB に書かず、状態の件数と不一致・失敗の一覧だけ出す |

## edinet/major_customers

`jobs/edinet/major_customers.py`

- 起動: cron に無い
- 書き込み: `xbrl_major_customer_status`, `xbrl_major_customers`
- 読み取りだけ: `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--zips` | Path |  | EDINET の ZIP（<doc_id>_type1.zip）を置いたフォルダ。下の階層も読む。ダウンロードはしない |
| `--codes` | nargs=+ |  | 銘柄コード（4 桁か 5 桁）に限る |
| `--dry-run` | フラグ |  | DB に書かず、状態の件数と不一致・失敗の一覧だけ出す |
