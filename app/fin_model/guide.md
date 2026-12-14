# 財務モデルの書き方（schemaVersion 2.0）

四半期の PL をドライバーから組み立て、通期・会社計画差・バリュエーションまで計算する JSON の文書を銘柄ごとに作る。株価・株式数・過去の実績・会社計画は書かない。保存・計算時に DB から `market` と `actuals`（`quarters`, `guidance`, `postSaveQuarters`）として入る。

## 作る手順

1. `model_snapshot` に `code` と `as_of`（情報の締切）を渡し、3 か月単独 PL・会社計画・直近 BS・株価を見る。
2. 同業他社・業界統計・マクロなど外部の数字を集め、会社の説明と食い違う点を論点にする。
3. 論点（`theses`）を 2〜4 個書く。`hypothesis` は何が動くと PL のどこが動くか、`evidence` は出所、`nextQuarterCheck` は次の決算で何がどうなら直すか（数字で）。
4. ドライバー行（`rows`）で PL アンカー（`plAnchors`）の式を書く。
   - **定規当てをしない。** 前年比の横引き（`prev(net_sales) * (1 + g)`）や一定の利益率（`net_sales * 0.1`）は `RULER_FORMULA` になる。
   - 売上は「数量 × 単価 × 期間」「受注残 × 消化率」のように、発生（受注・稼働）と認識（検収・期ずれ）が分かる形にする。
   - 費用は固定費と変動費に分け、限界利益（売上 − 変動費）から固定費を引く。
5. `model_put`・`model_patch` は`author_ai` を選ぶ。Gemini は番号なし。他は `author_version` に番号を文字列で渡す。不明なら `model_compute` に `doc` を渡す。初回は `model_put`。422 `MODEL_INVALID` は直して再送。
6. `model_compute` に `code` と `model_key` を渡し、会社計画差・PER・warning を見る。修正は同じ系列を `model_get` で読み `model_patch`。
7. 先頭に「保存後に決算実績が入った四半期」が出たら、`actualThrough` を進め、`nextQuarterCheck` を答え合わせする。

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

上位のキーは `schemaVersion`, `meta`, `horizon`, `theses`, `plAnchors`, `actualOverrides`, `rows`, `scenarios`。1,000,000 バイトまで。

- `meta`: `code`, `companyName`, `asOfDate`（締切日）, `fiscalYearEndMonth`, `consolidation`（`consolidated` か `non_consolidated`）, `sources`（`title`, `date`, `url`, `note`）
- `horizon`: `startQuarter` ≤ `actualThrough` < `endQuarter`。`currentFy` は最初の予想四半期の年度
- `theses`（2〜4 個）: `id`, `title`, 手順 3 の 3 つ, `rowIds`
- `plAnchors`: `{ アンカー: { "formula": 式, "basis": 根拠 } }`
- `actualOverrides`: `{ 四半期 id: { アンカー: { "value": 数値, "reason": 理由 } } }`。DB の実績が組替で使えない期だけ
- `rows`（200 行まで）: `id`, `label`, `block`（`kpi` か、`parentAnchor` の要る内訳の `pl_breakdown`）, `parentId`, `kind`（`input`, `formula`, `subtotal`）, `unit`（`jpy_m`, `jpy`, `pct`, `count`, `days`, `ratio`）, `agg`（通期: `sum`, `end`, `avg`, `formula`）, `values`, `formula`, `allowNull`, `basis`（1〜300 字）, `step`
  - `values` は `{ 期 id: 数値か null }` で、式より優先し、その期の参照も切る（内訳行でも実績は売上・予想は単価に入れれば互いを式で参照できる）。通期キーは書いていない四半期に（`sum` なら ÷4 で）入り、実績期にも入るので、予想だけの仮定は四半期キーで書く
- `scenarios`（0〜5 個）: `id`, `label`, `description`, `overrides`（`{ 行 id: { 期 id: 数値 } }`）

## 数式

四則演算、比較、行 id と関数: `prev(x)`（前の四半期）、`yoy(x)`（前年同期）、`lag(x, n)`、`val(x, "2027-1Q")`、`sum`, `min`, `max`, `abs`, `round(x, digits)`, `if(cond, a, b)`, `and`, `or`, `not`, `coalesce(a, b)`（a が null なら b）、`market("price")`・`market("netShares")`・`market("netCashM")`。

