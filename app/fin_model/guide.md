# 財務モデルの書き方（schemaVersion 2.0）

銘柄ごとに、四半期の PL を「売上の発生と認識のタイミング」と「固定費・変動費」に分けたドライバーから組み立て、通期・会社計画差・バリュエーションまで計算する文書を作る。文書は JSON 1 つで、`model_put` で版つきで保存する。株価・株式数・ネット現金・過去の四半期実績・会社計画は、保存した文書には書かず、読むたび・計算するたびに DB から自動で入る（下の「DB から自動で入る値」）。

## 作る手順

1. `model_guide`（この手引き）を読む。
2. `model_snapshot` に `code` と `as_of`（情報の締切）を渡し、過去 12 四半期までの 3 か月単独 PL、通期会社計画、直近 BS（現預金・有利子負債・契約負債や前受金などの先行指標）、株価・株式数を見る。
3. 決算説明資料・有報だけでなく、同業他社の採用単価・稼働率・受注単価、業界統計、マクロ指標など外部の数字も集める。会社の説明に縛られず、外部の数字と食い違うところこそ論点になる。
4. 論点（`theses`）を 2〜4 個書く。各論点は「何が変わると PL のどこが動くか」を `hypothesis` に、根拠の出所を `evidence` に、次の決算で何を見れば当否が分かるかを `nextQuarterCheck` に書き、関係する行を `rowIds` で指す。
5. ドライバー行（`rows`）を作り、PL アンカー（`plAnchors`）の式をドライバーで書く。
   - **定規当てをしない。** 前年比・前期比の横引き（`prev(net_sales) * (1 + g)`）や一定の利益率（`net_sales * 0.1`）は `RULER_FORMULA` の warning になる。
   - 売上は「数量 × 単価 × 期間」や「受注残 × 消化率」のように、発生（受注・稼働・出荷）と認識（検収・進行基準・期ずれ）のタイミングが分かる形に分ける。
   - 費用は固定費（人件費・家賃・償却）と変動費（外注・材料・送料）に分け、売上 − 変動費 = 限界利益を出してから固定費を引く。こうすると売上が振れたときの営業利益の振れ（営業レバレッジ）がモデルに出る。
6. 実績四半期にもドライバーの値を入れ、`author_ai` に今回の AI 名を入れて `model_put` で保存する。文書を丸ごと送るのはこの 1 回だけ。検証に error があれば保存せず 422 `MODEL_INVALID` で issue を全部返すので、そのときだけ直して送り直す。
7. `model_compute` に `code` を渡してバックフィット残差（式で作った実績期の値 − DB の実績）を見る。残差が売上比 5% を超える期は `BACKFIT_DRIFT` になる。残差が一方向に続くなら構造が欠けている（費目の漏れ・期ずれ・一過性）。一過性なら `actualOverrides` ではなくドライバーの値で説明できないかをまず考える。表と会社計画差・PER・EV/営業利益も確かめる。要る節だけ `sections` で出す（シナリオを見比べるなら `["annuals", "guidance", "valuation"]`）。直すときは文書を送り直さず `model_patch` で直す。
   - 保存したくない試算だけ、`model_put` の `dry_run=true` か `model_compute` の `doc` を使う。どちらも文書を丸ごと送る。
8. 決算のあと、`model_compute` の先頭に「保存後に決算実績が入った四半期」（`postSaveQuarters`）が出たら、`horizon.actualThrough` を進め、論点の `nextQuarterCheck` を答え合わせし、残差を見て直す（`model_get` → `model_patch`）。

## 識別子

- 四半期 id は `"YYYY-nQ"`。`YYYY` は決算期末の年（会計年度）、`n` は `1`〜`4`。7 月決算の 2027 年 7 月期の第 1 四半期（2026/8〜10）は `"2027-1Q"`、3 月決算の 2027 年 3 月期の第 4 四半期（2027/1〜3）は `"2027-4Q"`。並びは (年, 四半期) の順。
- 通期 id は `"FY"` + 年の下 2 桁（`"FY27"`）。`2027-1Q`〜`2027-4Q` の通期が `"FY27"`。
- 展開する四半期は 32 四半期まで。通期列は 4 四半期すべてが範囲に入る年度だけに出る。
- PL アンカーは `net_sales`, `gross_profit`, `sga`, `operating_income`, `net_income`, `eps` の 6 つで、この順に並ぶ。`net_sales`, `operating_income`, `net_income`, `eps` は必須、`gross_profit` と `sga` は開示の無い会社（IFRS・金融など）なら省ける。金額は百万円（`jpy_m`）、`eps` は円（`jpy`）。
- 行 id に PL アンカーの名前と関数名（`prev`, `yoy`, `lag`, `val`, `sum`, `min`, `max`, `abs`, `round`, `if`, `and`, `or`, `not`, `coalesce`, `market`）は使えない。

