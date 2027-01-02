# API の応答と規約

REST API の、コードからは読めない約束だけを書く。各 API の引数はタブごとの `gen/<tab>.md`「API の引数」（[画面設計](../SCREENS.md) から辿る）、応答の形は [API の応答](gen/api.md)（ルートの `response_model` から生成）、月次の書き込み API の動きは MCP のツール説明（[MCP のツール](../jobs/gen/mcp.md)）にある。

## 公開範囲

- 認証なしで公開するのは月次の読み取り（`GET /api/v1/tables`・`/{code}`・`/{code}/{year}`）だけである（テストは `tests/ops/test_nginx_public.py`・`tests/monthly/test_public_monthly.py`）。
- 月次・財務モデル・銘柄分析レポート・ストップ高安の理由・論文を足す依頼の書き込み（`PUT`・`POST`・`PATCH`・`DELETE`）は、同じホストの MCP からだけ呼ぶ。プロキシを通った要求は `403 FORBIDDEN` で断る（`forbid_proxied_write`）。画面から書けるのは、論文に PDF を付ける `PUT /api/literature/{work_id}/upload` だけで、ログインの検証と別サイトの拒否を通したものだけを受ける（[論文ライブラリ](../jobs/literature.md)「PDF を付ける」）。
- 残りの `/api/*` は、本番では Cloudflare Access の背後に置く。

## 時点指定（`as_of`）の読み方

`as_of` を受け取る API に共通の約束。読む時刻の規則は `app/point_in_time.py`（`parse_as_of`・`readable_on`・`visible_sql`）、形の検査は `app/api/monthly/_common.py` の `_parse_as_of`。

- 形は `YYYY-MM-DD` か `YYYY-MM-DDTHH:MM[:SS][+09:00]`。時差が無ければ JST、時差付きは JST に直す。日付だけは 0:00。
- 時刻の無い（または `00:00:00` の）開示・書類・公表日は、その日の 23:59:59 から読めたとみなす。本当に 0 時に出たものと見分けられないので、先読みにならない側に倒す。
- 形が違えば `400 INVALID_PARAM`。`as_of` が無いか空なら、`as_of` を渡さないときと同じ応答を返す。

## 決算速報

- 同じ期の 2 本目の短信（訂正）を開くと、変わっていない空欄の実績と予想を元の値で埋める（KAB-576）。
- `forecast_revision` は、同じ年度の直前の予想から `±0.1%` 以上動いたときだけ `up`・`down` を返す。
- `GET /api/earnings` の `revisions` は、同じ日に `actuals` の行が無い銘柄の業績予想の修正（KAB-936）。1 開示 1 行で、`actuals`・`kind`・カレンダーの件数には入れない。
  - `scope` は `fy`（通期の予想がある）か `h`（中間だけ）。`mark` は `up`・`down`（営業利益の予想が前回から `±0.1%` 以上動いた）、`revised`（それ以外）、`withdrawn`（取り下げ）。`op_pct` は `up`・`down` のときだけ入る。
  - `values` と `growth` は、`GET /api/earnings/detail/{code}` の `revisions` にある同じ開示の行と同じ。前回の予想が無いときと取り下げは `growth` が null。レンジは `bounds`。
  - `progress` は、直近の短信がその年度の 1Q〜3Q のときだけ、累計を修正後（`cur`）と修正前（`prev`）の通期予想で割る。`h` と `withdrawn` は null。
