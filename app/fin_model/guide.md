# 財務モデルの書き方

銘柄ごとの財務モデルを 1 つの JSON 文書（schemaVersion `"1.0"`）で書き、`model_put` で保存する。書くのは実績値・前提・数式・根拠だけ。計算は kabukpi のエンジンが行い、画面はその結果をスライダーやシナリオで動かして見せる。保存した文書は版つきで残り、消えない。

## 最初に考えること

- その会社で予想が外れる理由を先に 2〜3 個挙げる。たとえば人材会社なら「社員数 × 稼働率 × 単価」で説明できる範囲、創薬なら成功確率と独占期間を検討する。仮説を変える開示を優先して読む。開示に無い数字を実績として埋めない
- 仮説ごとに「何が分かれば撤回するか」「次の決算でどの行を見るか」を決める。主要な前提の `note` に出典ページ・定義・採用理由・反証条件を残す。同名の KPI は連結範囲、期末と平均、対象人数を照合する
- まず少数の行で売上や利益を過去の実績に突き合わせる。差額は理由を調べ、未説明ならそのまま明示する。効く前提を `model_compute` の `overrides` で一つずつ動かし、影響の大きい仮説から根拠を掘る。複数の前提を一緒に変えるのはその後
- 更新時は直前の版を固定し、①実績だけ差し替えた影響と②前提を見直した影響を分けて比較する。レビューでは「このモデルの結論を逆転させる最小の変更と、その根拠になる資料は何か」を問う

## 作る手順

1. 情報の締切を決めて `model_snapshot` で直近の BS を確認する。PL・BS・CF は `financial_statements`、決算の推移と会社予想は `earnings_detail`、概観と株価は `stock_overview`。足りない値（受注高、製品別の売上など）は説明資料（`briefing_search`）や外から取り、行の `note` と `meta.sources` に出どころを書く
2. 文書を組み、`model_put` に `author_ai` と `dry_run: true` を付けて送る。保存せずに検証と計算だけ行う
3. 返った issue（`level: "error"`）を全部直す。検証は 3 段で、前の段に error があると次の段は行わない。(1) キーと型（決まっていないキー、無いキー、型の違い）、(2) 参照と数式（`UNKNOWN_ROW` `UNKNOWN_PERIOD` `SYNTAX` `SCALAR_CONTEXT` `CYCLE` と、id の重複などの `SCHEMA`）、(3) 計算（`DIV_ZERO` `NOT_FINITE` `NULL_FORECAST` `CHECK_FAILED`）。同じ段の issue は全部まとめて返るので、直したらもう一度 `dry_run` で送る。warning は保存を止めないが、読んで意図どおりか確かめる
4. 保存する前に、`model_compute` に同じ文書を `doc` で渡して表を見る（保存しない。app にも書かない）。check 行が 0 に近いこと、KPI（理論株価など）が妥当なこと、`sensitivity: true` で感度表が思った向きに動くことを確かめる。シナリオは `scenario`、その場の試しは `overrides`、表を絞るのは `section` か `rows`
5. `dry_run` を外して `model_put` で保存する。返事の `revision` が版、`summary.kpis` が KPI カードの値、`summary.checks` が check 行の最大の絶対値。保存した後は `model_compute` に `code` を渡すと同じ表が出る
6. 直すときは `model_get` で読み、行だけなら `model_patch`（`rows` / `delete_rows` / `set`）、全体なら `model_put`。`model_patch` に読んだ版を `revision` で渡すと、間に別の保存があったとき 409 になる

金額の単位は百万円（`meta.amountUnit: "million"`）。比率は小数（10% は `0.1`）。

## 版ごとの作成 AI

`model_put` と `model_patch` を呼ぶたびに、その版を作った AI 名・モデル名・判明しているバージョンを `author_ai` に指定する。例は `{"code":"9999","author_ai":"Claude Code / Claude Opus 4.6","doc":{…}}`。`doc` の外で渡す。保存時の自己申告で、前の版の AI 名は転記しない。分かる範囲で書き、何も分からない場合だけ省く。

`creator_ai` は版 1、`author_ai` は選んだ版の作成 AI。未記録は null。一覧の TSV では空欄。文書が同じなら AI 名だけで版は増えず、既存の作成 AI を返す。

