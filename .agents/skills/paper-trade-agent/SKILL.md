---
name: paper-trade-agent
description: "日本株ペーパートレード（kabukpi.com）の口座開設・OAuth 接続から、GitHub リポジトリ・指示書・MCP 疎通確認までを AI ベンダー非依存でセットアップする。"
---

# paper-trade-agent

VPS への SSH や特定の AI ベンダー（Claude / Gemini / Codex など）に依存せず、このスキルと Python 3・`gh`・`git` だけでペーパートレード口座の開設（または既存口座への接続）、GitHub リポジトリの準備、MCP の動作確認までを完結させる。

スクリプトはこのフォルダの `scripts/`、リポジトリに置くファイルのテンプレートは `templates/` にある。

## セットアップ手順

トークンの値はチャットに貼らせず、ファイルの中身も表示しない。

0. 環境に `gh`・`git`・`python3` があり、`gh auth status` が通ることを確かめる。足りなければ先に進まず、ユーザーに次を頼む
   - `gh` を入れる: macOS は `brew install gh`、Windows は `winget install --id GitHub.cli`、Linux は [公式の手順](https://github.com/cli/cli/blob/trunk/docs/install_linux.md)
   - `gh auth login` でログインし、`git config --global user.name` と `user.email` を設定する
   - `gh` のログインは、その環境で動くエージェントからも使える。ほかのリポジトリに触らせたくなければ、専用の GitHub アカウントでログインする

1. ユーザーに次を確認する（既定を先頭にする）
   - リポジトリ名（既定 `paper-trade-fund`）と公開範囲（既定 `private`）。持ち主は `gh` でログインしているアカウント
   - 指示書: 既定（`templates/AGENTS.md.tmpl` と `templates/rules.md.tmpl`）か、差し替え（`AGENTS.md`・`rules.md` を置いたフォルダ）
   - トークンのファイル: 既定の場所（`~/.config/paper-trade/<名前>.env`）か、別の場所
2. OAuth デバイス認証で口座を開設（または既存口座を許可）し、トークンを受け取る
   - **コマンドを長時間待てない環境（クラウドサンドボックス型 AI など）**:
     1. 先に確認コードだけ発行する:
        ```sh
        python3 scripts/setup_agent.py --repo <名前> --start-login
        ```
     2. 表示された URL（`https://kabukpi.com/oauth/device?user_code=...`）と確認コードをユーザーに伝え、ブラウザで「新規口座を開設して接続（管理者トークン・口座 ID・表示名を入力）」または「既存の口座トークンで接続」を完了してもらう
     3. ユーザーから完了の連絡を受けたら、手順 3 のコマンドを実行する（保存済みの `device_code` から自動でトークンを受け取り、そのままセットアップを完走する）
   - **対話端末などポーリング待機できる環境**:
     手順 3 をそのまま実行すれば、トークン未設定時に自動で URL と確認コードを表示して承認を待ち、そのままセットアップを完走する
3. セットアップを実行する。何度流しても同じ状態になるので、途中で止まったら同じ引数で流し直す

   ```sh
   python3 scripts/setup_agent.py --repo <名前> [--visibility public] [--instructions <フォルダ>] [--token-file <パス>]
   ```

   終わりの条件は、終了コード 0 で `MCP: 分析用 N 個、注文用 M 個、現金 X 円` の行が出ること
4. ユーザーに以下を伝える
   - GitHub リポジトリの URL とローカルフォルダ（既定 `~/<名前>`）
   - トークンの保存先（既定 `~/.config/paper-trade/<名前>.env`、パーミッション 600）
   - MCP の使い方: MCP 対応エージェントは、起動の前に `rules.md` の「環境」にあるコマンドでトークンを更新して `PAPER_TOKEN` に読み込めば `.mcp.json` を利用でき、MCP 非対応の環境からも同梱の `mcp_client.py` で分析用・注文用ツールをすべて呼び出せること

## スクリプトがすること

- OAuth デバイスフロー（`POST /oauth/device/code` → ブラウザ `/oauth/device` で新規口座開設または既存口座承認 → `POST /oauth/token`）により、VPS へ SSH せずに分析用・注文用の両方に使える OAuth トークンを取得し、画面に出さず 600 のファイルへ保存する（既にトークンファイルがあれば再利用し、期限が近ければ更新する）
- `gh` でログインしているアカウントに GitHub のリポジトリを作り、フォルダに clone する
- Python 標準ライブラリだけの `mcp_client.py` で `kabukpi-analyst` と `kabukpi-paper` に直接接続し、ツール数と `get_account_summary` の現金を確認する。つながらなければ指示書を置く前に止まる
- `templates/` から `AGENTS.md`・`rules.md`・`.mcp.json`・`.gitignore`・`.claude/` の `settings.json` と、`scripts/mcp_client.py` をリポジトリに配置して push する。既にあるファイルは中身が違っても上書きしない（エージェントが書き直したものを守る）。`settings.json` は claude.ai のコネクタを切る（エージェントは持ち主の claude.ai アカウントで動くので、切らないと持ち主のコネクタが自動で読み込まれる）
- `rules.md` の初期資金・開設日・配当込みTOPIX の基準日は `get_account_summary` の結果から自動で埋める
