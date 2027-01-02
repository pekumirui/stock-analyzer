# 保存の規則: 財務モデル

AI が MCP で書く、銘柄ごとの財務モデル（数式モデル 2.0、四半期予想 2.1）と、モデルの版に付ける銘柄分析レポート（KAB-871）の保存の規則。文書の形・数式・issue の code は AI 向けの手引き `app/fin_model/guide.md`（MCP の `model_guide` が返す本文）が正本で、ここには写さない。ツールの引数は [MCP のツール](gen/mcp.md)、表の列は [テーブル](../SCHEMA.md) の `fin_models`、画面は [銘柄](../screen/stock.md) の「モデル」。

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
- `ai_vendor` はブランド（GPT、Claude、Gemini、Grok）、`ai_model` はブランド内の名称（Grok は NULL）、`ai_version` は番号の文字列。新しい版ではこの3項目から系列名を作る
- 旧 `default` や候補から外れた系列も `model_key` を指定して参照できる。過去の作成 AI は書き換えない。旧系列を元に新しい予想を保存するときは、文書を取得して今回の AI の系列に `model_put` する
- 最新の版と `doc_hash`（`doc_json` の SHA-256）が同じ文書は、行を足さずにその版を返す（`unchanged: true`）。同じ保存を繰り返しても結果は同じ
- `earnings_detail` は単独 PL、原価率、開示のある事業別実績、会社計画、次Qの ID をまとめて返す。`model_put` の `forecast` は次Q以降の数値を 2.1 形式で保存する。2.1 では論点・シナリオ・次Qの要因は空配列で、事業別（`segments`）は予想値だけ持てる。数式モデルは 2.0 形式。構造の error が無く、上書きなしの計算と、すべてのシナリオの計算に error が無いこと（`check_model(..., market=, actuals=).saveable`）。落ちたら保存せず、`422 MODEL_INVALID` の `error.issues` に issue を全部返す。warning（`RULER_FORMULA`・`FORECAST_JUMP`・`HAND_RATIO` など）は保存を止めず、保存できた返事の `issues` に入れて AI に見せる
- API では、segments 付き文書で開示事業の調査が抜けていないかも検証する。`meta.code`（4 字は末尾に 0 を足す）がパスの銘柄と同じであること、文書が 1,000,000 バイト以下であること（nginx が `/mcp` の本文を `client_max_body_size` までしか通さないので、保存できた文書はいつでも `model_put` で送り直せる）。いずれも `SCHEMA` の issue
- 保存するのは正規化した文書（エンジンが読んだ後の形）だけ。`plan`・`market`・`actuals`・`computed` は保存せず、読むたびに DB と文書から作る。株価の動きや保存後に発表された新しい四半期決算（`postSaveQuarters`）、エンジンの修正がそのまま全モデルに効く
- 銘柄マスタ（`stocks`）に無い銘柄も保存できる。DB に株価や決算が無いときは `market`・`actuals` を `null` にしてエンジンの既定値で計算する。一覧の `name` は `stocks.name`、無ければ文書の `meta.companyName`
- `PATCH` は最新の版に `delete_rows` → `rows` → `set` の順に当ててから、丸ごと検証する。`revision` を渡すと、最新と違うとき `409 VERSION_MISMATCH`（`error.revision` が最新）。渡さなくても、読んでから書くまでに別の保存が入れば同じ 409 になる
- `PUT` にも任意の `revision` を渡せる。最新と違うとき（その系列がまだ無いときも）`409 VERSION_MISMATCH`。最新の版が同じ文書なら 409 にせずその版を返すので、結果が分からない保存を再送してよい
- `PATCH` の `set` は、トップレベルのキーの丸ごとの置き換えのほかに、`rows.hire_growth.values.2027-3Q` のような `.` 区切りの道で 1 か所だけを置き換えられる。配列の要素は `id`・`name`・`rowId` か 0 からの番号で指す。当てる処理は `app/fin_model/patch.py` で、MCP の下書きと共用する
- `dry_run: true` は検証と計算だけで、書かない

