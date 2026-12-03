# 状態遷移（行の状態を持つ列）

手書き。値の一覧は機能別のスキーマページ（[XBRL スキーマ](xbrl.md) など）にある。ここにはコードが実際に書き換える遷移だけを置く。`[*]` は行の新規作成か、列を NULL に戻す先。条件は図のラベルでなく表を正とする。図と Enum・表と根拠の関数のずれ、状態を持つ列の書き漏れは `tests/nonfunctional/test_state_diagrams.py` が見つける。遷移はコードから抜き出せないので、状態を書く実装を変えたら手で直す。

## xbrl_filings.parse_status

開示書類 1 件ごとのパース進捗を表す列であり、TDnet の短信 ZIP・EDINET の報告書・TDnet の短信 PDF の 3 経路が共通で使用する。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> pending: 取込を始める
  [*] --> failed: EDINET で本体が 404
  pending --> parsed: 本表を保存
  pending --> skipped: iXBRL が無い
  pending --> failed: 読めない
  parsed --> pending: 読み直す
  failed --> pending: 読み直す
  skipped --> pending: 読み直す
  parsed --> skipped: EDINET で取下げ
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `pending` | 新規開示の取り込みを開始する（既存行を再取り込みするときも一旦 `pending` に戻す） | `app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/pdf/__init__.py` `_upsert` |
| `[*]` | `failed` | EDINET の書類本体（`type=1`）が `404` を返したとき、新規行を `failed` で記録する | `app/edinet/xbrl.py` `store_missing` |
| `pending` | `parsed` | fact の保存が完了したとき（ZIP 経路も PDF 経路も同じ保存関数を通る） | `app/xbrl/store.py` `store_package` |
| `pending` | `skipped` | ZIP 内に iXBRL ファイルが含まれないとき（`no-ixbrl`） | `app/xbrl/store.py` `parse_zip_into_filing` |
| `pending` | `failed` | 抽出できた fact が 0 件（`no-facts`）、取り込み中に例外が発生、または PDF の版式を解釈できないとき | `app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `mark_failed`<br>`app/xbrl/pdf/__init__.py` `_sync` |
| `parsed` | `pending` | `--reparse` 指定時、TDnet ZIP の SHA-256 が変化したとき、または PDF の指紋変化・再パース指定時 | `app/xbrl/jobs.py` `_plan_row`<br>`app/edinet/xbrl.py` `pending_documents`<br>`app/xbrl/pdf/__init__.py` `_sync` |
| `failed` | `pending` | `--retry-failed` または `--reparse` 指定時（PDF は指紋変化・再パース指定時） | `app/xbrl/jobs.py` `_plan_row`<br>`app/edinet/xbrl.py` `pending_documents`<br>`app/xbrl/pdf/__init__.py` `_sync` |
| `skipped` | `pending` | `--reparse` 指定時、または ZIP の SHA-256 が変化したとき | `app/xbrl/jobs.py` `_plan_row`<br>`app/edinet/xbrl.py` `pending_documents` |
| `parsed` | `skipped` | EDINET で取下げ・不開示になった書類を正規化層から外すとき（`parse_error` に `withdrawn` を記録） | `app/edinet/xbrl.py` `retract` |

## briefing_extracts.status

決算説明資料 1 冊を Anthropic Batch API に投入してページ要約・数値表を抽出する進捗を表す。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> submitted: Batch に出す
  submitted --> done: 1 ページでも読めた
  submitted --> failed: 読めなかった
  done --> submitted: 読み直す
  failed --> submitted: 読み直す
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `submitted` | Batch API へリクエストを送信し、`submitted` で行を作成する | `app/market/briefing_batch.py` `submit` |
| `submitted` | `done` | バッチ結果を取得し、少なくとも 1 ページがエラーなく読み取れたとき | `app/market/briefing_batch.py` `store_document` |
| `submitted` | `failed` | 全ページがエラーになったとき、または元の PDF を読み取れないとき | `app/market/briefing_batch.py` `store_document`<br>`app/market/briefing_batch.py` `collect` |
| `done` | `submitted` | `redo` 指定で再抽出に回すとき（現在 `submitted` のまま結果待ちの資料は対象外） | `app/market/briefing_batch.py` `pending_documents`<br>`app/market/briefing_batch.py` `submit` |
| `failed` | `submitted` | `redo` 指定で再抽出に回すとき | `app/market/briefing_batch.py` `pending_documents`<br>`app/market/briefing_batch.py` `submit` |

## xbrl_job_runs.status

XBRL 系バッチ（`xbrl_parse`・`xbrl_normalize`・`edinet_xbrl`）の 1 回ごとの実行結果を表す。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> running: 始める
  running --> success: エラー 0 件
  running --> failed: エラーあり
  running --> skipped: EDINET が保守中
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `running` | バッチ開始時に実行記録行を作成する | `app/xbrl/jobs.py` `start_run` |
| `running` | `success` | エラー 0 件で最後まで完了したとき | `app/xbrl/jobs.py` `run_parse`<br>`app/xbrl/jobs.py` `run_normalize`<br>`jobs/edinet/edinet_xbrl.py` `main` |
| `running` | `failed` | 処理中にエラーが 1 件以上発生したとき | `app/xbrl/jobs.py` `run_parse`<br>`app/xbrl/jobs.py` `run_normalize`<br>`jobs/edinet/edinet_xbrl.py` `main` |
| `running` | `skipped` | EDINET API がメンテナンス中のため実行を見送ったとき | `jobs/edinet/edinet_xbrl.py` `main` |

プロセス異常終了などで `finish_run` に到達しなかった行は `running` のまま残る（後から別状態へ進める回収処理は設けていない）。

## xbrl_filings.documents_status

短信 ZIP の原文 HTML を `xbrl_documents` に入れたかを表す。行を作った時点では NULL。同じ値への上書きは矢印にしない。NULL に戻す代入は無い。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> stored: HTML がある
  [*] --> empty: HTML が 0 件
  stored --> empty: 読み直して 0 件
  empty --> stored: 読み直して HTML がある
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `stored` | パース直後（`parse_status` が `skipped` でも）か、原文がまだ無く `empty` でもない filing を埋め直したとき、ZIP に表示用 HTML がある | `app/xbrl/documents.py` `store_documents`<br>`app/xbrl/jobs.py` `_store_documents_logged`<br>`app/xbrl/documents.py` `fill_missing_documents` |
| `[*]` | `empty` | 同じ呼び出しで、表示用 HTML が 0 件（毎時の埋め直しは `empty` を対象にしない） | `app/xbrl/documents.py` `store_documents`<br>`app/xbrl/jobs.py` `_store_documents_logged`<br>`app/xbrl/documents.py` `fill_missing_documents` |
| `stored` | `empty` | パースをやり直して `store_documents` が再び 0 件だったとき。埋め直しは `xbrl_documents` が残っている行を選ばない | `app/xbrl/documents.py` `store_documents`<br>`app/xbrl/jobs.py` `_store_documents_logged` |
| `empty` | `stored` | パースをやり直して HTML が見つかったとき。埋め直しは `empty` を選ばないので、この矢印はパース経路だけ | `app/xbrl/documents.py` `store_documents`<br>`app/xbrl/jobs.py` `_store_documents_logged` |

## xbrl_filings.presentation_status

財務 3 表に当たる表示リンクを読めたかを表す。行を作った時点では NULL。右向きの `[*]` は commit された NULL 戻しで、行は残る。同じ値への上書きは矢印にしない。`delete_filing_payload` が NULL にしても、同じトランザクションで `store_package` まで進めば観測できるのは書き終えた値である。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  direction LR
  [*] --> ok: 3 表の区分がある
  [*] --> none: 区分が無い
  [*] --> failed: 表示リンクが読めない
  [*] --> gone: ZIP が無い
  ok --> none: 区分が無くなった
  ok --> failed: 読めなくなった
  ok --> [*]: NULL に戻す
  none --> ok: 区分が付いた
  none --> failed: 読めなくなった
  none --> [*]: NULL に戻す
  failed --> ok: 区分が付いた
  failed --> none: 区分が無い
  failed --> [*]: NULL に戻す
  gone --> ok: 読み直して区分がある
  gone --> none: 読み直して区分が無い
  gone --> failed: 読み直して読めない
  gone --> [*]: NULL に戻す
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `ok` | ZIP のパース成功、または backfill が NULL の `parsed` を読んだとき、表示リンクに 3 表の区分がある。PDF の成功はここを通らない | `app/xbrl/store.py` `store_package`<br>`app/xbrl/store.py` `store_presentation`<br>`app/xbrl/presentation_backfill.py` `fill_one` |
| `[*]` | `none` | 表示リンクは読めたが 3 表の区分が無い。PDF の成功は `_kept` が `presentation` を落とすので常にここ。backfill が空の区分を書いたときもここ | `app/xbrl/store.py` `store_package`<br>`app/xbrl/store.py` `store_presentation`<br>`app/xbrl/pdf/__init__.py` `_sync`<br>`app/xbrl/presentation_backfill.py` `fill_one` |
| `[*]` | `failed` | ZIP の表示リンク読み取りが例外で `None` になったとき、または backfill が ZIP バイトを読めず `redo` ではないとき（`_mark` は一旦空リストで `store_presentation` してから `failed` を上書きする。commit されるのは `failed`） | `app/xbrl/store.py` `store_package`<br>`app/xbrl/store.py` `store_presentation`<br>`app/xbrl/parser.py` `_read_presentation`<br>`app/xbrl/presentation_backfill.py` `_mark`<br>`app/xbrl/presentation_backfill.py` `fill_one` |
| `[*]` | `gone` | backfill が ZIP を入手できず（ファイルが無い、EDINET が 404 で退避も無い）、`redo` ではないとき。`ok` のやり直しでは印を変えない | `app/xbrl/presentation_backfill.py` `_mark`<br>`app/xbrl/presentation_backfill.py` `fill_one` |
| `ok` | `none` | ZIP を読み直し、区分が無くなった。直前の値は見ない。PDF の成功も `none` を書くが、PDF 行が `ok` になる経路は無い | `app/xbrl/store.py` `store_package`<br>`app/xbrl/jobs.py` `parse_manifest_row` |
| `ok` | `failed` | ZIP を読み直し、表示リンクが読めなかった | `app/xbrl/store.py` `store_package`<br>`app/xbrl/parser.py` `_read_presentation`<br>`app/xbrl/jobs.py` `parse_manifest_row` |
| `ok` | `[*]` | `store_package` まで行かずに commit した。iXBRL が無い、fact が 0 件、パースが例外、PDF の版式を解釈できない、EDINET の取下げ | `app/xbrl/store.py` `delete_filing_payload`<br>`app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `mark_failed`<br>`app/xbrl/pdf/__init__.py` `_sync`<br>`app/edinet/xbrl.py` `retract` |
| `none` | `ok` | ZIP を読み直し、3 表の区分が付いた。backfill は `none` を選び直さない | `app/xbrl/store.py` `store_package`<br>`app/xbrl/jobs.py` `parse_manifest_row` |
| `none` | `failed` | ZIP を読み直し、表示リンクが読めなかった | `app/xbrl/store.py` `store_package`<br>`app/xbrl/parser.py` `_read_presentation`<br>`app/xbrl/jobs.py` `parse_manifest_row` |
| `none` | `[*]` | `ok` と同じく、`store_package` の前で commit した | `app/xbrl/store.py` `delete_filing_payload`<br>`app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `mark_failed`<br>`app/xbrl/pdf/__init__.py` `_sync`<br>`app/edinet/xbrl.py` `retract` |
| `failed` | `ok` | ZIP を読み直し、3 表の区分が付いた。backfill は `failed` を選び直さない | `app/xbrl/store.py` `store_package`<br>`app/xbrl/jobs.py` `parse_manifest_row` |
| `failed` | `none` | ZIP を読み直し、区分が無い | `app/xbrl/store.py` `store_package`<br>`app/xbrl/jobs.py` `parse_manifest_row` |
| `failed` | `[*]` | `ok` と同じく、`store_package` の前で commit した | `app/xbrl/store.py` `delete_filing_payload`<br>`app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `mark_failed`<br>`app/xbrl/pdf/__init__.py` `_sync`<br>`app/edinet/xbrl.py` `retract` |
| `gone` | `ok` | ZIP を読み直し、3 表の区分が付いた。backfill の `redo` は `ok` だけを選び、`gone` は対象外 | `app/xbrl/store.py` `store_package`<br>`app/xbrl/jobs.py` `parse_manifest_row` |
| `gone` | `none` | ZIP を読み直し、区分が無い | `app/xbrl/store.py` `store_package`<br>`app/xbrl/jobs.py` `parse_manifest_row` |
| `gone` | `failed` | ZIP を読み直し、表示リンクが読めなかった | `app/xbrl/store.py` `store_package`<br>`app/xbrl/parser.py` `_read_presentation`<br>`app/xbrl/jobs.py` `parse_manifest_row` |
| `gone` | `[*]` | `ok` と同じく、`store_package` の前で commit した。PDF の `_sync` は `source='tdnet_pdf'` だけなので、backfill が `gone` にした `tdnet` / `edinet` の行は通らない | `app/xbrl/store.py` `delete_filing_payload`<br>`app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `mark_failed`<br>`app/edinet/xbrl.py` `retract` |

## tdnet_pdf_documents.status

IR BANK の TDnet PDF を HTML にできたかを表す。`ok` と `missing` は取り込みの対象に戻らない。同じ値への上書きは矢印にしない。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> ok: HTML にできた
  [*] --> missing: PDF が 404
  [*] --> failed: 取得か変換に失敗
  failed --> ok: 取り直して HTML にできた
  failed --> missing: 取り直して 404
  missing --> ok: 手元の HTML を ok で上書き
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `ok` | 新規の開示で PDF を HTML にできたとき。検証用の `put_html` も、行が無ければ `ok` で作る | `jobs/xbrl/tdnet_pdf_ingest.py` `ingest_one`<br>`tools/tdnet_pdf/verify_financials.py` `put_html` |
| `[*]` | `missing` | 新規の開示で IR BANK が 404 のとき | `jobs/xbrl/tdnet_pdf_ingest.py` `_mark`<br>`jobs/xbrl/tdnet_pdf_ingest.py` `run` |
| `[*]` | `failed` | 新規の開示で PDF ではない、途中までの PDF、変換例外のとき | `jobs/xbrl/tdnet_pdf_ingest.py` `_mark`<br>`jobs/xbrl/tdnet_pdf_ingest.py` `run` |
| `failed` | `ok` | `--retry-failed` で再び取りに行き HTML にできたとき。`put_html` は、`failed` の行を `ok` で上書きする | `jobs/xbrl/tdnet_pdf_ingest.py` `ingest_one`<br>`jobs/xbrl/tdnet_pdf_ingest.py` `targets`<br>`tools/tdnet_pdf/verify_financials.py` `put_html` |
| `failed` | `missing` | `--retry-failed` で再び取りに行き 404 のとき | `jobs/xbrl/tdnet_pdf_ingest.py` `_mark`<br>`jobs/xbrl/tdnet_pdf_ingest.py` `targets` |
| `missing` | `ok` | 取り込みは `missing` を取り直さない。`put_html` だけが、既存行を `ok` で上書きする | `tools/tdnet_pdf/verify_financials.py` `put_html` |

## monthly_publications.basis

銘柄 × 暦年 × 月の最初の公表日が、どの出どころの日付かを表す。あとから訂正しても、より遅い日付では置き換えない。日付がある行を `unknown` に戻すことはない。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> tdnet: 新規の月
  [*] --> ir_page: 新規の月
  [*] --> first_seen: 新規の月
  [*] --> unknown: 新規の月
  unknown --> tdnet: 日付が付く
  unknown --> ir_page: 日付が付く
  unknown --> first_seen: 日付が付く
  first_seen --> tdnet: 同じ日かより前
  first_seen --> ir_page: 同じ日かより前
  ir_page --> tdnet: 同じ日かより前
  tdnet --> ir_page: より前のページ日付
  tdnet --> first_seen: 同じ確かさでより前
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `tdnet` | その月の最初の行を TDnet の開示日で作る | `app/monthly/publications.py` `note` |
| `[*]` | `ir_page` | その月の最初の行をページ・URL・表計算・JSON の暦日で作る | `app/monthly/publications.py` `note` |
| `[*]` | `first_seen` | その月の最初の行を、バッチが月を最初に見た日で作る | `app/monthly/publications.py` `note` |
| `[*]` | `unknown` | その月の最初の行を、日付が無い理由付きで作る | `app/monthly/publications.py` `note` |
| `unknown` | `tdnet` | 日付の無い行に、TDnet の開示日が来る | `app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `unknown` | `ir_page` | 日付の無い行に、ページ上の暦日が来る | `app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `unknown` | `first_seen` | 日付の無い行に、最初に見た日が来る | `app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `first_seen` | `tdnet` | より確かな開示日、または同じ確かさで同じ日かより前の開示日が来る | `app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `first_seen` | `ir_page` | より確かなページの暦日、または同じ確かさで同じ日かより前の暦日が来る | `app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `ir_page` | `tdnet` | 同じ確かさで、同じ日かより前の TDnet 開示日が来る | `app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `tdnet` | `ir_page` | 同じ確かさで、開示日より前のページ上の暦日が来る | `app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `tdnet` | `first_seen` | 同じ確かさで、開示日より前の観測日が来る | `app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |

取得日（`first_seen` は `estimated`）は、題名から特定した `exact` の開示日が後でも置き換わらない。

## monthly_publications.confidence

その日付を、どの確かさでその月に結び付けたかを表す。`exact` は題名の年月かページの暦日、`estimated` は月末から 45 日以内の開示か取得日、`unknown` は日付が無い。より低い確かさへは戻さない。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> exact: 新規の月
  [*] --> estimated: 新規の月
  [*] --> unknown: 新規の月
  unknown --> exact: 題名かページの暦日
  unknown --> estimated: 推定か取得日
  estimated --> exact: 題名かページの暦日
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `exact` | 題名の年月かページの暦日で行を作る | `app/monthly/publications.py` `note` |
| `[*]` | `estimated` | 45 日以内の開示、または取得日で行を作る | `app/monthly/publications.py` `note` |
| `[*]` | `unknown` | 日付の無い行を作る | `app/monthly/publications.py` `note` |
| `unknown` | `exact` | 日付の無い行に、題名かページの暦日が来る | `app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `unknown` | `estimated` | 日付の無い行に、推定か取得日が来る | `app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `estimated` | `exact` | 推定や取得日の行に、題名かページの暦日が来る。推定の方が早くても `exact` が勝つ | `app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |

## briefing_documents.storage

決算説明資料の PDF が VPS の `data/briefing` にあるか、OneDrive に移したかを表す。OneDrive の行は取り込みが取り直さないので、手元へ戻す矢印は無い。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> local: 手元に保存
  [*] --> onedrive: 古い資料を直接 OneDrive へ
  local --> onedrive: OneDrive へ移した
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `local` | TDnet・会社のページ・IR BANK から PDF を `data/briefing` に保存して索引を作る | `app/market/briefing_store.py` `record_briefing`<br>`jobs/market/tdnet_briefing_r2.py` `index_saved`<br>`jobs/market/homepage_briefing.py` `fetch_issuer` |
| `[*]` | `onedrive` | IR BANK の古い資料を手元に置かず OneDrive へ送り、届いたものだけ索引を作る | `tools/briefing/irbank_ingest.py` `_ship_old`<br>`tools/briefing/irbank_ingest.py` `_index` |
| `local` | `onedrive` | `briefing_offsite` が OneDrive へ移し、`rclone check` で一致したとき | `jobs/market/briefing_offsite.py` `_run_once`<br>`app/market/briefing_store.py` `mark_storage` |

## edinet_archives.status

EDINET の書類 ZIP を OneDrive 退避用に `data/edinet` へ保存したかを表す。退避の backfill は記録のある書類を選ばないので、`saved` から `gone` へは進まない。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> saved: ZIP を保存
  [*] --> gone: EDINET が 404
  gone --> saved: あとで取れた
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `saved` | 取込か backfill が EDINET から正しい ZIP を取れたとき | `app/edinet/archive.py` `download`<br>`app/edinet/archive.py` `backfill`<br>`app/edinet/archive.py` `save` |
| `[*]` | `gone` | backfill で EDINET が 404 を返したとき | `app/edinet/archive.py` `backfill`<br>`app/edinet/archive.py` `mark_gone` |
| `gone` | `saved` | 取込が同じ書類を取り直して ZIP が取れたとき（`download` は印を見ない） | `app/edinet/archive.py` `download`<br>`app/edinet/archive.py` `save` |

