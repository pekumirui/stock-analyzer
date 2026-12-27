# 状態遷移（行の状態を持つ列）

正は `app/schema_states.py`（`python -m tools.schema.render` で作り直す）。値の一覧は機能別のスキーマページ（[XBRL スキーマ](xbrl.md) など）にある。`[*]` は行の新規作成、行の削除、列を NULL にすることを表す。遷移は DB に届いた値の並びで数える。同じトランザクションの中で flush しただけの値（commit の前に書き直す値や、rollback で消える値）も 1 つの状態として数え、メモリの上で書き直しただけの値は数えない。同じ値への上書きは矢印にしない。条件は図のラベルでなく表を正とする。

テストの間は `tools/schema/state_check.py` が、宣言に無い遷移を app・jobs・tools・mcp・analyzer のコードが書いたテストを落とす。宣言にも除外にも無い Enum 列を、既にある行の上で書き換えたテストも落とす（列の名前によらない）。SQLite の一時トリガーで見るので、ORM の flush も Core の upsert や UPDATE・生の SQL も同じに数える。テストのコードが自分で用意した行と、別のプロセスや SQLAlchemy を通らない sqlite3 の接続（`tools/prodslice/load.py` などの丸ごとの写し）は見ない。

## xbrl_filings.parse_status

開示書類 1 件ごとのパース進捗。TDnet の短信 ZIP（`tdnet`）・EDINET の報告書（`edinet`）・TDnet の短信 PDF（`tdnet_pdf`）の 3 経路が使う。読む前に `pending` にして flush し、同じトランザクションで終わりの状態に書き換えるので、`pending` は commit されない。PDF の行は `skipped` にならない。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> pending: 行を作る
  pending --> parsed: 本表を保存
  pending --> skipped: iXBRL が無い
  pending --> failed: 読めない
  parsed --> pending: 読み直す
  skipped --> pending: 読み直す
  failed --> pending: 読み直す
  parsed --> failed: EDINET で本体が 404
  skipped --> failed: EDINET で本体が 404
  parsed --> skipped: EDINET で取下げ
  parsed --> [*]: PDF の行を消す
  failed --> [*]: PDF の行を消す
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `pending` | 新しい開示の行を `pending` で作る。EDINET の本体が 404 のときも、いったん `pending` で作ってから `failed` にする | `app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/pdf/__init__.py` `_upsert`<br>`app/edinet/xbrl.py` `store_missing` |
| `pending` | `parsed` | fact と表示リンクを保存した（ZIP・EDINET・PDF とも同じ保存関数） | `app/xbrl/store.py` `store_package` |
| `pending` | `skipped` | ZIP に iXBRL が無い | `app/xbrl/store.py` `parse_zip_into_filing` |
| `pending` | `failed` | fact が 0 件、読む途中の例外、PDF の版式を解釈できない、EDINET の本体が 404 | `app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `mark_failed`<br>`app/xbrl/pdf/__init__.py` `_sync`<br>`app/edinet/xbrl.py` `store_missing` |
| `parsed` | `pending` | ZIP は SHA-256 の変化か `--reparse`、EDINET は `--reparse`（`--restating` を含む）、PDF は指紋の変化か reparse の指定 | `app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/pdf/__init__.py` `_upsert` |
| `skipped` | `pending` | ZIP は SHA-256 の変化か `--reparse`、EDINET は `--reparse` | `app/xbrl/store.py` `parse_zip_into_filing` |
| `failed` | `pending` | ZIP は `--retry-failed`（`--reparse` だけでは読み直さない）、EDINET は `--retry-failed` か `--reparse`、PDF は指紋の変化か reparse の指定 | `app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/pdf/__init__.py` `_upsert` |
| `parsed` | `failed` | EDINET を読み直す回に書類本体が 404。`pending` を経ずに `failed` にする | `app/edinet/xbrl.py` `store_missing`<br>`app/xbrl/store.py` `mark_failed` |
| `skipped` | `failed` | `parsed` と同じ | `app/edinet/xbrl.py` `store_missing`<br>`app/xbrl/store.py` `mark_failed` |
| `parsed` | `skipped` | EDINET で取下げ・不開示になった `parsed` の行 | `app/edinet/xbrl.py` `retract` |
| `parsed` | `[*]` | PDF の行で、同じ開示の ZIP を読めたか、PDF から本表を作れなくなった（`_plan` が対象外とした） | `app/xbrl/pdf/__init__.py` `_sync`<br>`app/xbrl/store.py` `delete_filing` |
| `failed` | `[*]` | `parsed` と同じ | `app/xbrl/pdf/__init__.py` `_sync`<br>`app/xbrl/store.py` `delete_filing` |

## xbrl_job_runs.status

XBRL 系バッチ（`xbrl_parse`・`xbrl_normalize`・`edinet_xbrl`）の 1 回ごとの実行結果を表す。プロセスが落ちるなどで `finish_run` に届かなかった行は `running` のまま残る（あとから別の状態へ進める回収処理は無い）。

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
| `[*]` | `running` | バッチを始める | `app/xbrl/jobs.py` `start_run` |
| `running` | `success` | エラー 0 件で終わった | `app/xbrl/jobs.py` `finish_run`<br>`app/xbrl/jobs.py` `run_parse`<br>`app/xbrl/jobs.py` `run_normalize`<br>`jobs/edinet/edinet_xbrl.py` `main` |
| `running` | `failed` | エラーが 1 件以上。EDINET はエラーと読めなかった書類の合計で数える | `app/xbrl/jobs.py` `finish_run`<br>`app/xbrl/jobs.py` `run_parse`<br>`app/xbrl/jobs.py` `run_normalize`<br>`jobs/edinet/edinet_xbrl.py` `main` |
| `running` | `skipped` | EDINET API が保守中で見送った | `app/xbrl/jobs.py` `finish_run`<br>`jobs/edinet/edinet_xbrl.py` `main` |

## xbrl_filings.documents_status

短信 ZIP の原文 HTML を `xbrl_documents` に入れたかを表す。値を持つのは `tdnet` の行だけ。行を作った時点では NULL で、NULL に戻す代入も、値を持ったまま行を消す処理も無い。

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
| `[*]` | `stored` | パース直後か cron の回ごとの埋め直しで、表示用 HTML がある | `app/xbrl/documents.py` `store_documents`<br>`app/xbrl/jobs.py` `_store_documents_logged`<br>`app/xbrl/documents.py` `fill_missing_documents` |
| `[*]` | `empty` | パース直後か cron の回ごとの埋め直しで、表示用 HTML が 0 件 | `app/xbrl/documents.py` `store_documents`<br>`app/xbrl/jobs.py` `_store_documents_logged`<br>`app/xbrl/documents.py` `fill_missing_documents` |
| `stored` | `empty` | パースをやり直して 0 件 | `app/xbrl/documents.py` `store_documents`<br>`app/xbrl/jobs.py` `_store_documents_logged` |
| `empty` | `stored` | パースをやり直して HTML がある。埋め直しは `empty` の行を選ばないので、パース経路だけ | `app/xbrl/documents.py` `store_documents`<br>`app/xbrl/jobs.py` `_store_documents_logged` |

## xbrl_filings.presentation_status

財務 3 表に当たる表示リンクを読めたかを表す。行を作った時点では NULL。読み直しはいつも先に NULL に戻すので、値から値へ直接は移らない。`tdnet_pdf` の行は表示リンクを持たないので `none` か NULL にしかならない。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> ok: 3 表の区分がある
  [*] --> none: 区分が無い
  [*] --> failed: 表示リンクが読めない
  [*] --> gone: ZIP が無い
  ok --> [*]: NULL に戻す
  none --> [*]: NULL に戻すか行を消す
  failed --> [*]: NULL に戻す
  gone --> [*]: NULL に戻す
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `ok` | ZIP のパースか backfill で、3 表の区分がある | `app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `store_package`<br>`app/xbrl/presentation_backfill.py` `fill_one` |
| `[*]` | `none` | 表示リンクは読めたが区分が無い。PDF の成功は常にここ | `app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `store_package`<br>`app/xbrl/pdf/__init__.py` `_sync`<br>`app/xbrl/presentation_backfill.py` `fill_one` |
| `[*]` | `failed` | ZIP の表示リンクを読む途中で例外。backfill は `redo` でないとき | `app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `store_package`<br>`app/xbrl/presentation_backfill.py` `_mark`<br>`app/xbrl/presentation_backfill.py` `fill_one` |
| `[*]` | `gone` | backfill が ZIP を入手できない（`redo` でないとき） | `app/xbrl/presentation_backfill.py` `_mark`<br>`app/xbrl/presentation_backfill.py` `fill_one` |
| `ok` | `[*]` | ZIP・EDINET を読み直す前と、iXBRL が無い・fact が 0 件・読む途中の例外・EDINET の 404・取下げのときに NULL に戻す（行は残る）。読み直せば同じトランザクションで `[*]` から新しい値が入る | `app/xbrl/store.py` `delete_filing_payload`<br>`app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `mark_failed`<br>`app/edinet/xbrl.py` `store_missing`<br>`app/edinet/xbrl.py` `retract` |
| `none` | `[*]` | ZIP・EDINET を読み直す前と、iXBRL が無い・fact が 0 件・読む途中の例外・EDINET の 404・取下げのときに NULL に戻す（行は残る）。読み直せば同じトランザクションで `[*]` から新しい値が入る。PDF の行は読み直す前と版式を解釈できないときに NULL に戻し、対象外になれば行を消す | `app/xbrl/store.py` `delete_filing_payload`<br>`app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `mark_failed`<br>`app/edinet/xbrl.py` `store_missing`<br>`app/edinet/xbrl.py` `retract`<br>`app/xbrl/pdf/__init__.py` `_sync`<br>`app/xbrl/store.py` `delete_filing` |
| `failed` | `[*]` | ZIP・EDINET を読み直す前と、iXBRL が無い・fact が 0 件・読む途中の例外・EDINET の 404・取下げのときに NULL に戻す（行は残る）。読み直せば同じトランザクションで `[*]` から新しい値が入る | `app/xbrl/store.py` `delete_filing_payload`<br>`app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `mark_failed`<br>`app/edinet/xbrl.py` `store_missing`<br>`app/edinet/xbrl.py` `retract` |
| `gone` | `[*]` | ZIP・EDINET を読み直す前と、iXBRL が無い・fact が 0 件・読む途中の例外・EDINET の 404・取下げのときに NULL に戻す（行は残る）。読み直せば同じトランザクションで `[*]` から新しい値が入る | `app/xbrl/store.py` `delete_filing_payload`<br>`app/xbrl/store.py` `parse_zip_into_filing`<br>`app/xbrl/store.py` `mark_failed`<br>`app/edinet/xbrl.py` `store_missing`<br>`app/edinet/xbrl.py` `retract` |

## tdnet_pdf_documents.status

IR BANK の TDnet PDF を HTML にできたかを表す。通常の取込は `ok` と `missing` の開示を選ばず、`--retry-failed` は `failed` だけを選び直す。毎日の cron の `--redo` は今の変換器（`converter`）で作っていない開示を選び直すので、`missing` と `failed` の行も取り直す。`--redo` は失敗しても印を付けないので、`ok` から別の状態へは移らない。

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
  missing --> ok: 取り直して HTML にできた
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `ok` | 新しい開示の PDF を HTML にできた。検証用の `put_html` も行が無ければ `ok` で作る | `jobs/xbrl/tdnet_pdf_ingest.py` `ingest_one`<br>`jobs/xbrl/tdnet_pdf_ingest.py` `run`<br>`tools/tdnet_pdf/verify_financials.py` `put_html` |
| `[*]` | `missing` | 新しい開示で IR BANK が 404（`--redo` でないとき） | `jobs/xbrl/tdnet_pdf_ingest.py` `_mark`<br>`jobs/xbrl/tdnet_pdf_ingest.py` `run` |
| `[*]` | `failed` | PDF でない、途中までの PDF、変換の例外（`--redo` でないとき） | `jobs/xbrl/tdnet_pdf_ingest.py` `_mark`<br>`jobs/xbrl/tdnet_pdf_ingest.py` `run` |
| `failed` | `ok` | `--retry-failed` か `--redo` で HTML にできた。`put_html` も上書きする | `jobs/xbrl/tdnet_pdf_ingest.py` `targets`<br>`jobs/xbrl/tdnet_pdf_ingest.py` `redo_targets`<br>`jobs/xbrl/tdnet_pdf_ingest.py` `ingest_one`<br>`tools/tdnet_pdf/verify_financials.py` `put_html` |
| `failed` | `missing` | `--retry-failed` で 404 | `jobs/xbrl/tdnet_pdf_ingest.py` `targets`<br>`jobs/xbrl/tdnet_pdf_ingest.py` `_mark` |
| `missing` | `ok` | `--redo` で取り直して HTML にできた。`put_html` も上書きする | `jobs/xbrl/tdnet_pdf_ingest.py` `redo_targets`<br>`jobs/xbrl/tdnet_pdf_ingest.py` `ingest_one`<br>`tools/tdnet_pdf/verify_financials.py` `put_html` |

## monthly_publications.basis

銘柄 × 暦年 × 月の最初の公表日が、どの出どころの日付かを表す。新しい月は取込が作り、すでにある月を置き換えるのはほぼ人の割り当て（API の `put_publication`、MCP の `monthly_set_publication`）だけ。置き換えの順は `better` が決める。`override=true` の割り当ては順を問わずに書くので、どの basis からどの basis へも移り、`unknown` にも戻る。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> tdnet: 新しい月
  [*] --> ir_page: 新しい月
  [*] --> first_seen: 新しい月
  [*] --> unknown: 新しい月
  [*] --> manual: 人が調べた日付
  unknown --> tdnet: 日付が付く
  unknown --> ir_page: 日付が付く
  unknown --> manual: 日付が付く
  unknown --> first_seen: 日付が付く
  tdnet --> ir_page: より確か・前の日付
  tdnet --> manual: より確か・前の日付
  tdnet --> first_seen: より確か・前の日付
  ir_page --> tdnet: より確か・前の日付
  ir_page --> manual: より確か・前の日付
  ir_page --> first_seen: より確か・前の日付
  manual --> tdnet: より確か・前の日付
  manual --> ir_page: より確か・前の日付
  manual --> first_seen: より確か・前の日付
  first_seen --> tdnet: より確か・前の日付
  first_seen --> ir_page: より確か・前の日付
  first_seen --> manual: より確か・前の日付
  tdnet --> unknown: override で unknown
  ir_page --> unknown: override で unknown
  manual --> unknown: override で unknown
  first_seen --> unknown: override で unknown
  tdnet --> [*]: 値が無くなった
  ir_page --> [*]: 値が無くなった
  manual --> [*]: 値が無くなった
  first_seen --> [*]: 値が無くなった
  unknown --> [*]: 値が無くなった
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `tdnet` | その月の値が初めて入ったとき、TDnet の開示日で行を作る | `app/monthly/publications.py` `record_written`<br>`app/monthly/publications.py` `note` |
| `[*]` | `ir_page` | その月の値が初めて入ったとき、ページ・URL・表計算・JSON の暦日で行を作る | `app/monthly/publications.py` `record_written`<br>`app/monthly/publications.py` `note` |
| `[*]` | `first_seen` | その月の値が初めて入ったとき、バッチが月を最初に見た日で行を作る | `app/monthly/publications.py` `record_written`<br>`app/monthly/publications.py` `note` |
| `[*]` | `unknown` | その月の値が初めて入ったとき、日付の無い理由付きで行を作る。人が値を直した月もここ | `app/monthly/publications.py` `record_written`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `record_manual` |
| `[*]` | `manual` | 人が調べた発表日を、行の無い月に割り当てる | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note` |
| `unknown` | `tdnet` | 日付の無い行に日付を割り当てる。確かさが上がるので日付は見ない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `unknown` | `ir_page` | 日付の無い行に日付を割り当てる。確かさが上がるので日付は見ない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `unknown` | `manual` | 日付の無い行に日付を割り当てる。確かさが上がるので日付は見ない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `unknown` | `first_seen` | 日付の無い行に日付を割り当てる。確かさが上がるので日付は見ない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `tdnet` | `ir_page` | 人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `tdnet` | `manual` | 人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `tdnet` | `first_seen` | 人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `ir_page` | `tdnet` | 人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `ir_page` | `manual` | 人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `ir_page` | `first_seen` | 人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `manual` | `tdnet` | 人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `manual` | `ir_page` | 人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `manual` | `first_seen` | 人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `first_seen` | `tdnet` | 人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `first_seen` | `ir_page` | 人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `first_seen` | `manual` | 人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `tdnet` | `unknown` | `override=true` で日付の無い `unknown` を割り当てる | `app/monthly/publications.py` `assign` |
| `ir_page` | `unknown` | `override=true` で日付の無い `unknown` を割り当てる | `app/monthly/publications.py` `assign` |
| `manual` | `unknown` | `override=true` で日付の無い `unknown` を割り当てる | `app/monthly/publications.py` `assign` |
| `first_seen` | `unknown` | `override=true` で日付の無い `unknown` を割り当てる | `app/monthly/publications.py` `assign` |
| `tdnet` | `[*]` | その月の値が無くなったとき | `app/monthly/publications.py` `drop`<br>`app/monthly/publications.py` `_drop_gone` |
| `ir_page` | `[*]` | その月の値が無くなったとき | `app/monthly/publications.py` `drop`<br>`app/monthly/publications.py` `_drop_gone` |
| `manual` | `[*]` | その月の値が無くなったとき | `app/monthly/publications.py` `drop`<br>`app/monthly/publications.py` `_drop_gone` |
| `first_seen` | `[*]` | その月の値が無くなったとき | `app/monthly/publications.py` `drop`<br>`app/monthly/publications.py` `_drop_gone` |
| `unknown` | `[*]` | その月の値が無くなったとき | `app/monthly/publications.py` `drop`<br>`app/monthly/publications.py` `_drop_gone` |

