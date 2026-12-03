# stock-analyzer

個人用の日本株分析ツール（J-Quants V2 の株価・決算、月次、サプライ、XBRL）。ここにはテストや lint で確かめられない約束だけ書く。

## 正本

| 何 | 正本 |
|---|---|
| 全体像・分析ロジック | `docs/OVERVIEW.md` |
| 取込と保存の規則（機能ごと） | `docs/jobs/<機能>.md`。月次の行名は `docs/jobs/monthly_labels.md` |
| API の応答の形と約束 | `docs/screen/api.md` |
| 画面（タブ別）と共通の見た目 | `docs/screen/<tab>.md` / `docs/screen/SPEC.md` |
| 行の状態の遷移図 | `docs/schema/states.md` |
| SQLite バックアップ | `docs/DESIGN_backup.md` |
| VPS・MCP・共有データの運用 | `deploy/README.md` |
| 利用者向けの手順 | `README.md` |
| J-Quants API の仕様 | J-Quants の MCP。md に写さない |

- テーブル・ジョブ・画面・依存図・データの流れは `docs/SCHEMA.md` `docs/JOBS.md` `docs/SCREENS.md` `docs/overview/` `docs/DATA_FLOW.md` にコードから生成する。古いと CI が落ち、作り直すコマンドを出す。`docs/dataflow/viewer.html` は読まない
- 文書とコードが食い違うときはコードに従い、見つけた食い違いを最後の返答ですべて挙げる

## 環境

- `.venv` を使う（Linux は `./setup.sh` / `./run.sh`、Windows は `.\setup.ps1` / `.\run.ps1`）。システムの python に依存を入れない
- クラウドのエージェントは `bash .cursor/install.sh`。`stock.db` は本番から切り出して作る。SPA は `bash .cursor/start-web.sh` が 8000 で配信する。8000 を止めない・`reset` しない
- 秘密は各ベンダーの Secrets / 環境変数で渡す。無い変数の機能は使えないものとして進める。チャットで鍵を求めない
- Claude Code の自動メモリは `.claude/memory/`。環境は消えるので、メモリを足したら作業ブランチに一緒にコミットする

## 作業の進め方

1. 作業前に Linear（チーム `Kabukpi` / キー `KAB`、プロジェクト `stock-analyzer`）で issue を起票し、自分のベンダーのラベル（`agent:claude` など）を付ける。依頼に issue ID があればそれを使う。Linear につながらなければ起票せず、止まって人に確認する
2. `main` 上で実装しない。ブランチは `feature/<ID>`（新機能）・`improve/<ID>`（拡張）・`bug/<ID>`（不具合）・`chore/<ID>`（文書などの雑務）

- 経緯は commit / PR / issue に書く。知らないと壊す制約はテストか名前で表す
- 見た目の確認はスクリーンショットで行い、録画は作らない

## 反迎合

- 「でしょ？」「right?」で終わる問いも中立の仮定として扱い、前提に合わせない
- 検証する前に「はい」「問題ない」で始めない。先に自分で確かめてから結論を言う
- 前提が誤っていれば最初の文で指摘する。礼儀より技術的な正しさを優先する