- `GET /api/earnings/detail/{code}` の `disclosure_no` に業績予想の修正の番号を渡すと、その開示日を `date` に渡したときと同じ応答を返す。
- 会社予想がレンジで出た項目は、予想の値（`values`・`base`・一覧の `forecast_fy` と `revisions`）に中央値を入れ、`GET /api/earnings/detail/{code}` の予想の行（`forecast_h`・`forecast_fy`）に `bounds`、進捗率の今回の行に `base_bounds` として `[下限, 上限]` を足す。増減率と進捗率は中央値で計算する。レンジの無い項目はキーごと出さない（KAB-811）。
- `GET /api/earnings/detail/{code}` の `half_plan` は 2Q の短信のときだけ、その期の中間期の会社計画（`initial` は最初に出た値、`latest` は短信の前日までの最後の値で、売上と利益が `initial` と同じか、取り下げなら出さない）と、累計の実績 ÷ 計画の `achieved` を返す。2Q の短信自体は中間の予想を持たないため、前の書類から取る（KAB-1025）
- `GET /api/earnings/detail/{code}` は、累計・進捗率を 5 年度、3 か月を 12 四半期まで返す。`history=all` で持っている全期間に広げる（KAB-901。画面だけが使い、MCP は既定のまま）。`notes.no_ordinary` は広げても既定の期だけで決める
- `GET /api/earnings/detail/{code}` に `as_of`（上の「時点指定（`as_of`）の読み方」）を渡すと、その時刻までに読めた開示と XBRL だけで組んだ応答を返す（KAB-732）。まだ読めない `disclosure_no` は、無い番号と同じく最新の開示に落ちる。

## 短信・開示と説明資料（`as_of`）

- `GET /api/stock/{code}/filings`・`/api/stock/filings/{filing_id}/documents/{seq}`・`/api/stock/pdf/{disclosure_no}`・`/api/stock/{code}/decks`・`/api/stock/{code}/decks/{key}` は `as_of` を受け取り、その時刻までに読めた書類だけを返す（KAB-768）。読める時刻は、短信 ZIP が `xbrl_filings.submitted_at`、PDF が `disclosed_date` + `disclosed_time`、説明資料が `visible_at`（無ければ `pubdate`）。一覧の行ごとの時刻は下の「銘柄の開示の一覧」。
- 一覧は `as_of` で絞ってから件数の上限（`FILINGS_LIMIT`・`DECKS_LIMIT`）を掛ける。`/decks/search` も同じ絞り方（`stock_decks.py` の `_documents`）を使う。
- 本文の 3 つは、`as_of` より後の書類を無い id と同じ `404 NOT_FOUND`・同じ文面で断る。
- `/decks/search` だけは、形の違う `as_of` を `bi.format_as_of` の文面の `400 INVALID_PARAM` で断る。

## 銘柄の概要（`/api/stock/{code}/overview`）

- `today` が効くのは `margin` と `next_earnings` の「今後」の判定だけ。`quote` と `metrics` はいつも最新の値を返すので、過去の時点の答えとしては使えない（KAB-911）
- `margin` は `today` の夜に見えたもの。規則は [株価・決算](../jobs/market.md)「信用規制と信用残高」。`alert` が null で `alerts_date` があれば規制なし、両方 null なら規制の一覧そのものが無い。`balance` は `margin_balances` と規制の一覧の残高のうち申込日が新しいほう
- `margin.lending_fee` は直近の申込日（`lending_fees_date`）の逆日歩（KAB-922）。`per_day` は 1 株 1 日あたりの円で、満額（株不足なし）は 0。`max_per_day` は最高料率。`lending_fee` が null で `lending_fees_date` があれば、その日の一覧に無い銘柄。両方 null なら逆日歩の記録そのものが無い

## 銘柄の開示の一覧（`/api/stock/{code}/filings`）

