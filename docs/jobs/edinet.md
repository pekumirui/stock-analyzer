# 取込と保存の規則: EDINET

EDINET API v2（`EDINET_API_KEY`）と金融庁の EDINET コードリスト（キー不要）から、TDnet・J-Quants に無い法定開示を取るときの判断の正本。財務 XBRL は TDnet の短信と同じ `app/xbrlp` で読む（[XBRL の取込](xbrl.md)）。ジョブの時刻・引数は自動生成の [ジョブ設計](gen/edinet.md)、書類種別ごとに書く表は [データの流れ](../dataflow/edinet.md)、表・列は [スキーマ](../schema/edinet.md)。取る書類種別は `app/edinet/` の各モジュール（`xbrl.py` の `DEFAULT_DOC_TYPES`、`buybacks.py`・`tender_offers.py`・`large_holdings.py` の `DOC_TYPES`）、縦覧期間は `buybacks.py`・`tender_offers.py`・`large_holdings.py` の `KEEP_YEARS` と、有報・半期報・四半期報の `archive.py` の `_KEEP_YEARS`。

## 全体構成と対象書類

有価証券届出書・発行登録書など（`010`〜`110`）、臨時報告書（`180`）、親会社等状況報告書（`200`〜`210`）は一覧だけ残し、本文は取らない。募集・売出しの手続き、事由ごとの自由記述 1 つ、非上場の親会社の開示で、業績・株主の分析に使わないため。

## 共通基盤

`app/edinet_wrapper/` は vendor なので改変しない。ジョブ側の共通処理は `app/edinet/client.py`。

### 提出者

コードリストで `edinet_filers` と `stocks.edinet_code` を作る（`app/edinet/codes.py`）。TOKYO PRO Market の銘柄は EDINET コードが無く、ETF・ETN は運用会社の EDINET コードしか無いので、どちらも `NULL` にする。

### 書類一覧

- 取下げ・不開示・メタデータの修正は、その事象の日の一覧に同じ `doc_id` で再掲される。元の行を消さずに残すため、`edinet_documents` の主キーは一覧の日と連番で、`doc_id` を含めない（[スキーマ](../schema/edinet.md)）。
- 大量保有（`350`・`360`）と公開買付け（`240`〜`340`）の一覧の `sec_code` は、対象銘柄でなく提出者のもの。対象銘柄は各パーサが本文から取る。
- 取り直す日と確定の判定は `app/edinet/documents.py`、事後の事象を各表へ伝える規則は同じファイルの `apply_events`。

### 証券コードの紐付け（KAB-80）

上場廃止の会社の書類も分析に使えるよう（生存者バイアスを避ける）、`edinet_documents.code` には開示時点の証券コードを入れ、`stocks` にあるかは問わない。決め方は `app/edinet/documents.py` の `link_codes` だけにある。一覧を取ったあとと、コードリストを取り込んだあとに流れる。

1. すでに `code` が付いた行は、4 の再使用のときを除いて書き換えない。
2. 書類の `sec_code` が `stocks` にあればそれ。無ければ提出者の今の `sec_code`（`stocks` にあるとき）。上場前の書類はこれで今のコードに付く。
3. どちらも無ければ書類の `sec_code`。上場廃止の会社、名証・札証だけに上場の会社がここで付く。`00000` は上場前の仮の値なので使わない。
4. 1 つのコードを 2 つ以上の EDINET コードが使ったら（コードの再使用）、そのコードの書類はすべて `NULL` にし、`WARNING edinet code-reused` を出す（Slack に届く）。どちらの会社の書類かを規則で決めない。すでに `xbrl_filings` に入った分は残るので、出たら人が見て持ち方を決めてから直す。

会社の同一性は EDINET コード、時期は書類の日付で分かるので、`stocks` と二重のマスタや期間の表は作らない（市況の指数が使う区分の区間 `stock_class_intervals` は書類の銘柄付けに使わない。[株価・決算](market.md)）。`stocks` に廃止銘柄の行を足す案（案A）は取らなかった。`stocks` の主キーが `code` なので再使用を持てない、`stocks` を一覧に使う画面・ジョブをすべて直す必要がある、`daily_prices`・`statements` はすでに `stocks` に無いコードを持っており、XBRL もそれに揃う、の 3 つが理由。

`xbrl_filings.code`（`source='edinet'`）も同じコードになる。TDnet の短信は今までどおり `stocks` にあるコードだけ読む（`app/xbrl/jobs.py` の `_plan_row`）。銘柄ごとの API（`/api/stock/{code}/…` など）は、`stocks` に無いコードには XBRL があっても何も無いコードと同じ応答を返す（`tests/edinet/test_edinet_xbrl.py`）。銘柄をまたいで読むのは MCP（`xbrl_diff_summary`・`corpus_search`・`db_query`）、本文コーパス（`jobs/corpus/edinet.py`）と検証の道具で、廃止銘柄も対象にする。