## ツールと引数

7 本のツールは、下の表に無い引数を受けると、何もせずにエラーを返す（知らない引数の名前、近い引数、使える引数の一覧が出る）。打ち間違えた引数が黙って無視されることは無い。

### model_guide

この手引きを返す。引数は無い。

### model_snapshot

締切までに読める直近 1 期の BS を JSON で返す。`latestBsDate` は残高の日付（文書には写さなくてよい。保存・計算のたびにサーバーが調べる。「期中の評価」）。`period` に主書類・公表日時・連結区分、`rows` に主要科目ごとの名称・金額（百万円、丸めなし）・出所・要素名がある。簡略表示では現金などが省かれる場合がある。キーなし又は null は 0 に置き換えず、同じ締切・連結区分の `financial_statements` の `detail: "full"`（千円）で対象期の明細を確認する。採用した金額の行に出典を残す。新しい版を作るときに再取得する。

| 引数 | 型 | 省略 | 意味 |
|---|---|---|---|
| `code` | 文字列 | 要る | 銘柄コード |
| `as_of` | 文字列 | 要る | 情報の締切。例 `2026-12-11T16:00`。時差なしは JST、日付だけは午前 0 時 |
| `consolidated` | 真偽 | できる | 連結 true が既定。個別なら false。指定区分の開示が無い場合はエラー |

### model_list

財務モデルのある銘柄の一覧（銘柄ごとに最新の版の `code` `name` `as_of_date` `revision` `saved_at` `creator_ai` `author_ai`）を返す。引数は無い。

### model_get

保存した文書と `creator_ai`、`author_ai`、版番号別の `revision_authors` を JSON で返す。直すときの元にする。

| 引数 | 型 | 省略 | 意味 |
|---|---|---|---|
| `code` | 文字列 | 要る | 銘柄コード 4 字か 5 字（`215A` `69200`） |
| `revision` | 整数 | できる | 読む版。省くと最新 |
| `section` | 文字列 | できる | この section id の行だけ返す（ほかのキーは全部返す） |
| `rows` | 行 id の配列 | できる | この行だけ返す。`section` と一緒には渡せない |

### model_compute

文書を計算し、行 × 期の表（TSV）、scalar 行の値、issue を返す。何も保存しない。`code` か `doc` のどちらか 1 つを渡す。

| 引数 | 型 | 省略 | 意味 |
|---|---|---|---|
| `code` | 文字列 | `doc` を渡すなら省く | 保存した版を計算する銘柄 |
| `revision` | 整数 | できる | `code` と一緒に、計算する版。省くと最新 |
| `doc` | オブジェクト | `code` を渡すなら省く | 保存しない文書をその場で計算する。保存の前に表を見るのに使う。検証を通らない文書なら、表の代わりに issue を返す |
| `scenario` | 文字列 | できる | 当てるシナリオの id。省くと上書きなし |
| `overrides` | オブジェクト | できる | その場の上書き `{行 id: 数値}`（scalar 行）か `{行 id: {期 id: 数値}}`（期間行）。シナリオの上に重なる。保存しない |
| `sensitivity` | 真偽 | できる | true なら文書の `sensitivity` の格子（行の軸 × 列の軸 → 対象の行の値）も返す。シナリオと `overrides` の上で、軸の 2 行を上書きして計算する（画面の感度表と同じ値） |
| `section` | 文字列 | できる | この section id の行だけ表に出す |
| `rows` | 行 id の配列 | できる | この行だけ表に出す。`section` と一緒には渡せない |

### model_put

文書を丸ごと検証し、新しい版として保存する。検証に error があれば保存せず、HTTP 422 `MODEL_INVALID` で issue を全部返す。最新の版と同じ文書なら版を足さない（`unchanged: true`）。

| 引数 | 型 | 省略 | 意味 |
|---|---|---|---|
| `code` | 文字列 | 要る | 保存先の銘柄。`meta.code` と同じ銘柄にする |
| `doc` | オブジェクト | 要る | 文書そのもの（下の「文書の形」）。JSON の文字列にしない |
| `author_ai` | 文字列 | 不明なら省く | この版を作成した AI 名とモデルの版（1〜120 字、1 行） |
| `dry_run` | 真偽 | できる | true なら検証と計算だけで保存しない |

