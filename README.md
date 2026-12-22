# 株式分析ツール

日本株の株価・決算データを J-Quants API から日次で取り込み、Web/スマホから閲覧する個人用ツール。
設計は [docs/OVERVIEW.md](docs/OVERVIEW.md)。画面の一覧は [docs/SCREENS.md](docs/SCREENS.md)、ジョブと cron の時刻は [docs/JOBS.md](docs/JOBS.md)、モジュールの分担は [docs/overview/modules.md](docs/overview/modules.md)（どれも自動生成）。

## 免責事項

本ツールは個人の学習・分析用です。表示される数値・判定はデータソースの仕様や
本ツールの実装に起因する誤りを含む可能性があります。投資判断は自己責任で行ってください。
本ツールの利用によって生じたいかなる損害についても作者は責任を負いません。

株価・財務データは [J-Quants API](https://jpx-jquants.com/) (JPX総研) を利用しています。
データの再配布は行っていません。

## クイックスタート

APIキーは [jpx-jquants.com](https://jpx-jquants.com/ja) のダッシュボードで発行し、`.env` の `JQUANTS_API_KEY` に書く。既存の `.env` は上書きしない。

```bash
./setup.sh                      # .venv 作成 + 依存インストール
cp .env.example .env
./run.sh check                  # 疎通確認 + 項目マッピング検証（DB は触らない）
./run.sh prod 6857 7203         # 開発用: 本番から銘柄を切り出して DB を作る（読み取りの鍵が要る）
./run.sh backfill               # 全銘柄が要るとき
./run.sh serve                  # → http://localhost:8000
./run.sh batch                  # 以降の日次
```

Windows は `.\setup.ps1` と `.\run.ps1 <コマンド>`（`prod` / `prod-run` / `serve-prod` は Linux のみ）。スクリプト実行がブロックされる場合は一度だけ `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`。

コマンドの一覧は `./run.sh` を引数なしで流すと出る（`run.sh` の `case`）。各ジョブの引数は [docs/JOBS.md](docs/JOBS.md)。本番につなぐ鍵は [deploy/README.md](deploy/README.md)「本番の読み取り」。

> **バックフィル年数の目安**
> RS は 252 営業日、MA200 は 200 営業日の履歴が要るため、取得期間の最初の約 1 年はステージ判定・RS ランクが出ない。
> 今のスクリーニングだけなら **2 年**（`./run.sh backfill 2`）で足りる。過去の決算後パフォーマンスを遡るなら 5 年。
> J-Quants は Standard プラン前提（信用規制と信用残高は Light では取れない）。取れる期間などの仕様は J-Quants の MCP で確かめる。

## VPS 運用と CI/CD

本番は KAGOYA VPS の FastAPI + SQLite。初期設定・デプロイ・Secrets は [deploy/README.md](deploy/README.md)、CI は `.github/workflows/cicd.yml`。

公開リポジトリなので、フォークからの PR のコードが動く Test を self-hosted ランナーに戻さない。