## monthly_publications.confidence

その日付を、どの確かさでその月に結び付けたかを表す。`exact` は題名・本文の年月、ページの暦日、TDnet の開示日、人の割り当て、`estimated` は最初に見た日（API の本文で指定したときも）、`unknown` は日付が無い。ふつうは確かさが上がる向きにだけ移り、下がるのは `override=true` の人の割り当てだけ。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> exact: 新しい月
  [*] --> estimated: 新しい月
  [*] --> unknown: 新しい月
  unknown --> exact: 日付が付く
  unknown --> estimated: 日付が付く
  estimated --> exact: より確かな日付
  exact --> estimated: override
  exact --> unknown: override
  estimated --> unknown: override
  exact --> [*]: 値が無くなった
  estimated --> [*]: 値が無くなった
  unknown --> [*]: 値が無くなった
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `exact` | 題名・本文の年月、ページの暦日、TDnet の開示日、人の割り当てで行を作る | `app/monthly/publications.py` `record_written`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `assign` |
| `[*]` | `estimated` | 最初に見た日で行を作る。API の本文が `estimated` を指定したときも | `app/monthly/publications.py` `record_written`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `assign` |
| `[*]` | `unknown` | 日付の無い行を作る | `app/monthly/publications.py` `record_written`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `record_manual` |
| `unknown` | `exact` | 日付の無い行に `exact` の日付を割り当てる | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `unknown` | `estimated` | 日付の無い行に `estimated` の日付を割り当てる | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `estimated` | `exact` | 推定の行に `exact` を割り当てる。`exact` の方が遅くても勝つ | `app/monthly/publications.py` `assign`<br>`app/monthly/publications.py` `note`<br>`app/monthly/publications.py` `better` |
| `exact` | `estimated` | `override=true` で `estimated` を割り当てる | `app/monthly/publications.py` `assign` |
| `exact` | `unknown` | `override=true` で `unknown` を割り当てる | `app/monthly/publications.py` `assign` |
| `estimated` | `unknown` | `override=true` で `unknown` を割り当てる | `app/monthly/publications.py` `assign` |
| `exact` | `[*]` | その月の値が無くなったとき | `app/monthly/publications.py` `drop`<br>`app/monthly/publications.py` `_drop_gone` |
| `estimated` | `[*]` | その月の値が無くなったとき | `app/monthly/publications.py` `drop`<br>`app/monthly/publications.py` `_drop_gone` |
| `unknown` | `[*]` | その月の値が無くなったとき | `app/monthly/publications.py` `drop`<br>`app/monthly/publications.py` `_drop_gone` |

