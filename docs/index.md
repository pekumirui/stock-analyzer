# 株式分析ツール wiki

設計書・自動生成リファレンス・実装規約をまとめて検索できるサイト。入口は [全体像](OVERVIEW.md)。自動生成のページは手で直さず、生成元のコードを直す。

## 全体構成・アーキテクチャ

| ページ | 種別 |
|---|---|
| [システム全体像と分析ロジック](OVERVIEW.md) | 手書き |
| [モジュールの依存](overview/modules.md) | 自動生成 |
| [システム構成](overview/system.md) | 自動生成 |

## 画面と API 仕様

| ページ | 種別 |
|---|---|
| [画面の一覧・画面が呼ぶ API](SCREENS.md) | 自動生成 |
| [画面仕様の共通規則](screen/SPEC.md) | 手書き |
| [API の応答と規約](screen/api.md) | 手書き |
| [API の応答の形](screen/gen/api.md) | 自動生成 |
| [市況](screen/market.md) | 手書き |
| [決算速報](screen/earnings.md) | 手書き |
| [銘柄](screen/stock.md) | 手書き |
| [ランキング](screen/ranking.md) ・ [PTS](screen/pts.md) | 手書き |
| [月次](screen/monthly.md) | 手書き |
| [サプライ](screen/supply.md) | 手書き |
| [統計](screen/stats.md) | 手書き |
| [大量保有報告書](screen/holders.md) | 手書き |
| [論文](screen/literature.md) | 手書き |

## データモデルとデータフロー

| ページ | 種別 |
|---|---|
| [テーブル・列・索引・ER 図](SCHEMA.md) | 自動生成 |
| [状態遷移（行の状態を持つ列）](schema/states.md) | 自動生成 |
| [データの流れ（バッチ・API × テーブル）](DATA_FLOW.md)（[対話型ビューア](dataflow/viewer.html)） | 自動生成 |

## バッチ・データ取込・運用

| ページ | 種別 |
|---|---|
| [ジョブの一覧・1 日の時刻表・ジョブ間の依存](JOBS.md) | 自動生成 |
| [MCP のツール](jobs/gen/mcp.md) | 自動生成 |
| [設定と定数（環境変数・既定値）](SETTINGS.md) | 自動生成 |
| [株価・決算の取込規則](jobs/market.md) | 手書き |
| [月次の取込規則](jobs/monthly.md) ・ [月次の行名](jobs/monthly_labels.md) | 手書き |
| [サプライの取込規則](jobs/supply.md) | 手書き |
| [財務モデルの保存の規則](jobs/model.md) | 手書き |
| [オルタナティブデータのレイク](jobs/lake.md) | 手書き |
| [一括ファイル](jobs/bulk.md) | 手書き |
| [開示の文章のコーパス](jobs/corpus.md) | 手書き |
| [論文ライブラリの取込規則](jobs/literature.md) | 手書き |
| [説明会の書き起こし](jobs/transcripts.md) | 手書き |
| [XBRL の設計](jobs/xbrl.md) | 手書き |
| [EDINET の取込](jobs/edinet.md) | 手書き |
| [ペーパートレードの発注と夜間精算](jobs/paper_trade.md) | 手書き |
| [共通・運用ジョブ](jobs/common.md) ・ [本番 SQLite バックアップ](DESIGN_backup.md) | 手書き |
| [論文ライブラリの設計（残りの計画）](DESIGN_literature.md) | 手書き |

## 実装規約と Wiki 運用

- [`AGENTS.md`](../AGENTS.md)
- [`app/api/AGENTS.md`](../app/api/AGENTS.md)
- [Markdown wiki のビルドと公開](wiki-setup.md)
