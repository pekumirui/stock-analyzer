# 財務モデルの書き方（schemaVersion 2.0）

DB が `market` と `actuals`（`quarters`, `guidance`, `postSaveQuarters`）を補う。

## 次Q単独を先に作る

全モデルで `nextQuarter` に対象期 `quarter` と `drivers`（1〜30件）を必ず書く。下例の各観測を行に結ぶ。月次・受注残・為替・同業は公表日と締切時刻を確認。未発表月は仮定とし、一過性費用・検収ずれを分離。基本は通常の式、`bear`・`bull` は対象期の行を上書き。`model_compute` の `sections=["nextQuarter"]` で前年差・前Q差・営業増減益と3案を照合。

## 作る手順

1. `earnings_detail` に `code` と `as_of` を渡し、3か月と事業別の実績・会社計画を確認。BS は `financial_statements`。実績・株価・株数は計算時に DB から入るので書き写さない。
2. 同業他社・業界統計・マクロなど外部の数字を集め、会社の説明と食い違う点を論点にする。
3. 論点（`theses`）を 2〜4 個書く。`hypothesis` は何が動くと PL のどこが動くか、`evidence` は出所、`nextQuarterCheck` は次の決算で何がどうなら直すか（数字で）。
4. ドライバー行（`rows`）で PL アンカー（`plAnchors`）の式を書く。
   - **定規当てをしない。** 前年比の横引き（`prev(net_sales) * (1 + g)`）や一定の利益率（`net_sales * 0.1`）は `RULER_FORMULA` になる。
   - 売上は「数量 × 単価 × 期間」「受注残 × 消化率」で発生（受注・稼働）と認識（検収・期ずれ）が分かる形にする。
   - 費用は固定費と変動費に分け、限界利益（売上 − 変動費）から固定費を引く。
5. `model_compute` に `doc` は 1 回（説明文は後でよい）。次から `draft` と変更点の `patch`（例 `{"set":{"rows.hire_growth.values.2027-3Q":0.12}}`）。更新は `code` と `patch` から。会社計画差・warning・全案（`scenarios`）を確認。
6. 保存は `model_put` に `draft`。`author_ai` と Gemini 以外は番号を文字列で `author_version` に指定。不明なら試算のみ。`dry_run=true` で検証し、422 `MODEL_INVALID` は直す。確定保存は 1 依頼で同系列 1 回まで。
7. 先頭に「新しい実績」が出たら、`actualThrough` を進め、`nextQuarterCheck` を答え合わせする。

## 書き方の約束

- **実績期（`actualThrough` 以下）の `rows` には、開示から求まる値だけを書く。**
  - 書いてよい: 開示値そのもの、同じ期の開示値どうしの四則演算（テイクレート = 手数料 ÷ 流通総額 など）。
  - 書かない: 半期累計の四半期への按分、売上合計からの引き算の残り、仮定の単価や件数からの逆算。こうした期は空けておく（`null`）。
  - 実績期の PL アンカーは `actualOverrides` か DB の実績で、式は使わない。実績期の行の式は、参照先が `null` なら `null` になる。
- **予想期のストック・数量の行は手打ちにしない。** 期末人員・拠点数・受注残・前受金は `prev(行) + 純増`、季節性のある数量は `yoy(行) * (1 + 成長率)` で組む。`yoy` を使うなら `startQuarter` を 4 四半期以上前から取る。

## 識別子

- 四半期 id は `"YYYY-nQ"`（`YYYY` は決算期末の年）。7 月決算の 2026/8〜10 は `"2027-1Q"`、その年度は `"FY27"`。表は 32 四半期まで。
- PL アンカーは `net_sales`, `gross_profit`, `sga`, `operating_income`, `net_income`, `eps`。`gross_profit` と `sga` は省ける。金額は百万円、`eps` は円。

## 文書の形

`schemaVersion` は 2.0。1,000,000 バイトまで。

- `segments`: 全事業を調べる。`mode` は `disclosed`（開示あり）、`single`（単一と開示本文で確認。全社 1 件）、`manual`（データなし。単一と推定せず説明資料で補う）。`evidence` は区分の出典、`items` の例は `{"name":"サービス他","salesRow":"svc_sales","profitRow":"svc_op","research":"保守契約の増加と人件費","evidence":"説明資料 p.6","nextCheck":"契約数と粗利率","kpiRows":["contracts"]}`
  - `name` は `earnings_detail` の事業名と同じにする。消去・全社は `adjustment=true`（売上が無くても 0 の行を作る）。売上と利益は重複しない `jpy_m`・`sum` の行。単独実績は DB が入れ、欠ける期は出典を `basis` に書いて補う。予想は KPI から作り、調整額も含めて PL に集計する（不一致は `SEGMENT_TOTAL`、未調査は `SEGMENT_COVERAGE`）。`single` は `net_sales` と `operating_income` を直接指定できる