## briefing_documents.storage

決算説明資料の PDF が VPS の `data/briefing` にあるか、OneDrive に移したかを表す。OneDrive の行は取り込みが取り直さないので、手元へ戻す矢印は無い。`local` から `onedrive` へ移るのは `BACKUP_OFFSITE_MOVE=1` のときだけ（[SQLite バックアップ](../DESIGN_backup.md)「共有ファイルの退避」）。行は消さない。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> local: 手元に保存
  local --> onedrive: OneDrive へ移した
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `local` | TDnet・会社のページから PDF を `data/briefing` に保存して索引を作る。列を足す前の古い行の空の値も `local` で埋める | `app/market/briefing_store.py` `record_briefing`<br>`jobs/market/tdnet_briefing_r2.py` `index_saved`<br>`jobs/market/homepage_briefing.py` `fetch_issuer`<br>`app/market/briefing_store.py` `fill_blank_storage` |
| `local` | `onedrive` | `BACKUP_OFFSITE_MOVE=1` で `briefing_offsite` が OneDrive へ移し、`rclone check` で一致したとき | `jobs/market/briefing_offsite.py` `_run_once`<br>`app/market/briefing_store.py` `mark_storage` |

## edinet_archives.status

EDINET の書類 ZIP を OneDrive 退避用に `data/edinet` へ保存したかを表す。退避の backfill は記録のある書類を選ばないので、`saved` から `gone` へは進まない。行は消さない。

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

