# 取込と保存の規則: 共通・運用

手順・引数・読み書きする表は [ジョブ設計: 共通・運用](gen/common.md)。バックアップは [本番 SQLite バックアップ](../DESIGN_backup.md)、ゴールデン DB は [全体像](../OVERVIEW.md)「ゴールデンデータの DB」。

## 為替レート（`fx_rates`）

Frankfurter v1（ECB の公表値。`app/fx.py`）から取る。ECB は 16:00 CET ごろに公表するので、日次は翌朝 08:00 JST に流す。

## スキーマ追随（`migrate.py`）

デプロイの `deploy/update.sh` が、uvicorn を再起動する前に 1 回流す。複数のワーカーが起動時に同時に `CREATE INDEX` して競合しないため。手順は `jobs/migrate.py` の `migrate_once`。

## VPS パッケージ一覧（`vps_packages_r2.py`）

セキュリティの照合用に、ホストのパッケージと OS の情報を `data/inventory/` に書く（`jobs/ops/vps_packages_r2.py`）。DB と外部のネットワークには触らない。
