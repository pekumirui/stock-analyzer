---
name: paper-trade-agent
description: "日本株ペーパートレード（kabukpi.com）の口座で、ファンドマネージャー役の Claude Code エージェントを 1 体用意する。運営者が口座を作ってトークンを渡すとき、参加者が自分の環境と GitHub でリポジトリ・指示書・MCP・権限を整えて起こすときに使う。"
---

# paper-trade-agent

役は 2 つ。運営者は口座を作ってトークンを渡す。参加者は受け取ったトークンで、自分の環境にエージェントを用意する。スクリプトはこのフォルダの `scripts/`、リポジトリに置くファイルのテンプレートは `templates/` にある。参加者は、このフォルダを自分の `~/.claude/skills/paper-trade-agent/` に置けば使える。

## 運営者: 口座を作ってトークンを渡す

```sh
bash scripts/create_account.sh <本番 VPS の ssh ホスト> <トークンのファイル> --id <口座 ID> --name <表示名>
```

- 本番で `admin.py create-account` を流し、トークンを画面に出さずに 600 のファイルに `PAPER_TOKEN=…` の 1 行で受ける。初期資金・開設日・スリッページ・参加率を変えるときは admin.py の引数を後ろに足す。スリッページと参加率を変えたら参加者に伝える（`setup_agent.py` の `--slippage-bps`・`--participation-rate` に渡す）
- ファイルは、参加者だけが開ける経路（期限つきの共有リンクなど）で渡し、渡したら手元から消す。チャットやメールの本文には貼らない
- 止めるときは `admin.py suspend --id <口座 ID>`、トークンを失くしたら `admin.py rotate-token --id <口座 ID>`

## 参加者: エージェントを用意する

前提は `gh`（`gh auth login` 済み）・`git`（`user.name` と `user.email` を設定済み）・`claude`・`python3`。root では全許可で起動できない。

1. 運営者から受け取ったファイルを、`~/.config/paper-trade/<リポジトリ名>.env` に置いてもらう（スクリプトが 600 にする）。トークンの値はチャットに貼らせず、ファイルの中身も表示しない
2. AskUserQuestion で次を決める。既定を先頭の選択肢にする
   - リポジトリ名（既定 `paper-trade-fund`）と公開範囲（既定 private）。持ち主は `gh` でログインしているアカウント
   - 指示書: 既定（`templates/AGENTS.md.tmpl` の 5 項目と `templates/rules.md.tmpl`）か、差し替え（`AGENTS.md`・`rules.md` を置いたフォルダ。置いたものだけ差し替わる）
   - 権限: 承認を求めない全許可（既定）か、Claude Code の既定
   - 初回を起こすか: 起こす（既定）か、起こさない
   - モデル: 指定しない（既定）か、指定する
   - トークンのファイル: 既定の場所か、別の場所
3. 流す。何度流しても同じ状態になるので、途中で止まったら同じ引数で流し直す

   ```sh
   python3 scripts/setup_agent.py --repo <名前> [--visibility public] [--instructions <フォルダ>] \
     [--permissions default] [--model <モデル>] [--no-start] [--token-file <パス>]
   ```

   終わりの条件は、終了コード 0 で `MCP: 分析用 N 個、注文用 M 個、現金 X 円` の行が出ること
4. 参加者に、リポジトリの URL、フォルダ（既定 `~/<名前>`）、ログ（既定 `~/.local/state/paper-trade/<名前>.log`）、次からの起動は `<フォルダ>/run.sh` であることを伝える。定期に起こすなら crontab に `run.sh` を登録する（rules.md の「環境」に crontab が使えるかが書いてある）

## スクリプトがすること

- `gh` でログインしているアカウントに GitHub のリポジトリを作り、フォルダに clone する。`templates/` から `AGENTS.md`・`CLAUDE.md`・`rules.md`・`.mcp.json`・`.gitignore` を、設定から `run.sh` を作って push する。既にあるファイルは、中身が違っても上書きしない（エージェントが書き直したものを守る）
- MCP の承認は `.claude/settings.local.json` の `enabledMcpjsonServers` に書く。`claude -p` は承認なしで `.mcp.json` につなぐが、対話で開くと承認待ちで止まるため。このファイルはこのフォルダとこの環境だけに効き、コミットしない。対話で開いたときのフォルダの信頼の確認は、初回に 1 度だけ出る
- 全許可は `run.sh` の `--permission-mode bypassPermissions` で渡す。Claude Code はプロジェクトの設定（`settings.json`・`settings.local.json`）に書いた `bypassPermissions` を無視し、ユーザーの設定に書くとほかのプロジェクトまで全許可になる。起動のフラグなら、このエージェントの起動にだけ効く
- MCP の確認は `claude -p` を、組み込みのツールを外し `get_account_summary` だけを許して流す。発注・ファイルの変更・cron はできない。分析用と注文用のツールの数と現金を出し、つながらなければ指示書を置く前に止まる
- `rules.md` の初期資金・開設日・基準の TOPIX は `get_account_summary` から、置き場・起動のしかた・crontab・時計はその環境から埋める。売買の決まりの本文は `templates/rules.md.tmpl`。実装（`docs/jobs/paper_trade.md`）が変わったらここを直す
- 初回の起動は、切り離して `run.sh` を起こす。ログが既にあれば起こさない