### 書類の ZIP

ZIP は `app/edinet/archive.py` の `download` が探す。手元の `data/edinet` にあればそれを読む。手元に無く（移動の設定で OneDrive へ移したなど）、縦覧期間切れか EDINET が 404 で、退避の記録があれば OneDrive から読む。OneDrive から読んだ ZIP は手元に戻さない。

## 書類種別ごとの取込規則

### 有報・半期報の財務 XBRL

対象の選び方とメタデータは `app/edinet/xbrl.py`。直らない欠損（404）は `failed` で終了コード `0`、5xx は `1`。

#### 1 書類だけ読み直す

`--doc-id <書類管理番号> --reparse` で、その 1 件だけ読み直す。指紋（`raw_sha256`）は記録するだけで判定に使わないので、`--reparse` が要る。別の書類の一式が入った ZIP は、先に `config/xbrl/zip_manifest_only.json` に載せる（KAB-592）。

```bash
python jobs/edinet/edinet_xbrl.py --doc-id S100W2KO --reparse
```

#### 前年度欄を残す（KAB-662）

当期以外の context は、次元の無い本表の数値（`jpcrp_cor` 以外）と、前年同期のセグメントの数値（KAB-1030）だけ残す（`app/edinet/xbrl.py` の `keep_fact`）。会計基準を変えた会社の過去の期を、後の書類の前年度欄で組み直すため（[XBRL の取込](xbrl.md)「財務3表」、KAB-654）。`jpcrp_cor` の「主要な経営指標等の推移」は、基準を変えた年に古い基準の年度も並ぶので捨てる。

KAB-662 より前に読んだ書類には前年度欄が無い。1 年前の期と会計基準が違う書類だけ読み直すには `--restating` を付ける。おおむね 2018 年以前の IFRS の書類は、値が `jpcrp_cor` の推移表にしか無いので、読み直しても前年度欄は増えない。

```bash
python jobs/edinet/edinet_xbrl.py --restating
```

#### TDnet 短信 XBRL との住み分け

TDnet の短信 XBRL（`source='tdnet'`）とは上書きし合わず、同じ期でも別の行で持つ。`statements` は発表直後の短信と粒度もタイミングも違うので、EDINET からは書かない（`tests/nonfunctional/test_statements_writers.py`）。財務 3 表で出どころを合わせる規則は `app/xbrl/three_statements.py`。

#### タクソノミが足りないとき

タクソノミは足りない分だけ自動で落とす（[XBRL の取込](xbrl.md)「ZIP とタクソノミ」）。新しい年度の版は手で足さなくてよい。ホストの障害などで `failed` が残ったら読み直す。

```bash
python jobs/edinet/edinet_xbrl.py --retry-failed
```

### 有報の地域ごとの情報（KAB-687）

「地域ごとの情報」は XBRL に数字として無く、表（TextBlock）でだけ載る。`app/xbrl/geo_regions.py` が規則で読み、`app/edinet/geo_regions.py` が入れる。半期報にはほぼ載らないので有報だけ読む。状態の意味は [スキーマ](../schema/xbrl.md) の `xbrl_geo_status`。

### 有報の主要な顧客ごとの情報（KAB-829）

「主要な顧客ごとの情報」も表（TextBlock）でだけ載る。`app/xbrl/major_customers.py` が読み、`app/edinet/major_customers.py` が地域と同じ有報の取り込みで入れる。状態の意味は [スキーマ](../schema/xbrl.md) の `xbrl_major_customer_status`。画面は [銘柄](../screen/stock.md)「事業別」。