- 行は開示 1 件に 1 行（KAB-843）。`key` は TDnet が `t` + 14 桁の開示番号、EDINET が `e` + docID、月次が `m` + 年月で、画面のルート（`#stock/:code/news/:key`）にもなる。
- TDnet の行は `tdnet_disclosures` と、短信の原文（`xbrl_filings` の `tdnet` と `tdnet_pdf_documents`）を開示番号で突き合わせて作る。原文だけあって一覧に無い開示も行にする。開示番号ごとに、ZIP の HTML があればそれを、無ければ PDF の HTML を `documents` に入れる。時刻は一覧の `disclosed_at`、無ければ原文の時刻。
- 表題は一覧の表題、短信 ZIP、PDF の 1 ページ目の順に、J-Quants の書類種別（`FYFinancialStatements_Consolidated_JP` のような英数字だけの名前）でない最初のものを使う。過去分の一覧には書類種別が表題として入っている行があるためである。
- `category` は 8 つ（`app/filing_category.py`。MCP の `earnings_docs` の `categories` も同じ。`earnings_docs` は `categories` を省くと `other` を件数だけにする）。`earnings`（決算短信）、`revision`（業績・配当予想の修正）、`briefing`（説明資料）、`monthly`（月次）、`edinet`（有報など）、`timely`（M&A、資金調達、特別・営業外損益、資産譲渡、受注・契約、事故・不正、設備投資、自社株買い、配当）、`transcript`（説明会の書き起こし）、`other`。TDnet の行は `xbrl_filings.doc_type` が短信か予想の修正ならそれで、ほかは表題で決める（`app/disclosure_kinds.py` の `category`。語と優先順位は [コーパス](../jobs/corpus.md)「題名から決める種類」）。`label` に `受注・契約` などを入れる。
- EDINET は、有報・四半期報・半期報・臨時報告書とその訂正（`120`〜`190`）だけを出す。確認書・内部統制報告書は有報に添える定型の書類、大量保有報告書・自己株券買付状況報告書・公開買付は株主タブで見るか他社が出す書類なので出さない。同じ docID の取り下げ・不開示の行があれば出さない。
- 月次は `monthly_publications` の公表日のある月を出す。同じ日に TDnet の月次の行があれば出さない。表題も原文の場所も表に無いので、行は月次タブへつなぐ。
- `link` は `documents` が空の行だけに入る。TDnet の PDF（`pdf_name` があり、開示から 30 日以内）、EDINET の閲覧ページ、月次タブ（`#monthly/{code}`）。
- 説明会の書き起こしは `transcripts` の `status = 'ok'` の行（KAB-846）。`key` と `doc_id` は corpus.db と同じ `logmi-<記事番号>`、`source` は `logmi`、時刻は記事の公開日時、`label` はタグから `決算説明会` か `個人投資家向け説明会`、表題は記事の題名に副題を括弧で添える。`documents` は空で、`link` は元の記事。画面は `link` を開かず、下の本文の API を読む。
- `as_of` は、TDnet の一覧を `disclosed_at`、短信 ZIP を `submitted_at`、PDF を `disclosed_date` + `disclosed_time`、EDINET を `submit_datetime`、月次を `published_on` + `published_time`、書き起こしを `published_at` で切る。新しい順に並べて `limit` 件（省くと `FILINGS_LIMIT`、最大 `FILINGS_MAX`）で切る。画面は `limit` を渡さない。MCP の `earnings_docs` は全件を読み、期間の外に残した件数を出す（KAB-898）。

## 説明会の書き起こしの本文（`/api/stock/transcripts/{doc_id}`）

- `doc_id` は一覧の `doc_id`（`logmi-<記事番号>`）。台帳の題名・副題・開催日・公開日時・タグ・元の記事の URL と、corpus.db の書類ごとの最新版の章（`sections` の `name` と `text`、記事の順）を返す（KAB-846）
- 章の名前は `pres-NN <見出し>`（説明の部）と `qa-NN <問い>`（質疑応答）。画面は番号を外し、`qa` には「質疑応答：」を付けて見出しにする
- 台帳に無い、`ok` でない、`as_of` より後に公開された、corpus.db が無いときは `404 NOT_FOUND`

## 有報の設備（`/api/stock/{code}/facilities`）