### model_patch

最新の版を部分的に直し、新しい版として保存する。`delete_rows` → `rows` → `set` の順に当ててから検証する（下の「model_patch」）。`rows` `delete_rows` `set` のどれか 1 つは要る。

| 引数 | 型 | 省略 | 意味 |
|---|---|---|---|
| `code` | 文字列 | 要る | 直す銘柄 |
| `rows` | 行の配列 | できる | 丸ごとの行。同じ id があれば置き換え、無ければ足す。行に `after` か `before`（行 id）を足すとその隣に置く |
| `delete_rows` | 行 id の配列 | できる | 消す行 |
| `set` | オブジェクト | できる | `meta` `periods` `sections` `scenarios` `kpiCards` `charts` `sensitivity` `valuation` のうち、渡したキーを丸ごと置き換える |
| `revision` | 整数 | できる | 直す元にした版。最新と違えば 409 `VERSION_MISMATCH` で何もしない |
| `author_ai` | 文字列 | 不明なら省く | この版を作成した AI 名とモデルの版（1〜120 字、1 行） |
| `dry_run` | 真偽 | できる | true なら検証と計算だけで保存しない |

## 文書の形

キー名は camelCase。決まっていないキーは書けない（error）。

| キー | 中身 |
|---|---|
| `schemaVersion` | `"1.0"` |
| `meta` | 銘柄の情報（下表） |
| `valuation` | 評価日・現金の時点と検証したい行（省略可。「期中の評価」を参照） |
| `periods` | 期の並び。actual を先、forecast を後。forecast が 1 つ以上。40 期まで |
| `sections` | 行のまとまり。`id` `label` `tab`（`summary` / `drivers` / `statements` / `dcf`）`order`（数値。画面の並び） |
| `rows` | 行の並び。この順に画面に出る。1000 行まで |
| `scenarios` | シナリオ。`id` `label` `description?` `overrides` |
| `kpiCards` | KPI カード。`label` `rowId` `periodId` `compareTo?`（`currentPrice` / `prevPeriod`）。期間行を指すカードは `periodId` が要り、scalar 行を指すカードは `periodId` を書けない |
| `charts` | グラフ。`id` `title` `type`（`bar_line` / `stacked_bar` / `line`）`periodIds` `series[]`（`rowId` `label?` `chartType`（`bar` / `line`）`yAxis`（`left` / `right`）） |
| `sensitivity` | 感度表（省略可）。`title` `targetRowId` `rowParam` `colParam`（それぞれ `rowId` `label` `values[]`） |

`meta`:

| キー | 中身 |
|---|---|
| `code` | 4 字か 5 字（`6920` `215A` `69200`）。保存先の銘柄と同じでないと error |
| `companyName` `market` | 社名と市場 |
| `fiscalYearEndMonth` | 決算月 1〜12 |
| `asOfDate` | 基準日 `YYYY-MM-DD` |
| `currentPrice` `sharesIssued` `treasuryShares` | 株価（円）、発行済株式数、自己株式数（株） |
| `currency` | `JPY` か `USD` |
| `amountUnit` | `million` |
| `sources` | 出どころ。`title` `date?` `url?` |

`periods[]`: `id`（英数字で始まる 20 字まで。`FY26` `FY27E` など）`label` `type`（`actual` / `forecast`）`isGuidance?`（会社計画の期）。

`rows[]`:

| キー | 中身 |
|---|---|
| `id` | `[a-z][a-z0-9_]*` で一意。関数名（`sum` など）は使えない。旧版との互換のため `meta` だけは行 id にも使える |
| `label` `sectionId` | 表示名と、属する section |
| `parentId` | 内訳の親。同じ section の別の行。画面は内訳として足し上げに見せるので、子の和が親になる行にだけ付ける（一部の製品だけの受注高や、営業 CF の中の減価償却費には付けない）。前でも後ろでもよい（内訳を先、小計を後に並べられる）。親をたどって自分に戻る並びは不可 |
| `kind` | `input`（値だけ）/ `formula` / `subtotal` / `total` / `check`。input は `formula` を持てず、ほかは `formula` が要る |
| `unit` | `jpy_m`（百万円）/ `jpy`（円）/ `pct` / `days` / `count` / `ratio` |
| `isScalar` | true なら期を持たない 1 つの値（WACC、理論株価など） |
| `values` | 期間行の値 `{期 id: 数値 か null}`。scalar 行は持てない |
| `scalarValue` | scalar 行の値。期間行は持てない |
| `formula` | 数式（2000 字まで） |
| `applyFormulaToActuals` | true なら actual 期でも、値の無いセルに数式を使う（成長率、合計、check など） |
| `allowNull` | 数式を持つ行だけ（check 行にも付けられる）。true ならその行の forecast 期のセルが null でも NULL_FORECAST を出さない。一部の期にしか前提が無い行（受注残高など）に使う。その null を `allowNull` でない行が読んで null になれば、読んだ行に NULL_FORECAST が出る |
| `tolerance` | check 行だけ。許す絶対値（既定 1）。check 行は `applyFormulaToActuals` を付けないと actual 期を確かめない |
| `slider` | 画面のスライダー。`min` `max` `step` `featured?`（true なら主要な前提として先に並ぶ）。数式の行にも付けられ、動かすと上書きとして数式に勝つ。動き方は下の「画面での見え方」 |
| `note` | 根拠・出どころ |

## セルの値の決まり方

セルは（行, 期）。scalar 行は期を持たない 1 セル。

1. 上書き（シナリオか `overrides`）があればその値
2. `values[期]`（scalar は `scalarValue`）が null でなければその値
3. `formula` があり、forecast 期か、`applyFormulaToActuals` か、scalar 行なら数式の値
4. それ以外は null

実績は `values` に書き、予測は数式で出す。forecast 期に値を書くとその期は数式を使わない（会社計画をそのまま置くときに使う）。

`values` の null は「値が無い」で、数式を止めない。`applyFormulaToActuals` の行で actual 期の 1 セルだけ数式を使いたくないときは、そのセルに実績の値を書く（値は数式に勝つ）。そのセルを空のままにしたいなら、`applyFormulaToActuals` を外し、数式を使いたい actual 期の値を `values` に書く（`applyFormulaToActuals` の無い行は、actual 期で数式を使わない）。

## 数式

- 数値、行 id、`+ - * / ^`、単項マイナス、括弧、比較 `< <= > >= == !=`（結果は 1 か 0）
- 行 id は、期間行の数式の中では同じ期のその行の値。scalar 行の id は、その 1 つの値
- 文字列は `val` の第 2 引数（期 id）と `meta` の引数（数値キー）に書ける

| 関数 | 意味 |
|---|---|
| `meta("currentPrice")` | その版の株価。`"sharesIssued"` と `"treasuryShares"` も指定できる |
| `prev(row)` | 1 期前。`lag(row, 1)` と同じ |
| `lag(row, n)` | n 期前（n は 1 以上の整数）。最初の期より前は null |
| `val(row, "FY26")` | その期の値 |
| `sum(e1, e2, ...)` `min(...)` `max(...)` | 式の並びの合計・最小・最大 |
| `abs(e)` | 絶対値 |
| `round(e)` `round(e, digits)` | 四捨五入。0.5 は 0 から遠い側（Excel の ROUND と同じ）。digits は -15 から 15 の整数 |
| `if(cond, a, b)` | cond が 0 以外なら a、0 なら b。選ばれた枝だけ計算する |
| `and(...)` `or(...)` `not(e)` | 1 か 0 |
| `coalesce(a, b)` | a が null なら b |
| `npv(rate, row)` | forecast 期 f1..fN について Σ row[fi] / (1+rate)^i |
| `last(row)` | 最後の forecast 期の値 |
| `total(row)` | forecast 期の合計 |
| `nforecast()` | forecast 期の数。引数は書かない。scalar 行と期間行のどちらの数式でも使える。継続価値を最後の forecast 期から割り引く `(1 + wacc) ^ nforecast()` のように、期の数を数字で直書きしない（期を足したときに黙ってずれる） |

