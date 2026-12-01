---
name: prod-run
description: "ブランチに置いた検証スクリプトを、本番の VPS で読み取り専用の囲いの中で流して出力を受け取る（./run.sh prod-run）。本番の全銘柄で集計・新旧のロジックの比較・件数の確認をしたいとき、MCP の db_query では時間切れや大きすぎで回らないときに使う。"
---

# prod-run

push 済みのコミットのスクリプトを、本番の `stock.db` と `data/` に対して流す。出力は標準出力でそのまま返る。仕組みと鍵は `deploy/README.md`「本番の読み取り」。

1 銘柄の確認や軽い集計は MCP（`db_query` など）で足りる。全銘柄を回す・ブランチのコードを本番のデータで動かす、のときにこれを使う。

## 流す

```sh
git push -u origin <ブランチ>
./run.sh prod-run tools/<機能>/check_x.py > /tmp/check_x.out
```

- 流れるのは HEAD のコミット。別のコミットは `--rev <コミット>`。push していないコミットは断られる
- 本番はコミットまるごとを展開して動かすので、`app/` も `tools/` もそのコミットのもの。本番の main のコードは混ざらない
- 長いもの（全銘柄で 30〜40 分）はバックグラウンドで流し、出力はファイルに受ける。同時に何本でも流せる。2 時間で打ち切られる
- 終了コードはスクリプトのもの。systemd が止めたときは標準エラーに `prod_ro_run: stopped by systemd: <理由>` が出る
- `.venv` が無い worktree では `python -m tools.prodslice.run <スクリプト>`（どの python でもよい。標準ライブラリだけで動く）

## スクリプトの書き方

- 引数は渡せない。銘柄・期間などはスクリプトの中に書く
- DB は環境変数で受ける。`PROD_RO_DB` がパス、`DATABASE_URL` が読み取り専用の URL。`from app.db import engine` はそのまま読み取り専用で開く。自分で開くなら `sqlite3.connect(f"file:{os.environ['PROD_RO_DB']}?mode=ro", uri=True)`
- 共有データは `Path(os.environ["PROD_RO_DB"]).parent / "data"`。cwd は展開したコードの直下（`/tmp/src`）で、そこの `data/` にはリポジトリのゴールデンデータしか無い
- 結果は標準出力に書く。ファイルに書けるのは囲いの中だけの `/tmp` で、終わると消える
- ネットワークは無い。J-Quants・EDINET・本番の API（`127.0.0.1:8000`）は呼べない
- 書き込みはできない。`stock.db` も `data/` も読み取り専用。マイグレーションや `create_all` を呼ぶコードは落ちる
- メモリの上限は無いが、VPS のメモリが尽きるとこのスクリプトが止められる。全件を dict に載せる突き合わせは避け、1 件ずつ読んで書く（KAB-548）

## 流したあと

- 返ってきた数字は、ほかの数字（MCP の `db_stats` など）と合うか確かめてから使う
- 検証だけのスクリプトは、マージしない使い捨てのブランチ（`chore/<ID>-check` など）に置き、終わったらブランチを消す

## うまくいかないとき

| 出るもの | 原因 |
|---|---|
| `本番につなぐ ssh の設定が無い` | 読み取り用の鍵が無い。`deploy/README.md`「本番の読み取り」の「鍵の置き方」 |
| `prod_ro: cannot fetch commit` | そのコミットが GitHub に無い。push する |
| `unable to open database file` | 本番のアプリが再起動中で `stock.db-shm` が無い。少し待って流し直す |
| `PermissionError`・`Read-only file system` | 囲いの外を読もうとした・書こうとした。上の「スクリプトの書き方」 |
