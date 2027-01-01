# ジョブ設計

- 起動時刻は `deploy/crontab` と `deploy/*.timer` の `OnCalendar`、引数は各ジョブの `add_argument`、読み書きする表は `docs/dataflow/entries.json`（PR の CI が `python -m tools.ci.gendocs` で作る）から拾う
- 読み書きする表はテストが通った道だけなので下限。読み方は [DATA_FLOW.md](DATA_FLOW.md)
- ジョブは `jobs/` のうち `__main__` を持つファイル。機能は `jobs/<機能>/` のフォルダ
- 時刻は Asia/Tokyo。所要時間は載せない（cron とタイマーからは分からない）

## 機能ごとのページ

ジョブごとの引数・読み書きする表と、ジョブ間の依存図。

| 機能 | cron のジョブ | cron に無いジョブ |
|---|---|---|
| [株価・決算](jobs/gen/market.md) | `briefing_index`, `briefing_ocr`, `briefing_offsite`, `company_excel`, `homepage_briefing`, `intraday_1m`, `pts_snapshot`, `run_batch`, `tanshin_covers`, `tdnet_briefing_r2` | `check_api`, `check_demo`, `homepages` |
| [月次](jobs/gen/monthly.md) | `ir_monthly_html_ingest`, `ir_monthly_html_r2`, `ir_monthly_json_ingest`, `ir_monthly_r2`, `ir_monthly_xls_ingest`, `monthly_gap`, `tdnet_monthly_pdf_ingest`, `tdnet_monthly_pdf_sidecar`, `tdnet_monthly_r2` | `monthly_names` |
| [XBRL・決算書類](jobs/gen/xbrl.md) | `tdnet_list`, `tdnet_pdf_ingest`, `tdnet_xbrl_r2`, `xbrl_gap`, `xbrl_normalize`, `xbrl_parse`, `xbrl_statements` | `pdf_segments`, `xbrl_presentation` |
| [EDINET・大量保有](jobs/gen/edinet.md) | `edinet_archive`, `edinet_buybacks`, `edinet_codes`, `edinet_documents`, `edinet_large_holdings`, `edinet_tender_offers`, `edinet_xbrl` | `edinet_shareholders`, `geo_regions`, `major_customers` |
| [サプライ](jobs/gen/supply.md) | `material_stats` |  |
| [共通・運用](jobs/gen/common.md) | `boj`, `edinet`, `logmi`, `tanshin`, `timely`, `timely_list_irbank`, `timely_pdf`, `timely_pdf_irbank`, `fred`, `fx_rates`, `jmtba`, `literature`, `backup_data`, `backup_db`, `bulk_files`, `vps_packages_r2`, `settle` | `documents`, `tanshin_pdf`, `tanshin_decisions`, `migrate`, `rebuild_daily_prices` |

## 1 日の時刻表

ひし形は 1 回の起動。帯はその間に毎時くり返し起動する（何分かは名前に出す）。帯の長さは所要時間ではない。「続き n/m」は crontab の 1 行に並べて順に走らせるジョブの n 番目。