- 銘柄の最新の有報（`edinet_documents` の `doc_type_code = '120'`、取り下げ・不開示・書類情報の修正の行を除き、`submit_datetime` が一番新しいもの）の ZIP を、要求のたびに置き場（`EDINET_ARCHIVE_DIR`、無ければ共有の `edinet/`）から読む（KAB-817）。訂正有報（`130`）は見ない。表も DB の行も作らない。
- 返すのは `MajorFacilitiesTextBlock`（主要な設備の状況）と `PlannedAdditionsRetirementsEtcOfFacilitiesTextBlock`（設備の新設、除却等の計画）だけ。中身は段落（`kind: "text"`）と表（`kind: "table"`。セルの文字と `colspan`・`rowspan`）の並びで、数には直さない。セルの中と段落の中の改行は `\n` で残し、HTML の空白だけを 1 つに詰める（全角空白は残す）。`h1`〜`h3` のうち `【` を含む節の見出し（「２【主要な設備の状況】」）は `title` と重なるので落とす。`h3` に「(2) 国内子会社」を置く会社があるので、`【` の無い見出しは段落として残す。（注）の行は単位と意味を持つので段落として残す。
- `status` は 3 つ。`ok`、ZIP が置き場に無い `zip_missing`（rclone も EDINET も呼ばない。`sections` は空）、有報の無い `no_annual_report`（書類の欄が `null`）。インスタンスに無い TextBlock は `blocks: null`、「該当事項はありません。」は段落 1 つで返す。銘柄が無ければ `404 NOT_FOUND`。
- 応答は ZIP の展開と XML・HTML の解析で決まる。トヨタ・日立など 10 社の有報を各 20 回読んで p95 137 ms（2026-12-13、手元のディスク）。半分強が TextBlock の HTML の解析、残りがインスタンスの XML の解析である。

## 有報の主要な顧客（`/api/stock/{code}/customers`）

- 列は期末ごとに、最も新しく出た有報（訂正があれば訂正）の `xbrl_major_customer_status` を 1 つ採る（KAB-829）。`parsed` 以外の年も列として残し、`status` と `reason` を返す。`sales` は照合に使った書類の売上で、`parsed` の年だけ入る。
- `customers` は空白だけを除いた顧客名（`key`）で年をまたいで突き合わせ、`name` は最新の年の書類の表記のまま返す。書類のセルの折り返しで「ラ・ ロシュ」「ロシュ・ リミテッド」と空白の位置が年ごとに変わるためで、それ以外の名寄せはしない。同じ書類に同じ名前が 2 行あれば足す。`segment` は最新の年のもの、`share` は同じ年の `sales` に対する %（小数 1 桁）。
- `periods` は期末の新しい順に数えて残す数（1〜20、既定 8）。その範囲に値の無い顧客は返さない。銘柄が無ければ `404 NOT_FOUND`。

## 財務 3 表

- 主要項目だけの表である。会社独自の要素と、対応の付かない PDF の行は足さない（`BS` は「その他」に入る）。

## 月次の公表日

- 書き込みで渡した `publication` は、値を載せた一番新しい月が初めて値を持つときだけ、その月の公表日になる。`month_publications`（`{year, month, publication}` の配列で、`publication` の `confidence` は `exact`）があれば、それ以外で初めて値が付いた月にはその月の分を使う。残りの新しい月は `unknown` / `carried_history` にする。`publication` が無ければ新しい月は `unknown` にする。

## 月次の一覧の絞り込み（`code`）

- `GET /api/v1/tables?code=` は、その銘柄の行だけを返す（KAB-785）。4 字は末尾に 0 を足す。表が無い銘柄は空の配列、形の合わない code は `400 INVALID_PARAM`。行の中身は絞らない一覧の同じ銘柄の行と同じ。

## 月次の時点指定（`as_of`）

