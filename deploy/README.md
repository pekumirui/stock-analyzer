# VPS (KAGOYA / Ubuntu 24.04)

手で nginx / ufw / systemd を積む必要はない。**root でデプロイ鍵を一度入れる**と、あとは GitHub Actions が `deploy/update.sh` → `deploy/provision.sh` で冪等に揃える。ユニット・nginx・cron の定義は [システム構成](../docs/overview/system.md) と [バッチ一覧](../docs/JOBS.md)（どちらも生成）。

## 一度だけ（root）

```bash
ssh-keygen -t ed25519 -C "github-actions@stock-analyzer" -f stock-analyzer-deploy -N ""
# 秘密鍵の中身 → GitHub → Settings → Secrets and variables → Actions → VPS_SSH_KEY
ssh -t root@YOUR_HOST "bash -s '$(cat stock-analyzer-deploy.pub)'" < deploy/enable-cicd.sh
```

リポジトリは公開だが、VPS は SSH で clone するので鍵が要る。`deploy/setup-github-ssh.sh` が出す公開鍵を GitHub → Settings → Deploy keys（read-only）に一度だけ登録する。clone が鍵未登録で落ちたら、登録してから `deploy/enable-cicd.sh` を再実行する。

## GitHub Secrets と Variables

名前は `.github/workflows/cicd.yml` の deploy の `env`。無い Secret は `.env` の行を触らず、その機能が動かないだけ。

- `ANTHROPIC_API_KEY` は従量課金。Console で利用額の上限を付ける
- Slack の Webhook はコミットしない。漏れたら rotate する

`stock.db` はパイプラインが触らない。初回データは手元で backfill して scp するか、VPS 上で `jobs/market/run_batch.py`。

## パイプラインが毎回やること

`deploy/update.sh` が順に揃える。理由だけ書く。

- デプロイは再起動しない。`provision.sh` はカーネルのメタパッケージ（`linux-image-generic` と `linux-headers-generic`）だけを今までどおり上げる。`/var/run/reboot-required` があっても、デプロイは `shutdown -r` しない。すでに予約された再起動は、provision の最初で取り消す（デプロイの SSH が切れないようにする）
- 再起動の判断は `stock-kernel-reboot.timer`（時刻は [バッチ一覧](../docs/JOBS.md)）。窓と書き込みの見方は下の「カーネル再起動の窓」
- `jobs/migrate.py` が表の定義を揃えてから uvicorn を上げる。複数のワーカーが同時に CREATE INDEX しないため
- ワーカーのヘルスチェックは 10 秒。日次バッチ中にスワップへ出たワーカーが 5 秒で kill され 502 になった（KAB-366）

