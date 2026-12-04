---
name: monthly-html-pair-review
description: >
  stock-analyzer の IR HTML 月次ウェーブの 2 回目の確認（ペアレビュー）。網羅・数値・parse との一致・表記揺れを
  本番の monthly_get とソース HTML で確かめ、pass / fail を返す。書き込みはしない。
  monthly-html-ops-ingest のウェーブのあと親が Task で起動したとき、またはユーザーがペアレビューを頼んだときに使う。
disable-model-invocation: true
---

# IR HTML 月次ペアレビュー

チェック項目の正本はこのファイル。取込の手順は `.cursor/skills/monthly-html-ops-ingest/SKILL.md`、トラップは同じフォルダの `gotchas.md`。行名の規則は `docs/jobs/monthly_labels.md`。

対象外: ギャップ埋め、`monthly_ingest`、エイリアス追加の PR、パーサー修正。

## 厳守

- 自分がレビュー担当。さらに別のペアレビューを起動しない
- 読むだけ。MCP は `monthly_get` / `monthly_list` / `monthly_get_doc` / `monthly_publications` と、手元の `parse_issuer` だけ使う
- 親（取り込んだエージェント）の自己証明を信用しない。`monthly_get` とソースを自分で取り直す
- 2024 年から今年までのどれかの年を見ていなければ不合格
- ブランド名の変更をマージしない（報告だけ）。単位が怪しければ不合格にして止める

## 最初の行動

1. このファイルを読み終える。親のプロンプトより、ここの判定基準を先に使う
2. 親またはユーザーから次をそろえる。欠けていて推測できなければ、不合格にして質問で止める

| 必須の引数 | 内容 |
|---|---|
| codes | ウェーブで触った銘柄（5 桁） |
| urls | ソース HTML（ライブ / アーカイブ） |
| as_of | 投入に使った日付 |
| year mapping | `plan_column_years` の結果、または fy_end と months |
| posted JSON | POST したペイロード、または同じ element / unit / 暦月の値 |
| years | 2024 年から今年まで |
| blockers | 証明済みの 404 / アーカイブなし（あれば） |

## 手順

1. 触った銘柄ごとに、各年の `monthly_get` を取る
2. ソース HTML を取り、手元で `parse_issuer` する。行名は `_canonical_element`（`app/api/monthly/_common.py`）と同じ変換を通してから比べる
3. 必要なら `plan_column_years` で暦年を再現し、親の年の割り当てを確かめる
4. 下の 4 項目をすべて埋める。1 つでも欠ければ不合格
5. 親へ pass / fail と報告テンプレートを返す。Issue コメントも同じ形

## 網羅（必須）

銘柄 × 年ごとに、値のある月・欠けた月・空で想定どおりか（未開示 / アーカイブなし）を書く。最初のウェーブのあと 2024 は欠けやすい。Issue に証明済みのブロッカー（404、アーカイブなし）が無い限り、2024/1〜2 や 2024 全体の欠損は欠陥。

## 数値の一致（必須）

月があるだけでは足りない。DB の値をソース HTML（または POST した JSON）と抜き打ちで比べる。

- 序盤・中盤・終盤の月を 1 つずつ。隣の年度のページから埋めたなら暦年の 1〜2 月も
- 同じ要素・同じ暦月で、DB の値 == ソース。`yoy_pct` は保存時に形が変わる（`coerce_monthly_storage`）
- 不一致、ソースに数値があるのに null、年の割り当て違い（2024 の値が 2025 に入った）は不合格

## parse ↔ monthly_get の一致（必須）

- 同じ暦月・同じ最終 element 名・同じ unit で値が一致する
- パーサーだけにある行、DB だけにある双子・ゴースト行があれば不合格（意図的な運用マージの途中なら Issue に残件を書く）
- cron の `.ingest.json` を再パースしたなら、その JSON の element も alias 後に DB の最終形と一致する

## 表記揺れなし（必須）

銘柄 × 年のすべての `element` 名を挙げる。同じ指標が 2 つの名前の下にある、または消えるはずの接頭辞が残っていれば不合格。

- 1 行になるべきスコープの双子（例: HTML が全社だけなのに `全店` と `全社`、USMH）。HTML に本当に両方あるとき（アルペン）は不合格にしない
- 接頭辞の残り: `売上（%）`、`U.S.M.H`
- 1 年の中で月をまたいでブランド名が変わった 2 つの名前（例: マックスバリュ関東 と イオンフードスタイル）。報告するが自動でマージしない。質問する
- 同じ指標の月が双子の行に分かれている（名前 A に 3〜8 月、名前 B に 1〜2 月）
- 単位がまともか（件数の行が `yoy_pct` になっていないか）

## 報告テンプレート

```
# pair-review: <codes>

Verdict: pass | fail

## 網羅
| code | year | 値のある月 | 欠損 | 空で想定どおりか |
|---|---|---|---|---|

## 数値サンプル
- code / year-month / element / source / db / match?

## parse ↔ monthly_get
- 一致した最終 element 名 / unit
- パーサーだけ / DB だけの行

## element 名
- code × year の名前の一覧
- 双子・ゴースト: なし | あり（名前）

## ブロッカー
- 証明済みの 404 / 判断が要るブランド変更 / なし
```