## 文書の形

上位のキーは `schemaVersion`, `meta`, `horizon`, `theses`, `plAnchors`, `actualOverrides`, `rows`, `scenarios`。知らないキー（どの階層でも）は `SCHEMA` の error。キーは camelCase。

### meta

| キー | 中身 |
|---|---|
| `code` | 銘柄コード（パスの銘柄と同じ） |
| `companyName` | 会社名 |
| `asOfDate` | 情報の締切日（YYYY-MM-DD）。`market.asOfPrice` はこの日の終値 |
| `fiscalYearEndMonth` | 決算月（1〜12） |
| `consolidation` | `"consolidated"`（既定）か `"non_consolidated"`。DB の実績・BS もこの区分で取る |
| `sources` | 使った資料の配列（既定 `[]`）。要素は `title`（必須）, `date`, `url`, `note` |

### horizon

| キー | 中身 |
|---|---|
| `startQuarter` | 表の最初の四半期 |
| `actualThrough` | 実績の最後の四半期。これより後が予想 |
| `endQuarter` | 表の最後の四半期 |
| `currentFy` | 今期の通期 id。範囲にその年度の 4 四半期がそろっていること |

`startQuarter` ≤ `actualThrough` < `endQuarter`（予想が 1 四半期以上）。

### theses（論点、2〜4 個）

| キー | 中身 |
|---|---|
| `id` | 論点 id |
| `title` | 見出し |
| `hypothesis` | 仮説。何が変わると PL のどこが動くか |
| `evidence` | 根拠と出所。自社資料に限らず同業他社・業界統計・外部指標を使う |
| `nextQuarterCheck` | 次の決算で何がどうなら仮説を直すか（数字で書く） |
| `rowIds` | 関係する `rows[].id` か `plAnchors` のキー（1 個以上） |

### plAnchors

キーは PL アンカー名、値は `formula`（数式）と `basis`（根拠の要点）。実績四半期では DB の実績が表示され、式の値はバックフィット残差の検算に使う。予想四半期では式の値がそのまま PL になる（`null` は `NULL_FORECAST` の error）。

### actualOverrides（既定 `{}`）

`{ 四半期 id: { アンカー名: { "value": 数値, "reason": "理由" } } }`。`actualThrough` 以下の四半期だけ書ける。DB の 3 か月単独が決算期変更・組替・基準変更で使えない期に、説明資料の組替値を入れる。

### rows（200 行まで）

| キー | 中身 |
|---|---|
| `id` | 行 id |
| `label` | 表示名 |
| `block` | `"pl_breakdown"`（PL アンカーの内訳）か `"kpi"`（ドライバー・KPI） |
| `parentAnchor` | `pl_breakdown` で必須。どのアンカーの内訳か。`kpi` では書けない |
| `parentId` | `kpi` の中で字下げする親の行 id（任意） |
| `kind` | `"input"`（値を書く）, `"formula"`, `"subtotal"`（式が必須） |
| `unit` | `"jpy_m"`, `"jpy"`, `"pct"`, `"count"`, `"days"`, `"ratio"` |
| `agg` | 通期の集め方。`"sum"`, `"end"`（4Q の値）, `"avg"`, `"formula"`（通期で式を評価。`input` では使えない） |
| `values` | `{ 四半期 id か通期 id: 数値か null }`。通期キーは個別に書いていない四半期に、`sum` なら ÷4、`end`・`avg` ならそのまま入る |
| `formula` | 数式 |
| `allowNull` | `true` なら予想四半期の `null` を `NULL_FORECAST` にしない（既定 `false`） |
| `basis` | 根拠の要点（1〜300 字、表の右端に出る） |
| `step` | 画面の ± ボタンの刻み（任意。省くと `pct` は 0.005、`jpy_m`・`count` は 1） |