自己株券買付状況報告書 1 件の読み取り結果。`meta` は取得状況を省いた書類。`parsed` と `meta` は `--reparse`、`failed` は `--retry-failed` か `--reparse` でだけ読み直す。保存期間を過ぎて退避も無い書類は `failed` で記録する。行は消さない。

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
| `[*]` | `parsed` | 新しい書類を読めたとき | `app/edinet/buybacks.py` `ingest_document`<br>`app/edinet/buybacks.py` `store_report` |
| `[*]` | `meta` | 新しい書類を読めたが、取得状況が省かれていたとき | `app/edinet/buybacks.py` `ingest_document`<br>`app/edinet/buybacks.py` `store_report` |
| `[*]` | `failed` | 読めない、404、保存期間を過ぎて退避が無いとき | `app/edinet/buybacks.py` `store_failed`<br>`app/edinet/buybacks.py` `mark_outside_window` |
| `parsed` | `meta` | `--reparse` で読み直し、取得状況が省かれていたとき | `app/edinet/buybacks.py` `pending_documents`<br>`app/edinet/buybacks.py` `ingest_document`<br>`app/edinet/buybacks.py` `store_report` |
| `parsed` | `failed` | `--reparse` で読み直して、読めないか 404 のとき | `app/edinet/buybacks.py` `pending_documents`<br>`app/edinet/buybacks.py` `ingest_document`<br>`app/edinet/buybacks.py` `store_failed` |
| `meta` | `parsed` | `--reparse` で読み直し、取得状況が読めたとき | `app/edinet/buybacks.py` `pending_documents`<br>`app/edinet/buybacks.py` `ingest_document`<br>`app/edinet/buybacks.py` `store_report` |
| `meta` | `failed` | `--reparse` で読み直して、読めないか 404 のとき | `app/edinet/buybacks.py` `pending_documents`<br>`app/edinet/buybacks.py` `ingest_document`<br>`app/edinet/buybacks.py` `store_failed` |
| `failed` | `parsed` | `--retry-failed` か `--reparse` で読めたとき | `app/edinet/buybacks.py` `pending_documents`<br>`app/edinet/buybacks.py` `ingest_document`<br>`app/edinet/buybacks.py` `store_report` |
| `failed` | `meta` | `--retry-failed` か `--reparse` で読め、取得状況が省かれていたとき | `app/edinet/buybacks.py` `pending_documents`<br>`app/edinet/buybacks.py` `ingest_document`<br>`app/edinet/buybacks.py` `store_report` |