- `GET /api/v1/tables` と `/{code}/{year}` は `as_of`（上の「時点指定（`as_of`）の読み方」）を受け取り、その時点で読めた月だけで答える（KAB-732）。
- 月が見えるのは、`monthly_publications` の行があり、`published_on` があり、`published_on` + `published_time` が `as_of` 以前のときだけである。行の無い月は、どの `as_of` でも見えない。
- `published_on` の無い月（`unknown`）は仮置きで見せる（KAB-754）。その銘柄の `exact` の月すべてから、月末から公表日までの日数の最大を取り、月末にその日数と余裕の 3 日（`ASSUMED_MARGIN_DAYS`）を足した日の翌日 0 時から見える。公表の遅れは値ではないので、`as_of` より後に分かった遅れも使う。年度末の月（通期の書類 `period_type = 'FY'` の `xbrl_filings.fiscal_year_end` の月。四半期の書類の `fiscal_year_end` は四半期末なので使わない）とそれ以外の月で、最大を別に取る。当てはまる `exact` の月が無ければ見えない。規則は `app/monthly/publications.py` の `assumed_months`
  - 月の前半に決算を出す会社では、前月分が決算日に出ていないことがよくある（2026-12-09 の本番で、翌月に短信がある `exact` の 223 か月のうち 49 か月は短信の日にまだ出ていなかった）。「締切の前月末分は見える」とすると先読みになるので、銘柄ごとの実績の遅れで待つ
  - 本番の `exact` の 4,791 か月を 1 か月ずつ unknown とみなして当てた（2026-12-09）。`as_of` までに読めた月だけで最大を取ると 36% が本当の公表より早く見え、全期間の最大では 3.7%（多くは 1 日以内）、3 日足すと 0.6%（30 か月）、7 日足すと 0.2%
  - 仮置きで見せた月は `/{code}/{year}` の `assumed_months` に並べる。`latest_publication` は公表日のある月だけから選ぶ
- `/{code}/{year}`: 見えない月の値は `null`、見える値が 1 つも無い要素は出さない、自動ツリーも見える値だけで組む。見える月が 1 つも無い年は、表が無いときと同じ `404 TABLE_NOT_FOUND` にする。
- `/tables`: 見える月の無い年と銘柄は出さない。`all_store_yoy` / `existing_store_yoy` は見える最新の月、`latest_publication` は `as_of` までに読めた公表から選ぶ。`last_ingested_at` が `as_of` より後なら `null` にし、`is_new` / `ingested_today` は `as_of` の日付で数える。プロセスのキャッシュは読みも書きもしない。

## 財務モデル（`/api/models`・`/api/stock/{code}/model`・`/api/stock/{code}/model/context`）

