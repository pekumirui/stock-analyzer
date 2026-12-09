# 取込と保存の規則: 共通・運用

手順・引数・読み書きする表は [ジョブ設計: 共通・運用](gen/common.md)。バックアップは [本番 SQLite バックアップ](../DESIGN_backup.md)、ゴールデン DB は [全体像](../OVERVIEW.md)「ゴールデンデータの DB」。

## 為替レート（`fx_rates`）

Frankfurter v1（ECB の公表値。`app/fx.py`）から取る。ECB は 16:00 CET ごろに公表するので、日次は翌朝 08:00 JST に流す。

## FRED のマクロ指標（`fred_observations`）

取る系列は `config/macro/fred_series.json`。`jobs/fred.py`（`app/fred.py`）が毎朝 08:10 JST に取る。`FRED_API_KEY` が無ければ何もせず正常に終わる。

- FRED の値は後から改定される（米 CPI の 2024 年 1 月分は 2024-02-13 に初出、2025-02-12 と 2026-02-13 に改定）。最新の値で過去を見ると先読みになるので、ALFRED の版（`realtime_start`）ごとに持つ。前の版と同じ値の版は持たない
- 見える時刻は全系列で 1 つ: `realtime_start`（米国の日付）の翌日 23:59:59 JST から。米中部時間のその日の終わりは日本時間の翌日 15 時なので、どの系列でも先読みにならない。日次の金利（DGS10 など）は観測日の翌営業日が `realtime_start` になる
- 版の記録が始まる前の観測（VIX は 2010-11-22 より前など）は、記録の始まりの日に初めて見えたものとして持つ。日付を計算で作らない
- 全期間の版を 1 回で取ると、日次の系列は FRED の上限（1 回 2000 版）に当たる。`series/vintagedates` を 2000 件ずつに切り、その区間の realtime 窓で取る。窓の始まりで前の版が同じ値で繰り返されるので、同じ値の版は畳む。毎日の回は、持っている最後の `realtime_start` の 7 日前からの版だけ取る
- `fred_series.units` は今の版の単位。指数の古い版は別の基準年の値のことがある（INDPRO など）
- 外した系列: 日本 CPI（2021 年で更新が止まった）、中国 CPI（2025 年で止まった）、S&P500（版の履歴が無い）、HY スプレッド（履歴が 3 年しかない）、円ドル（`fx_rates` と重なる）
- MCP は `macro_list` / `macro_series` / `macro_value`。`as_of` を渡すとその時刻に見えた版だけを返す

## スキーマ追随（`migrate.py`）

デプロイの `deploy/update.sh` が、uvicorn を再起動する前に 1 回流す。複数のワーカーが起動時に同時に `CREATE INDEX` して競合しないため。手順は `jobs/migrate.py` の `migrate_once`。

## VPS パッケージ一覧（`vps_packages_r2.py`）

セキュリティの照合用に、ホストのパッケージと OS の情報を `data/inventory/` に書く（`jobs/ops/vps_packages_r2.py`）。DB と外部のネットワークには触らない。

## 大量の行を読むバッチ

`daily_prices` のような数百万行は、ORM でなく `db.connection().exec_driver_sql` で流して読み、日付は整数で受ける。ORM は全行を Row と行ごとの `date` にしてから返し、glibc は大きな配列を解放したあとヒープの穴を OS に返さない（KAB-694）。メモリを詰めるときは、段階ごとの RSS と段階を抜けた後の常駐を並べて測る。
