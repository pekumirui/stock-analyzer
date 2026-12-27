# stock-analyzer

個人用の日本株分析ツール（J-Quants V2 の株価・決算、月次、サプライ、XBRL）。ここにはテストや lint で確かめられない約束だけ書く。

## 正本

| 何 | 正本 |
|---|---|
| 全体像・分析ロジック | `docs/OVERVIEW.md` |
| 取込と保存の規則（機能ごと） | `docs/jobs/<機能>.md`。月次の行名は `docs/jobs/monthly_labels.md` |
| API の応答の形と約束 | `docs/screen/api.md` |
| 画面（タブ別）と共通の見た目 | `docs/screen/<tab>.md` / `docs/screen/SPEC.md` |
| 行の状態の遷移 | `app/schema_states.py`（`docs/schema/states.md` に生成） |
| SQLite バックアップ | `docs/DESIGN_backup.md` |
| 研究ループの評価仕様 | `app/research/spec.py`（理由は `docs/research.md`） |
| VPS・MCP・共有データの運用 | `deploy/README.md` |
| 利用者向けの手順 | `README.md` |
| J-Quants API の仕様 | J-Quants の MCP。md に写さない |

- テーブル・ジョブ・画面・依存図・データの流れは `docs/SCHEMA.md` `docs/JOBS.md` `docs/SCREENS.md` `docs/overview/` `docs/DATA_FLOW.md`、環境変数と定数は `docs/SETTINGS.md` にコードから生成する。古いと CI が落ち、作り直した差分（`docs-patch`）を渡すので、CI のログのコマンドで当ててコミットする。`docs/dataflow/viewer.html` は読まない
- 文書とコードが食い違うときはコードに従い、見つけた食い違いを最後の返答ですべて挙げる

## 環境

- `.venv` を使う（Linux は `./setup.sh` / `./run.sh`、Windows は `.\setup.ps1` / `.\run.ps1`）。システムの python に依存を入れない
- クラウドのエージェントは `bash .cursor/install.sh`。`stock.db` は本番から切り出して作る。SPA は `bash .cursor/start-web.sh` が 8000 で配信する。8000 を止めない・`reset` しない
- 秘密は各ベンダーの Secrets / 環境変数で渡す。無い変数の機能は使えないものとして進める。チャットで鍵を求めない
- Claude Code の自動メモリ（`.claude/memory/`）はほかのベンダーに渡らない。全員に効く約束はここ・`docs/`・テストに書き、メモリには Claude だけの作業の癖を置く。足したら作業ブランチに一緒にコミットする

## 作業の進め方

- 作業前に Linear（チーム `Kabukpi` / キー `KAB`、プロジェクト `stock-analyzer`）で issue を起票し、自分のベンダーのラベル（`agent:claude` など）を付ける。依頼に issue ID があればそれを使う。Linear につながらなければ起票せず、止まって人に確認する
- 手元で全テストを流さない。全テストは PR の CI に任せ、手元では書いているテストだけを流す。main が進んでも取り込み直さない（衝突したときだけ取り込む）
- PR を出したら、聞かずに `gh pr merge <番号> --squash --auto` を付ける。CI が通るとマージされ、コードの変更は本番に出る。次のものは、人の OK を取ってから付ける
  - 本番 DB のデータを書き換えるもの
  - 機能を消すもの
  - 銘柄や開示の対応付け・振り分けを変えるもの
- 経緯は commit / PR / issue に書く。知らないと壊す制約はテストか名前で表す
- 見た目の確認はスクリーンショットで行い、録画は作らない
- 返事は日本語で書く（途中経過・表の見出しも）
- 画像入りのレポートは PDF にして `onedrive:deck-reader/` に置く。持ち主はスマホで見る

## 判断の約束

- 動作を変えずに消せるものは消す。前後で同じことを道具で示す（AST・OpenAPI・pytest が集めるテストの一覧・出力の一致）。用途が消えるもの（実験・検証の道具・凍結中の機能）は消す前に聞く
- 外から来るデータの誤りは、見分ける規則で自動に直さない。確かめた番号と外が返す誤った値の一覧を持ち、両方が一致したときだけ直す。新しい発生はアラートで知らせる。対応付けや振り分けを変えるときは、マージ前に本番で新旧を比べ、対象以外が 1 行も変わらないことを数で示す
- 開示の並びを受け取って値を返す関数の網羅は、本物のコードに全通りを流す pytest にする。TLA+ は並行・途中の失敗・再実行だけに使う

## 反迎合

- 「でしょ？」「right?」で終わる問いも中立の仮定として扱い、前提に合わせない
- 検証する前に「はい」「問題ない」で始めない。先に自分で確かめてから結論を言う
- 前提が誤っていれば最初の文で指摘する。礼儀より技術的な正しさを優先する