- null は伝わる。引数に null が 1 つでもあれば結果は null（`coalesce` と、`if` の選ばれなかった枝を除く）
- scalar 行の数式は、ほかの scalar 行と `meta` を読める。期間行は `val` `last` `npv` `total` で期を指定する。期間行をそのまま書く・`prev` `lag` を使うのは error（SCALAR_CONTEXT）。期間行の数式から scalar 行を読むのはよい
- `cash = prev(cash) + x` は循環ではない。同じ期で互いに参照し合うと循環（CYCLE）で、message に `row@期 → ...` の経路が出る
- 0 で割ったセルと、有限でない結果のセルは null になり、issue が出る
- `meta("currentPrice")`、`meta("sharesIssued")`、`meta("treasuryShares")` でその版の株価・発行済株式数・自己株式数を読む。裸の `currentPrice` は行参照になる。外部から自動更新しない。株式分割や希薄化の調整は基準と理由を別の行に書く

### 期中の評価

`meta.asOfDate` は情報の基準日。`valuation` は次のように書く。日付は YYYY-MM-DD。行名から検証対象を推測しない。

```
"valuation": {
  "date": "2026-09-30", "cashDate": "2026-09-30",
  "firstFlow": {"rowId": "remaining_fcf", "periodId": "FY27E", "startDate": "2026-10-01",
                "fullYearRowId": "annual_fcf", "ytdRowId": "h1_fcf"},
  "priceRowId": "share_price", "cashRowId": "cash",
  "terminalPvRowId": "pv_terminal", "enterpriseValueRowId": "enterprise_value"
}
```

- 必須は `date`（割引の起点）と `cashDate`（株主価値に使った現金残高の日付）。株価の取得日と四半期末は分けて記録する
- 直近 BS の日付は書かなくてよい。サーバーが `meta.asOfDate` の日に読める（その日の開示を含む）BS のうち一番新しい期末日を調べる（連結が無ければ個別）。`latestBsDate` を書いた場合は、調べた日付と新しい方を使う
- `firstFlow` は割引に実際に使う最初の CF の期間行・予想期・対象初日。割引年数を 0.5 に直しても金額は半期分にならない。たとえば通期 100、同じ定義の上期実績 40 なら下期は 60。`fullYearRowId`（同じ期の通期額）と `ytdRowId`（累計実績の scalar）は比較可能なときだけ両方指定する。営業 CF から設備投資を引いた額と UFCF が同じとは限らない
- `priceRowId` は 1 株価値の scalar（jpy）、`cashRowId` は予想現金の期間行。`terminalPvRowId` は割引後の継続価値、`enterpriseValueRowId` は事業価値で、両方 scalar。1 株価値以外は jpy_m。検証は宣言した行・日付に基づく。式や出典の意味を自動判定せず、金額と割引年数も変えない

`terminalPvRowId` と `enterpriseValueRowId` を指定すると、警告の有無にかかわらず、保存・検証時の `summary.terminalShare` に継続価値の現在価値を事業価値で割った比率（例 0.754）が入る。`model_compute` と画面の KPI はシナリオと上書きを反映した比率を % で表示する。値が欠けている場合や事業価値が 0 以下の場合、比率は null になる。

### 割引の書き方

`npv(rate, row)` は forecast 期の 1 期を 1 年として、i 番目の forecast 期を `(1 + rate) ^ i` で割る。基準日は最初の forecast 期の 1 年前（最後の actual 期の末）とみなす。継続価値は `last(fcf) * (1 + g) / (wacc - g) / (1 + wacc) ^ nforecast()` のように最後の forecast 期から割り引く。

期の長さが 1 年でない（変則決算）か、基準日が期の途中のときは、割り引く年数を自分で書く。

