# 本番 SQLite バックアップ

本番の `stock.db` を止めずに OneDrive へ世代保管する `jobs/ops/backup_db.py`（同じ実行で `paper_trade.db`・`oauth.db`・`literature.db` も `<名前>-YYYY-MM-DD.db.gz` で同じ置き場に保管し、世代は名前ごとに数える。無いファイルは飛ばす）と、`data/` を退避する `jobs/ops/backup_data.py` の設計の理由と運用手順。起動時刻は [バッチ一覧](JOBS.md)、デプロイ後の確認は [`deploy/README.md`](../deploy/README.md)。

## 設計方針

WAL モード稼働中の SQLite ファイルを `cp` で複製すると壊れるため、SQLite backup API で整合スナップショットを作る。標準ライブラリの `sqlite3` は VFS を差し替えられないため、読み取り元と書き出し先の両方に APSW を使う。

コピーの間は元 DB の読み取りトランザクションを張ったままにする。別プロセスの commit でページ 1 からやり直さずに済み、その間の書き込みは WAL 側へ進む。

OneDrive の OAuth トークンは環境変数やリポジトリには置かず、ユーザー `stock` の `~/.config/rclone/rclone.conf` に保持する。

## 復元手順

稼働中のまま `stock.db` を上書きしてはならない。必ず `stock.db` を開くアプリと 3 つの MCP（`deploy/update.sh` が再起動するもの）を止めて既存の WAL・SHM を外し、`PRAGMA quick_check` が `ok` を返したことを確認してから再起動する。中間 `.gz` をローカルに置かずストリーム展開するため、事前に `df -h /` で展開後の DB が収まる空き容量があることを確認する。

1. サービスを停止し、既存の DB と WAL・SHM ファイルを退避する。
   ```bash
   sudo systemctl stop stock-analyzer stock-analyzer-mcp stock-analyzer-analyst-mcp stock-analyzer-paper-mcp
   cd /home/stock/stock-analyzer
   mv -n stock.db stock.db.bak-$(date +%F)
   mv -n stock.db-wal stock.db-wal.bak-$(date +%F) 2>/dev/null || true
   mv -n stock.db-shm stock.db-shm.bak-$(date +%F) 2>/dev/null || true
   ```
2. OneDrive（送信失敗でローカルに残っている日なら `/home/stock/backups/daily/`）から展開して権限を整え、整合性を検査する。
   ```bash
   rclone cat onedrive:stock-analyzer-backups/daily/stock-YYYY-MM-DD.db.gz | gzip -dc > stock.db
   # ローカルに残っている世代を使う場合:
   # gzip -dc /home/stock/backups/daily/stock-YYYY-MM-DD.db.gz > stock.db
   chown stock:stock stock.db
   chmod 644 stock.db
   sqlite3 stock.db "PRAGMA quick_check;"
   ```
3. 出力が `ok` であることを確認してからサービスを起動する（`ok` 以外なら展開した `stock.db` を外し、`stock.db.bak-*` を戻す）。
   ```bash
   sudo systemctl start stock-analyzer stock-analyzer-mcp stock-analyzer-analyst-mcp stock-analyzer-paper-mcp
   ```

## 既にある VPS ローカル世代の整理

`backup_db.py` が削除するのはその実行で生成した `<名前>-YYYY-MM-DD.db.gz`（`stock`・`paper_trade`・`oauth`・`literature`）だけであり、過去の失敗や設定変更前に `/home/stock/backups/` へ残った古いファイルは自動では消さない。ディスクを空ける際は本番削除の承認を取ったうえで、ユーザー `stock` で OneDrive との一致を確認してから削除する。

1. ローカルに残っている世代ファイルを確認する（`notes.txt` など命名規則外のファイルは対象外）。
   ```bash
   find /home/stock/backups/daily /home/stock/backups/weekly \
     -maxdepth 1 -type f -name '*.db.gz' -printf '%s %p\n' | sort
   ```
2. 各ファイルが OneDrive 側と一致するか `rclone check` で照合する（ハッシュ非対応で失敗する場合は `rclone lsjson` の `Size` と `stat -c %s` の一致を確認し、不一致またはリモート未存在のものは `KEEP` とする）。
   ```bash
   REMOTE=onedrive:stock-analyzer-backups
   for kind in daily weekly; do
     for path in /home/stock/backups/$kind/*.db.gz; do
       [ -f "$path" ] || continue
       name=$(basename "$path")
       if rclone check "$(dirname "$path")" "$REMOTE/$kind" --one-way --include "/$name"; then
         echo "confirmed $kind/$name"
       else
         echo "KEEP $kind/$name"
       fi
     done
   done
   ```
3. 出力を目視し、`confirmed` になったパスだけを手動で `rm` する（`KEEP` は消さない）。

## 共有ファイルの退避（`backup_data.py`）

R2 バケット `share` には送らない。取り直せない原本だけを OneDrive へ送る（対象と送り方は `backup_data.py` の `KINDS`）。手元へ戻すときは `rclone copy onedrive:stock-analyzer-backups/data/xbrl data/xbrl`。

既定は手元を消さないコピー。原本は取り直せないので、ディスクに余裕があるうちは手元と OneDrive の両方に置く。ディスクが埋まってきたら `BACKUP_OFFSITE_MOVE=1` で移動に戻す（KAB-717）。

| 設定 | `data/xbrl`・`data/monthly`・`data/company_excel` | `data/edinet` | `data/briefing` | `data/timely` | `data/logmi` | `data/literature` |
|---|---|---|---|---|---|---|
| 既定（`0`） | copy のあと `check` | `*.zip` を copy | `*.pdf` を copy | `*.pdf` を copy | `*.html.gz` を copy | `*.pdf` を copy |
| `BACKUP_OFFSITE_MOVE=1` | 同じ | `*.zip` を move（手元から消す） | 送らない。`briefing_offsite` が 1 年より前の PDF を移す | `*.pdf` を copy（手元に残す。`corpus.db` を作り直す元） | `*.html.gz` を copy（手元に残す。`corpus.db` を作り直す元） | `*.pdf` を copy（手元に残す。画面が読む） |

`data/edinet`・`data/briefing`・`data/timely`・`data/logmi` は数万〜数十万ファイルあるので、`rclone check` を cron の回で流さない（`data/literature` も同じ扱い）。OneDrive と手元に共通のハッシュがあると `check` は手元の全ファイルを読み直すため。送るファイルの一致は `copy`・`move` 自身が送ったあとにハッシュで確かめる。書きかけを送らないよう 10 分より古いファイルだけ送り、1 回 50 分で区切る（残りは次の回。打ち切りは失敗にしないが、移動のときに 1 件も移せないまま打ち切ったら失敗にする）。

`rclone` の癖:

- ルートの一覧に失敗すると、ファイルを比べないまま `0 differences found` と出して終了コード 1 になる。この表示だけでは成功にしない
- `rclone check` は `--retries` を見ない
- OneDrive の HTTP 400 `invalidRequest`（Invalid paging token と drive id malformed）は `--low-level-retries` の対象外なので、そのフラグを足すだけではこの失敗は消えない