```mermaid
gantt
  title 1 日の起動時刻（Asia/Tokyo）
  dateFormat HH:mm
  axisFormat %H:%M
  todayMarker off
  section 株価・決算
  pts_snapshot 火〜土曜 :milestone, 00:00, 0m
  briefing_ocr 毎時 12・42 分 :00:12, 23:42
  briefing_index 続き 5/6 :milestone, 00:30, 0m
  briefing_offsite :milestone, 01:40, 0m
  tanshin_covers 毎時 32 分 続き 6/12 :12:32, 22:32
  company_excel 毎時 32 分 続き 7/12 :12:32, 22:32
  tdnet_briefing_r2 毎時 32 分 続き 8/12 :12:32, 22:32
  homepage_briefing 毎時 32 分 続き 9/12 :12:32, 22:32
  briefing_index 毎時 32 分 続き 10/12 :12:32, 22:32
  tanshin_covers 毎時 02 分 続き 6/12 :13:02, 23:02
  company_excel 毎時 02 分 続き 7/12 :13:02, 23:02
  tdnet_briefing_r2 毎時 02 分 続き 8/12 :13:02, 23:02
  homepage_briefing 毎時 02 分 続き 9/12 :13:02, 23:02
  briefing_index 毎時 02 分 続き 10/12 :13:02, 23:02
  pts_snapshot 平日 :milestone, 15:30, 0m
  pts_snapshot 平日 毎時 00・30 分 :16:00, 23:30
  run_batch 平日 :milestone, 16:45, 0m
  run_batch :milestone, 19:30, 0m
  intraday_1m 平日 続き 1/2 :milestone, 20:30, 0m
  tdnet_briefing_r2 :milestone, 22:10, 0m
  homepage_briefing 日曜 :milestone, 22:25, 0m
  company_excel 日曜 :milestone, 22:40, 0m
  tanshin_covers :milestone, 23:35, 0m
  section 月次
  ir_monthly_r2 :milestone, 10:00, 0m
  ir_monthly_html_r2 :milestone, 10:20, 0m
  ir_monthly_html_ingest :milestone, 10:30, 0m
  ir_monthly_json_ingest :milestone, 10:30, 0m
  ir_monthly_xls_ingest :milestone, 10:40, 0m
  ir_monthly_r2 :milestone, 16:00, 0m
  ir_monthly_html_r2 :milestone, 16:20, 0m
  ir_monthly_html_ingest :milestone, 16:30, 0m
  ir_monthly_json_ingest :milestone, 16:30, 0m
  ir_monthly_xls_ingest :milestone, 16:40, 0m
  tdnet_monthly_r2 :milestone, 18:00, 0m
  tdnet_monthly_pdf_sidecar :milestone, 18:20, 0m
  tdnet_monthly_pdf_ingest :milestone, 18:30, 0m
  tdnet_monthly_r2 :milestone, 21:00, 0m
  tdnet_monthly_pdf_sidecar :milestone, 21:20, 0m
  tdnet_monthly_pdf_ingest :milestone, 21:30, 0m
  monthly_gap :milestone, 21:40, 0m
  section XBRL・決算書類
  tdnet_list 続き 1/6 :milestone, 00:30, 0m
  tdnet_pdf_ingest :milestone, 02:20, 0m
  tdnet_list 毎時 32 分 続き 1/12 :12:32, 22:32
  tdnet_xbrl_r2 毎時 32 分 続き 2/12 :12:32, 22:32
  xbrl_parse 毎時 32 分 続き 3/12 :12:32, 22:32
  xbrl_normalize 毎時 32 分 続き 4/12 :12:32, 22:32
  xbrl_statements 毎時 32 分 続き 5/12 :12:32, 22:32
  tdnet_list 毎時 02 分 続き 1/12 :13:02, 23:02
  tdnet_xbrl_r2 毎時 02 分 続き 2/12 :13:02, 23:02
  xbrl_parse 毎時 02 分 続き 3/12 :13:02, 23:02
  xbrl_normalize 毎時 02 分 続き 4/12 :13:02, 23:02
  xbrl_statements 毎時 02 分 続き 5/12 :13:02, 23:02
  xbrl_gap :milestone, 23:45, 0m
  section EDINET・大量保有
  edinet_archive 毎時 15 分 :00:15, 06:15
  edinet_codes :milestone, 07:30, 0m
  edinet_documents 毎時 40 分 :08:40, 23:40
  edinet_xbrl 毎時 50 分 :08:50, 23:50
  edinet_large_holdings 毎時 05 分 :09:05, 23:05
  edinet_tender_offers 毎時 20 分 :09:20, 23:20
  edinet_buybacks 毎時 25 分 :09:25, 23:25
  section サプライ
  material_stats 月曜 :milestone, 07:10, 0m
  material_stats :milestone, 07:15, 0m
  material_stats :milestone, 07:45, 0m
  section 共通・運用
  literature 毎時 05 分 :00:05, 23:05
  bulk_files :milestone, 00:12, 0m
  timely 続き 2/6 :milestone, 00:30, 0m
  tanshin 続き 3/6 :milestone, 00:30, 0m
  edinet 続き 4/6 :milestone, 00:30, 0m
  timely_pdf 続き 6/6 :milestone, 00:30, 0m
  timely_list_irbank :milestone, 00:50, 0m
  timely_pdf_irbank :milestone, 02:35, 0m
  literature :milestone, 02:47, 0m
  backup_data :milestone, 03:30, 0m
  backup_db :milestone, 05:00, 0m
  literature 日曜 :milestone, 06:17, 0m
  vps_packages_r2 :milestone, 06:40, 0m
  fx_rates :milestone, 08:00, 0m
  fred :milestone, 08:10, 0m
  boj :milestone, 09:10, 0m
  literature :milestone, 11:33, 0m
  timely 毎時 32 分 続き 11/12 :12:32, 22:32
  tanshin 毎時 32 分 続き 12/12 :12:32, 22:32
  literature :milestone, 12:47, 0m
  literature :milestone, 18:47, 0m
  timely 毎時 02 分 続き 11/12 :13:02, 23:02
  tanshin 毎時 02 分 続き 12/12 :13:02, 23:02
  logmi 平日 毎時 40 分 :15:40, 22:40
  jmtba :milestone, 16:25, 0m
  literature :milestone, 17:12, 0m
  literature :milestone, 23:12, 0m
  literature :milestone, 17:41, 0m
  literature :milestone, 20:41, 0m
  settle 平日 続き 2/2 :milestone, 20:30, 0m
  section systemd
  stock-kernel-reboot.timer :milestone, 04:35, 0m
```