## edinet_buybacks.parse_status

自己株券買付状況報告書 1 件の読み取り結果。`meta` は取得状況を省いた書類。`parsed` と `meta` は `--reparse`、`failed` は `--retry-failed` か `--reparse` でだけ読み直す。保存期間を過ぎて退避も無い書類は `failed` で記録する。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> parsed: 読めた
  [*] --> meta: 取得状況が省略
  [*] --> failed: 読めない・取れない
  parsed --> meta: 読み直す
  parsed --> failed: 読み直す
  meta --> parsed: 読み直す
  meta --> failed: 読み直す
  failed --> parsed: 読み直す
  failed --> meta: 読み直す
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `parsed` | 新しい書類を読めたとき | `app/edinet/buybacks.py` `ingest_document`<br>`app/edinet/buybacks.py` `report_row` |
| `[*]` | `meta` | 新しい書類を読めたが、取得状況が省かれていたとき | `app/edinet/buybacks.py` `ingest_document`<br>`app/edinet/buybacks.py` `report_row` |
| `[*]` | `failed` | 読めない、404、保存期間を過ぎて退避が無いとき | `app/edinet/buybacks.py` `store_failed`<br>`app/edinet/buybacks.py` `mark_outside_window` |
| `parsed` | `meta` | `--reparse` で読み直し、取得状況が省かれていたとき | `app/edinet/buybacks.py` `pending_documents`<br>`app/edinet/buybacks.py` `report_row` |
| `parsed` | `failed` | `--reparse` で読み直して読めなかったとき | `app/edinet/buybacks.py` `pending_documents`<br>`app/edinet/buybacks.py` `store_failed` |
| `meta` | `parsed` | `--reparse` で読み直し、取得状況が読めたとき | `app/edinet/buybacks.py` `pending_documents`<br>`app/edinet/buybacks.py` `report_row` |
| `meta` | `failed` | `--reparse` で読み直して読めなかったとき | `app/edinet/buybacks.py` `pending_documents`<br>`app/edinet/buybacks.py` `store_failed` |
| `failed` | `parsed` | `--retry-failed` か `--reparse` で読めたとき | `app/edinet/buybacks.py` `pending_documents`<br>`app/edinet/buybacks.py` `report_row` |
| `failed` | `meta` | `--retry-failed` か `--reparse` で読め、取得状況が省かれていたとき | `app/edinet/buybacks.py` `pending_documents`<br>`app/edinet/buybacks.py` `report_row` |