### scenarios（0〜5 個）

`id`, `label`, `description`, `overrides`。`overrides` は `{ 行 id: { 四半期 id か通期 id: 数値 } }` で、`rows` の行だけ上書きできる（`plAnchors` は上書きできない）。通期キーは予想四半期だけを上書きし、`sum` の行は元の四半期の比率で按分（元が 0 なら 4 等分、実績のある今期は残りの予想四半期で調整）、`end`・`avg` の行は予想四半期すべてを同じ値にする。個別の四半期キーが通期キーより優先。

## 数式

四則演算（`+ - * /`）、比較、括弧、数値、行 id。関数:

- `prev(x)`: 前の四半期の x（通期の式では前の通期）
- `yoy(x)`: 前年同期の x（通期の式では前の通期）
- `lag(x, n)`: n 四半期前の x（通期の式では null）
- `val(x, "2026-1Q")`: 指定した四半期の x（通期の式では null）
- `sum(a, b, ...)`, `min(a, b, ...)`, `max(a, b, ...)`, `abs(x)`, `round(x)` か `round(x, digits)`
- `if(cond, a, b)`, `and(a, b, ...)`, `or(a, b, ...)`, `not(a)`, `coalesce(a, b)`（a が null なら b）
- `market("price")`, `market("netShares")`, `market("netCashM")`: DB から入る市場の値。EPS は `net_income * 1000000 / market("netShares")` と書く

## DB から自動で入る値

保存した文書の `GET /api/stock/{code}/model`、`model_put`・`model_patch` の検証、`model_compute` はいつも、その銘柄の最新の `market` と `actuals` を DB から組んで計算に渡す。株価が動けば PER が、新しい決算が入れば実績とバックフィット残差が、保存し直さなくても変わる。DB に何も無い銘柄では両方 `null` になり、エンジンは `market` の既定値（株価 1000 円・株式数 100 万株・ネット現金 0）で計算する。

`market`:

| キー | 中身 |
|---|---|
| `price` | 最新の終値（`model_snapshot` では `as_of` の前の日までの終値） |
| `asOfPrice` | `meta.asOfDate` の終値 |
| `netShares` | 最新の短信の期末発行済株式数 − 自己株式数を、そのあとの株式分割で今の株数に直したもの |
| `marketCapM` | `price` × `netShares`（百万円） |
| `cashM` | 直近 BS の現金及び預金（百万円） |
| `debtM` | 直近 BS の有利子負債（短期・1 年内返済の借入金、CP、社債、長期借入金、リース負債の合計。百万円） |
| `netCashM` | `cashM` − `debtM` |
| `latestBsDate` | 直近 BS の期末日 |

`actuals`:

| キー | 中身 |
|---|---|
| `quarters` | `{ 四半期 id: { net_sales, gross_profit, sga, operating_income, net_income, eps } }`。累計の差で作った 3 か月単独（百万円、eps は円で今の株数に直した値）。販管費は日本基準だけ 粗利 − 営業利益。会計基準の切り替え・変則決算で単独差が作れない期は値が `null` |
| `guidance` | 最新の通期会社予想。`fy`、`net_sales`, `operating_income`, `net_income`, `eps`、レンジ予想なら `ranges`（`{ 科目: [下限, 上限] }`、値は中央値）。予想が無ければ `null` |
| `postSaveQuarters` | 文書の `actualThrough` より後に実績が入った四半期 id |

## 計算の結果

- `plan.quarters`（`id`, `fy`, `q`, `isActual`）と `plan.annuals`（`id`, `quarterIds`, `hasForecast`）
- `computed.quarters[行 id][四半期 id]`、`computed.annuals[通期 id][行 id]`
- `computed.backfit[四半期 id][アンカー]` = `actual`, `modeled`, `diff`（modeled − actual）, `salesRatioDiff`（diff ÷ 実績売上）
- `computed.valuations[通期 id]` = `per`（`price` ÷ 通期 EPS）, `evM`（`marketCapM` − `netCashM`）, `evEbit`（`evM` ÷ 通期営業利益）, `guidanceDiff`（会社計画の年度だけ、科目ごとの `diff` と `pct`）

## issue の code