- `meta`: `code`, `companyName`, `asOfDate`（締切日）, `fiscalYearEndMonth`, `consolidation`（`consolidated` か `non_consolidated`）, `sources`（`title`, `date`, `url`, `note`）
- `horizon`: `startQuarter` ≤ `actualThrough` < `endQuarter`。`currentFy` は最初の予想四半期の年度
- `theses`（2〜4 個）: `id`, `title`, 手順 3 の 3 つ, `rowIds`
- `plAnchors`: `{ アンカー: { "formula": 式, "basis": 根拠 } }`
- `actualOverrides`: `{ 四半期 id: { アンカー: { "value": 数値, "reason": 理由 } } }`。DB の実績が組替で使えない期だけ
- `rows`（200 行まで）: `id`, `label`, `block`（`kpi` か、`parentAnchor` の要る内訳の `pl_breakdown`）, `parentId`, `kind`（`input`, `formula`, `subtotal`）, `unit`（`jpy_m`, `jpy`, `pct`, `count`, `days`, `ratio`）, `agg`（通期: `sum`, `end`, `avg`, `formula`）, `values`, `formula`, `allowNull`, `basis`（1〜300 字）, `step`
  - `values` は `{ 期 id: 数値か null }` で、式より優先し、その期の参照も切る（実績期は `null` も同じ）。通期キーは書いていない四半期に（`sum` なら ÷4 で）入り、実績期にも入るので、予想だけの仮定は四半期キーで書く
- `scenarios`（2〜5 個）: `id`, `label`, `description`, `overrides`（`{ 行 id: { 期 id: 数値 } }`）

## 数式

四則演算、比較、行 id と関数: `prev(x)`（前の四半期）、`yoy(x)`（前年同期）、`lag(x, n)`、`val(x, "2027-1Q")`、`sum`, `min`, `max`, `abs`, `round(x, digits)`, `if(cond, a, b)`, `and`, `or`, `not`, `coalesce(a, b)`（a が null なら b）、`market("price")`・`market("netShares")`・`market("netCashM")`。

## issue

error は `SCHEMA`（形の誤り）, `UNKNOWN_ROW`, `CYCLE`, `NULL_FORECAST`（予想期の null。`allowNull` で許す）, `DIV_ZERO`。warning は `RULER_FORMULA`（定規当て）、`FORECAST_JUMP`（最初の予想四半期の売上・粗利・販管費が直前の実績の 0.5 倍未満か 2 倍超）、`HAND_RATIO`（手で割った実績）。元の版が古ければ 409 `VERSION_MISMATCH`。直し方は `message` にある。

## 例

人材サービス（架空）。

```json
{
"schemaVersion":"2.0",
"meta":{"code":"9556","companyName":"見本株式会社","asOfDate":"2026-12-11","fiscalYearEndMonth":3},
"horizon":{"startQuarter":"2026-3Q","actualThrough":"2027-2Q","endQuarter":"2028-4Q","currentFy":"FY27"},
"theses":[{"id":"hiring","title":"採用","hypothesis":"純増が前年同期の 1 割増","evidence":"説明資料","nextQuarterCheck":"3Q 末 830 人未満なら下げる","rowIds":["net_hires"]},
{"id":"price","title":"単価","hypothesis":"FY28 に 5% 上げ","evidence":"同業","nextQuarterCheck":"3Q 1.03 未満なら下げる","rowIds":["unit_price"]}],
"plAnchors":{"net_sales":{"formula":"headcount * unit_price * 3","basis":"人員 × 月単価 × 3"},"gross_profit":{"formula":"net_sales * (1 - var_rate)","basis":"限界利益"},"sga":{"formula":"sga_fixed + net_hires * 0.5","basis":"固定費 ＋ 採用費"},"operating_income":{"formula":"gross_profit - sga","basis":"粗利 − 販管費"},"net_income":{"formula":"operating_income * 0.7","basis":"税率 30%"},"eps":{"formula":"net_income * 1000000 / market(\"netShares\")","basis":"1 株"}},
"rows":[{"id":"net_hires","label":"純増","block":"kpi","kind":"formula","unit":"count","agg":"sum","formula":"yoy(net_hires) * (1 + hire_growth)","values":{"2026-3Q":12,"2026-4Q":10,"2027-1Q":18,"2027-2Q":15},"basis":"実績は開示"},
{"id":"hire_growth","label":"純増の伸び","block":"kpi","kind":"input","unit":"pct","agg":"avg","values":{"2027-3Q":0.1,"2027-4Q":0.1,"FY28":0.1},"basis":"採用環境"},
{"id":"headcount","label":"期末人員","block":"kpi","kind":"formula","unit":"count","agg":"end","formula":"prev(headcount) + net_hires","values":{"2026-3Q":780,"2026-4Q":790,"2027-1Q":808,"2027-2Q":823},"basis":"実績は開示"},
{"id":"unit_price","label":"月単価","block":"kpi","kind":"formula","unit":"jpy_m","agg":"avg","formula":"net_sales / (headcount * 3)","values":{"2027-3Q":1.05,"2027-4Q":1.05,"FY28":1.1},"basis":"予想は仮定"},
{"id":"var_rate","label":"外注比率","block":"kpi","kind":"input","unit":"pct","agg":"avg","values":{"2027-3Q":0.6,"2027-4Q":0.6,"FY28":0.6},"basis":"原価明細"},
{"id":"sga_fixed","label":"固定費","block":"pl_breakdown","parentAnchor":"sga","kind":"input","unit":"jpy_m","agg":"sum","values":{"2027-3Q":340,"2027-4Q":340,"FY28":1400},"basis":"本社費"}],
"scenarios":[{"id":"bear","label":"採用難","overrides":{"hire_growth":{"2027-3Q":-0.25}}},
{"id":"bull","label":"採用加速","overrides":{"hire_growth":{"2027-3Q":0.5}}}],
"nextQuarter":{"quarter":"2027-3Q","drivers":[{"rowId":"hire_growth","published":"2026-12-10","source":"月次人員表","observed":"10〜11月純増9人","assumption":"12月4人を加え前年12人比約1割増","invalidate":"12月純増2人以下"}]}
}
```