## edinet_tender_offer_docs.parse_status

公開買付の書類 1 件の読み取り結果。`meta` は本文を読まない書類種別で、種別は変わらないので `parsed` / `failed` と行き来しない。読み直しの指定は `edinet_buybacks.parse_status` と同じ。行は消さない。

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
| `parsed` | `failed` | `--reparse` で読み直して、読めないか 404 のとき | `app/edinet/tender_offers.py` `pending_documents`<br>`app/edinet/tender_offers.py` `store_failed` |
| `failed` | `parsed` | `--retry-failed` か `--reparse` で読めたとき | `app/edinet/tender_offers.py` `pending_documents`<br>`app/edinet/tender_offers.py` `ingest_document` |

## large_holding_reports.parse_status

大量保有報告書 1 件の CSV の読み取り結果。読み直しの指定は `edinet_buybacks.parse_status` と同じ。行は消さない。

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
| `[*]` | `parsed` | 新しい書類の CSV を読めたとき | `app/edinet/large_holdings.py` `ingest_document`<br>`app/edinet/large_holdings.py` `store_report` |
| `[*]` | `failed` | 読めない、404、保存期間を過ぎて退避が無いとき | `app/edinet/large_holdings.py` `store_failed`<br>`app/edinet/large_holdings.py` `mark_outside_window` |
| `parsed` | `failed` | `--reparse` で読み直して、読めないか 404 のとき | `app/edinet/large_holdings.py` `pending_documents`<br>`app/edinet/large_holdings.py` `store_failed` |
| `failed` | `parsed` | `--retry-failed` か `--reparse` で読めたとき | `app/edinet/large_holdings.py` `pending_documents`<br>`app/edinet/large_holdings.py` `ingest_document`<br>`app/edinet/large_holdings.py` `store_report` |

## transcripts.status