## 下書き

`model_compute` と `report_put` に渡した未保存の文書は、MCP プロセスが番号を付けて `data/mcp/drafts.db`（`mcp/draft_store.py`）に置く。AI が数字を 1 つ直すたびに全文を書き直すと、分析の時間と費用の多くがそこに消えるため（KAB-1031）。

- 下書きは書き換えない。`patch`・`set` で直すと新しい番号になる。検証役が同じ番号から試算しても作り手の下書きは動かず、再送しても結果は同じ。同じ中身なら同じ番号を返す
- 形に誤りのある文書も置く。誤った所だけを直せるようにするため
- 保存した版から作った下書き（`model_compute` の `code` と `patch`）は、元の系列と版を覚える。同じ系列に `model_put` するとき、その版を `revision` として `PUT` に付ける。間に別の版が入っていれば 409 になる
- 7 日使わない下書きは、次に下書きを読み書きするときに消える。バックアップの対象にしない。本番の `stock.db` には書かない
- 下書きを置けないとき（空き容量が無いなど）も計算は返す。番号が付かないだけ
- 分析用 MCP（`/analyst`）には出さない。口座どうしで下書きが見えてしまうため

## 実績の区分

- `consolidation: "consolidated"`（既定）の実績四半期は、業績詳細と同じく連結・個別で履歴を絞らずに作る。連結を始める前の個別の期も並び、期ごとの `consolidated`（true / false）で区分を示す。区分が変わった期の単独値は、前の期の累計を別の区分で引いた差になる
- `"non_consolidated"` は個別の決算だけを使う。BS はどちらも指定した区分で取る
- 販管費の実績には業績詳細の損益計算書と同じ3か月単独値を使う。期末・四半期区分・連結区分を照合し、累計をそのまま 2Q 以降に入れない。単独値が無い場合は日本基準のみ粗利から営業利益を引く。連結区分や会計基準をまたぐ差分は使わない

## 書ける経路

- `PUT` と `PATCH` は同じホストの MCP プロセスからだけ受ける。プロキシを通った要求（`X-Forwarded-For` か `X-Real-IP` がある）は `403 FORBIDDEN`。月次の書き込みと同じ `forbid_proxied_write`
- MCP プロセスは DB に直に書かない。書き込みは loopback の HTTP で FastAPI に送る。`earnings_detail` の販管費と事業別、`model_compute` に保存前の `doc` を渡したときの DB 文脈の取得には読み取り専用の `GET /api/stock/{code}/model/context` を使い、計算自体は MCP プロセスの中で `app.fin_model` を呼ぶ
- 財務モデルの分類の 11 本のツール（レポートの 5 本を含む）は、inputSchema に無い引数を受けると何もせずにエラーを返す。打ち間違えた引数が黙って無視され、別の結果に見えるのを防ぐ。ほかのツールは今までどおり知らない引数を無視する

## 銘柄分析レポート

AI が検証のあとも残った主張と本文を書き、保存した財務モデルの 1 つの版に付ける（KAB-871）。文書の形と字数・個数の上限は `app/fin_model/report.py` が正本で、AI には MCP の `report_put` の説明で伝える。表の列は [テーブル](../SCHEMA.md) の `fin_model_reports`。

```
AI ──MCP report_put / report_patch──▶ MCP プロセス ──loopback HTTP POST / PATCH──▶ FastAPI（app/api/report.py）──▶ fin_model_reports
AI ──MCP report_delete──▶ MCP プロセス ──loopback HTTP DELETE /api/stock/{code}/reports/{id}──▶ 1 行を消す
画面・AI ◀── GET /api/stock/{code}/reports（一覧）・/api/stock/{code}/reports/{id}（本文）
```