## cron のジョブ

読み書きする表は機能ごとのページのジョブの節に出す。

| ジョブ | 機能 | 起動 | 引数 |
|---|---|---|---|
| `market/briefing_index` | 株価・決算 | 毎日 00:30<br>毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分 | `--limit 0` |
| `market/briefing_ocr` | 株価・決算 | 毎日 0〜23 時の毎時 12・42 分 | `--days 7 --pages 60` |
| `market/briefing_offsite` | 株価・決算 | 毎日 01:40 |  |
| `market/company_excel` | 株価・決算 | 日曜 22:40 |  |
| `market/company_excel` | 株価・決算 | 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分 | `--pending 7` |
| `market/homepage_briefing` | 株価・決算 | 日曜 22:25 | `--years 5 --ledger /var/log/app/homepage_briefing_ledger.json` |
| `market/homepage_briefing` | 株価・決算 | 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分 | `--years 5 --pending 7 --ledger /var/log/app/homepage_briefing_ledger.json` |
| `market/intraday_1m` | 株価・決算 | 平日 20:30 |  |
| `market/pts_snapshot` | 株価・決算 | 火〜土曜 00:00<br>平日 15:30<br>平日 16〜23 時の毎時 00・30 分 |  |
| `market/run_batch` | 株価・決算 | 毎日 19:30 |  |
| `market/run_batch` | 株価・決算 | 平日 16:45 | `--prices-only` |
| `market/tanshin_covers` | 株価・決算 | 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分 | `--days 1` |
| `market/tanshin_covers` | 株価・決算 | 毎日 23:35 | `--days 3` |
| `market/tdnet_briefing_r2` | 株価・決算 | 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分 | `1` |
| `market/tdnet_briefing_r2` | 株価・決算 | 毎日 22:10 | `7` |
| `monthly/ir_monthly_html_ingest` | 月次 | 毎日 10:30<br>毎日 16:30 | `--ledger /var/log/app/html_ingest_ledger.json` |
| `monthly/ir_monthly_html_r2` | 月次 | 毎日 10:20<br>毎日 16:20 |  |
| `monthly/ir_monthly_json_ingest` | 月次 | 毎日 10:30<br>毎日 16:30 |  |
| `monthly/ir_monthly_r2` | 月次 | 毎日 10:00<br>毎日 16:00 |  |
| `monthly/ir_monthly_xls_ingest` | 月次 | 毎日 10:40<br>毎日 16:40 | `--all --post` |
| `monthly/monthly_gap` | 月次 | 毎日 21:40 |  |
| `monthly/tdnet_monthly_pdf_ingest` | 月次 | 毎日 18:30<br>毎日 21:30 | `--ledger /var/log/app/pdf_ingest_ledger.json` |
| `monthly/tdnet_monthly_pdf_sidecar` | 月次 | 毎日 18:20<br>毎日 21:20 |  |
| `monthly/tdnet_monthly_r2` | 月次 | 毎日 18:00<br>毎日 21:00 | `7` |
| `xbrl/tdnet_list` | XBRL・決算書類 | 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分 | `1` |
| `xbrl/tdnet_list` | XBRL・決算書類 | 毎日 00:30 | `7` |
| `xbrl/tdnet_pdf_ingest` | XBRL・決算書類 | 毎日 02:20 | `--redo config/xbrl/tdnet_pdf_redo.txt --limit 190` |
| `xbrl/tdnet_xbrl_r2` | XBRL・決算書類 | 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分 | `2` |
| `xbrl/xbrl_gap` | XBRL・決算書類 | 毎日 23:45 |  |
| `xbrl/xbrl_normalize` | XBRL・決算書類 | 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分 |  |
| `xbrl/xbrl_parse` | XBRL・決算書類 | 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分 |  |
| `xbrl/xbrl_statements` | XBRL・決算書類 | 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分 |  |
| `edinet/edinet_archive` | EDINET・大量保有 | 毎日 0〜6 時の毎時 15 分 | `--limit 1000` |
| `edinet/edinet_buybacks` | EDINET・大量保有 | 毎日 9〜23 時の毎時 25 分 | `--limit 500` |
| `edinet/edinet_codes` | EDINET・大量保有 | 毎日 07:30 |  |
| `edinet/edinet_documents` | EDINET・大量保有 | 毎日 8〜23 時の毎時 40 分 |  |
| `edinet/edinet_large_holdings` | EDINET・大量保有 | 毎日 9〜23 時の毎時 05 分 | `--limit 1000` |
| `edinet/edinet_tender_offers` | EDINET・大量保有 | 毎日 9〜23 時の毎時 20 分 | `--limit 100` |
| `edinet/edinet_xbrl` | EDINET・大量保有 | 毎日 8〜23 時の毎時 50 分 | `--limit 300` |
| `supply/material_stats` | サプライ | 月曜 07:10 | `--source estat` |
| `supply/material_stats` | サプライ | 毎日 07:15 | `--source meti --only seidou --ledger /var/log/app/material_stats_ledger.json` |
| `supply/material_stats` | サプライ | 毎日 07:45 | `--source meti --only sekiyu --ledger /var/log/app/material_stats_ledger.json` |
| `boj` | 共通・運用 | 毎日 09:10 |  |
| `corpus/edinet` | 共通・運用 | 毎日 00:30 | `--limit 0` |
| `corpus/logmi` | 共通・運用 | 平日 15〜22 時の毎時 40 分 |  |
| `corpus/tanshin` | 共通・運用 | 毎日 00:30<br>毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分 | `--limit 0` |
| `corpus/timely` | 共通・運用 | 毎日 12〜22 時の毎時 32 分<br>毎日 13〜23 時の毎時 02 分 | `1` |
| `corpus/timely` | 共通・運用 | 毎日 00:30 | `7` |
| `corpus/timely_list_irbank` | 共通・運用 | 毎日 00:50 | `--since 2021-08-01 --until 2026-11-20 --limit 2110 --min-remaining 1890` |
| `corpus/timely_pdf` | 共通・運用 | 毎日 00:30 | `7` |
| `corpus/timely_pdf_irbank` | 共通・運用 | 毎日 02:35 | `--since 2021-08-01 --limit 1500` |
| `fred` | 共通・運用 | 毎日 08:10 |  |
| `fx_rates` | 共通・運用 | 毎日 08:00 |  |
| `jmtba` | 共通・運用 | 毎日 16:25 |  |
| `literature/literature` | 共通・運用 | 毎日 0〜10・12〜23 時の毎時 05 分 | `--steps add,fetch,figures --minutes 50` |
| `literature/literature` | 共通・運用 | 毎日 02:47 | `--steps jstage --minutes 40` |
| `literature/literature` | 共通・運用 | 毎日 17:12・23:12 | `--steps judge` |
| `literature/literature` | 共通・運用 | 毎日 17:41・20:41 | `--steps pdf` |
| `literature/literature` | 共通・運用 | 毎日 12:47・18:47 | `--steps relate` |
| `literature/literature` | 共通・運用 | 毎日 11:33 | `--venues arxiv --steps collect,judge` |
| `literature/literature` | 共通・運用 | 日曜 06:17 | `--venues openalex,jalc --steps collect,judge,cite` |
| `ops/backup_data` | 共通・運用 | 毎日 03:30 |  |
| `ops/backup_db` | 共通・運用 | 毎日 05:00 |  |
| `ops/bulk_files` | 共通・運用 | 毎日 00:12 |  |
| `ops/vps_packages_r2` | 共通・運用 | 毎日 06:40 |  |
| `paper_trade/settle` | 共通・運用 | 平日 20:30 |  |