説明会の書き起こし 1 本を取り込めたかを表す（KAB-846）。取込は `ok` と `no_code` を取り直さず、`truncated` は毎回取り直す。原本からの作り直し（`tools/logmi/backfill.py --from-raw`）は、その時の `stocks` と今のパーサーで全行を決め直すので、どの状態の間でも移る。行は消さない。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> ok: 全文を取れ code が stocks にある
  [*] --> truncated: 会員の壁で本文が切れた
  [*] --> no_code: 証券コードが無いか stocks に無い
  truncated --> ok: 取り直して全文を取れた
  truncated --> no_code: code が stocks に無い
  ok --> no_code: 作り直して stocks に無い
  no_code --> ok: 作り直して stocks にある
  ok --> truncated: 作り直して壁を見つけた
  no_code --> truncated: 作り直して stocks にある
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `ok` | 記事に会員の壁（`LockForm_container`）が無く、提供元の証券コードが `stocks` にある。corpus.db に入れる | `app/transcripts/__init__.py` `status_of`<br>`app/transcripts/__init__.py` `store` |
| `[*]` | `truncated` | 証券コードは `stocks` にあるが、ログインしても本文が会員の壁で切れた。corpus.db に入れない | `app/transcripts/__init__.py` `status_of`<br>`app/transcripts/__init__.py` `store` |
| `[*]` | `no_code` | 証券コードが無いか `stocks` に無い（本文が切れていてもこちら）。台帳と原本だけ | `app/transcripts/__init__.py` `status_of`<br>`app/transcripts/__init__.py` `store` |
| `truncated` | `ok` | 次の回の `retry_truncated` で取り直したか、原本から作り直して、全文を取れたとき | `app/transcripts/logmi.py` `Run.retry_truncated`<br>`app/transcripts/__init__.py` `store`<br>`app/transcripts/__init__.py` `status_of`<br>`app/transcripts/__init__.py` `rebuild` |
| `truncated` | `no_code` | 取り直したか作り直したとき、その銘柄が `stocks` に無い | `app/transcripts/logmi.py` `Run.retry_truncated`<br>`app/transcripts/__init__.py` `store`<br>`app/transcripts/__init__.py` `status_of`<br>`app/transcripts/__init__.py` `rebuild` |
| `ok` | `no_code` | `--from-raw` で作り直したとき、その銘柄が `stocks` に無い。corpus.db の行は消さない | `app/transcripts/__init__.py` `rebuild`<br>`app/transcripts/__init__.py` `store`<br>`app/transcripts/__init__.py` `status_of` |
| `no_code` | `ok` | `--from-raw` で作り直したとき、その銘柄が `stocks` にあり、全文 | `app/transcripts/__init__.py` `rebuild`<br>`app/transcripts/__init__.py` `store`<br>`app/transcripts/__init__.py` `status_of` |
| `ok` | `truncated` | `--from-raw` で作り直したとき、今のパーサーが原本を壁で切れていると読んだ（パーサーを変えたとき） | `app/transcripts/__init__.py` `rebuild`<br>`app/transcripts/__init__.py` `store`<br>`app/transcripts/__init__.py` `status_of` |
| `no_code` | `truncated` | `--from-raw` で作り直したとき、code があとから `stocks` に入り、原本が壁で切れていた | `app/transcripts/__init__.py` `rebuild`<br>`app/transcripts/__init__.py` `store`<br>`app/transcripts/__init__.py` `status_of` |

## statements.source

決算サマリ 1 行の値をどこから入れたかを表す。J-Quants の行は短信 XBRL が来ると XBRL の値で上書きして `xbrl` にし、そのあとの J-Quants の取り込みは空欄だけを埋めて `xbrl` のまま残す。NULL は列ができる前の J-Quants の行。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> jquants: J-Quants
  [*] --> xbrl: 短信 XBRL
  jquants --> xbrl: 短信 XBRL
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `jquants` | J-Quants の応答で行を作る | `app/market/ingest.py` `upsert_statements` |
| `[*]` | `xbrl` | J-Quants より先に短信 XBRL で行を作る。NULL の行に XBRL が来たときも | `app/xbrl/statements.py` `merge_into` |
| `jquants` | `xbrl` | J-Quants の行に短信 XBRL の値を上書きする | `app/xbrl/statements.py` `merge_into` |

## works.state

