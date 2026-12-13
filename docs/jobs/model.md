# 保存の規則: 財務モデル

AI が MCP で書く、銘柄ごとの財務モデル（KAB-802）の保存の規則。文書の形・数式・issue の code は AI 向けの手引き `app/fin_model/guide.md`（MCP の `model_guide` が返す本文）が正本で、ここには写さない。ツールの引数は [MCP のツール](gen/mcp.md)、表の列は [テーブル](../SCHEMA.md) の `fin_models`、画面は [銘柄](../screen/stock.md) の「モデル」。

## 流れ

```
AI ──MCP model_put / model_patch──▶ MCP プロセス ──loopback HTTP──▶ FastAPI（app/api/model.py）──▶ fin_models
                                                                       │
                                     app/fin_model（I/O なしの純粋な計算）◀┘  parse → 検証 → plan → 計算
画面 ◀── GET /api/stock/{code}/model { doc, plan, values, issues }
```

## 保存

- `fin_models` は追記だけ。行を書き換えない・消さない。銘柄ごとに `revision` を 1 から増やす。版の採番は書き込みのトランザクションの中で行い、`(code, revision)` の一意制約で守る
- `author_ai` は保存リクエストごとに申告した AI 名をその版に記録する。文書・ハッシュから独立して保持し、未指定の版では NULL とする。部分更新でも前の版から引き継がない。作成 AI だけの変更では保存版を増やさない。既存 DB は通常の `migrate` で列を追加する
- 最新の版と `doc_hash`（`doc_json` の SHA-256）が同じ文書は、行を足さずにその版を返す（`unchanged: true`）。同じ保存を繰り返しても結果は同じ
- 保存するのは検証を通った文書だけ。構造の error が無く、上書きなしの計算と、すべてのシナリオの計算に error が無いこと（`check_model(...).saveable`）。落ちたら保存せず、`422 MODEL_INVALID` の `error.issues` に issue を全部返す。warning は保存を止めず、保存できた返事の `issues` に入れて AI に見せる
- API が足す検証は 2 つ。`meta.code`（4 字は末尾に 0 を足す）がパスの銘柄と同じであること、文書が 1,000,000 バイト以下であること（nginx が `/mcp` の本文を `client_max_body_size` までしか通さないので、保存できた文書はいつでも `model_put` で送り直せる）。どちらも `SCHEMA` の issue
- 保存するのは正規化した文書（エンジンが読んだ後の形）だけ。`plan` と計算結果は保存せず、読むたびに文書から作る。エンジンを直せば全モデルに効く
- 銘柄マスタ（`stocks`）に無い銘柄も保存できる。上場前や外部の銘柄のモデルを作れるようにするため。一覧の `name` は `stocks.name`、無ければ文書の `meta.companyName`
- `PATCH` は最新の版に `delete_rows` → `rows` → `set` の順に当ててから、丸ごと検証する。`revision` を渡すと、最新と違うとき `409 VERSION_MISMATCH`（`error.revision` が最新）。渡さなくても、読んでから書くまでに別の保存が入れば同じ 409 になる
- `dry_run: true` は検証と計算だけで、書かない

## 書ける経路

- `PUT` と `PATCH` は同じホストの MCP プロセスからだけ受ける。プロキシを通った要求（`X-Forwarded-For` か `X-Real-IP` がある）は `403 FORBIDDEN`。月次の書き込みと同じ `forbid_proxied_write`
- MCP プロセスは DB に書かない。書き込みは loopback の HTTP で FastAPI に送る。`model_compute` は `code` なら API で文書を取り、`doc` なら渡された文書を使い、MCP プロセスの中で `app.fin_model` を呼んで計算する（計算用の API は無い。`doc` のときも直近 BS の日付だけは本表 API で読む）
- 直近 BS の日付は文書に頼らずサーバーが調べ、事実（`Facts`）としてエンジンに渡す。`meta.asOfDate` の 23:59:59 までに読める BS の一番新しい期末日（本表 API と同じ `statement_runs` の読み出しで、連結が無ければ個別）。保存・`dry_run`・読み出し・`model_compute` のどれも同じ日付を使うので、同じ文書なら同じ警告が出る
- `model_snapshot` は既存の本表 API から `as_of` までに読める同じ連結区分の直近 BS だけを読む。モデルを保存・再計算するときに外部の値を再取得しない。評価に使った残高・出典・日付と株価・株式数は文書の版に固定する
- 財務モデルの 7 本のツールは、inputSchema に無い引数を受けると何もせずにエラーを返す。打ち間違えた引数が黙って無視され、別の結果に見えるのを防ぐ。ほかのツールは今までどおり知らない引数を無視する（`monthly_set_publication` が schema に無い引数を読むなど、全ツールに広げると振る舞いが変わる）

## 読み出しの速さ

`GET /api/stock/{code}/model` は毎回、保存した文書から `check_model` で plan と値と issue を作る。結果は文書の文字列と直近 BS の日付の組ごとに 8 件まで覚える（`_check_stored`）。直近 BS の日付は毎回調べ、新しい BS が出れば別の組になるので、覚えた結果が古くなることは無い。`ResponseCache` は DB のどこかが書かれるたびに捨てるので使わない。

| 文書 | 覚えていないとき | 覚えているとき |
|---|---|---|
| 見本（41 行 × 5 期、シナリオ 3） | 14ms | 9〜13ms |
| 上限（1000 行 × 40 期、シナリオ 3） | 822〜850ms | 180〜209ms |

2026-12-12、Azure VM、TestClient で測った。上限の文書の `PUT` は 680ms。覚えた結果は uvicorn のワーカーごとなので、各ワーカーの最初の 1 回だけ遅い。

直近 BS の日付は覚えずに毎回調べ、上の時間に足される。開示の多いアドバンテスト（68570）で 175〜220ms、Heartseed（219A0）で 25ms（2026-12-13、Azure VM、本番の切り出しで `statement_runs` を測った）。

## 対象外

Excel 出力、共有 URL、複数銘柄の比較、四半期の軸、実績値と kabukpi の値の突き合わせ、モデルの削除。