- 最初の forecast 期の末まで `stub` 年（scalar 行。例 0.4）で、そのあと 1 年ずつのとき: `npv(wacc, fcf) * (1 + wacc) ^ (1 - stub)`。継続価値は `/ (1 + wacc) ^ (nforecast() - 1 + stub)`
- 期ごとに年数が違うとき: 期間行 `years`（各 forecast 期の末までの年数。例 `{"FY27E": 0.4, "FY28E": 1.4, "FY29E": 2.4}`）を置き、期間行 `pv_fcf` を `fcf / (1 + wacc) ^ years`、その和を scalar 行で `total(pv_fcf)` と書く。継続価値は `/ (1 + wacc) ^ last(years)`
- 深さの上限。括弧・関数・単項マイナス・`^` の入れ子は 40 段まで、`a + b + …` `a * b * …` のような演算の連なりは 200 項まで。超えると SYNTAX。長い合計は `sum(a, b, …)` で書く（引数の数に上限は無い）

## 検証と issue

issue は `{level, code, message, rowId?, periodId?, scenarioId?}`。message が行・期・原因を名指しする。

| code | いつ |
|---|---|
| `SCHEMA` | 形が違う（無いキー、型、決まっていないキー、id の重複、並び、上限、`meta.code` と保存先の銘柄の食い違い、文書が 1,000,000 バイトを超える）。場所は行 id で示し、決まっていないキーには近いキーを添える（`行 revenue の notes: 決まっていないキーは書けない。近いキー: note`） |
| `UNKNOWN_ROW` | 数式・`kpiCards`・`charts`・`sensitivity`・シナリオが無い行を指す |
| `UNKNOWN_PERIOD` | `values` のキー・`val`・`kpiCards`・`charts`・上書きが無い期を指す |
| `SYNTAX` | 数式が読めない（何文字目かが出る） |
| `SCALAR_CONTEXT` | scalar 行の数式が期間行をそのまま読む、または `prev` `lag` を使う |
| `CYCLE` | 循環参照 |
| `DIV_ZERO` | 0 で割った。分母が式なら、式とその中で読んだ値が出る（`分母 wacc - terminal_growth が 0（wacc = 0.03、terminal_growth = 0.03）`）。actual 期では warning |
| `NOT_FINITE` | 結果が有限な数にならない。actual 期では warning |
| `NULL_FORECAST` | forecast 期の数式セル、または scalar 行の数式が null になった（`allowNull` の行を除く）。message に null だった参照が出る。原因のセルにだけ出る |
| `CHECK_FAILED` | check 行の絶対値が `tolerance` を超えた（actual 期も forecast 期も） |

`valuation` の警告は保存を止めない。警告に対する判断を該当行の `note` に残す。

- `CASH_DATE_MISMATCH` は評価日と現金の時点のずれ。`STALE_BS` は現金の日付が直近 BS（サーバーが調べた日付と `latestBsDate` の新しい方）より古い。`FUTURE_BS` は基準日より後の BS
- `VALUATION_MISSING` は `valuation` が無く、基準日に読める BS がある。message に直近 BS の日付が出る。「期中の評価」の形で `valuation` を書く
- `FLOW_OVERLAP` と `FLOW_GAP` は現金残高の日付（`cashDate`）の翌日を基準に、初回 CF の重なり・空白を判定する。割引の起点とのずれは `CASH_DATE_MISMATCH` で別に確認する。`FLOW_MISSING` は照合する値が空。`FLOW_MISMATCH` は初回 CF と通期から累計実績を引いた額の差が 1 百万円超
- `HIGH_TERMINAL_SHARE` は丸める前の継続価値の比率が 90% を超えたときだけ出る。最終期利益の持続性や特許切れを確認する。`NEGATIVE_PRICE` は負の 1 株価値。`NEGATIVE_CASH` は予想現金が負になる最初の期。調達行があっても不足が残ると警告する

保存できるのは、上書きなしの計算と、すべてのシナリオの計算で error が 1 つも無いとき。warning は保存を止めない。actual 期の数式セルが null になるのは許す（最初の期の成長率など）。

`sensitivity` の `targetRowId` `rowParam` `colParam` は scalar 行。軸の 2 行は input でも数式でもよく、数式の scalar 行も上書きで動かせる。

## 画面での見え方

銘柄の「モデル」サブタブに出る。上から、シナリオの切り替え、KPI カード（`kpiCards` の順。最後に検証の結果のカード）、その下に「前提を動かす」（スライダー）と表示が並ぶ（広い画面は左右、幅 860px 以下は上下）。