論文 1 本が、集める → 判定 → 本文の取得 のどこにいるかを表す（`data/literature/literature.db`。[論文ライブラリ](../jobs/literature.md)）。どの手順も今の値から次にやることを決めるので、途中で落ちて流し直しても同じ所から続く。変換に続けて失敗した論文も `has_pdf` のままにし、理由を `fail_reason` に残す。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> found: 書誌を入れた
  found --> rejected: 判定した
  found --> borderline: 判定した
  found --> wanted: 判定した
  rejected --> borderline: 判定し直した
  rejected --> wanted: 判定し直した
  borderline --> rejected: 判定し直した
  borderline --> wanted: 判定し直した
  rejected --> found: 題名か要旨が変わった
  borderline --> found: 題名か要旨が変わった
  ready --> wanted: arXiv の版が上がった
  has_pdf --> wanted: arXiv の版が上がった
  no_text --> wanted: 本文が現れた
  wanted --> ready: 本文を入れた
  has_pdf --> ready: 本文を入れた
  wanted --> has_pdf: PDF が付いた
  borderline --> has_pdf: PDF が付いた
  no_text --> has_pdf: PDF が付いた
  ready --> has_pdf: PDF が付いた
  wanted --> no_text: 取れる本文が無い
  found --> [*]: 1 件にまとめた
  rejected --> [*]: 1 件にまとめた
  borderline --> [*]: 1 件にまとめた
  wanted --> [*]: 1 件にまとめた
  has_pdf --> [*]: 1 件にまとめた
  no_text --> [*]: 1 件にまとめた
  ready --> [*]: 1 件にまとめた
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `found` | 場所の一覧に新しく現れた論文を入れる | `app/literature/store.py` `put_record`<br>`app/literature/store.py` `_create` |
| `found` | `rejected` | 確率が 0.15 未満 | `app/literature/store.py` `save_judgement`<br>`app/literature/store.py` `judged_state`<br>`app/literature/store.py` `record_failure` |
| `found` | `borderline` | 確率が 0.15 以上 0.5 未満（要旨が無ければ 0.7 未満）、API が続けて断った | `app/literature/store.py` `save_judgement`<br>`app/literature/store.py` `judged_state`<br>`app/literature/store.py` `record_failure` |
| `found` | `wanted` | 確率が 0.5 以上（要旨が無ければ 0.7 以上）。または、手で足すと頼まれて判定を待たずに載せた | `app/literature/store.py` `save_judgement`<br>`app/literature/store.py` `judged_state`<br>`app/literature/store.py` `record_failure`<br>`app/literature/store.py` `settle_borderline`<br>`app/literature/store.py` `list_anyway` |
| `rejected` | `borderline` | 質問かモデルを変えて判定し直し、確率が 0.15 以上 0.5 未満（要旨が無ければ 0.7 未満）、API が続けて断った | `app/literature/store.py` `save_judgement`<br>`app/literature/store.py` `judged_state`<br>`app/literature/store.py` `record_failure` |
| `rejected` | `wanted` | 質問かモデルを変えて判定し直し、確率が 0.5 以上（要旨が無ければ 0.7 以上）。または、手で足すと頼まれて判定を待たずに載せた | `app/literature/store.py` `save_judgement`<br>`app/literature/store.py` `judged_state`<br>`app/literature/store.py` `record_failure`<br>`app/literature/store.py` `settle_borderline`<br>`app/literature/store.py` `list_anyway` |
| `borderline` | `rejected` | 質問かモデルを変えて判定し直し、確率が 0.15 未満 | `app/literature/store.py` `save_judgement`<br>`app/literature/store.py` `judged_state`<br>`app/literature/store.py` `record_failure` |
| `borderline` | `wanted` | 質問かモデルを変えて判定し直し、確率が 0.5 以上（要旨が無ければ 0.7 以上）。または、手で足すと頼まれて判定を待たずに載せた | `app/literature/store.py` `save_judgement`<br>`app/literature/store.py` `judged_state`<br>`app/literature/store.py` `record_failure`<br>`app/literature/store.py` `settle_borderline`<br>`app/literature/store.py` `list_anyway` |
| `rejected` | `found` | 集め直して題名か要旨が変わった。もう一度判定する | `app/literature/store.py` `put_record`<br>`app/literature/store.py` `_renew` |
| `borderline` | `found` | 集め直して題名か要旨が変わった。もう一度判定する | `app/literature/store.py` `put_record`<br>`app/literature/store.py` `_renew` |
| `ready` | `wanted` | arXiv に新しい版が出た（取り下げを除く）。`has_pdf` は arXiv の番号が後から付いたときも | `app/literature/store.py` `put_record`<br>`app/literature/store.py` `_renew` |
| `has_pdf` | `wanted` | arXiv に新しい版が出た（取り下げを除く）。`has_pdf` は arXiv の番号が後から付いたときも | `app/literature/store.py` `put_record`<br>`app/literature/store.py` `_renew` |
| `no_text` | `wanted` | arXiv の新しい版か番号、OpenAlex の PDF が後から付いた | `app/literature/store.py` `put_record`<br>`app/literature/store.py` `_renew` |
| `wanted` | `ready` | arXiv の Web 版を Markdown にできた。図はまだ無くてもよい | `app/literature/store.py` `save_text` |
| `has_pdf` | `ready` | PDF を Markdown にできた | `app/literature/store.py` `save_text` |
| `wanted` | `has_pdf` | arXiv の Web 版が無いか読めず PDF を取れた。arXiv に無く OpenAlex か J-STAGE の PDF を取れた | `app/literature/store.py` `attach_pdf`<br>`app/literature/store.py` `place_pdf`<br>`app/literature/jstage.py` `take` |
| `borderline` | `has_pdf` | 持ち主が PDF を付けた | `app/literature/store.py` `attach_pdf`<br>`app/literature/store.py` `place_pdf` |
| `no_text` | `has_pdf` | J-STAGE の PDF を取れた。または、持ち主が PDF を付けた | `app/literature/store.py` `attach_pdf`<br>`app/literature/store.py` `place_pdf`<br>`app/literature/jstage.py` `take` |
| `ready` | `has_pdf` | 持ち主が PDF を付けた | `app/literature/store.py` `attach_pdf`<br>`app/literature/store.py` `place_pdf` |
| `wanted` | `no_text` | 取り下げ、arXiv にも OpenAlex にも本文が無い、PDF が使えない、続けて取れなかった。J-STAGE の PDF を待つ論文は、番が来るまでここにいる | `app/literature/fetch.py` `from_arxiv`<br>`app/literature/fetch.py` `from_openalex`<br>`app/literature/jstage.py` `take`<br>`app/literature/store.py` `mark_no_text`<br>`app/literature/store.py` `record_failure` |
| `found` | `[*]` | 別々に入った 2 行が同じ論文と分かり、進んでいる方へまとめて消す | `app/literature/store.py` `_join` |
| `rejected` | `[*]` | 別々に入った 2 行が同じ論文と分かり、進んでいる方へまとめて消す | `app/literature/store.py` `_join` |
| `borderline` | `[*]` | 別々に入った 2 行が同じ論文と分かり、進んでいる方へまとめて消す | `app/literature/store.py` `_join` |
| `wanted` | `[*]` | 別々に入った 2 行が同じ論文と分かり、進んでいる方へまとめて消す | `app/literature/store.py` `_join` |
| `has_pdf` | `[*]` | 別々に入った 2 行が同じ論文と分かり、進んでいる方へまとめて消す | `app/literature/store.py` `_join` |
| `no_text` | `[*]` | 別々に入った 2 行が同じ論文と分かり、進んでいる方へまとめて消す | `app/literature/store.py` `_join` |
| `ready` | `[*]` | 別々に入った 2 行が同じ論文と分かり、進んでいる方へまとめて消す | `app/literature/store.py` `_join` |