## edinet_tender_offer_docs.parse_status

公開買付の書類 1 件の読み取り結果。`meta` は本文を読まない書類種別で、種別は変わらないので `parsed` / `failed` と行き来しない。読み直しの指定は `edinet_buybacks.parse_status` と同じ。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> parsed: 読めた
  [*] --> meta: 本文を読まない種別
  [*] --> failed: 読めない・取れない
  parsed --> failed: 読み直す
  failed --> parsed: 読み直す
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `parsed` | 本文を読む種別の書類を読めたとき | `app/edinet/tender_offers.py` `ingest_document` |
| `[*]` | `meta` | 本文を読まない種別の書類を記録するとき（保存期間外も同じ） | `app/edinet/tender_offers.py` `ingest_document`<br>`app/edinet/tender_offers.py` `mark_outside_window` |
| `[*]` | `failed` | XBRL が無い、読めない、404、保存期間を過ぎて退避が無いとき | `app/edinet/tender_offers.py` `store_failed`<br>`app/edinet/tender_offers.py` `mark_outside_window` |
| `parsed` | `failed` | `--reparse` で読み直して読めなかったとき | `app/edinet/tender_offers.py` `pending_documents`<br>`app/edinet/tender_offers.py` `store_failed` |
| `failed` | `parsed` | `--retry-failed` か `--reparse` で読めたとき | `app/edinet/tender_offers.py` `pending_documents`<br>`app/edinet/tender_offers.py` `ingest_document` |

