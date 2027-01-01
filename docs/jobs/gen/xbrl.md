# ジョブ設計: XBRL・決算書類

読み方と作り方は [JOBS.md](../../JOBS.md)。表との線は [データの流れ](../../dataflow/xbrl.md)。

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
  n3["corpus/timely_list_irbank"]:::ext
  n4["corpus/timely_pdf"]:::ext
  n5["corpus/timely_pdf_irbank"]:::ext
  n6["edinet/edinet_archive"]:::ext
  n7["edinet/edinet_codes"]:::ext
  n8["edinet/edinet_documents"]:::ext
  n9["edinet/edinet_xbrl"]:::ext
  n10["market/run_batch"]:::ext
  n11["market/tanshin_covers"]:::ext
  n12["monthly/ir_monthly_html_ingest"]:::ext
  n13["monthly/ir_monthly_html_r2"]:::ext
  n14["monthly/ir_monthly_json_ingest"]:::ext
  n15["monthly/ir_monthly_xls_ingest"]:::ext
  n16["monthly/tdnet_monthly_pdf_ingest"]:::ext
  n17["ops/bulk_files"]:::ext
  n18["paper_trade/settle"]:::ext
  n19["xbrl/tdnet_list"]:::own
  n20["xbrl/tdnet_pdf_ingest"]:::own
  n21["xbrl/xbrl_gap"]:::own
  n22["xbrl/xbrl_normalize"]:::own
  n23["xbrl/xbrl_parse"]:::own
  n24["xbrl/xbrl_statements"]:::own
  n3 -->|"tdnet_disclosures"| n21
  n7 -->|"edinet_documents"| n22
  n8 -->|"edinet_documents"| n22
  n9 -->|"xbrl_filings"| n20
  n9 -->|"xbrl_filings<br>xbrl_financials<br>ほか 1"| n21
  n9 -->|"xbrl_contexts<br>xbrl_elements<br>ほか 1"| n22
  n9 -->|"xbrl_filings<br>xbrl_financials"| n24
  n10 -->|"statements"| n20
  n10 -->|"statements"| n21
  n10 -->|"statements"| n22
  n10 -->|"statements"| n23
  n19 -->|"tdnet_disclosures"| n2
  n19 -->|"tdnet_disclosures"| n4
  n19 -->|"tdnet_disclosures"| n5
  n19 -->|"tdnet_disclosures"| n17
  n19 -->|"tdnet_disclosures"| n21
  n20 -->|"tdnet_pdf_documents"| n2
  n20 -->|"tdnet_pdf_documents"| n4
  n20 -->|"tdnet_pdf_documents"| n5
  n20 -->|"tdnet_pdf_documents"| n9
  n20 -->|"tdnet_pdf_documents"| n11
  n20 -->|"tdnet_pdf_documents"| n22
  n20 -->|"tdnet_pdf_documents"| n23
  n22 -->|"xbrl_filings"| n0
  n22 -->|"xbrl_filings"| n1
  n22 -->|"xbrl_filings"| n2
  n22 -->|"xbrl_filings"| n4
  n22 -->|"xbrl_filings"| n5
  n22 -->|"xbrl_filings"| n6
  n22 -->|"xbrl_element_mappings<br>xbrl_std_items"| n9
  n22 -->|"xbrl_element_mappings<br>xbrl_filings<br>ほか 2"| n10
  n22 -->|"xbrl_filings"| n11
  n22 -->|"xbrl_filings"| n15
  n22 -->|"xbrl_filings<br>xbrl_financials<br>ほか 4"| n17
  n22 -->|"xbrl_filings"| n20
  n22 -->|"xbrl_filings<br>xbrl_financials<br>ほか 1"| n21
  n22 -->|"xbrl_filings<br>xbrl_financials<br>ほか 1"| n24
  n23 -->|"xbrl_filings"| n0
  n23 -->|"xbrl_documents<br>xbrl_filings"| n1
  n23 -->|"xbrl_documents<br>xbrl_filings"| n2
  n23 -->|"xbrl_documents<br>xbrl_filings"| n4
  n23 -->|"xbrl_documents<br>xbrl_filings"| n5
  n23 -->|"xbrl_filings"| n6
  n23 -->|"xbrl_element_mappings<br>xbrl_std_items"| n9
  n23 -->|"xbrl_element_mappings<br>xbrl_filings<br>ほか 2"| n10
  n23 -->|"xbrl_documents<br>xbrl_filings"| n11
  n23 -->|"xbrl_filings"| n15
  n23 -->|"xbrl_filings<br>xbrl_financials<br>ほか 4"| n17
  n23 -->|"xbrl_documents<br>xbrl_filings"| n20
  n23 -->|"xbrl_filings<br>xbrl_financials<br>ほか 1"| n21
  n23 -->|"xbrl_contexts<br>xbrl_elements<br>ほか 1"| n22
  n23 -->|"xbrl_filings<br>xbrl_financials<br>ほか 1"| n24
  n24 -->|"statements"| n2
  n24 -->|"statements"| n9
  n24 -->|"statements"| n12
  n24 -->|"statements"| n13
  n24 -->|"statements"| n14
  n24 -->|"statements"| n15
  n24 -->|"statements"| n16
  n24 -->|"statements"| n17
  n24 -->|"statements"| n18
  n24 -->|"statements"| n20
  n24 -->|"statements"| n21
  n24 -->|"statements"| n22
  n24 -->|"statements"| n23
  classDef own fill:#e3ecff,stroke:#3b5bdb
  classDef ext fill:#f1f3f5,stroke:#868e96,stroke-dasharray:4 3