## batches.status

論文 1 本を Message Batches に送ってから、結果を受け取るまで（`data/literature/literature.db`）。`sent` の行がある論文は送らない。送る前に仮の番号で行を作り、送れたら本当の番号に直す。その間に落ちたら、次の回が Batch の一覧で送れたかを確かめる。

```mermaid
---
config:
  layout: elk
---
stateDiagram-v2
  [*] --> sent: 送る
  sent --> done: 本文を入れた
  sent --> failed: 入れられなかった
  sent --> [*]: 送れていなかった
  done --> [*]: 1 件にまとめた
  failed --> [*]: 1 件にまとめた
```

| 元 | 先 | 条件 | 根拠 |
|---|---|---|---|
| `[*]` | `sent` | PDF を送る直前 | `app/literature/store.py` `batch_sent` |
| `sent` | `done` | 結果を受け取り、検査を通って本文を入れた | `app/literature/store.py` `batch_received` |
| `sent` | `failed` | 検査で落ちた、期限切れ、API の誤り、送ったあとに PDF か状態が変わった | `app/literature/store.py` `batch_received` |
| `sent` | `[*]` | API が受け付けなかったか、落ちた回の Batch が一覧に無い。論文が 1 件にまとまり、同じ Batch の行が残る方にもあるときも | `app/literature/store.py` `batch_unsent`<br>`app/literature/store.py` `_join` |
| `done` | `[*]` | 論文が 1 件にまとまり、同じ Batch の行が残る方にもある | `app/literature/store.py` `_join` |
| `failed` | `[*]` | 論文が 1 件にまとまり、同じ Batch の行が残る方にもある | `app/literature/store.py` `_join` |

## 状態遷移図に含めない列

以下の列は、前回の値から移る状態ではないので図を描かない。書き直すたびに今の入力から値を決め直すか、決まった順位で強い方を残すか、決めた行を正しい値に直すだけである。

| 列 | 理由 |
|---|---|
| `edinet_tender_offers.status` | 最新の提出書類から毎回計算し直す（`app/edinet/tender_offers.py` の `offer_row`） |
| `xbrl_geo_status.status` | 有報を読むたびに行を消して作り直す（`app/edinet/geo_regions.py` の `store_geo`） |
| `xbrl_major_customer_status.status` | 有報を読むたびに行を消して作り直す（`app/edinet/major_customers.py` の `store_customers`） |
| `xbrl_filings.doc_type` | 書類を読むたびに、書類のメタデータから書き直す（`app/xbrl/store.py` の `parse_zip_into_filing`、`app/xbrl/pdf/__init__.py` の `_upsert`） |
| `xbrl_filings.period_type` | 書類を読むたびに、書類のメタデータから書き直す（`app/xbrl/store.py` の `parse_zip_into_filing`） |
| `xbrl_filings.accounting_standard` | 書類を読むたびに、書類のメタデータと名前空間から書き直す（`app/xbrl/store.py` の `parse_zip_into_filing`） |
| `xbrl_financials.source_layer` | 正規化のたびに、値を取った要素から書き直す（`app/xbrl/normalize.py` の `normalize_filing`） |
| `tdnet_disclosures.origin` | 同じ開示が別の出どころから来たら、Enum の並びで前にある強い出どころを残す（`app/xbrl/disclosures.py` の `merge`） |
| `tanshin_covers.source` | 表紙を読むたびに、読んだ候補の出どころで書き直す（`app/market/tanshin_cover.py` の `save_cover`） |
| `homepages.source` | 取り込みのたびに候補から選び直す。`manual` の行だけは選び直さない（`app/market/homepages.py` の `sync_homepages`） |
| `company_excel_versions.visible_rule` | 見える時刻を決めた規則。今の規則で計算し直して時刻が早まったときだけ書き直す（`app/market/company_excel.py` の `revisit_visible`） |
| `monthly_elements.unit` | 人が行の単位を直したときだけ書き直す（`app/api/monthly/doc.py` の `_doc_apply`、`app/api/monthly/elements.py`） |