| code | level | 意味 |
|---|---|---|
| `SCHEMA` | error | 形の誤り（知らないキー、型、個数、旧 `schemaVersion`、`meta.code` とパスの銘柄の違い、1,000,000 バイト超え） |
| `UNKNOWN_ROW` | error | 無い行・アンカーを指している |
| `CYCLE` | error | 式が循環している |
| `NULL_FORECAST` | error | 予想四半期の値が null（`allowNull` で許せる） |
| `DIV_ZERO` | error | 0 で割った |
| `BACKFIT_DRIFT` | warning | 実績期で式の値と実績の差が売上比 5% かつ 10 百万円を超えた（eps は 10% かつ 1 円） |
| `RULER_FORMULA` | warning | 定規当て。売上が前年比・前期比の横引きだけ、粗利・販管費・営業利益が売上 × 一定率だけ |

エンジンが返す issue はこれ以外の code もある。どれも `message` に直し方を書いている。

## ツールと引数

### model_guide

引数なし。この手引きを返す。

### model_snapshot

| 引数 | 中身 |
|---|---|
| `code` | 銘柄コード（4 字か 5 字） |
| `as_of` | 情報の締切（YYYY-MM-DD か YYYY-MM-DDTHH:MM、JST）。この時刻までに読めた開示だけを使う（必須） |
| `consolidated` | 連結なら true（既定）、個別なら false |

返す JSON: `market`、`quarters`（過去 12 四半期まで）、`guidance`、`latestBsDate`・`period`・`rows`（直近 BS の科目ごとの百万円）。

### model_list

引数なし。モデルのある銘柄と最新の版・作成 AI の一覧。

### model_get

| 引数 | 中身 |
|---|---|
| `code` | 銘柄コード |
| `revision` | 版。省くと最新 |
| `rows` | 返す行 id の配列（ほかのキーは全部返す） |

### model_compute

| 引数 | 中身 |
|---|---|
| `code` | 保存した版を計算する銘柄（`doc` とどちらか 1 つ） |
| `revision` | 版。`code` と一緒に使う |
| `doc` | 保存しない文書をその場で計算する（`meta.code` の銘柄の market・actuals を使う） |
| `scenario` | 当てるシナリオの id |
| `overrides` | `{ 行 id: { 四半期 id か通期 id: 数値 } }`。シナリオの上にさらに当てる（保存しない） |
| `rows` | 内訳・KPI の表に出す行 id（PL アンカーはいつも出る） |
| `sections` | 出す節の名前の配列。省くと全部出す。先頭行と issues はいつも出る |

返す表: 市場（`market`）、論点（`theses`）、PL アンカーの式と根拠（`anchors`）、四半期表（`quarters`、A は実績、E は予想）、通期表（`annuals`）、会社計画差（`guidance`）、バックフィット残差（`backfit`）、バリュエーション（`valuation`）、issues。かっこの中が `sections` に書く名前で、並びはいつもこの順。

### model_put

| 引数 | 中身 |
|---|---|
| `code` | 銘柄コード |
| `doc` | 文書（オブジェクト。文字列にしない） |
| `author_ai` | この版を作った AI 名（毎回書く） |
| `dry_run` | true なら検証と計算だけで保存しない |

### model_patch

| 引数 | 中身 |
|---|---|
| `code` | 銘柄コード |
| `rows` | 丸ごと置き換える・足す行。`after` か `before` に行 id を書くとその隣に置く |
| `delete_rows` | 消す行 id |
| `set` | 丸ごと置き換える上位のキー: `meta`, `horizon`, `theses`, `plAnchors`, `actualOverrides`, `scenarios`（`actualOverrides` は null で消す） |
| `revision` | 読んだ版。最新と違えば 409 `VERSION_MISMATCH` |
| `author_ai` | この版を作った AI 名 |
| `dry_run` | true なら保存しない |

当てる順は `delete_rows` → `rows` → `set`。検証に落ちれば保存せず 422 `MODEL_INVALID`。

## 小さな完全な例

人材サービス（3 月決算）。売上は 稼働人員 × 月単価 × 3 か月、原価は外注（売上連動の変動費）と固定原価、販管費は固定販管費と採用費に分けている。実績四半期にもドライバーを入れているので、`model_compute` でバックフィット残差が出る。