- 要素は `InformationForEachOfMainCustomers`・`InformationAboutMajorCustomers` で始まる TextBlock。会社の拡張要素（名前の後ろに語が付くもの）も同じに読む。連結を先に、当期の文脈だけ読む。要素の中は顧客の見出しから読み、顧客でない「〜に関する情報」「〜の情報」の見出しで止める。次の注記まで 1 つの要素に入れる会社があり、止めないと契約負債の表を顧客と読む。要素の無い 2016〜2018 年の書類は、セグメント注記の中の見出し「主要な顧客」から、次の番号の見出し（「６ 現金及び現金同等物」のような全角の数字と空白も）・【・報告セグメントごと・のれん・減損・関連当事者の手前までを切り出す。止めないと現金や繰延収益の表を顧客と読む。セグメント注記は前期と当期を 1 つの TextBlock に並べるので、前期の見出しの下の節は読まない。
- 顧客名は書類のまま持つ（空白の連続を 1 つにし、末尾の ※・(注) を外すだけ）。会社をまたいだ名寄せはしない。
- 2 期の表は当期の列を読む。当期が「－」の行は「当期は 10% 未満」の意味なので持たない（0 にしない）。
- 表の形の揺れ（KAB-834）: 見出しの行と顧客の行を別の表に分ける会社は、見出しだけの表の列を次の同じ幅の表に当てる。見出しの字の間の空白（「売 上 高」「相 手 先」）は詰めて読み、金額の列は売上・収益・金額のほか「営業収入」「完成工事高」も読む。1 つのセルに改行で顧客を並べた行は、名前・金額・セグメントの数がそろうときだけ分ける。顧客名が文（「主要な顧客は〜であり」）にだけあり、表が前期と当期の金額 1 行だけのときは、文の名前に当期の金額を当てる。「記載を省略」の文を表のセルに書いた書類は `none`。範囲で書く表（「10%～20%」）は読まない。
- セグメント注記が散文だけ（`failed` の `text_only:`）のときは、MD&A（`ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock` 等）の「主な相手先別の販売実績」の表をフォールバックで読み、検証を通って `parsed` になったときだけ採用する（既存の `parsed`・`none`・`no_table`・`mismatch` は変えない）。
- 単位は文・単位だけの表・金額の見出し（「売上高（千円）」）・セルの「1,024,208千円」から読む。どこにも無いときは、全行が売上の 9.5〜100% に入る円の単位が 1 つだけのときに限ってそれを当て、`unit_guessed` にする。米ドルなど円でない単位は `failed`。
- 照合の売上は同じ書類の当期の売上（次元の無い値、個別だけの会社は NonConsolidatedMember の値）。売上を超える顧客が 1 行でもあれば、書類の単位の書き誤り（「百万円」と書いて千円の値）とみて直さず `mismatch` にし、行は持たない。10% 未満の顧客は会社が任意に載せた本物なので残す。
- 手元の ZIP から作り直すのは `python jobs/edinet/major_customers.py --zips <ZIP のフォルダ>`（`--codes`・`--dry-run`）。書類ごとに消してから入れるので、何度流しても同じ行になる。本番の有報 38,013 件では none 21,969・parsed 14,332・no_table 1,293・failed 415・mismatch 4、23,905 行のうち 22,691 行が売上の 9.5〜100% に入った（2026-12-14、prod-run）。failed の多くは顧客名を表でなく文で書く書類（232）と、範囲で書くなど規則で読めない表（176）である。表の形の揺れを読むようにした後（KAB-834）は、そのときの failed のうち table_unread 176・見出しだけの text_only 13 ほかの 197 件で parsed 150・none 10・mismatch 1 に変わり、failed は 36 件に減った。parsed だった 112 件・none だった 188 件の抜き取りは 1 件も変わらない。
- cron の `edinet_xbrl` で有報の主要顧客が読めなかった（`failed`）ときは、取込の行 `edinet xbrl parsed doc_id=… customers=failed` が #alerts-batch に届く（KAB-836）。`none`・`no_table`・`mismatch` は届かない。読めなかった書類は人が原本を見て、規則で読めるなら読み取りを直す。
- 一覧の行は `doc_id=… status=… reason=…` の形で出す。書類ごとの `failed` は読めなかった書類の状態でジョブの失敗ではないので、batch のアラート（`failed doc_id=`）に当たる形にしない。

### 有報の大株主の状況・所有者別状況

正規化は `app/xbrl/shareholders.py`。所有者別の比率は小数（`0.2780` が 27.80%）で持つ。大株主は MCP の `stock_holders` だけに出し、画面には出さない（引き方は `app/holders.py` の `major_shareholders`）。

KAB-266 より前に読んだ書類には大株主の fact が無く、`--rebuild` では埋まらない。大株主の行だけを ZIP から足すには次を流す（`app/edinet/shareholders.py`）。`edinet_xbrl.py --reparse` は前年度欄・セグメントの名前も今の読み方で書き換えるので使わない。

```bash
python jobs/edinet/edinet_shareholders.py --fill-missing
```

1 書類ごとに確定し、埋めた書類は次から選ばない。ZIP に大株主の表が無い書類（`no_table`）は、流すたびに 1 回だけ読み直す。

### 大量保有報告書

読み取りは `app/edinet/large_holdings.py`、画面向けの引き方は `app/holders.py`。後から古い時点の報告書を訂正しても、報告義務発生日の新しい報告書を現在の保有として残す（KAB-647）。

