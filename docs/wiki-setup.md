# Markdown wiki のビルドと公開

`docs/` と全 `AGENTS.md` を MkDocs でビルドし、Cloudflare Pages へ Direct Upload する。集め方は `tools/wiki/collect.py`、CI は `.github/workflows/wiki.yml`。

## 手元でのビルドとプレビュー

ER 図（Liam ERD）の生成に Node.js の `npx` が要る。無いと `--strict` のビルドが落ちる。Liam ERD は `file://` では動かないので `http://` で開く。ポート `8000` は SPA が使うので `8001` にする。

```bash
.venv/bin/pip install -r requirements-wiki.txt
.venv/bin/mkdocs build --strict
.venv/bin/mkdocs serve -a 127.0.0.1:8001
```

## Cloudflare Pages と GitHub Actions の設定

VPS の CI/CD（self-hosted）には載せず、`ubuntu-latest` でビルドして上げる。Pages のプロジェクトは必ず **Direct Upload** で作る。Git 連携で作るとビルドが二重になり、あとから Direct Upload へ切り替えられない。

1. Cloudflare の [Workers & Pages](https://dash.cloudflare.com/?to=/:account/workers-and-pages) で **Create** > **Pages** > **Direct Upload** を選ぶ。Production branch は `main` にする。UI ではあとから変えられないので、違ったら [Update Project API](https://developers.cloudflare.com/pages/get-started/direct-upload/#production-branch-configuration) で直す。中身は空でよい。
2. [API Tokens](https://dash.cloudflare.com/?to=/:account/api-tokens) の Custom Token で、**Account** / **Cloudflare Pages** / **Edit** だけを対象アカウントに絞って発行する。Workers や Zone DNS の権限は付けない。
3. GitHub の **Settings** > **Secrets and variables** > **Actions** に、`wiki.yml` の `env` にある 3 つを登録する。トークンと Account ID は Secrets、プロジェクト名は Variables（`vars.CLOUDFLARE_PAGES_PROJECT`）に置く。1 つでも無い間はビルドの検査だけ流れ、デプロイは警告を出して飛ばす。

## Cloudflare Access による閲覧制限

`<project>.pages.dev` とプレビュー URL（`<hash>.<project>.pages.dev`）は誰でも見られるので、Access で本人のメールアドレスだけに閉じる。

- Access の対象に `*.pages.dev` 全体を指定しない。他アカウントの Pages まで巻き込む
- Pages の **Enable access policy** だけではプレビューしか守られず、本番の `<project>.pages.dev` が公開のまま残る

[Known issues の手順](https://developers.cloudflare.com/pages/platform/known-issues/#enable-access-on-your-pagesdev-domain)で本番とプレビューの両方を守る。

1. Zero Trust の **Settings** > **Authentication** でログイン方法（メールなら **One-time PIN**）を有効にする。
2. Pages の **Settings** > **General** で **Enable access policy** を押す（プレビュー用の Application ができる）。
3. できた Application の **Configure** で **Public hostname** の Subdomain から `*` を消して保存する。これが本番用になる。
4. Pages に戻り、もう一度 **Enable access policy** を押す（プレビュー用ができ直す）。
5. **Access** > **Applications** に 2 つ並ぶのを確かめ、両方とも Action `Allow`、Include **Emails** = 本人のアドレスだけにする。カスタムドメインを足すときは、そのホスト名の Application も作る。
6. ログインしていないブラウザで本番とプレビューの URL を開き、どちらも認証画面に入ること、ログイン後に検索・Mermaid 図・Liam ERD が動くことを確かめる。