```json
{
  "schemaVersion": "2.0",
  "meta": {"code": "9556", "companyName": "見本株式会社", "asOfDate": "2026-12-11", "fiscalYearEndMonth": 3, "consolidation": "consolidated", "sources": [{"title": "FY27/3 2Q決算説明資料", "date": "2026-11-10", "note": "p.8 人員推移"}]},
  "horizon": {"startQuarter": "2026-1Q", "actualThrough": "2027-2Q", "endQuarter": "2028-4Q", "currentFy": "FY27"},
  "theses": [
    {"id": "hiring", "title": "採用ペースが売上の天井を決める", "hypothesis": "下期の純増が 20 人/Q に戻れば FY28 の稼働人員は 900 人に届く", "evidence": "2Q説明資料 p.8 の採用数と、同業 SES の採用単価の上昇", "nextQuarterCheck": "3Q末の稼働人員が 860 人未満なら FY28 を下げる", "rowIds": ["headcount"]},
    {"id": "outsourcing", "title": "外注比率と固定原価", "hypothesis": "外注比率 60% は変わらず、固定原価だけが人員に遅れて増える", "evidence": "有報の原価明細と同業の外注単価", "nextQuarterCheck": "3Q の粗利率が 34% を割れば外注比率を見直す", "rowIds": ["var_rate", "cogs_fixed"]}
  ],
  "plAnchors": {
    "net_sales": {"formula": "headcount * unit_price * 3", "basis": "稼働人員 × 月単価 × 3 か月"},
    "gross_profit": {"formula": "net_sales - cogs_var - cogs_fixed", "basis": "売上 − 外注原価 − 固定原価"},
    "sga": {"formula": "sga_fixed + recruiting", "basis": "固定販管費 ＋ 採用費"},
    "operating_income": {"formula": "gross_profit - sga", "basis": "粗利 − 販管費"},
    "net_income": {"formula": "operating_income * (1 - tax_rate)", "basis": "営業利益 × (1 − 実効税率)"},
    "eps": {"formula": "net_income * 1000000 / market(\"netShares\")", "basis": "純利益 ÷ 自己株控除後株式数"}
  },
  "rows": [
    {"id": "headcount", "label": "稼働人員", "block": "kpi", "kind": "input", "unit": "count", "agg": "end", "values": {"FY26": 800, "FY27": 850, "FY28": 900}, "basis": "期末の稼働人員（説明資料）"},
    {"id": "unit_price", "label": "月単価", "block": "kpi", "kind": "input", "unit": "jpy_m", "agg": "avg", "values": {"FY26": 1.0, "FY27": 1.05, "FY28": 1.1}, "basis": "1 人あたり月単価"},
    {"id": "var_rate", "label": "外注比率", "block": "kpi", "kind": "input", "unit": "pct", "agg": "avg", "values": {"FY26": 0.6, "FY27": 0.6, "FY28": 0.6}, "basis": "外注原価 ÷ 売上"},
    {"id": "tax_rate", "label": "実効税率", "block": "kpi", "kind": "input", "unit": "pct", "agg": "avg", "values": {"FY26": 0.3, "FY27": 0.3, "FY28": 0.3}, "basis": "法定実効税率"},
    {"id": "cogs_var", "label": "外注原価", "block": "pl_breakdown", "parentAnchor": "gross_profit", "kind": "formula", "unit": "jpy_m", "agg": "sum", "formula": "net_sales * var_rate", "basis": "売上 × 外注比率"},
    {"id": "cogs_fixed", "label": "固定原価", "block": "pl_breakdown", "parentAnchor": "gross_profit", "kind": "input", "unit": "jpy_m", "agg": "sum", "values": {"FY26": 400, "FY27": 420, "FY28": 440}, "basis": "正社員の人件費"},
    {"id": "sga_fixed", "label": "固定販管費", "block": "pl_breakdown", "parentAnchor": "sga", "kind": "input", "unit": "jpy_m", "agg": "sum", "values": {"FY26": 900, "FY27": 920, "FY28": 940}, "basis": "本社費"},
    {"id": "recruiting", "label": "採用費", "block": "pl_breakdown", "parentAnchor": "sga", "kind": "input", "unit": "jpy_m", "agg": "sum", "values": {"FY26": 80, "FY27": 90, "FY28": 100}, "basis": "採用数 × 採用単価"}
  ],
  "scenarios": [
    {"id": "slow", "label": "採用難", "description": "FY28 も人員が増えない場合", "overrides": {"headcount": {"FY28": 850}}}
  ]
}
```