## issue

error は `SCHEMA`（形の誤り）, `UNKNOWN_ROW`, `CYCLE`, `NULL_FORECAST`（予想期の null。`allowNull` で許す）, `DIV_ZERO`。warning は `RULER_FORMULA`（定規当て）、`FORECAST_JUMP`（予想の最初の四半期の売上・粗利・販管費が直前の実績の 0.5 倍未満か 2 倍超。単位やつなぎの誤り）、`HAND_RATIO`（実績が 2 行の比か積と同じ）。`model_patch` の `revision` が古ければ 409 `VERSION_MISMATCH`。直し方は `message` にある。

## 例

人材サービス（3 月決算）。実績期は開示の人員・純増と、その割り算の月単価だけ。予想の人員と純増は `prev` と `yoy` で連鎖する。

```json
{
  "schemaVersion": "2.0",
  "meta": {"code": "9556", "companyName": "見本株式会社", "asOfDate": "2026-12-11", "fiscalYearEndMonth": 3},
  "horizon": {"startQuarter": "2026-3Q", "actualThrough": "2027-2Q", "endQuarter": "2028-4Q", "currentFy": "FY27"},
  "theses": [
    {"id": "hiring", "title": "採用", "hypothesis": "純増が前年同期の 1 割増", "evidence": "説明資料", "nextQuarterCheck": "3Q 末 830 人未満なら下げる", "rowIds": ["net_hires"]},
    {"id": "price", "title": "単価", "hypothesis": "FY28 に 5% 上げ", "evidence": "同業", "nextQuarterCheck": "3Q 1.03 未満なら下げる", "rowIds": ["unit_price"]}
  ],
  "plAnchors": {
    "net_sales": {"formula": "headcount * unit_price * 3", "basis": "人員 × 月単価 × 3"},
    "gross_profit": {"formula": "net_sales * (1 - var_rate)", "basis": "限界利益"},
    "sga": {"formula": "sga_fixed + net_hires * 0.5", "basis": "固定費 ＋ 採用費"},
    "operating_income": {"formula": "gross_profit - sga", "basis": "粗利 − 販管費"},
    "net_income": {"formula": "operating_income * 0.7", "basis": "税率 30%"},
    "eps": {"formula": "net_income * 1000000 / market(\"netShares\")", "basis": "1 株"}
  },
  "rows": [
    {"id": "net_hires", "label": "純増", "block": "kpi", "kind": "formula", "unit": "count", "agg": "sum", "formula": "yoy(net_hires) * (1 + hire_growth)", "values": {"2026-3Q": 12, "2026-4Q": 10, "2027-1Q": 18, "2027-2Q": 15}, "basis": "実績は開示"},
    {"id": "hire_growth", "label": "純増の伸び", "block": "kpi", "kind": "input", "unit": "pct", "agg": "avg", "values": {"2027-3Q": 0.1, "2027-4Q": 0.1, "FY28": 0.1}, "basis": "採用環境"},
    {"id": "headcount", "label": "期末人員", "block": "kpi", "kind": "formula", "unit": "count", "agg": "end", "formula": "prev(headcount) + net_hires", "values": {"2026-3Q": 780, "2026-4Q": 790, "2027-1Q": 808, "2027-2Q": 823}, "basis": "実績は開示"},
    {"id": "unit_price", "label": "月単価", "block": "kpi", "kind": "formula", "unit": "jpy_m", "agg": "avg", "formula": "net_sales / (headcount * 3)", "values": {"2027-3Q": 1.05, "2027-4Q": 1.05, "FY28": 1.1}, "basis": "予想は仮定"},
    {"id": "var_rate", "label": "外注比率", "block": "kpi", "kind": "input", "unit": "pct", "agg": "avg", "values": {"2027-3Q": 0.6, "2027-4Q": 0.6, "FY28": 0.6}, "basis": "原価明細"},
    {"id": "sga_fixed", "label": "固定費", "block": "pl_breakdown", "parentAnchor": "sga", "kind": "input", "unit": "jpy_m", "agg": "sum", "values": {"2027-3Q": 340, "2027-4Q": 340, "FY28": 1400}, "basis": "本社費"}
  ],
  "scenarios": [{"id": "slow", "label": "採用難", "overrides": {"hire_growth": {"FY28": -0.2}}}]
}
```