- 表示のタブは「サマリー」「ドライバー」「3 表」「DCF・感度」の順で、中身のあるものだけ出る。section の `tab` がそのタブを作る。`summary` は `charts` があるときも出て、`dcf` は `sensitivity` があるときも出る
- 「サマリー」は全部の `charts` が先、そのあとに `tab: "summary"` の section。「DCF・感度」は感度表が先、そのあとに `tab: "dcf"` の section。「ドライバー」「3 表」は section だけ
- section は `order` の順。1 つの section の中は scalar 行の表が先、期間行の表が後。行は `rows` の並びのまま
- スライダーは `slider` のある全部の行。`featured: true` の行が先に並び、ほかは「その他の前提」に畳まれる。幅の狭い画面（860px 以下）では「前提を動かす」は閉じて始まる
- scalar 行のスライダーは値そのものを `min`〜`max` で動かす
- 期間行のスライダーは、forecast 期で値のあるセル全部に同じ幅を足す（null のセルはそのまま）。幅の範囲は、いま選んでいるシナリオの値（画面で動かす前の値）で決まる。forecast 期の値が全部 `min`〜`max` に収まる幅を動かせる。値の開きが `max − min` より広くて全部は収まらないときは、最初の forecast 期の値が `min`〜`max` に収まる幅になる。どちらでも 0（動かさない）は必ず範囲に入る。横に、足した幅と、最初の forecast 期の結果の値が出る

## シナリオと上書き

`overrides` は `{行 id: 数値}`（scalar 行）か `{行 id: {期 id: 数値}}`（期間行）。上書きしたセルは数式を使わない。シナリオは保存した文書の一部で、`model_compute` の `overrides` は保存しない試し。

## model_patch

最新の版に `delete_rows` → `rows` → `set` の順に当ててから検証する。

- `rows`: 行を丸ごと書く。同じ id があれば置き換え、無ければ末尾に足す。`"after": "行 id"` か `"before": "行 id"` を足すとその隣に置く（既存の行も動く）
- `delete_rows`: 消す行 id。その行を参照している数式は UNKNOWN_ROW になるので、一緒に直す
- `set`: `meta` `periods` `sections` `scenarios` `kpiCards` `charts` `sensitivity` `valuation` のうち渡したキーを丸ごと置き換える。`sensitivity` と `valuation` は null で消す

## 小さな完全な例