```

## xbrl/pdf_segments

`jobs/xbrl/pdf_segments.py`

- 起動: cron に無い
- 書き込み: `xbrl_segments`
- 読み取りだけ: `statements`, `tdnet_pdf_documents`, `xbrl_filings`, `xbrl_financials`, `xbrl_std_items`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--since` | date.fromisoformat |  | この日以降に開示された filing（YYYY-MM-DD） |
| `--until` | date.fromisoformat |  | この日までに開示された filing（YYYY-MM-DD） |
| `--codes` | nargs=+ | `[]` | 銘柄コード（4 桁か 5 桁） |
| `--dry-run` | フラグ |  | 数えるだけで書かない |
| `--from-json` | Path |  | ルールで通らない書類に使う読み（既定は config/xbrl/pdf_segment_readings.json）。同じ照合にかける |

## xbrl/tdnet_list

`jobs/xbrl/tdnet_list.py`

- 起動: 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分（`1`）
- 起動: 毎日 00:30（`7`）
- 続けて走る順: **xbrl/tdnet_list** → corpus/timely → corpus/tanshin → corpus/edinet → market/briefing_index → corpus/timely_pdf
- 続けて走る順: **xbrl/tdnet_list** → xbrl/tdnet_xbrl_r2 → xbrl/xbrl_parse → xbrl/xbrl_normalize → xbrl/xbrl_statements → market/tanshin_covers → market/company_excel → market/tdnet_briefing_r2 → market/homepage_briefing → market/briefing_index → corpus/timely → corpus/tanshin
- 書き込み: `tdnet_disclosures`
- 読み取りだけ: （観測なし）

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `days`（位置） | int |  | 今日（JST）から遡る日数（今日を含む）。TDnet は約 30 日しか残さない |

## xbrl/tdnet_pdf_ingest

`jobs/xbrl/tdnet_pdf_ingest.py`

- 起動: 毎日 02:20（`--redo config/xbrl/tdnet_pdf_redo.txt --limit 190`）
- 書き込み: `tdnet_pdf_documents`
- 読み取りだけ: `statements`, `stocks`, `xbrl_documents`, `xbrl_filings`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--code` | append | `[]` | 銘柄コード（4 桁か 5 桁）。複数可 |
| `--all` | フラグ |  | 全銘柄（statements にある銘柄すべて） |
| `--limit` | int |  | この実行で取る最大件数 |
| `--sleep` | float | `1.0` | 1 件ごとの間隔（秒）。既定 1 |
| `--retry-failed` | フラグ |  | failed の回も取り直す |
| `--redo` |  |  | 開示番号を 1 行 1 つ書いたファイル。今の変換器で変換し直していない回だけ取り直す |
| `--dry-run` | フラグ |  | 対象の件数と先頭 10 件だけ出す |

## xbrl/tdnet_xbrl_r2

`jobs/xbrl/tdnet_xbrl_r2.py`

- 起動: 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分（`2`）
- 続けて走る順: xbrl/tdnet_list → **xbrl/tdnet_xbrl_r2** → xbrl/xbrl_parse → xbrl/xbrl_normalize → xbrl/xbrl_statements → market/tanshin_covers → market/company_excel → market/tdnet_briefing_r2 → market/homepage_briefing → market/briefing_index → corpus/timely → corpus/tanshin
- 書き込み: （観測なし）
- 読み取りだけ: `stocks`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `days`（位置） | int |  | days back from today JST (inclusive) |
| `--dest` |  | `DEFAULT_DEST` | destination directory |

## xbrl/xbrl_gap

`jobs/xbrl/xbrl_gap.py`

- 起動: 毎日 23:45
- 書き込み: （観測なし）
- 読み取りだけ: `statements`, `stocks`, `tdnet_disclosures`, `xbrl_filings`, `xbrl_financials`, `xbrl_job_runs`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--now` | datetime.fromisoformat | `datetime.now(JST).replace(tzinfo=None)` | この時刻（JST）に流したものとして数える |

## xbrl/xbrl_normalize

`jobs/xbrl/xbrl_normalize.py`