- レポートは財務モデルの 1 つの版（`code`・`model_key`・`model_revision`）に付く。1 つの版に何本でも付けられる。書く AI（`author_ai`）はモデルの作成 AI と違ってよい。作成 AI の選び方と列（`ai_vendor`・`ai_model`・`ai_version`）はモデルと同じく `app/fin_model/authors.py` を使う
- 保存のときに、付ける版が `fin_models` にあることを確かめる。無ければ `404 NOT_FOUND` で保存しない。DB の外部キーは張らない（`fin_models` は行を消さないので、一度通った参照は切れない）
- `fin_model_reports` の行は書き換えない。特定 id を上書きする API は無い。全文を送り直すときは `POST /api/stock/{code}/reports`（`report_put`）、既存レポートを元に一部の節や項目だけ直すときは `PATCH /api/stock/{code}/reports`（`report_patch`）を使い、どちらも新しい行として保存する。消すのは `DELETE /api/stock/{code}/reports/{id}`（MCP の `report_delete`）で 1 本ずつだけ。物理削除で元に戻せない。その銘柄に無い id は `404 NOT_FOUND`。レポートを消しても `fin_models` には触らない（モデルを消す手段は無い）
- 同じ版・同じ `author_ai` の最新のレポートと `doc_hash`（`doc_json` の SHA-256）が同じ文書は、行を足さずにそのレポートを返す（`unchanged: true`）。比べるのは同じ AI の最新の 1 本だけで、前に出した文書に戻すと新しい行になる
- 数の正本はモデルで、レポートは数の表を持たない。本文の Markdown に数を書くのはよい。次の決算で見る KPI は `outlook` の節に書く。検証のやりとりそのものも保存しない
- 文書の誤り（知らないキー、立場の値、字数・個数の上限など）は保存せず、`422 REPORT_INVALID` の `error.issues` に issue を全部返す。上限は字数と個数で掛け、文書全体は MCP で送れる大きさに収まる
- 書き込み（`POST`・`PATCH`・`DELETE`）は `forbid_proxied_write` で loopback だけ。`dry_run: true` は検証だけで書かない。このときだけ `model_key` と `model_revision` を両方とも省ける（モデルを保存する前に下書きを検証するため）
- 一覧は保存の新しい順。`model_key` と `model_revision` で絞れる。行には文書から `stance` と `stanceReason` を出す

## 対象外

画面での編集の保存、Excel 出力、共有 URL、複数銘柄の比較、モデルの削除、旧 `schemaVersion: "1.0"` との互換。

## セグメント

任意の `segments` は調査・出典・売上と利益とKPIの行参照を保持する。詳細は `app/fin_model/guide.md`。実績は計算計画にのみ差し込み、保存文書へ複製しない。事業別の調査が未入力でも開示値を表示する。

### 次Q単独の予想

対象期は単独実績の最終期の次（本決算の次は翌期の 1Q）。数式モデル（2.0）では `nextQuarter.quarter` を actualThrough の次に合わせ、drivers に行ID、資料公表日、出所、観測、仮定、見直し条件を保存する。公表日は基準日まで。同日内の時刻は分析時に確認する。bear と bull は対象期の行を指定する。nextQuarter と両シナリオは必須。

`model_compute` に `doc` を渡す試し計算だけは、計算に使わない説明の欄（`basis`・`theses`・`segments` の調査文と `kpiRows`・`nextQuarter` の `drivers` など。`document.py` の `TrialDocument`）の不足で止めない。保存の検証はすべて必須のままで、不足は「保存の前に直す説明の欄」として件数を返す。式・行の参照・事業の売上と利益の行など、計算に関わる誤りは試し計算でも止める。

`model_compute` の nextQuarter 節は選択中の試算を前年同期・前Q・発表実績と比較する。営業利益差から粗利差と販管費の減少額を引いた分をその他差額とする。基本と各シナリオの比較には追加の overrides を含めない。実績との比較は読み込み時点の再計算値を使う。