```json
{
  "schemaVersion": "1.0",
  "meta": {
    "code": "9999", "companyName": "見本株式会社", "market": "東証プライム", "fiscalYearEndMonth": 3,
    "asOfDate": "2026-12-11", "currentPrice": 300, "sharesIssued": 10000000, "treasuryShares": 0,
    "currency": "JPY", "amountUnit": "million",
    "sources": [{"title": "FY26.3 決算短信", "date": "2026-05-10"}]
  },
  "periods": [
    {"id": "FY25", "label": "FY25.3", "type": "actual"},
    {"id": "FY26", "label": "FY26.3", "type": "actual"},
    {"id": "FY27E", "label": "FY27.3E", "type": "forecast", "isGuidance": true},
    {"id": "FY28E", "label": "FY28.3E", "type": "forecast"}
  ],
  "sections": [
    {"id": "drivers", "label": "前提", "tab": "drivers", "order": 1},
    {"id": "pl", "label": "損益", "tab": "statements", "order": 2},
    {"id": "bs", "label": "資産と資本", "tab": "statements", "order": 3},
    {"id": "dcf", "label": "価値", "tab": "dcf", "order": 4}
  ],
  "rows": [
    {"id": "rev_growth", "label": "売上成長率", "sectionId": "drivers", "kind": "input", "unit": "pct",
     "values": {"FY27E": 0.1, "FY28E": 0.08}, "slider": {"min": -0.2, "max": 0.4, "step": 0.01, "featured": true},
     "note": "FY27E は会社計画"},
    {"id": "op_margin", "label": "営業利益率", "sectionId": "drivers", "kind": "input", "unit": "pct",
     "values": {"FY27E": 0.2, "FY28E": 0.21}},
    {"id": "tax_rate", "label": "税率", "sectionId": "drivers", "kind": "input", "unit": "pct", "isScalar": true, "scalarValue": 0.3},
    {"id": "revenue", "label": "売上高", "sectionId": "pl", "kind": "formula", "unit": "jpy_m",
     "values": {"FY25": 900, "FY26": 1000}, "formula": "prev(revenue) * (1 + rev_growth)"},
    {"id": "revenue_yoy", "label": "前年比", "sectionId": "pl", "parentId": "revenue", "kind": "formula", "unit": "pct",
     "formula": "revenue / prev(revenue) - 1", "applyFormulaToActuals": true},
    {"id": "op_income", "label": "営業利益", "sectionId": "pl", "kind": "subtotal", "unit": "jpy_m",
     "values": {"FY25": 170, "FY26": 190}, "formula": "revenue * op_margin"},
    {"id": "net_income", "label": "純利益", "sectionId": "pl", "kind": "total", "unit": "jpy_m",
     "values": {"FY25": 119, "FY26": 133}, "formula": "op_income * (1 - tax_rate)"},
    {"id": "cash", "label": "現金", "sectionId": "bs", "kind": "formula", "unit": "jpy_m",
     "values": {"FY25": 300, "FY26": 433}, "formula": "prev(cash) + net_income"},
    {"id": "equity", "label": "純資産", "sectionId": "bs", "kind": "formula", "unit": "jpy_m",
     "values": {"FY25": 300, "FY26": 433}, "formula": "prev(equity) + net_income"},
    {"id": "bs_check", "label": "資産 − 資本", "sectionId": "bs", "kind": "check", "unit": "jpy_m",
     "formula": "cash - equity", "applyFormulaToActuals": true, "tolerance": 0.001},
    {"id": "wacc", "label": "WACC", "sectionId": "dcf", "kind": "input", "unit": "pct", "isScalar": true, "scalarValue": 0.08,
     "slider": {"min": 0.05, "max": 0.12, "step": 0.0025}},
    {"id": "terminal_growth", "label": "永久成長率", "sectionId": "dcf", "kind": "input", "unit": "pct", "isScalar": true,
     "scalarValue": 0.02},
    {"id": "pv_income", "label": "予測期の現在価値", "sectionId": "dcf", "kind": "formula", "unit": "jpy_m", "isScalar": true,
     "formula": "npv(wacc, net_income)"},
    {"id": "pv_terminal", "label": "継続価値の現在価値", "sectionId": "dcf", "kind": "formula", "unit": "jpy_m", "isScalar": true,
     "formula": "last(net_income) * (1 + terminal_growth) / (wacc - terminal_growth) / (1 + wacc) ^ nforecast()"},
    {"id": "share_price", "label": "理論株価", "sectionId": "dcf", "kind": "total", "unit": "jpy", "isScalar": true,
     "formula": "(pv_income + pv_terminal + val(cash, \"FY26\")) * 1000000 / (meta(\"sharesIssued\") - meta(\"treasuryShares\"))"}
  ],
  "scenarios": [
    {"id": "base", "label": "Base", "overrides": {}},
    {"id": "bull", "label": "Bull", "description": "増収と資本コストの低下",
     "overrides": {"rev_growth": {"FY27E": 0.15}, "wacc": 0.075}}
  ],
  "kpiCards": [
    {"label": "理論株価", "rowId": "share_price", "compareTo": "currentPrice"},
    {"label": "営業利益", "rowId": "op_income", "periodId": "FY27E", "compareTo": "prevPeriod"}
  ],
  "charts": [
    {"id": "pl", "title": "売上と営業利益率", "type": "bar_line", "periodIds": ["FY25", "FY26", "FY27E", "FY28E"],
     "series": [{"rowId": "revenue", "chartType": "bar", "yAxis": "left"},
                {"rowId": "op_margin", "label": "営業利益率", "chartType": "line", "yAxis": "right"}]}
  ],
  "sensitivity": {
    "title": "理論株価の感度", "targetRowId": "share_price",
    "rowParam": {"rowId": "wacc", "label": "WACC", "values": [0.07, 0.08, 0.09]},
    "colParam": {"rowId": "terminal_growth", "label": "永久成長率", "values": [0.01, 0.02, 0.03]}
  }
}
```
