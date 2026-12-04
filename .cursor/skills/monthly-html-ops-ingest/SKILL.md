---
name: monthly-html-ops-ingest
description: >
  stock-analyzer の IR HTML 月次を本番の monthly_* MCP で運用として入れる。アーカイブ / 年次 URL での暦年の
  ギャップ埋め（2024 年 1〜2 月や上期・下期の欠け）、複数の表の結合、パーサーの as_of の上書き、
  エイリアス追加後のゴースト行の付け替えに使う。ウェーブの終わりにはペアレビューを別のエージェントに頼み、自分では証明しない。
---

# IR HTML 月次の運用取込

本番の MCP（`monthly_*`）へ入れる運用の手順だけ。設計の正本は `docs/jobs/monthly.md` / `docs/screen/monthly.md` / `docs/jobs/monthly_labels.md`。トラップは [gotchas.md](gotchas.md)。

使うとき: `config/monthly/ir_monthly.json` の HTML 発行体で欠けた暦月を埋める。GitHub Issue（#180 の型）でウェーブを追う。エイリアスや正規化を出したあと古い行名を消す。

対象外: パーサー修正（別 PR）、TDnet PDF、XBRL、画面の確認（`verify-stock-analyzer`）。合否の判定は `.cursor/skills/monthly-html-pair-review/SKILL.md` で、ここではしない。

## パイプライン

1. ライブ HTML（年次 / アーカイブ URL）を手元で `parse_issuer`（`jobs/monthly/html_issuers/`）する
2. 必要ならペイロードを手で直す（`as_of`、月、要素名、表の結合）
3. `plan_column_years` で、POST 前に暦年を証明する
4. 重なるセルは `monthly_get` と突き合わせる
5. `monthly_ingest` で UPSERT する
6. `monthly_get` で確かめる
7. ウェーブが終わったらペアレビューを起動する（下の節）

## 厳守

- パーサーの `as_of` を信じきらない。ライブ HTML で会計年度が証明できれば `as_of` / ラベルを上書きする（かっぱ寿司）。パーサーのバグがあっても取り込みは止めない
- エイリアスを足しても、保存済みの行は付け替わらない。マージしたら Actions の Monthly names を plan → apply で流す
- 新しいデータに year 付きの PUT をしない（`monthly_put_values` は訂正だけ）
- 件数の行を入れたら、件数の語を `config/monthly/issuer_metrics.json` に足す（コードの PR）
- 取り込んだエージェントはウェーブの完了を証明しない。網羅・数値の抜き打ち・表記揺れの判定を自分で書くのは自己証明で、不合格

止まって聞く（POST しない）:

- `as_of` / 暦年の対応が分からない（かっぱ寿司型）
- 単位がおかしい（件数なのに `yoy_pct`。ワタミ型）
- アーカイブが 404 で、その月を証明する別の URL が無い
- マージすると等しくない値がぶつかる
- ブランド・スコープの名前の判断が要る（マックスバリュ関東 と イオンフードスタイル、アルペンのような二重スコープ）。ブランド名の変更はマージしない

## POST 前のチェックリスト

```
- [ ] ソース URL を取った。パース結果に要る月がある
- [ ] 本番の statements（または既知の情報）で fy_end を確かめ、plan_column_years を出した
- [ ] as_of を自分で選んだ（パーサーの既定か上書き）。うるう日も可（2024-02-29）
- [ ] 要素名が DB の最終形と一致する（alias が本番にまだ無いなら、ゴーストの接頭辞を付けずにきれいな名前を送る）
- [ ] parse_issuer（alias は POST の中だけで効くので、比べるなら alias 後）の element / unit / 暦月の値が、POST する JSON と投入後の monthly_get に一致する。ずれたらパーサー修正か alias、または POST 名を直す
- [ ] monthly_get と重なるセルに、ぶつかる非 null が無い（一致を証明したあとだけ force）
- [ ] 新しいセルに year 付きの PUT をしていない
- [ ] Issue コメント: URL、as_of、割り当てる年、何を埋めるか
- [ ] ウェーブのあと、ペアレビューを起動した
```

## ギャップ埋め

1. 銘柄ごとに、2024 年から今年までの `monthly_get` を取り、欠けた月を挙げる
2. アーカイブ / 年次 URL を探す（`index_url` だけでなく）。cron は銘柄ごとに最新の 1 ファイルしか入れないので、同じ URL を上書きする発行体はバックフィルできない
3. パース → `plan_column_years`。「2024」のページが 1〜2 月を暦年 2025 に載せるなら、暦年 2024/1〜2 は前の年度のページから取る
4. 複数の表（上期と下期）は POST 前にマージする。パーサーは表を 1 つしか持たない
5. `monthly_ingest` で POST し、`monthly_get` で確かめる
6. 「2024」のページのウェーブのあと、2024 年の 1〜12 月をもう一度見る（最初のウェーブでは 1〜2 月や下期が空のまま残りやすい）
7. ペアレビューを起動する。これなしで Issue をクローズしない

## ペアレビューの起動（必須）

親（このスキルを動かすエージェント）はレビューをしない。`monthly-html-pair-review` を自分で読んで埋めるのも自己証明。ユーザーが「自分がレビューする」と明示したときだけ省ける。そのときは Issue に「ペアレビュー未実施」と書き、クローズしない。

ギャップ埋めでも表記揺れ消しでも、POST と投入後の `monthly_get` が終わったら:

1. Cursor の `Task` を呼ぶ。`subagent_type`: `generalPurpose`。`run_in_background` は使わない（子の pass / fail を待つ）。`environment`: `cloud` にしない
2. `description`: `Pair-review monthly HTML`（銘柄が少なければ code を足してよい）
3. `prompt` の最初の行: `Read .cursor/skills/monthly-html-pair-review/SKILL.md then follow it. Do not ingest, POST, PUT, or DELETE.`
4. 同じ `prompt` に、pair-review の「必須の引数」の表をすべて書く（子は親の会話を見ない）
5. 子が pass / fail と報告を返すまで Issue をクローズしない。不合格なら追加の POST もクローズもせず、残件を Issue に書く
6. 子の報告を Issue コメントにする

## 表記揺れを消す

1. 規則の証明: `issuer_aliases` に対して単独で正規化してみる（grep / 手元で適用）
2. 規則が無ければ小さな PR（エイリアスか正規化）と `docs/jobs/monthly_labels.md` の 1 行
3. 本番での運用（エイリアスは古い行を付け替えない）:
   - src と dst で同じ月がぶつからないか見る
   - 要るなら dst を `monthly_add_element`（近い名前なら `force`）
   - `monthly_put_values` で写す → src を null にする → 空になった src を `monthly_delete_element`
4. 全社と全店を 1 つにしない（全社 ≠ 全店）。アルペンは両方残す。USMH のゴースト `全店` → `全社` は、HTML が全社だけのときに限る
5. マージが終わったらペアレビューを起動する