- 保存の規則は [財務モデルの保存の規則](../jobs/model.md)。書き込みは loopback だけ（上の「公開範囲」）。
- `PUT /api/stock/{code}/model` の `forecast` は `doc` と排他。例は `{"2027-1Q":{"net_sales":120,"operating_income":12,"net_income":8,"eps":4.2}}`。最新実績の次から連続した四半期単独値を入れる。金額は百万円、EPS は円。`gross_profit` と `sga` は任意で全期同じ項目にする。事業別の実績がある会社は `segments`（`{"小売":{"net_sales":80,"operating_income":9}}`）も任意で足せる。実績にある事業と調整項目を全部入れ、ほかに全社との差があれば `調整額` を足す。合計が全社と合わなければ `400 INVALID_PARAM` で、ずれた四半期と金額を返す。保存時に 2.1 の行に展開する。1期から保存でき、通期値は4期そろった年度だけ計算する。
- 数式モデル（2.0）の `doc.nextQuarter` と `scenarios`（bear・bull を含む2〜5件）は必須。PATCH の `set.nextQuarter` で全体を置き換える（`.` 区切りの道で 1 か所だけも直せる）。対象期、参照行、公表日と弱気・強気の上書きを検証する。
- actuals.segments は実績四半期別の開示期間と書類ID、事業名別の外部売上・内部込み売上・利益（百万円）。比較可能な単独値を salesQ・profitQ に入れる。開示がないときはキーを省く。
- 検証に落ちた `PUT`・`PATCH` は `422 MODEL_INVALID` で、`error.issues` に issue を全部入れる（`{level, code, message, rowId?, periodId?, scenarioId?}`）。本文の形の誤り（知らないキー、`doc` も `forecast` も無い、`PATCH` の無い行 id など）は `400 INVALID_PARAM`、モデルの無い銘柄と版は `404 NOT_FOUND`、`PATCH` と `PUT` に渡した `revision`（`PUT` も任意）の食い違いは `409 VERSION_MISMATCH`。
- `PUT` と `PATCH` の本文直下に `author_ai` を指定する。`Gemini Neon` と `Gemini Carbon` では `author_version` を省き、他は番号の文字列を必ず渡す（`dry_run` も同じ）。例えば `Claude Opus` と `5.10` なら応答の `author_ai` と `model_key` は `Claude Opus 5.10`。必須項目の省略、候補外、Gemini への番号指定、不正な番号、`PATCH` の `model_key` との不一致は `400 INVALID_PARAM`。同一文書の再送時は既存版の値を返す。一覧と詳細の `creator_ai` は初版、`author_ai` は対象版の作成 AI。詳細の `revisions` には版ごとに `author_ai` が入る。未記録は null。
- `GET /api/stock/{code}/model` の `plan`・`market`・`actuals`・`computed` は保存せず、読むたびに DB の最新の株価・直近 BS・過去四半期単独 PL・会社計画と保存文書から作る。2.0・2.1 の検証を通らない古い版は、`plan` と `computed` が `null` で `issues` に理由が入る。
- `GET /api/stock/{code}/model/context`（任意の `as_of`・`consolidation`）は、その銘柄の `market`・`actuals` だけを返す読み取り専用エンドポイントで、MCP の `earnings_detail`（販管費と事業別の3か月）と未保存 `doc` の `model_compute` が使う。

## 銘柄分析レポート（`/api/stock/{code}/reports`・`/api/stock/{code}/reports/{id}`）

- 保存の規則は [財務モデルの保存の規則](../jobs/model.md)「銘柄分析レポート」。書き込みは `POST`・`PATCH`・`DELETE` で、loopback だけ（上の「公開範囲」）。`PATCH` は元のレポートを書き換えず、直した文書を新しい行として保存する。`PUT` の経路は無い。
- `POST` の本文は `model_key`・`model_revision`・`doc`・`author_ai`（と番号の `author_version`、任意の `dry_run`）。作成 AI の約束は財務モデルの `PUT` と同じ。`dry_run: true` のときだけ `model_key` と `model_revision` を両方とも省け、応答の両方が `null` になる。本文の形の誤りと知らないキーは `400 INVALID_PARAM`、付ける版が無ければ `404 NOT_FOUND`、文書の誤りは `422 REPORT_INVALID` で `error.issues` に全部入れる。
- 一覧は、レポートの無い銘柄でも `404` にせず空の `reports` を返す。画面がモデルの版ごとに引くため。
- 本文は節の見出し `section_titles`（`app/fin_model/report.py` の `SECTION_TITLES`、節の順）も返す。画面が見出しを JS に写さないため。
- 本文の `id` は全銘柄で通しの番号。パスの銘柄と違うレポートの `id` は、無い `id` と同じ `404 NOT_FOUND`。
- `DELETE /api/stock/{code}/reports/{id}` はレポート 1 本の行を物理削除する（KAB-875）。元に戻せない。応答は消した行の `id`・`code`・`model_key`・`model_revision`・`author_ai`・`saved_at` と `deleted: true`。無い `id` とパスの銘柄と違う `id` は `GET` と同じ `404 NOT_FOUND` で、何も消さない。付いた財務モデルの版（`fin_models`）は消さない。