## systemd のタイマー

`deploy/*.timer`。起こす先のユニットは [システム構成](overview/system.md)。

| タイマー | 起こす先 | 起動 | 説明 |
|---|---|---|---|
| `stock-kernel-reboot.timer` | `stock-kernel-reboot.service` | 毎日 04:35 | Daily kernel reboot check |

## cron に無いジョブ

手で流すか、GitHub Actions から流す。

| ジョブ | 機能 | Actions |
|---|---|---|
| `market/check_api` | 株価・決算 |  |
| `market/check_demo` | 株価・決算 |  |
| `market/homepages` | 株価・決算 |  |
| `monthly/monthly_names` | 月次 | `monthly-names.yml` |
| `xbrl/pdf_segments` | XBRL・決算書類 |  |
| `xbrl/xbrl_presentation` | XBRL・決算書類 |  |
| `edinet/edinet_shareholders` | EDINET・大量保有 |  |
| `edinet/geo_regions` | EDINET・大量保有 |  |
| `edinet/major_customers` | EDINET・大量保有 |  |
| `corpus/documents` | 共通・運用 |  |
| `corpus/tanshin_pdf` | 共通・運用 |  |
| `lake/tanshin_decisions` | 共通・運用 |  |
| `migrate` | 共通・運用 |  |
| `ops/rebuild_daily_prices` | 共通・運用 |  |

## MCP のツール

画面が無い。一覧は [MCP のツール](jobs/gen/mcp.md)（`python -m tools.mcp.render` が `mcp/*.py` の `TOOLS` から作る）。