#### 報告義務発生日の誤記補正

提出者が年を取り違えて未来の日付を書き、訂正も出さない事例がある（KAB-372）。確かめた誤記は `config/large_holding_date_fixes.json` に `doc_id` と正しい `obligation_date` を載せ、`python jobs/edinet/edinet_large_holdings.py --reparse-fixes` で反映する。未登録の未来日は通常実行が `WARNING edinet lvh obligation-date-future` を出す。

### 自己株券買付状況報告書

読み取りは `app/edinet/buybacks.py`。株主総会と取締役会の決議は同じ枠のことも別の枠のこともあるので、月次・累計は決議枠の和でなく、その月に動いた行の合計（累計は最大値）にする。決議ごとの内訳は `edinet_buyback_resolutions` に持つ。

#### 取得状況の誤記補正

日別の行・計・進捗率がそろって同じ値を示すのに、累計の行だけが違う誤記があり、そのままだと「報告月の取得が累計を超えている」で `failed` になる（KAB-834 の S100ZNM9）。確かめた誤記は `config/buyback_value_fixes.json` に `doc_id`・決議（`kind`・`resolution_date`）・列・書かれた値（`recorded`）・正しい値を載せる。読んだ値が `recorded` と同じときだけ直し、違えば `WARNING edinet buyback value-fix-mismatch` を出して直さない。`failed` の書類は毎時の回が読み直さないので、載せたら `python jobs/edinet/edinet_buybacks.py --retry-failed --from <提出日> --to <提出日>` で読み直す。

### 公開買付け

買付者と対象会社が別々に書類を出すので、書類ごとの行（`edinet_tender_offer_docs`）を案件 1 行（`edinet_tender_offers`）に束ねる。公開買付報告書（`270`）と意見表明報告書（`290`）には届出書（`240`）への `parent_doc_id` が入らない。束ね方は `app/edinet/tender_offers.py` の `refresh_offers`。

## 運用

### cron とログ

直らない欠損（縦覧期間切れ・404）は DB に `failed` を残して終了コード `0`、通信障害（5xx・タイムアウト）とパース失敗は `1` にして Slack に通知させる。

### EDINET のメンテ

金融庁は日曜深夜や四半期末に API を止め、`503` を返す。ジョブは `app/edinet/client.py` の `skip_on_maintenance` で 1 行の `WARN` を出して終了コード `0` で抜ける。翌日以降の通常実行が一覧を取り直すので、手で埋めなくてよい。

### ZIP の退避と過去分の取り直し

cron の `jobs/ops/backup_data.py` が `data/edinet` の ZIP を OneDrive へ送る。写すか移すかは `BACKUP_OFFSITE_MOVE` で決まる（KAB-439・KAB-717。[SQLite バックアップ](../DESIGN_backup.md)「共有ファイルの退避」）。移した ZIP は縦覧期間が切れても `download` が OneDrive から読むので、読み直せる。まとめて手元に戻すときは `app/edinet/archive.py` の `rclone_copy` で種別のフォルダごと戻してからジョブを流す。

### 上場廃止の会社の過去分（KAB-80）

紐付けを変えた直後は、上場廃止などで `code` が空だった書類に一度に `code` が付き、有報・四半期報などの財務 XBRL が取込待ちになる。EDINET からは提出から約 10 年で取れなくなるので、古い日付から先に読む。cron の `edinet_xbrl.py` は新しい書類から読むので、古い分は `--from`・`--to` で区切って手で流す。

```bash
python jobs/edinet/edinet_codes.py
python jobs/edinet/edinet_xbrl.py --to 2016-12-31 --limit 0
python jobs/edinet/edinet_xbrl.py --from 2017-01-01 --to 2017-12-31 --limit 0
```

cron の `edinet_xbrl.py` と同じ書類を同時に読まないよう、手で流すのは cron の回が無い時間にする（時刻は [JOBS.md](../JOBS.md)）。残りは cron の回が消化する。読んだ ZIP は `data/edinet` に残る。

### 初回投入の手順

空の環境では、銘柄マスタ（`run_batch.py`）が入った状態で次の順に流す。

```bash
python jobs/edinet/edinet_codes.py
python jobs/edinet/edinet_documents.py --backfill-years 5
```

そのあとは cron の回ごとに `--limit` 件ずつ消化する。まとめて全件読むときは、各ジョブ（`edinet_xbrl.py`・`edinet_large_holdings.py`・`edinet_buybacks.py`・`edinet_tender_offers.py`）に `--limit 0` を付けて手で流す。