## large_holding_reports.parse_status

大量保有報告書 1 件の CSV の読み取り結果。読み直しの指定は `edinet_buybacks.parse_status` と同じ。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> parsed: 読めた
  [*] --> failed: 読めない・取れない
  parsed --> failed: 読み直す
  failed --> parsed: 読み直す
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `parsed` | 新しい書類の CSV を読めたとき | `app/edinet/large_holdings.py` `ingest_document` |
| `[*]` | `failed` | 読めない、404、保存期間を過ぎて退避が無いとき | `app/edinet/large_holdings.py` `store_failed`<br>`app/edinet/large_holdings.py` `mark_outside_window` |
| `parsed` | `failed` | `--reparse` で読み直して読めなかったとき | `app/edinet/large_holdings.py` `pending_documents`<br>`app/edinet/large_holdings.py` `store_failed` |
| `failed` | `parsed` | `--retry-failed` か `--reparse` で読めたとき | `app/edinet/large_holdings.py` `pending_documents`<br>`app/edinet/large_holdings.py` `ingest_document` |

## 状態遷移図に含めない列

以下の列は、取り込みのたびに計算し直す値で、前回の状態から遷移する列ではない。

| 列 | 理由 |
|---|---|
| `edinet_tender_offers.status` | 最新の提出書類から毎回計算し直す（`app/edinet/tender_offers.py` の `offer_row`） |
| `xbrl_geo_status.status` | 有報を読むたびに行を消して作り直す（`app/edinet/geo_regions.py` の `store_geo`） |
| `briefing_facts.sum_status` | 抽出した数値の内訳の検算結果で、抽出のたびに作り直す（`app/market/briefing_extract.py`） |
