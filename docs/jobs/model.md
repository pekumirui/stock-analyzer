# 保存の規則: 財務モデル

AI が MCP で書く、銘柄ごとの財務モデル（KAB-819、`schemaVersion: "2.0"`）の保存の規則。文書の形・数式・issue の code は AI 向けの手引き `app/fin_model/guide.md`（MCP の `model_guide` が返す本文）が正本で、ここには写さない。ツールの引数は [MCP のツール](gen/mcp.md)、表の列は [テーブル](../SCHEMA.md) の `fin_models`、画面は [銘柄](../screen/stock.md) の「モデル」。

## 流れ

```
AI ──MCP model_put / model_patch──▶ MCP プロセス ──loopback HTTP──▶ FastAPI（app/api/model.py）──▶ fin_models
                                                                       │
                                     app/fin_model（I/O なしの純粋な計算）◀┘  market・actuals を DB から取得 → parse → 検証 → plan → 計算
画面 ◀── GET /api/stock/{code}/model { doc, plan, market, actuals, computed, issues }
```

## 保存

- `fin_models` は追記だけ。行を書き換えない・消さない。銘柄 × モデル系列（`model_key`）ごとに `revision` を 1 から増やす。版の採番は書き込みのトランザクションの中で行い、`(code, model_key, revision)` の一意制約で守る
- `model_put` と `model_patch` では毎回、今回の作成 AI を `author_ai` の候補から選ぶ。MCP の選択肢と API の検証は `app/fin_model/authors.py` の `AUTHOR_AI_CHOICES` を共用する。候補の追加もここで行う。`Gemini Neon` と `Gemini Carbon` は番号を付けず、選択名だけで保存する。他は `author_version` に半角数字とピリオドで番号を書き、選択名と半角空白でつなぐ（例 `Claude Opus 5.5`）。どちらも `author_ai` と `model_key` に同じ名前を保存する。社名を付けず、`5.1` と `5.10` は区別する。AI や必要な番号が不明か候補にない場合は `model_compute` に `doc` を渡して保存せずに試算する
- `ai_vendor` はブランド（GPT、Claude、Gemini、Grok）、`ai_model` はブランド内の名称（Grok は NULL）、`ai_version` は番号の文字列。新しい版ではこの3項目から系列名を作る。旧データのうち KAB-832 で指定された7版だけは照合値が一致するときに限り移行し、1版を削除して残りを各系列の初版にする。移行分の `GPT Astra` は番号を補わず参照用に残す
- 旧 `default` や候補から外れた系列も `model_key` を指定して参照できる。過去の作成 AI は書き換えない。旧系列を元に新しい予想を保存するときは、文書を取得して今回の AI の系列に `model_put` する
- 最新の版と `doc_hash`（`doc_json` の SHA-256）が同じ文書は、行を足さずにその版を返す（`unchanged: true`）。同じ保存を繰り返しても結果は同じ
- 保存するのは検証を通った `schemaVersion: "2.0"` の文書だけ。構造の error が無く、上書きなしの計算と、すべてのシナリオの計算に error が無いこと（`check_model(..., market=, actuals=).saveable`）。落ちたら保存せず、`422 MODEL_INVALID` の `error.issues` に issue を全部返す。warning（`RULER_FORMULA`・`FORECAST_JUMP` など）は保存を止めず、保存できた返事の `issues` に入れて AI に見せる
- API が足す検証は 2 つ。`meta.code`（4 字は末尾に 0 を足す）がパスの銘柄と同じであること、文書が 1,000,000 バイト以下であること（nginx が `/mcp` の本文を `client_max_body_size` までしか通さないので、保存できた文書はいつでも `model_put` で送り直せる）。どちらも `SCHEMA` の issue
- 保存するのは正規化した文書（エンジンが読んだ後の形）だけ。`plan`・`market`・`actuals`・`computed` は保存せず、読むたびに DB と文書から作る。株価の動きや保存後に発表された新しい四半期決算（`postSaveQuarters`）、エンジンの修正がそのまま全モデルに効く
- 銘柄マスタ（`stocks`）に無い銘柄も保存できる。DB に株価や決算が無いときは `market`・`actuals` を `null` にしてエンジンの既定値で計算する。一覧の `name` は `stocks.name`、無ければ文書の `meta.companyName`
- `PATCH` は最新の版に `delete_rows` → `rows` → `set` の順に当ててから、丸ごと検証する。`revision` を渡すと、最新と違うとき `409 VERSION_MISMATCH`（`error.revision` が最新）。渡さなくても、読んでから書くまでに別の保存が入れば同じ 409 になる
- `dry_run: true` は検証と計算だけで、書かない

## 実績の区分

- `consolidation: "consolidated"`（既定）の実績四半期は、業績詳細と同じく連結・個別で履歴を絞らずに作る。連結を始める前の個別の期も並び、期ごとの `consolidated`（true / false）で区分を示す。区分が変わった期の単独値は、前の期の累計を別の区分で引いた差になる
- `"non_consolidated"` は個別の決算だけを使う。BS はどちらも指定した区分で取る

## 書ける経路

- `PUT` と `PATCH` は同じホストの MCP プロセスからだけ受ける。プロキシを通った要求（`X-Forwarded-For` か `X-Real-IP` がある）は `403 FORBIDDEN`。月次の書き込みと同じ `forbid_proxied_write`
- MCP プロセスは DB に直に書かない。書き込みは loopback の HTTP で FastAPI に送る。`model_snapshot` と、`model_compute` に保存前の `doc` を渡したときの DB 文脈の取得には読み取り専用の `GET /api/stock/{code}/model/context` を使い、計算自体は MCP プロセスの中で `app.fin_model` を呼ぶ
- 財務モデルの 7 本のツールは、inputSchema に無い引数を受けると何もせずにエラーを返す。打ち間違えた引数が黙って無視され、別の結果に見えるのを防ぐ。ほかのツールは今までどおり知らない引数を無視する

## 対象外

画面での編集の保存、Excel 出力、共有 URL、複数銘柄の比較、モデルの削除、旧 `schemaVersion: "1.0"` との互換。