- 起動: 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分
- 続けて走る順: xbrl/tdnet_list → xbrl/tdnet_xbrl_r2 → xbrl/xbrl_parse → **xbrl/xbrl_normalize** → xbrl/xbrl_statements → market/tanshin_covers → market/company_excel → market/tdnet_briefing_r2 → market/homepage_briefing → market/briefing_index → corpus/timely → corpus/tanshin
- 書き込み: `xbrl_element_mappings`, `xbrl_filings`, `xbrl_financials`, `xbrl_job_runs`, `xbrl_major_shareholders`, `xbrl_segments`, `xbrl_shareholder_filings`, `xbrl_shareholding_by_category`, `xbrl_std_items`
- 読み取りだけ: `edinet_documents`, `statements`, `tdnet_pdf_documents`, `xbrl_contexts`, `xbrl_elements`, `xbrl_facts`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--rebuild` | フラグ |  | xbrl_financials / xbrl_segments / 大株主を消して parsed filing を全部やり直す |
| `--code` |  |  | 5桁コードに限定（--rebuild と併用可） |
| `--since` | date.fromisoformat |  | YYYY-MM-DD 以降に提出された parsed filing を、消さずに 1 件ずつやり直す |
| `--source` | tdnet / tdnet_pdf / edinet |  | filing の source に限定 |

## xbrl/xbrl_parse

`jobs/xbrl/xbrl_parse.py`

- 起動: 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分
- 続けて走る順: xbrl/tdnet_list → xbrl/tdnet_xbrl_r2 → **xbrl/xbrl_parse** → xbrl/xbrl_normalize → xbrl/xbrl_statements → market/tanshin_covers → market/company_excel → market/tdnet_briefing_r2 → market/homepage_briefing → market/briefing_index → corpus/timely → corpus/tanshin
- 書き込み: `xbrl_contexts`, `xbrl_documents`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_job_runs`, `xbrl_major_shareholders`, `xbrl_pdf_matches`, `xbrl_presentation_roles`, `xbrl_segments`, `xbrl_shareholder_filings`, `xbrl_shareholding_by_category`, `xbrl_std_items`
- 読み取りだけ: `statements`, `stocks`, `tdnet_pdf_documents`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `command`（位置） | parse / load-mappings / report-unmapped、nargs=? | `parse` |  |
| `--from` |  |  | YYYY-MM-DD |
| `--to` |  |  | YYYY-MM-DD |
| `--doc-id` |  |  |  |
| `--retry-failed` | フラグ |  |  |
| `--reparse` | フラグ |  | parsed/skipped で sha が同じ ZIP も再パースする（KAB-48 の Summary 取りこぼし直し） |
| `--dest` |  | `XBRL_DEST` |  |
| `--limit` | int | `50` |  |

## xbrl/xbrl_presentation

`jobs/xbrl/xbrl_presentation.py`

- 起動: cron に無い
- 書き込み: `edinet_archives`, `xbrl_filings`, `xbrl_presentation_roles`
- 読み取りだけ: `edinet_documents`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--source` | SOURCES、append |  | 繰り返し可。無ければ両方 |
| `--code` | append | `[]` | 4 桁または 5 桁。繰り返し可 |
| `--limit` | int | `0` | 最大件数（0 以下は無制限） |
| `--batch` | int | `None` | N 件ごとに進み具合を 1 行出す |
| `--sleep` | float | `0.0` | EDINET・OneDrive から取ったあと待つ秒数 |
| `--local-only` | フラグ |  | EDINET・OneDrive に行かない。手元（data/edinet）に無い書類は印を付けずに飛ばす |
| `--archived-only` | フラグ |  | 退避の記録（edinet_archives）がある EDINET の書類だけ。OneDrive からの読み出しを測るとき |
| `--offsite-chunk` | int | `0` | 退避済みの ZIP を N 件ずつ OneDrive から一時フォルダへまとめて写してから読む（0 は 1 件ずつ） |
| `--dest` |  | `XBRL_DEST` | 短信 XBRL の ZIP の根（raw_path の起点） |
| `--redo-flat` | フラグ |  | 埋めてある（ok）が要素に深さの無い書類を読み直す。ZIP が無い・読めないときは今の行を残す |
| `--dry-run` | フラグ |  | 対象の件数だけ |

## xbrl/xbrl_statements

`jobs/xbrl/xbrl_statements.py`

- 起動: 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分
- 続けて走る順: xbrl/tdnet_list → xbrl/tdnet_xbrl_r2 → xbrl/xbrl_parse → xbrl/xbrl_normalize → **xbrl/xbrl_statements** → market/tanshin_covers → market/company_excel → market/tdnet_briefing_r2 → market/homepage_briefing → market/briefing_index → corpus/timely → corpus/tanshin
- 書き込み: `statements`
- 読み取りだけ: `xbrl_filings`, `xbrl_financials`, `xbrl_std_items`

| 引数 | 種類 | 既定 | 説明 |
|---|---|---|---|
| `--since` | date.fromisoformat |  | f'YYYY-MM-DD 以降に提出された短信。省略時は直近 {DEFAULT_DAYS} 日' |