証明書は RSA + ISRG Root X1。ECDSA 既定の Root YE は端末にまだ無く「セキュリティ保護なし」になる。必要な名前（apex と www）を載せた期限内の証明書があるときは、デプロイは certbot を起動しない。更新は `certbot.timer` に任せる。証明書が無い・期限切れ・名前が足りないときだけ発行し、別の Certbot が動いていればロックが空くまで待ってやり直す。公開の月次は [https://kabukpi.com/monthly](https://kabukpi.com/monthly)、個人ツールは [https://kabukpi.com/app](https://kabukpi.com/app)（Cloudflare Access）。

ホスト鍵は `deploy/known_hosts` にピン留め。VPS を作り直したら `ssh-keyscan YOUR_HOST` で更新する。

失敗したデプロイのやり直しは Actions の **Run workflow**（`bump: none`）。

## Cloudflare（プロキシと Access）

kabukpi.com の DNS は Cloudflare。A レコードをプロキシ（オレンジの雲）にし、ログインが要る場所を Cloudflare Access で守る。Cloudflare のヘッダーは偽造できるので、送り元の IP でなく Access の JWT だけを信じる（`app/cf_access.py`）。Cloudflare の IP 範囲（[一覧](https://www.cloudflare.com/ips/)）が変わったら `deploy/nginx-site.sh` の `CF_IPS` を直す。

ダッシュボードの手順（順番どおり）:

1. nginx と `app/cf_access.py` をデプロイする（プロキシ前なので何も変わらない）
2. **SSL/TLS** → **Overview** を **Full (strict)**。VPS の Let's Encrypt の証明書をそのまま使う
3. **DNS** → `kabukpi.com`（と `www`）の A レコードを **Proxied** にする。SSH と Actions のデプロイは IP 直なので影響しない
4. Zero Trust → **Access** → **Applications** → **Add** → **Self-hosted**。ログイン方法は wiki と同じ One-time PIN、ポリシーは **Allow**・Include は **Emails** に本人のアドレスだけ。**Session Duration** は最長（1 か月）
5. 同じ Application の公開しない Hostname / Path: `kabukpi.com/app`、`kabukpi.com/api`、`kabukpi.com/docs`、`kabukpi.com/redoc`、`kabukpi.com/openapi.json`
6. もう 1 つ Self-hosted の Application を `kabukpi.com/api/v1/tables` で作り、ポリシーは **Bypass**・Include は **Everyone**。公開の `/monthly` の画面がこの GET を読む。Access はより長いパスの Application を使う
7. 1 つめの Application の **Overview** の **Application Audience (AUD) Tag** を GitHub Variables `CF_ACCESS_AUD`、チームのドメイン（**Settings** → **Custom Pages** の Team domain）を `CF_ACCESS_TEAM_DOMAIN` に入れてデプロイし直す
8. 確認: 未ログインのブラウザで `/app` が Access の画面になり、直接 IP で `/app` を開くと 401。`/monthly`・`/api/v1/tables`・`/mcp`（Claude.ai のコネクタ）が今までどおり

Cloudflare 経由では、オリジンの応答が約 100 秒止まると 524 で切れる（Free）。`/mcp` の `db_query` は 180 秒まで待つので、100 秒を超える問い合わせは切れる。

戻すとき: DNS の A レコードを **DNS only** に戻す。Access の証明が来なくなるので `/app` などは 401 のまま（Basic 認証は無い）。

## CVE-2026-98432（IPv4 TCP の緩和とカーネル）

`provision.sh` が [Ubuntu の緩和](https://ubuntu.com/security/CVE-2026-98432)（`deploy/cve-2026-98432.nft`）を入れ、カーネルのメタパッケージだけを上げる。リスクは下がるが完全には防げない。distro の `nftables.service` は有効にしない。`ExecStop` と既定の `/etc/nftables.conf` が `flush ruleset` で、ufw のルールが消える。カーネルを上げたあとの再起動はデプロイでは行わず、`stock-kernel-reboot.timer` が窓の中だけで予約する。

デプロイ後:

```bash
sudo nft list table inet cve_2026_98432
sudo systemctl is-enabled cve-2026-98432.service
sudo ufw status
apt-cache policy apt | head -n 3
if sudo grep -q 'libpcre2.*deleted' /proc/"$(pgrep -o nginx)"/maps; then
  echo "nginx still maps a deleted libpcre2"
fi
```

`input` チェーンの drop は 1 行だけ。ルールファイルはテーブルを宣言・削除・作り直しの順に書いてあり、`nft -f` が 1 つのトランザクションで入れ替えるので、何度流しても増えず、入れ替えの途中で防御は外れない。SSH、[https://kabukpi.com/](https://kabukpi.com/) 、[https://kabukpi.com/mcp](https://kabukpi.com/mcp) がつながること。`ufw status` は 22/80/443 のまま。`apt` は 2.8.4ubuntu0.1 以上。nginx の maps に `libpcre2` の `(deleted)` が無いこと。

戻し方（このテーブルだけ外す。ufw は触らない）:

```bash
sudo systemctl disable --now cve-2026-98432.service
sudo rm -f /etc/systemd/system/cve-2026-98432.service /etc/cve-2026-98432.nft
sudo systemctl daemon-reload
if sudo nft list table inet cve_2026_98432 >/dev/null 2>&1; then
  sudo nft delete table inet cve_2026_98432
fi
```

`disable --now` の停止処理がこのテーブルだけを消す（`flush ruleset` はしない）。

## カーネル再起動の窓

`provision.sh` が `stock-kernel-reboot.timer` と `stock-kernel-reboot.service` を入れて有効にする。手で cron や timer を足す作業は要らない。タイマーは毎日 1 回だけ（時刻は [バッチ一覧](../docs/JOBS.md) の「systemd のタイマー」）`provision.sh --kernel-reboot-only` を root で走らせる。`/var/run/reboot-required` が無いときは何もしない。

窓は `deploy/kernel-upgrade.sh` の `kernel_reboot_window_start_minute` 以上 `kernel_reboot_window_end_minute` 未満（JST）。タイマーは窓の中ほどに置くので、systemd が 1 分ほど前後しても窓の中に収まる（窓の中にあることは `tests/ops/test_kernel_upgrade.py` が確かめる）。窓の外は再起動を予約しない。窓の中でも次のどれかがあればその日は見送り、翌日のタイマーでやり直す。

- `~/jobs` の生きている pid、`cron-run.sh`、作業ディレクトリが `~/jobs` のプロセス
- デプロイのロック（`/tmp/stock-analyzer-deploy.lock`）
- `stock.db` の書き込みトランザクション

書き込みは、`stock` ユーザで `stock.db` に `BEGIN IMMEDIATE` を timeout 0 で張れるかで見る。張れなければ書き込み中。張れたらすぐ `ROLLBACK` する。root が `-shm` を作らないよう、タイマーは root でもこの確認だけ `stock` で開く。データベースのファイルが無いときは書き込み中とみなさない。開けないときは見送る。予約するときは stock-analyzer と MCP を enable してから `shutdown -r +1`。窓のあとに最初に始まる cron は `backup_db` で、窓の終わりから間をあけて置く。窓の中で予約すれば再起動は `backup_db` の前に終わる。

窓の中に開始する cron のジョブは置かない。窓の前後のジョブとの関係は次のとおり（時刻は [バッチ一覧](../docs/JOBS.md)）。

- `tdnet_pdf_ingest`・`edinet_archive` は DB に書く。窓に入ってもまだ動いていれば見送る
- `backup_data` は `data/edinet` の move を 50 分で打ち切るので、窓の前に終わる時刻に置く。copy が伸びていればジョブとして見送る
- `backup_db` は窓のあと。SQLite のスナップショットを取る

確認:

```bash
systemctl is-enabled stock-kernel-reboot.timer
systemctl status stock-kernel-reboot.timer
journalctl -u stock-kernel-reboot.service -n 50
```

## このPCから SSH（鍵のみ）

sshd はパスワードを受け付けない。手元の公開鍵は `deploy/admin_keys` に書いてデプロイする。

`provision.sh`（`deploy/ssh_key_only.sh`）が `/etc/ssh/sshd_config.d/00-key-only.conf` を置く。sshd は先に読んだ値を使うので、cloud-init の `50-cloud-init.conf`（`PasswordAuthentication yes`）より前の名前にしている。`sshd -T` で鍵だけになったことを確かめてから reload し、なっていなければ元のファイルに戻してデプロイを止める。置き換えたファイルは `/var/backups/ssh-key-only/` に残す。

```
# 手元 ~/.ssh/config の例
Host stock-vps
  HostName 133.18.154.227
  User stock
  IdentityFile ~/.ssh/id_ed25519
  IdentitiesOnly yes

Host stock-vps-root
  HostName 133.18.154.227
  User root
  IdentityFile ~/.ssh/id_ed25519
  IdentitiesOnly yes
```

`ssh stock-vps` / `ssh stock-vps-root`。

## box からの読み取り専用 SFTP（boxro）

box エージェントはユーザ `boxro` で sftp するだけ。chroot の `/data` が `$APP_DIR/data`（box からは `/mnt/vps/data`）。`/srv/boxro` は 750 root:root で、`boxro` だけ ACL の検索ビットで辿る。他のローカルユーザーは辿れない。仕組みは `deploy/boxro.sh`、鍵は `deploy/ssh/boxro_authorized_keys`。

元に戻す（root）:

```bash
rm -f /etc/ssh/sshd_config.d/90-boxro.conf /etc/ssh/authorized_keys/boxro
sshd -t && systemctl reload ssh
umount /srv/boxro/data
# /etc/fstab の /srv/boxro/data の 1 行を消す（logs 行は provision が消す）
userdel boxro
rmdir /srv/boxro/data /srv/boxro
```

## box から data/monthly へ PDF を追加する（monthly_push）

TDnet に無い古い月次 PDF を box から `data/monthly/<code>/` に置く書き込み専用の経路（KAB-135）。box の IP は固定でないので IP 制限はしない。仕組みは `deploy/monthly_push.sh`、鍵は `deploy/ssh/monthly_push_authorized_keys`。秘密鍵は box の `~/.ssh/vps_monthly_push` だけに置く。

```bash
rsync -a --ignore-existing -e 'ssh -i ~/.ssh/vps_monthly_push -o IdentitiesOnly=yes' \
  ./YYYYMMDD_CODE_….pdf stock@133.18.154.227:CODE/
```

`CODE/` は `data/monthly` からの相対。外すときは root で stock の `authorized_keys` から box-monthly-push の 1 行だけ消す（provision は消さない）。

## 本番の読み取り（prod_ro）

エージェントが本番のデータを読むための鍵（KAB-598）。この鍵でできるのは `deploy/prod_ro_command.sh` の命令（`slice` / `get` / `run`）だけ。使う側は `./run.sh prod` / `serve-prod` / `prod-run`（`tools/prodslice/`）。`run` は `deploy/prod_ro_run.sh` の囲いで動く。読み取り専用・ネットワーク無し・メモリが尽きたらアプリより先に止まる。

囲いが動く間、囲いの外で `stock` として DB の接続を 1 本開いたままにする。読み取り専用の囲いは `stock.db-shm` を作れず、接続が 1 本も無いと SQLite が `-wal`・`-shm` を消すため。

鍵の置き方:

- 公開鍵は `deploy/ssh/prod_ro_authorized_keys`（1 行 1 鍵）。provision が stock の `authorized_keys` に足すだけ
- 秘密鍵は使う側だけに置く。Azure VM は `~/.ssh/id_vps_ro`。クラウドのエージェントは Secrets / 環境変数 `VPS_RO_KEY` に入れると、`.cursor/setup-vps-ssh.sh` が `~/.ssh/id_vps_ro` と `Host stock-vps-ro` を作る。リポジトリと GitHub Secrets には置かない
- 鍵を足すときは使う側で `ssh-keygen -t ed25519 -f ~/.ssh/id_vps_ro`、公開鍵を上のファイルに `restrict,command="/home/stock/stock-analyzer/deploy/prod_ro_command.sh" ` を頭に付けて足し、デプロイする
- 外すときは上のファイルから行を消し、VPS の `/home/stock/.ssh/authorized_keys` からも同じ行を手で消す（provision は消さない）

## 決算予想の台帳（pit）

決算予想の台帳 `data/forecast/forecasts.db` と、締切時刻で切る MCP（`analyzer/agent_forecast/pit_mcp.py`）を出すための鍵（KAB-737）。この鍵でできるのは `deploy/pit_command.sh` の命令（`list` / `build` / `start` / `mcp` / `finish` / `score` / `report`）だけ。stock として動き、`stock.db` は読み取り専用で開き、書くのは `data/forecast/` だけ。手順は `analyzer/agent_forecast/README.md`。

- 公開鍵は `deploy/ssh/pit_authorized_keys`。置き方・外し方は prod_ro と同じ（provision の `pit_apply` が足すだけ。行の頭は `restrict,command="/home/stock/stock-analyzer/deploy/pit_command.sh" `）
- 秘密鍵は使う側だけに置く。Azure VM は `~/.ssh/id_vps_pit` と `Host stock-vps-pit`

## ログ MCP

`mcp/log_mcp.py`。ツールの一覧は [MCP ツール](../docs/jobs/gen/mcp.md)（生成）。任意のシェルと restart は足さない。認証は `MCP_TOKEN`（Bearer か OAuth の access token）。

OAuth は `mcp/oauth.py`。client と、code・token の SHA-256 は SQLite `data/mcp/oauth.db`（`MCP_OAUTH_DB` で変えられる）に置く。token は対象（`admin` / `analyst` / `paper`）を持ち、対象は authorize と token の要求の `resource`（RFC 8707）で決まる。`resource` が無いか `/mcp` なら `admin`。`/mcp` に入れるのは `admin` の token と `MCP_TOKEN` だけ。起動時に `.mcp-oauth.json` があれば、その token と client を一度だけ `admin` として移す（`oauth_imports` に印を残すので、二度目からは読まない）。移したあとの `.mcp-oauth.json` は使わない。

### MCP の呼び出し

`/mcp` と `/analyst/mcp` はコンパクトな一覧だけを返す。接続 URL の変更は不要。以前の一覧が残る場合はクライアントで再取得する。旧 URL の `view` は無視する。**従来の `?view=compact` でも管理用トークンなら書き込める**。読み取りだけを許可する接続には分析用の口座と `/analyst/mcp` を使う。

- 読み取りツールごとの引数は read の args の説明に `fx_rates(from, to, pair?=USD/JPY, …)` の形で並べる（`?` は省略可、`[]` は配列、`=` の右は 4 つまでの選択肢か、スキーマの `default` の既定値）。AI は引数の意味や制約が不明なときに `tool_help({"tool":"stock_overview"})` で該当する定義を取得し、`read({"tool":"stock_overview","args":{"code":"7203"}})` で読む。読み取り可能な名前は read の tool の列挙値にある。
- 管理用の書き込みは機能ごとに個別のツールで公開する。AI には先に tool_help で注意事項を確認するよう案内する。ヘルプの取得は実行許可を与えない。read から書き込みはできない。
- read の args と書き込みの引数で必須項目が欠けるか未定義の項目がある場合は、実行せずエラーにその機能の詳細を添える。サーバーは再実行しない。
- 既存スクリプトのため、従来の名前での読み取りも同じ権限で受け付け、従来の結果形式を返す。口座の履歴には実際の機能名と引数が残る。

read は `corpus_search`・`literature_search` の `hits` と `db_schema` の各表の `columns` を、同じキーの行が 3 件以上あり短くなる場合に限り `{"columns":[列名…],"rows":[値の配列…]}` にする。

計測用に `.venv` に `tiktoken` を入れ、`.venv/bin/python -m tools.mcp.measure_tokens` を実行すると、o200k_base で空白を詰めたツール定義の JSON と instructions を数える。クライアント側の変換、必要時のヘルプ取得、分析結果は含まない。

## ペーパートレードの分析用 MCP

`mcp/analyst_mcp.py`（`stock-analyzer-analyst-mcp.service`、127.0.0.1:8011、`https://kabukpi.com/analyst/mcp`）。ログ MCP の `ANALYST_TOOLS` に一括取得用の `bulk_list` と `bulk_get` を加え、`model_compute` は `doc` だけ受ける。入れるのは口座トークン（Bearer の直送り）と、許可画面で口座トークンを入れて発行した `analyst` の OAuth token。`MCP_TOKEN` と `admin`・`paper` の token は 401。呼んだツールは口座ごとに `data/paper_trade/paper_trade.db`（`PAPER_TRADE_DB` で変えられる）の `pt_reads` に残る。

同じサービスが `https://kabukpi.com/analyst/bulk` で一括ファイルを配る（規則は [一括ファイル](../docs/jobs/bulk.md)）。入れるのは `bulk_get` が返した署名つきの URL だけ。Cloudflare Access の公開しない Path に `/analyst` を足さない（curl で取れなくなる）。ファイルは cron が毎日作る。初めてのデプロイのあとと、`app/bulk/datasets.py` の列を変えたデプロイのあとは、次の回を待たずにユーザ `stock` で一度流す（約 4 分。`stock.db` は読むだけ）:

```bash
deploy/cron-run.sh jobs/ops/bulk_files.py
```

口座は stock ユーザで `tools/paper_trade/admin.py` を流して作る。トークンは作ったときに 1 度だけ出し、DB には SHA-256 だけ残る。

```bash
.venv/bin/python tools/paper_trade/admin.py create-account --id claude-1 --name "Claude"   # 初期資金の既定は 1,000 万円
.venv/bin/python tools/paper_trade/admin.py rotate-token --id claude-1   # 前のトークンとその口座の OAuth token を失効
.venv/bin/python tools/paper_trade/admin.py suspend --id claude-1        # resume で戻す
.venv/bin/python tools/paper_trade/admin.py list
```

## ペーパートレードのエージェント用のユーザー

エージェントは 1 体ずつ別の Unix ユーザーで動かす。`deploy/agent_users` に 1 行足してデプロイすると、`provision.sh`（`deploy/agent_users.sh`）がユーザーを作り、`deploy/ssh/agent_users_authorized_keys` の公開鍵を足す。名前は `ptagent` か `ptagent<数字>` だけ。

- すでにある鍵は消さない。一覧から消しても、ユーザーは消えない
- 秘密鍵は Azure VM の `~/.ssh/ptagent_ed25519`。接続名は `stock-vps-<ユーザー名>`

## ペーパートレードの注文用 MCP と夜間精算

`mcp/paper_mcp.py`（`stock-analyzer-paper-mcp.service`、127.0.0.1:8012、`https://kabukpi.com/paper/mcp`）。口座の 7 ツール（発注・取消・照会）を出す。入れるのは口座トークンと、許可画面で口座トークンを入れて発行した `paper` の OAuth token。`MCP_TOKEN` と `admin`・`analyst` の token は 401。`stock.db` は読み取り専用で開き、書くのは `paper_trade.db` だけ。

夜間精算は `jobs/paper_trade/settle.py`。crontab で `intraday_1m.py` のあとに続けて流す。規則は [ペーパートレード](../docs/jobs/paper_trade.md)。`WARNING paper_trade` の行は Slack に出る。

- `pending_data`: 日足に出来高があるのに 1 分足が無いか、信用の新規があるのにその日の規制の一覧（`margin_alerts`）が無い。その口座はその日を何も適用せずに止まり、次の回に同じ日からやり直す。1 分足は直近 7 日まで取り直されるので、それを過ぎても続くなら 1 分足の取得を調べる。規制の一覧は次の夜の回が前の営業日の分も取り直す。それでも無ければ `run_batch.py --backfill-feeds 1` で埋める
- `stale`: 保有か建玉の銘柄の日足が無い。`trade_type=` に、持っている区分（`cash` 現物・`margin_long` 買建・`margin_short` 売建）を全部並べる。上場廃止なら、並んだ区分ごとに `force-liquidate --trade-type <区分>` を流して確定価格で清算する
- `adj_factor`: 分割・併合ではない調整（ライツイシューなど）。保有は直さないので、手で確かめる
- `margin_call`: 信用の維持率が 20% を割った。翌営業日の寄付きで全部の建玉を返済するので、手は要らない。何日も続くなら、出来高が足りないか売買の無い銘柄を持っている
- `lending_fee`: 品貸料の表（`lending_fees`）が無い申込日がある。「次の精算で表があれば積む」の間に取り直せば間に合う（[株価](../docs/jobs/market.md)「品貸料（逆日歩）」）

```bash
.venv/bin/python tools/paper_trade/admin.py report               # 口座ごとの現金・拘束・時価・NAV・対 TOPIX（_tr は配当込み）・グロスとネット（対 NAV）・維持率・追証
.venv/bin/python tools/paper_trade/admin.py report --id claude-1 # その口座の保有と建玉も
.venv/bin/python tools/paper_trade/admin.py settle --date 2026-12-16   # その日まで、まだ精算していない日を精算する
.venv/bin/python tools/paper_trade/admin.py force-liquidate --id claude-1 --code 7203 --price 2500 --note "TOB 価格"
.venv/bin/python tools/paper_trade/admin.py force-liquidate --id claude-1 --code 7203 --trade-type margin_short --price 2500 --note "TOB 価格"   # 売建
```

`config/monthly/issuer_aliases.json` か月次の行名の正規化を変えたら、Actions の **Monthly names** を `plan` で流してログを確かめてから `apply` する。

nginx の `limit_except` が `/monthly` と `/api/v1/tables` の書き込みを断るのは設計どおりなので、Slack には送らない。

Actions の backfill は `cron-run.sh` を通さず、ワークフローのログに出す。VPS のジョブログには混ぜない。

リモート MCP（Grok / Cursor / Claude）は OAuth 前提。許可画面で `MCP_TOKEN` を入れる。

Grok:

1. GitHub secret `MCP_TOKEN` を入れる（未設定ならデプロイが VPS の `.env` に生成する）
2. [grok.com/connectors](https://grok.com/connectors) → New Connector → Custom
3. Server URL: `https://kabukpi.com/mcp`
4. OAuth を聞かれたら:

| 項目 | 値 |
|---|---|
| クライアントID | `stock-analyzer` |
| クライアントシークレット | 空 |
| 認証エンドポイント | `https://kabukpi.com/oauth/authorize` |
| トークンエンドポイント | `https://kabukpi.com/oauth/token` |
| トークン認証方法 | none（PKCEのみ） |

5. ブラウザに許可画面が出るので、`MCP_TOKEN` を入れて「許可する」

Claude.ai（Customize → Connectors → Add custom connector）:

1. Server URL: `https://kabukpi.com/mcp`
2. Advanced の OAuth Client ID / Secret は空（DCR）。手で入れるなら Client ID は `stock-analyzer`、Secret は空
3. Connect → 許可画面で `MCP_TOKEN`

Gemini アプリ（gemini.google.com → MCP サーバーに接続）:

1. MCP サーバーの URL: `https://kabukpi.com/mcp`
2. クライアント ID / シークレットは空（DCR）。聞かれたらクライアント ID は `stock-analyzer`、シークレットは空
3. 許可画面で `MCP_TOKEN`

Gemini の戻り先は `https://oauth-redirect.googleusercontent.com/r/…`。`googleusercontent.com` には利用者の中身も載るので、許すのはこのホストだけ。

ChatGPT（設定 → コネクタ → 作成。開発者モードが要る）:

1. MCP サーバーの URL: `https://kabukpi.com/mcp`、認証は OAuth
2. クライアント ID / シークレットは空（DCR）。聞かれたらクライアント ID は `stock-analyzer`、シークレットは空
3. 許可画面で `MCP_TOKEN`

ChatGPT の戻り先は `https://chatgpt.com/connector_platform_oauth_redirect`。

Codex CLI / IDE 拡張（`~/.codex/config.toml`）:

```toml
[mcp_servers.kabukpi]
url = "https://kabukpi.com/mcp"
```

`codex mcp login kabukpi` でブラウザが開くので、許可画面で `MCP_TOKEN`。戻り先は手元の `http://127.0.0.1[:port]/callback/…` で、ループバックはもとから許している。Web 版の Codex（chatgpt.com/codex）は ChatGPT と同じ `chatgpt.com` に戻る。

「kabukpi のサインインサービスに登録できませんでした」は DCR が `invalid_redirect_uri` のとき。callback が `mcp/oauth.py` の `redirect_ok` の許可リストに無い。Client ID を足しても authorize が同じ redirect を見るので止まる。

MCP 自体が死んだときの退避路は Actions の **Debug VPS**。

## 監視（KAB-333）

`deploy/monitoring/`。中身とテストは `tests/ops/test_monitoring.py`。

- 実行ファイルを上げるときは `binaries.txt` の行を各リリースの checksum の値で差し替える
- 手元から直接見るときは `ssh -L 8428:127.0.0.1:8428` してブラウザで `http://127.0.0.1:8428/vmui/`。AI からはログ MCP の `metrics_query`

## 共有ファイル（data/）と手で流すバッチ

ジョブが書く共有ファイルは VPS の `data/`（接頭辞は `app/share_paths.py`）。書くのは VPS の cron だけ。R2 は使わない（KAB-66）。リポジトリに PDF / ZIP を置かない。cron の時刻と引数は [バッチ一覧](../docs/JOBS.md)、振る舞いは `docs/jobs/` の各ページ。

月次 PDF の初回バックフィルは Actions → **TDnet monthly backfill** → Run workflow、`days=30`。

日足を全部取り直すとき（KAB-188）と、プランの期間より前の調整後株価を直すとき（KAB-193）は、日次バッチ（`run_batch`。時刻は [バッチ一覧](../docs/JOBS.md)）と重ならない時間にユーザ `stock` で一度だけ流す。止めても再実行で続きから。

```bash
deploy/cron-run.sh jobs/market/run_batch.py --refetch-prices
deploy/cron-run.sh jobs/market/run_batch.py --readjust-prices
```

銘柄の区分の区間（`stock_class_intervals`。KAB-873。[規則](../docs/jobs/market.md)「銘柄の区分の区間」）の過去は、デプロイのあと日次バッチと重ならない時間にユーザ `stock` で一度だけ埋める。`--from` の日から今日までの全営業日の銘柄一覧を J-Quants から 1 日 1 回ずつ取り（初回は約 1,220 回で 20〜35 分。429 は待って取り直す）、`/var/tmp/stock_class_master/<日付>.json.gz` に置く。そろったら表を作り直し（1〜2 分、1 つのトランザクション）、市況の指数を作り直す（約 50 秒）。止まったら同じコマンドで、取ってある日を飛ばして続きから取る。壊れたファイルは取り直す。最後の行が `{'market_index_daily': …}` なら済み:

```bash
deploy/cron-run.sh tools/market/stock_class_backfill.py --from 2016-12-26
```

貸借区分の過去（KAB-891）も、デプロイのあとに上のコマンドを 1 回流して埋める。本番は 2016-12-26 から埋めてある（KAB-894）。区間は `--from` からの一覧だけで作り直すので、遅い日を渡すと古い区間が消え、市況の指数の過去の値も変わる。J-Quants で取れるのは 10 年前までなので、その日を過ぎると古い分は取り直せない。作り直す必要が出たら、先に表を写しておく。

信用規制・信用残高・指数・業種別空売り・空売り残高の過去（KAB-891・KAB-893。[規則](../docs/jobs/market.md)「日付ごとに 1 回取るデータ」）は、デプロイのあと一度だけ取る。10 年で約 10,300 回（120 回/分で 1 時間半ほどの見込み）。日次バッチと J-Quants の回数の枠を分け合うので、重ならない時間に流す:

```bash
deploy/cron-run.sh jobs/market/run_batch.py --backfill-feeds 10
```

時価総額の過去分（KAB-952。[規則](../docs/jobs/market.md)「時価総額」）は、デプロイのあと日次バッチと重ならない時間に一度だけ書き換える。一括ファイルを `/var/tmp/valuation_bulk` に取り（約 140 回）、違う行の `market_cap` だけを 1 ファイルずつ書いて、市況の指数と `screen_metrics` を作り直す。止めても同じコマンドで続きから進む。`--write` を付けなければ違う行を数えるだけ:

```bash
deploy/cron-run.sh tools/market/market_cap_backfill.py
deploy/cron-run.sh tools/market/market_cap_backfill.py --write
```

説明資料のページ目次・全文検索索引（`briefing_index`。KAB-730、LLM 不使用）は cron の差分更新に加え、初回の一括取り込みややり直しを手で回せる。

```bash
python jobs/market/briefing_index.py --code 6857 --dry-run
deploy/cron-run.sh jobs/market/briefing_index.py --limit 0
```

IRBANK の API の上限は、アカウントで 1 日 4,000 回（Pro。JST 0 時に戻る）。IRBANK の MCP（IRBANK Connect）も同じ枠を使う。開示一覧（1 ページ 100 件）も PDF も 1 回と数える。毎日の cron `timely_list_irbank`（過去一覧の穴埋め。2,110 回）・`tdnet_pdf_ingest`（190 件）・`timely_pdf_irbank`（過去 PDF。1,500 件）で 3,800 回を使い（時刻は [JOBS.md](../docs/JOBS.md)）、残りの約 200 回を MCP とほかのツールで分ける。`timely_list_irbank` が終わったら crontab から外して `timely_pdf_irbank` の `--limit` を戻す。

2026-11-15 より前の適時開示の一覧のうち `tdnet_disclosures` に `origin=irbank` が無い社は、cron の `timely_list_irbank` が 1 日 1 回 IRBANK から埋める（KAB-1026）。一覧だけを取り、PDF 取得は `timely_pdf_irbank`、corpus 投入は `timely` に任せる。`stopped=limit`・`stopped=min_remaining`・`stopped=daily_limit` で終わり、翌日の回が続きから取る。`left=0` になったら crontab の行を外す。残りの社数を見るとき:

```bash
python jobs/corpus/timely_list_irbank.py --since 2021-08-01 --until 2026-11-20 --dry-run
```

期間内に TDnet 開示が 0 件だった社（`data/timely/irbank_list_empty.json`）は次から飛ばす。取り直すときは `--retry-empty` を付ける。

`timely_irbank`（TDnet が消した過去の適時開示を IRBANK の API から `corpus.db` へ。PDF は `data/timely` に残す。KAB-749）も cron に入れず手で回す。`.env` に `IRBANK_API_KEY` が要る。銘柄ごとの一覧の TDnet の行はすべて `stock.db` の `tdnet_disclosures` に入れ（KAB-842）、本文が stock.db にも `data/timely` にも無い開示だけ PDF を取る。1 日の上限で `stopped=daily_limit` になったら、翌日に最後の行の `last=` を `--from` に渡して続ける。`--until-code` はその銘柄の手前で止める。入れ済みの開示は取らない:

```bash
python tools/corpus/timely_irbank.py --code 9828 --since 2021-08-01 --dry-run
deploy/cron-run.sh tools/corpus/timely_irbank.py --all --since 2021-08-01
deploy/cron-run.sh tools/corpus/timely_irbank.py --all --since 2021-08-01 --until-code 70440
```

適時開示の PDF を種類で選ばずに `data/timely` へ残す過去分（KAB-895。[規則](../docs/jobs/corpus.md)「種類で選ばずに PDF を残す」）は、cron の `timely_pdf_irbank` が 1 日 1 回 IRBANK から取る（KAB-935）。`stopped=limit` か `stopped=daily_limit` で終わり、翌日の回が続きから取る。`left=0` になったら crontab の行を外す。残りの件数を見るとき:

```bash
python jobs/corpus/timely_pdf_irbank.py --since 2021-08-01 --dry-run
```

取れなかった開示（`data/timely/irbank_misses.json`）は次から飛ばす。取り直すときは `--retry-misses` を付ける。

`logmi_backfill`（ログミーファイナンスの説明会の書き起こしの過去分を `stock.db` の `transcripts` と `corpus.db` へ。原本は `data/logmi` に残す。KAB-846。[`docs/jobs/transcripts.md`](../docs/jobs/transcripts.md)）も cron に入れず手で回す。`.env` に `LOGMI_EMAIL` と `LOGMI_PASSWORD` が要る。タグごとに検索の 1 ページ目から 2020-01-01 まで遡り、台帳にある記事は取らない。請求は 2 秒間隔で、検索 1 ページ（30 件）に約 1 分かかる。止まったら同じコマンドで続きから進む（`--page` で読み始めるページを飛ばせる）。`corpus.db.lock` を持つので、流している間は cron の `jobs/corpus/logmi.py` と `timely` などは飛ぶ。最後の行の `truncated=` が 1 以上ならログインが効いていない:

```bash
deploy/cron-run.sh tools/logmi/backfill.py --tag 決算説明会 --pages 1
deploy/cron-run.sh tools/logmi/backfill.py
python tools/logmi/backfill.py --from-raw
```

会社の IR ページの説明資料（KAB-413）を 1 社だけ試すとき、初回の一括（KAB-429。空きが足りず `stopped=disk_low` で止まったら、空きを作ってから同じコマンドで続きから。`BACKUP_OFFSITE_MOVE=1` なら翌日の `briefing_offsite` が空ける）:

```bash
deploy/cron-run.sh jobs/market/homepage_briefing.py --only 6728 --dry-run
deploy/cron-run.sh jobs/market/homepage_briefing.py --only 6728 --limit 2
deploy/cron-run.sh jobs/market/homepage_briefing.py --years 5 --dry-run
deploy/cron-run.sh jobs/market/homepage_briefing.py --years 5
```

短信の表紙（KAB-416）は初回だけ長めに入れる。どの会社も 1 四半期に 1 回は短信を出すので、`--days 100` で各社の最新の短信が入る。説明資料を OneDrive へ移す分（KAB-345）を手で試すときは `briefing_offsite`。動く条件は [SQLite バックアップ](../docs/DESIGN_backup.md)「共有ファイルの退避」。

```bash
deploy/cron-run.sh jobs/market/tanshin_covers.py --days 100 --dry-run
deploy/cron-run.sh jobs/market/tanshin_covers.py --days 100
deploy/cron-run.sh jobs/market/briefing_offsite.py --dry-run
deploy/cron-run.sh jobs/market/briefing_offsite.py --limit 20
```

### デプロイ後に一度だけ

ユーザ `stock` で。パッケージ一覧（`jobs/ops/vps_packages_r2.py`）と SQLite のバックアップ（[`docs/DESIGN_backup.md`](../docs/DESIGN_backup.md)）を確かめる。

```bash
cd /home/stock/stock-analyzer && deploy/cron-run.sh jobs/ops/vps_packages_r2.py
rclone listremotes
rclone lsd onedrive:stock-analyzer-backups || true
cd /home/stock/stock-analyzer && deploy/cron-run.sh jobs/ops/backup_db.py
ls -lh /home/stock/backups/daily /home/stock/backups/weekly
rclone ls onedrive:stock-analyzer-backups/daily
rclone ls onedrive:stock-analyzer-backups/weekly
tail -n 50 /var/log/app/backup_db.log
```

ログに `stage=disk`、`stage=copy done`、`stage=quick_check done ok`、`stage=gzip done`、`offsite ok daily`、`removed local daily=1 ... offsite=ok`、`backup_db done` があること。今回の `stock-YYYY-MM-DD.db.gz` は VPS に無く、OneDrive にあること。実行中の空きは `df -h /` と `du -sh /home/stock/backups/.tmp` で見る。`.blk` の `ls` は穴の分だけ大きく見える。

### J-Quants の期の日付が 1 年前の開示を直す（KAB-454）

取込は `config/market/statement_period_fixes.json` の開示だけ期の日付を直す（`docs/jobs/market.md`「日次バッチ」）。一覧を足したとき・初めて入れたときは、既存の `statements` の行を手で直す（`--write` の前に引数なしで出力を確かめる）。

日次の回の `WARNING jquants statements period-candidate`（#alerts-batch）は候補。短信の原本の期の印字（1 ページ目の「2026年9月期 第2四半期決算短信」など）で確かめ、期が 1 年前なら一覧に足す（開示番号・J-Quants が返す `CurPerEn`・根拠）。1 年でなくずれていれば `months` を書く（KAB-579）。1 年後の出し直し（訂正）なら何もしない。`period-fix-mismatch` は J-Quants が直した印なので、その開示を一覧から外す。

```bash
cd /home/stock/stock-analyzer
deploy/cron-run.sh jobs/ops/backup_db.py
.venv/bin/python tools/market/fix_statement_periods.py               # 変わる行を出すだけ。最後の行の changed= が書く件数
.venv/bin/python tools/market/fix_statement_periods.py --write       # 書く。2 回目は changed=0
.venv/bin/python tools/tdnet_pdf/financials.py --reparse --code 2121 # 期が変わった銘柄の短信 PDF を読み直す（--code は繰り返し可）
.venv/bin/python tools/market/fix_statement_periods.py --candidates  # DB 全体の候補（書かない。一覧の開示は出ない）
```

短信 PDF の指紋は `statements` の日付を含まないので、読み直しには `--reparse` が要る。

### 短信の総資産・現金・キャッシュフローの誤りを直す（KAB-987）

取込は `config/market/statement_raw_fixes.json` の開示だけ、`recorded` と一致した `raw_json` の項目を直す（`docs/jobs/market.md`「総資産・現金・キャッシュフローの誤りの補正」）。一覧を足したとき・初めて入れたときは、既存の行を手で直す。本番の `statements` を書き換えるので、マージ後に持ち主の OK を取ってから `--write` する。

日次の回の `WARNING jquants statements raw-candidate`（#alerts-batch）は候補。短信の原本で確かめ、一覧に足す（開示番号・項目・いまの値・正しい値・根拠）。`raw-fix-mismatch` は J-Quants が値を変えた印なので、原本を見て一覧を直すか外す。

`TA`・`CashEq`・`CFO` に専用の列は無い。書くのは `raw_json` だけで、指標の作り直しは要らない。

```bash
cd /home/stock/stock-analyzer
deploy/cron-run.sh jobs/ops/backup_db.py
.venv/bin/python tools/market/fix_statement_raw.py               # 変わる行を出すだけ。最後の行の changed= が書く件数
.venv/bin/python tools/market/fix_statement_raw.py --write       # recorded と一致した行だけ書く。2 回目は changed=0
.venv/bin/python tools/market/fix_statement_raw.py --candidates  # DB 全体の候補（書かない）
```

書いたあとの確認:

```sql
SELECT disclosure_no, json_extract(raw_json,'$.TA') AS TA,
       json_extract(raw_json,'$.CashEq') AS CashEq, json_extract(raw_json,'$.CFO') AS CFO,
       json_extract(raw_json,'$.CFI') AS CFI, json_extract(raw_json,'$.CFF') AS CFF
FROM statements
WHERE disclosure_no IN (
  '20190412403954','20180313488806','20210513414873','20210520424074',
  '20220511538872','20200213463392','20260911534864'
);
```

### 短信 PDF の行に XBRL の要素を付ける（`xbrl_pdf_matches`）

cron には入れない。短信 PDF の読み直しのたび・`app/xbrl/three_statements.py` の突き合わせを直したとき・四半期ごとに有報が出そろったあとに流す。短信 PDF の全件読み直し（`tools/tdnet_pdf/financials.py`）と同時には流さない。設計は `docs/jobs/xbrl.md`「出どころをまたいで要素名で引く」。

```bash
cd /home/stock/stock-analyzer
.venv/bin/python tools/tdnet_pdf/matches.py --code 9880               # 1 銘柄で試す
.venv/bin/python tools/tdnet_pdf/matches.py --batch 200               # 全銘柄。止めて流し直してよい
.venv/bin/python tools/tdnet_pdf/matches.py --unmatched 50            # 付かなかった行名の多い順（書き込まない）
```

### XBRL の表示リンクを過去の書類に埋める（`xbrl_presentation_roles`）

過去分を手で流す。cron には入れない。止めて流し直してよい。短信 XBRL と手元の EDINET の ZIP を先に流し、残りの EDINET（OneDrive・EDINET から取る分）は `--limit` で区切る。設計は `docs/jobs/xbrl.md`「過去の書類の表示リンクを埋める」。

```bash
cd /home/stock/stock-analyzer
.venv/bin/python jobs/xbrl/xbrl_presentation.py --dry-run                                  # 残りの件数だけ
.venv/bin/python jobs/xbrl/xbrl_presentation.py --source tdnet --batch 500                 # 短信 XBRL（共有データの ZIP）
.venv/bin/python jobs/xbrl/xbrl_presentation.py --source edinet --local-only --batch 500   # 手元の data/edinet にある分だけ
.venv/bin/python jobs/xbrl/xbrl_presentation.py --archived-only --limit 50 --batch 10       # 退避済み（OneDrive）の読み出しを 50 件で測る
.venv/bin/python jobs/xbrl/xbrl_presentation.py --archived-only --offsite-chunk 2000 --batch 500  # 退避済みを 2,000 件ずつまとめて写して読む
.venv/bin/python jobs/xbrl/xbrl_presentation.py --source edinet --limit 3000 --batch 200 --sleep 1  # 残り（EDINET から取る分）
.venv/bin/python jobs/xbrl/xbrl_presentation.py --code 7203 --code 6758                    # 銘柄を絞る（繰り返し可）
```

深さと見出しの表示名を保存する前に埋めた書類は `--redo-flat` で読み直す。ZIP が無い・読めない書類は印を残すので、`remaining` は 0 にならないことがある。

```bash
.venv/bin/python jobs/xbrl/xbrl_presentation.py --redo-flat --dry-run                                 # 読み直す件数だけ
.venv/bin/python jobs/xbrl/xbrl_presentation.py --redo-flat --source tdnet --batch 500                # 短信 XBRL
.venv/bin/python jobs/xbrl/xbrl_presentation.py --redo-flat --source edinet --local-only --batch 500  # 手元の EDINET の ZIP
.venv/bin/python jobs/xbrl/xbrl_presentation.py --redo-flat --archived-only --offsite-chunk 2000 --batch 500  # 退避済み
```

### TDnet 月次 PDF の未投入

前回と同じ書式の PDF は cron（`tdnet_monthly_pdf_sidecar` → `tdnet_monthly_pdf_ingest`。`docs/jobs/monthly.md`）が入れる。入らなかった銘柄はサイドカーのログに `manual <code> <pdf>: <理由>` が出るので、MCP `monthly_ingest` で入れる。PDF と `monthly_values` の差は VPS 上のスクリプトで見る（読み取りだけ。MCP にも cron にも載せない）。本文を開かず、開示日の前の暦月を出ているはずの月とみなすので、ingest の暦年と完全には一致しない。

```bash
cd /home/stock/stock-analyzer
.venv/bin/python tools/monthly/tdnet_monthly_pending.py --only-stale
.venv/bin/python tools/monthly/tdnet_monthly_pending.py --code 9279 --json
.venv/bin/python -u jobs/monthly/tdnet_monthly_pdf_sidecar.py --dry-run
.venv/bin/python -u jobs/monthly/tdnet_monthly_pdf_sidecar.py --only 428A
.venv/bin/python -u jobs/monthly/tdnet_monthly_pdf_ingest.py --ledger /var/log/app/pdf_ingest_ledger.json --dry-run
.venv/bin/python -u jobs/monthly/tdnet_monthly_pdf_ingest.py --ledger /var/log/app/pdf_ingest_ledger.json
```

409（`UNIT_CONFLICT` など）で止まったら、ログの existing / incoming を確かめてから `--force --only <code>`。自動で入ったものを直すときは MCP の `monthly_put_values`（暦年）。

### IR 月次 HTML の強制再取得・再投入（--force）

パーサーを直したあと、HTML を書き直し、sidecar を今のパーサーで作り直してから入れ直す。cron のコマンドは変えない。fetch、その次に ingest の順。どちらも `--force` には `--only` が要る。`--months` の意味は `--help`。ユーザ `stock` で:

```bash
cd /home/stock/stock-analyzer && .venv/bin/python -u jobs/monthly/ir_monthly_html_r2.py --force --only 3082
cd /home/stock/stock-analyzer && .venv/bin/python -u jobs/monthly/ir_monthly_html_ingest.py --ledger /var/log/app/html_ingest_ledger.json --force --only 3082 --months 2026-07,2026-08
```

### クラウドのエージェントから VPS を触る

経路は次の 3 つ。任意シェルは MCP に足さない。

| やりたいこと | 経路 |
|---|---|
| ログ・DB 件数・`data/` の読み取り・月次 ingest / 訂正 | `stock-analyzer` MCP（`https://kabukpi.com/mcp`）。ベンダーごとにコネクタ / MCP 設定で足す |
| `--reparse` や `ir_monthly_html_ingest.py` などシェル | Secrets / 環境変数の `VPS_SSH_KEY` → `ssh stock-vps`。無ければ人がローカル PC から SSH |
| 画面の確認に本番のデータを読む | `VPS_RO_KEY`（または `VPS_SSH_KEY`）→ `./run.sh prod` / `./run.sh serve-prod`（「本番の読み取り」） |

`VPS_SSH_KEY` は GitHub Actions と同じデプロイ秘密鍵でよい。チャットに貼らない。

1. エージェントの Secrets / 環境変数に `VPS_SSH_KEY` を登録する（Cursor は Dashboard → Cloud Agents → Secrets のリポジトリ scope。Claude Code on the web は環境設定の環境変数。他のベンダーも同じ名前で渡す）
2. 新しいエージェントを起動する（既存 VM / コンテナには入らない）。`bash .cursor/install.sh` が `.cursor/setup-vps-ssh.sh` を呼ぶ。install を回さないときは `bash .cursor/setup-vps-ssh.sh` だけでよい
3. エージェントから:

```bash
ssh stock-vps 'cd /home/stock/stock-analyzer && .venv/bin/python -u jobs/monthly/ir_monthly_html_r2.py --reparse'
ssh stock-vps 'cd /home/stock/stock-analyzer && .venv/bin/python -u jobs/monthly/ir_monthly_html_ingest.py --ledger /var/log/app/html_ingest_ledger.json'
```

接続確認: `ssh stock-vps 'echo ok $(hostname)'`。失敗したら公開鍵が `stock` の `authorized_keys` にあるか、Actions の **Debug VPS** を見る。