## 統計（`/api/stats`）

- `GET /api/stats` は一覧の行（`rows`）と新着（`news`）を 1 回で返す。`GET /api/stats/{series_id}` は系列のページを返す。`series_id` は大文字小文字を区別しない。無い系列は `404 NOT_FOUND`。
- 値は表示の単位に直して返す（登録の `scale` を掛けた後。小売売上高は億ドル、GDP と輸出額は兆円）。`unit`・`digits` は表示の単位と小数の桁である。
- `change`（前回比）と `yoy`（前年比）の `published` は、出所の印字の値なら `true`、最新の版どうしから計算した値なら `false`。比べる値が無いときは `null`。
- 一覧は系列ごとに最新の日付から 380 日分の行だけを読む（`LIST_WINDOW`）。前年比の相手に足りる幅である。全期間を読むと、本番と同じ FRED 24.8 万行で 1.6 秒かかり、窓で読むと 0.04 秒になる（2026-12-10。応答は全期間と同じ）。
- `as_of` は受け取らない。取り込んだ全部の版から答える。

## 市況の指数（`/api/market/indices`）

- 業種・規模・市場区分の日次騰落率の全期間と、同じ日の TOPIX の終値（`topix`）を 1 回で返す（KAB-865）。期間の切り替えは画面がする。
- `series` の値は騰落率を 100 万倍した整数である。小数のまま返すと、本番の 5 年分で応答が 1.6 倍になり、gzip にかかる時間が 4 倍になった（2026-12-17、手元で 180 ms と 45 ms）。日ごとの丸めの誤差は 0.5×10⁻⁶ で、5 年積み上げても指数 100 に対して 0.01 に届かない。
- `dates` に無い日の値と TOPIX の欠けは `null`。画面は騰落率の `null` を 0、TOPIX の `null` を前の日の終値として描く。
- 応答はプロセスの中に DB の版（`PRAGMA data_version`）ごとに持つ。版が変わるたびに作り直し、本番の読み取り専用の囲いで 20 回 p95 114 ms（組み立て・JSON・gzip）、手元の HTTP で作り直し p95 129 ms・使い回し 2 ms（2026-12-17、全期間 51,920 行）。

## 市況のヒートマップ（`/api/market/heatmap`）

- 直近の営業日（`market_index_daily` の業種の最新日）の全銘柄を 1 回で返す（KAB-866）。業種の絞り込みはブラウザでする。ツリーマップは全業種の銘柄を描くので、業種ごとに分けて返しても往復が増えるだけである。
- `stocks` の 1 行は `[code, name, sector33, market, 騰落率, 売買代金, 時価総額]`。騰落率は「市況の指数」と同じく 100 万倍した整数、売買代金と時価総額は百万円の整数。騰落率は同じ銘柄の前の行の `adj_close` との比で、前の行が無ければ `null`。母集団の条件は指数と同じ `POPULATION` で、優先株は入らない。ただし指数はその日の所属（`stock_class_intervals`）に掛け、ヒートマップは今の `stocks` に掛けるので、銘柄一覧の更新とずれた日は数が合わないことがある。
- `sectors` はその日の業種の騰落率（`market_index_daily` の値）。業種別の指数グラフの右端の 1 日と同じ数になる。
- 本番の 2026-12-17 の 3,660 銘柄で、読み取り専用の囲いで 20 回、組み立て p95 35 ms・gzip p95 36 ms・合計 p95 72 ms（測った時点では本番に `market_index_daily` が無かったので、その日の業種の行を一時表に作った）。応答は「市況の指数」と同じく DB の版ごとに持つ。

## 市況の騰落レシオ（`/api/market/breadth`）

- 市場区分ごとに、`market_breadth_daily` の新しい 60 営業日を新しい順に返す（KAB-867）。市場の切り替えと 10 行・60 行の切り替えは画面がする。
- 騰落レシオはサーバーで計算する。窓関数で表の全期間を数えるので、60 行目の 25 日の値にも、返さない古い日が入る。`days` の各 n について、n 営業日の値上がりの合計を値下がりの合計で割って 100 を掛け、小数 2 桁に丸める。n 日に足りない行と、値下がりの合計が 0 の行は `null`。
- 出来高は百万株、売買代金は億円の整数。`topix_chg` は `topix` 表の前の行の終値との差で、前の行が無ければ `null`。
- `topix_tr`・`topix_tr_chg` は配当込みTOPIX（`index_bars` の `6000`、KAB-927）の終値と前の行との差。その日の行がまだ無ければ両方 `null` で、前の日の値は入れない。
- 本番の 2026-12-17 の 3 市場 180 行で、読み取り専用の囲いで 20 回、組み立て・JSON・gzip の合計 p95 44 ms（測った時点では本番に `market_breadth_daily` が無かったので、`rebuild` で一時表に作った。作るのに 24.7 秒）。応答は「市況の指数」と同じく DB の版ごとに持つ。

## ストップ高・ストップ安の理由（`/api/ranking/limit-reasons`・`/api/ranking/limit-reasons/{id}`）

- 書き込みは `POST` と `DELETE` で、loopback だけ（上の「公開範囲」）。
- `POST` の本文は `code`・`date`・`reason`（と任意の `sources`・`side`・`dry_run`）。その日の `daily_prices` に `upper_limit = 1` または `lower_limit = 1` が無ければ `404 NOT_FOUND`。同日に両方 `1` の銘柄だけ `side`（`upper` か `lower`）を必須とし、省くと `400 INVALID_PARAM`。文書の誤り（`reason` が空・200 字超、`sources` が 10 件超、URL の形が違うなど）は `422 LIMIT_REASON_INVALID` で `error.issues` に全部入れる。
- `limit_move_reasons` は追記のみで、同じ銘柄・日・方向の最新と同じ内容なら行を足さず `unchanged: true` を返す。読み取り（`GET /api/ranking/price` の `stop_high` / `stop_low` と `GET /api/ranking/limit-reasons`）は同じ銘柄・日・方向で最も新しい 1 行を返す。
- `DELETE /api/ranking/limit-reasons/{id}` は 1 行を物理削除する。無い `id` は `404 NOT_FOUND`。

## エラー

- `ApiError` は `{"error": {"code": "...", "message": "..."}}` で返す。月次のほか、銘柄と大量保有の API も使う。
- コードとステータスの一覧は `tests/nonfunctional/test_api_errors.py` が持ち、コードが増減すると落ちる。1 つのコードは 1 つのステータスにだけ使う。

## スクリーナーの増配 × 高利回り

`GET /api/screener/dividend-raises?days=20` は株価の最新日までの1〜60営業日を対象に、開示日ごとの該当銘柄を返す。画面の「増配 × 高利回り」を開くか、期間を選ぶか、「更新」を押すと再計算する。ステージとRSの絞り込みは独立している。

- 内国株券で、年間配当の増加率が10%以上500%未満、予想配当を開示日終値で割った利回りが3.5%以上15%未満、当日を含む20営業日の売買代金合計を20で割った値が5,000万円以上。株価がまだない開示は次の取込を待つ。
- 期中は同じ決算期の直前予想と比較する。本決算は直前予想から実績への変化と実績から来期予想への変化の大きい方を採用し、利回りには来期予想を使う。途中に分割があれば直前予想との比較を外す。銘柄ごとに同日最大の増配を表示するため、後の訂正や特別配当は個別に確認する。
- `basis` は比較の種別、`before_dividend` と `after_dividend` は比較した年額、`dividend` は利回りに使った年額。金額は円、率はパーセント、`age` は開示日を0とする経過営業日。過去の開示時点での判定で、現在も同じ予想や利回りとは限らない。
