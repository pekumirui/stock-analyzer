# 取込と保存の規則: 開示の文章のコーパス

手順と引数は [ジョブ設計: 共通・運用](gen/common.md) の `corpus/tanshin`・`corpus/tanshin_pdf`・`corpus/edinet`・`corpus/timely`。説明会の書き起こし（`source=logmi`）の規則は [説明会の書き起こし](transcripts.md)。書き込み・読み出し・検索は `app/corpus/__init__.py`、短信は `app/corpus/tanshin.py`、有報は `app/corpus/edinet.py`。ここにはコードから読めない理由だけを書く（KAB-714）。

## なぜ stock.db と別のファイルか

- 文章は数値の表より桁違いに大きい。`stock.db` に入れるとバックアップと本番の切り出しが重くなる
- 書き込みは取込のジョブだけで、`stock.db` のロックを取り合わない。消しても `stock.db`・OneDrive の ZIP・`data/timely` の PDF から作り直せる。作り直しで TDnet・IRBANK・EDINET は読まない
- 置き場は `data/corpus/corpus.db`（`SHARE_ROOT` があればその下）。ジョブは `--corpus` で替える

## 行と版

- `sections` の 1 行が 1 つの書類の 1 つの章。短信は添付資料を見出しで章に分ける（下の「短信の章」）。`tanshin-qualitative-1`・`tanshin-pdf-1` の版は添付資料まるごとを `qualitative` の 1 章にしていた
- `doc_id` は外の番号にする。短信は TDnet の書類 ID（`xbrl_filings.doc_id`）、適時開示は 14 桁の開示番号。`xbrl_filings.id` は DB を作り直すと変わるので使わない
- 一意キーは `(source, doc_id, section, extractor)`。`extractor` は抽出器の版で、文章の作り方を変えたら上げる。古い行は消さずに新しい行を足す
- 読み出しと検索は書類ごとの最新版だけを見る。最新版は、`(source, doc_id)` で最後に足した行（`id` が最大）の `extractor` と同じ `extractor` の行（KAB-724）
  - 章ごと（`(source, doc_id, section)`）に最新を決めると、新しい版で章の名前が変わったとき、古い章と新しい章がどちらも最新に残り、同じ文章が検索に 2 回当たる
  - 新しい版で章が 0 だった書類は行が足されないので、古い版が最新のまま残る。抽出を直して文章が取れなくなった書類で、読めるものまで消さないため
  - 同じ式を `_latest()`・`latest_sections` ビュー・`section_yoy`・索引のトリガーが使う
- `sections` は書き換えも削除もしない（トリガーで止める）。全文検索の索引 `sections_fts` は本文を `sections` から引く作りで、行を足したときのトリガーだけで更新する。書き換えや削除をすると索引と食い違う。直すときは `extractor` の版を上げて足す
- `extractions` は書類ごとに読んだ記録。章が 1 つも無かった書類も残すので、再実行で同じ ZIP を読み直さない

## いつ入るか

- 日中の TDnet の連鎖（`tdnet_list` から始まる cron の行）の最後と、corpus の連鎖（`jobs/corpus/` のジョブを並べた cron の行）で入れる。時刻は [JOBS.md](../JOBS.md)。決算の日のうちに `corpus_read` で読めるようにするため（KAB-788）。corpus の連鎖だけだと、昼に出た短信が翌日まで読めない。`available_at` は開示の時刻なので、締切で切る決算予想では、バックテストで読めた材料が本番の事前予想で読めなかった
- corpus.db に書くジョブは同時に 1 本だけ。SQLite は書き手が 1 つで、ほかは 30 秒待つと落ちる。入れ済みかの判定はジョブの初めに 1 度読むので、適時開示を入れる 2 本（定期の `timely.py` と手で流す `timely_irbank.py`）が重なると同じ開示が 2 度入る
  - `corpus.open_engine` が `corpus.db.lock` の排他ロックをプロセスの終わりまで持つ。取れなければ 10 分待ち、取れなければ `busy` と出して書かずに終わる（終了コード 0）。どのジョブも何度流しても同じ結果なので、次の回が拾う
  - 手で長く流す `tools/corpus/timely_irbank.py` もロックを持つ。流している間、定期の分は飛ぶ

## available_at

- その文章が市場で読めるようになった時刻（JST）。短信は `xbrl_filings.submitted_at`、有報は `edinet_documents.submit_datetime`（EDINET の提出日時）
- 適時開示は `tdnet_disclosures.disclosed_at`（分まで）。強い元の時刻が残るので、TDnet の一覧・IRBANK の API の `disclosed_at`・短信 ZIP の `submitted_at` の順（[`xbrl.md`](xbrl.md) の `tdnet_disclosures`）
- 有報で提出日時が無い書類は入れない。`file_date` の 0 時で埋めると、実際より前に読めたことになる
- 抽出した時刻（`created_at`）ではない。文章は開示のあと変わらないので、検索の `as_of` は `available_at` だけで切る（切り方は下の「全文検索」）

## 適時開示

業績や株価に関わる開示（下の「題名から決める種類」）を、決算予想が締切時刻までに読めるようにする（KAB-749・KAB-842・KAB-899）。選ぶのは `app/corpus/timely.py` の `notices`、書き込みは `ingest`。

- `source` は `timely`。`tdnet` と分けるのは、`lake/tanshin_decisions` が `tdnet` の書類をすべて採点の候補にするのと、`documents`・前年比較が短信の期を前提にするため。`documents` の期の列は `NULL`
- 対象は stock.db の `tdnet_disclosures`（KAB-840）の行。一覧を読むのは `jobs/xbrl/tdnet_list.py`（TDnet の連鎖と corpus の連鎖の先頭）と `tools/corpus/timely_irbank.py` だけで、`jobs/corpus/timely.py` は表を 1 度の SELECT で読む（`timely.notices`）。種類を足しても一覧を読み直さずに次の回が入れる
- `doc_id` は 14 桁の開示番号（`tdnet_disclosures.disclosure_no`）。本文をどこから作っても同じ番号になる。MCP の `corpus_read` も 14 桁で引く。`earnings_docs` の doc_id の列は corpus.db にある doc_id をそのまま出す（KAB-843）
  - 18 桁（TDnet の PDF 名 `1401…`・ZIP 名 `0912…`）の行が残っていると `timely.ingested` が止める（同じ開示を 14 桁でもう 1 度足さないため）
- 本文は次の順に探し、最初にあったもので作る（`timely.HELD`）。どれも stock.db か `data/timely` にあるので、作り直すときにネットワークを使わない
  1. TDnet の ZIP の `summary`（`xbrl_filings.disclosure_no` で結ぶ。`summary` だけの ZIP に限る。`extractor` は `timely-zip-1`）。`prose(whole_tables=True)` で文字にし、表の行はセルをタブでつなぐ。修正前後の数字の表を残すため
  2. `tdnet_pdf_documents` の HTML（`timely-html-1`）。変換した HTML のページの行をそのまま並べる（`html_text`）。文字化けしたページは落とす
  3. `data/timely/<4桁>/<14桁>.pdf`（`timely-pdf-1`）。文字は説明資料の索引と同じ `briefing_index.extract_pages` で取る
  4. どれも無いときだけ PDF を取る。cron の `jobs/corpus/timely.py` は TDnet（`tdnet_disclosures.pdf_name`）から直近の引数の日数の分だけ、`timely_irbank.py` は IRBANK の API から。取れないものは `missing` に数え、次の回にまた探す
- 章は `body` だけ。本文の頭に題名（`tdnet_disclosures.title`）を置く。検索の抜粋に題名が出ないため。画像だけの PDF は題名だけの章になる
- 対象は題名で決める（下の「題名から決める種類」）。`doc_type` に当たった種類を `+` でつないで入れる
  - 説明資料（`briefing`）だけに当たる開示は、説明資料の索引（`briefing_documents`）にあれば入れない。索引のほうにページの目次と画像があるため。索引に入るのは表題が `title_decision` に合う資料だけで、「質疑応答の公開のお知らせ」のような残りを corpus で読む。索引の採否を広げないのは、PDF が TDnet から 30 日で消え、索引には `data/timely` の PDF を読む道が無いため
  - 入れたときの `doc_type` は書き換えない（`sections` は追記だけ）。種類や語を足す前に入った行は、入れたときの種類のまま残る。画面と `earnings_docs` は題名から毎回決めるので食い違わない
- 1 回に入れるのは `--limit`（既定 1,000 件）まで、公表の新しい順。種類を足した直後や過去の PDF がまとまって届いたときも、corpus.db の排他ロックを数分で放し、ほかのジョブが待ちきれずに飛ぶのを防ぐ。残り（`waiting`）は次の回が入れる
- 本文がどこにも無い開示（`missing`）は、番号をまとめて 1 度照らして外す（`timely.held`）。1 件ずつ探すと、PDF の無い古い開示が増えたぶんだけ毎回遅くなる
- 業績予想・配当予想の修正（`forecast_revision`・`dividend_revision`）は、題名に加えて J-Quants の `statements.type_of_document`（`EarnForecastRevision`・`DividendForecastRevision` と REIT のもの）と `xbrl_filings.doc_type` でも選ぶ。修正の開示の約 12%（1,661 件）は題名に「修正」が無い（「配当予想に関するお知らせ」など）
  - 修正の開示の原文は、2026-08-09 までは PDF だけ（`tdnet_pdf_documents` の HTML。2021〜2025 年は J-Quants の修正の開示がすべてそろう）。2026-08-10 からは TDnet の ZIP が入り、本文は `summary` だけ（`qualitative` が無いので短信の corpus に入らない）
- TDnet の連鎖（その日の分）と corpus の連鎖（直近 7 日）で `jobs/corpus/timely.py` が入れる。引数は TDnet から PDF を取る日数。TDnet は約 30 日しか残さない
- それより前は `tools/corpus/timely_irbank.py --since <日>` を手で流す（手順は [`deploy/README.md`](../../deploy/README.md)）。IRBANK の API（https://docs.irbank.net）の銘柄ごとの開示一覧と PDF を、鍵 `IRBANK_API_KEY` で読む。一覧の TDnet の行はすべて `tdnet_disclosures` に `origin=irbank` で入れてから、その銘柄の表の開示を上の順で入れる
  - IRBANK の規約（2026-11-30 施行）は、API（IRBANK Connect）を除く自動取得を禁じている。irbank.net の一覧のページと、認証の無い `api.irbank.net/api/market-files/...` の PDF（画面表示用。IP ごとに 1 日 200 件）は、プログラムから読まない（KAB-900。`tests/nonfunctional/test_repo_guards.py` が落とす）
  - 1 日の上限は一覧と PDF を合わせて Free 200・Standard 1,000・Pro 4,000 回（JST 0 時に戻る）、ほかに 1 分 60 回。使い切ったら `stopped=daily_limit` で止まり、翌日 `--from` で続ける。`--until-code` はその銘柄の手前で止める（2 周目で前半の銘柄だけ流すため）
  - TDnet の開示は公表から 24 時間たつまで API で取れない。直近は cron の `jobs/corpus/timely.py` が TDnet から取る
  - 取ったデータは私的な分析の範囲で使う。第三者への再配信はできない
- PDF は `data/timely/<4桁>/<14桁の開示番号>.pdf` に残し、`backup_data` が OneDrive へコピーする。IRBANK の契約がいつまで続くか分からないので、取り直せない原本として扱う
- PDF を先に置いてから本文を作る。読めない PDF でも原本は残る

### 題名から決める種類

題名から種類を決める規則は `app/disclosure_kinds.py` の `RULES` の 1 か所だけに置く（KAB-899）。画面のニュース欄・決算速報のニュース欄・`earnings_docs` は `category`、corpus.db と決算予想の pit は `matched` を使う。語を変えるときは `tests/corpus/test_disclosure_kinds.py` に題名を足し、本番の全銘柄の題名で新旧を比べる。

- 優先順位は `RULES` の並び。前からある語で決算、修正、説明資料、月次、（足した語の修正）、M&A、借入、特別損益、資産譲渡、受注と見て、どれにも当たらなければ、足した語で事故・不正、説明資料、M&A、特別・営業外損益、資金調達、受注・契約、設備投資、自社株買い、配当の順に見る
- 1 つの題名が複数の種類に当たるとき、画面は先に当たったもの 1 つを出し、corpus.db の `doc_type` は当たったものを全部、同じ順でつなぐ。前からある語を上に置くのは、語を足しても付いている種類が動かないようにするため
- 1 つの種類が 2 行に分かれているものがある。前からある語と、足した語とで、除く語と優先順位が違うため
- 足した語は、日本語の無い題名と「英語版」「英文」の付く題名には当てない。同じ開示の日本語版があるため
- 「（訂正）」「（開示事項の経過）」は題名に元の開示の語が残るので、元と同じ種類になる

| 画面の種類 | `doc_type` | 入れるもの | 入れないもの |
|---|---|---|---|
| 決算 | （corpus では短信の章） | 決算短信 | |
| 修正 | `forecast_revision`・`dividend_revision` | 業績予想と配当予想の修正、業績予想の公表・取り下げ、予想や前期の実績との差異 | 中期経営計画の目標の修正 |
| 説明資料 | `briefing` | 決算説明資料、決算補足資料、質疑応答、書き起こし、決算概要 | 説明会の開催の案内 |
| 月次 | （入れない） | 月次、速報 | |
| M&A | `m_and_a` | 子会社化・株式や事業の取得と譲渡、公開買付け、MBO、資本業務提携、経営統合、出資、子会社や合弁会社の設立 | グループ内の合併、第三者割当の株式譲渡報告書、法定の事前・事後開示書類、持株会社への移行、自己株式の公開買付け、業務提携だけのもの |
| 資金調達 | `borrowing`・`financing` | 借入とその契約、増資、売出し、社債、第三者割当の新株予約権、資金使途の変更 | 新株予約権の行使状況、ストックオプションと株式報酬、自己株式の処分だけのもの、行使価額や転換価額の調整 |
| 特別・営業外損益 | `extraordinary` | 特別損益、営業外損益、減損、評価損、引当金、売却益、繰延税金資産、債権の取立不能 | 子会社からの配当金の受領 |
| 資産譲渡 | `asset_sale` | 固定資産の譲渡 | |
| 受注・契約 | `order` | 受注、落札、薬や医療機器の承認、ライセンス契約、独占販売契約、供給契約 | 受注状況、上場や譲渡の承認、販売代理店などの契約 |
| 事故・不正 | `incident` | 不正アクセス、情報漏えい、生産や営業の停止、火災、災害の影響、調査委員会、決算発表や報告書の延期、内部統制の不備、行政処分、改善報告書 | 災害の支援、上場維持基準による監理銘柄、対策サービスの宣伝 |
| 設備投資 | `capex` | 固定資産の取得、設備投資、工場などの新設・増設・稼働、収益不動産の取得 | 販売用不動産の取得 |
| 自社株買い | `buyback` | 取得の決定と変更、立会外買付、自己株式の公開買付け、消却 | 取得状況・結果・終了だけのもの（数字は EDINET の自己株券買付状況報告書にある）、処分 |
| 配当 | `dividend` | 剰余金の配当、配当予想、増配・減配、配当方針、株主還元方針 | 子会社からの配当金の受領 |

- 資金調達が 2 つの `doc_type` を持つのは、借入だけだった `borrowing` の意味を変えないため。名前だけを変えた種類（特別・営業外損益、受注・契約、資金調達）も、corpus.db にある値は前のまま使う
- 題名の「自己株式」は、株式の取得・譲渡の語を当てる前に見分ける。「株式の取得」を含む題名はほとんどが自己株式のもの
- 「承認」は薬・医療機器などの語と並ぶときだけ受注・契約にする。「半期報告書の提出期限延長に係る承認」は事故・不正になる
- グループ内かどうかは題名の「子会社」「グループ」「簡易合併」「略式合併」で見る。社名しか書かない題名の合併は M&A に入る
- その他に残すのは、株主優待、株式分割、中期経営計画、株主総会、人事、製品の発表、訴訟、業務提携、株式の立会外分売など

### 種類で選ばずに PDF を残す

`data/timely` には、上の種類に当たらない開示の PDF も置く（KAB-895）。種類の分け方を後で変えても取り直さずに済ませるため。TDnet は約 30 日で消し、IRBANK の契約もいつまで続くか分からない。選ぶのは `app/corpus/timely_pdf.py` の `unsaved`、書くのは `save_all`。

- 残すだけで、画面のニュース欄の分類は変わらない。corpus.db に入り決算予想に渡るのは `notices` が選んだ開示だけで、`timely.ingest` はほかの PDF を開かない
  - `kinds` に当たるのに PDF が無かった開示は、ここで PDF がそろうと次の `jobs/corpus/timely.py` が corpus.db に入れる
- 対象は普通株（`stocks.product_category` が `011` でコード末尾 0）の、題名にかなか漢字がある開示。英語版は取らない。題名が NULL の行は日本語か分からないので外す
- 次のどれかにある開示は取らない。どれも 14 桁の開示番号で結ぶ
  - 短信などの ZIP の HTML（`xbrl_documents`）、`tdnet_pdf_documents` の HTML、`data/timely` の PDF
  - 決算説明資料（`briefing_documents` の `tdnet`・`irbank`。`document_id` の後ろ 14 桁）。会社の IR ページから取った資料（`homepage`）は開示番号を持たないので結べず、同じ資料が `data/timely` にも入ることがある。`data/monthly` の月次 PDF も同じ
- 毎日の分は corpus の連鎖の最後の `jobs/corpus/timely_pdf.py` が TDnet から取る。日中の連鎖に入れないのは、ZIP と説明資料を取り終えてから足りないものだけを取るためと、急ぐ読み手がいないため
- TDnet が消した開示の一覧のうち `tdnet_disclosures` に `origin=irbank` が無い社は、`jobs/corpus/timely_list_irbank.py` が IRBANK から 1 日 1 回埋める（KAB-1026）。1 社の全ページを取り終えてから `tdnet_disclosures` へ書くので途中で止まっても銘柄単位で整合を保つ。0 件だった社は `data/timely/irbank_list_empty.json` に残して次から飛ばす
- TDnet が消した開示と PDF 名の無い開示は、`jobs/corpus/timely_pdf_irbank.py` が IRBANK から取る。cron が 1 日 1 回、上限の一部だけを使って流す（KAB-935。上限の分け方は [`deploy/README.md`](../../deploy/README.md)）。番号・題名・時刻は `tdnet_disclosures` にあるので、銘柄ごとの一覧は求めない
  - 新しい順に取る。途中で止めても新しい分がそろい、次の回は続きから進む
  - 取れなかった開示は `data/timely/irbank_misses.json` に残して次から飛ばす。残さないと、毎回いちばん新しい所で 1 日の上限を使う。5 件続けて失敗したら（404 は数えない）鍵か API の側の問題とみて止まり、その 5 件は残さない
- corpus.db に書かないので `corpus.db.lock` は持たない。流している間も適時開示の取込は動く

## 株価と結ぶ営業日

- 文章を読んでから取引できる最初の営業日は `app/market/trading_days.py` の `first_trading_day(available_at, trading_days)` で引く（KAB-725）
- 営業日の表は `load_trading_days(db)` で `stock.db` の `daily_prices.date` から読む。祝日を計算で作らない
- 東証現物の取引終了時刻は `CLOSE_TIMES` に日付ごとの表で持つ。`2024-11-04` 以前は `15:00`、`2024-11-05` 以降は `15:30`（東証の取引時間延伸）。大納会・大発会の半日立会は 2009-12-30・2010-01-04 で廃止済みのため、対象期間に半日取引の例外日は無い
- 開示時刻が終了時刻ちょうど・それ以降のときは翌営業日を返す（終了時刻ちょうどは当日の終値に間に合わない）。休場日の開示は休場明けの最初の営業日、`daily_prices` の日付範囲外（最古日より前、または翌営業日がまだ未取得）は `None` を返す

```python
from sqlalchemy import select
from app import corpus
from app.corpus import Source
from app.db import SessionLocal
from app.market.trading_days import first_trading_day, load_trading_days
from app.models import DailyPrice

with SessionLocal() as db:
    days = load_trading_days(db)
    for doc in corpus.latest_documents(corpus.read_engine(), Source.TDNET):
        trade_day = first_trading_day(doc.available_at, days)
        if trade_day is None:
            continue
        price = db.scalar(select(DailyPrice).where(DailyPrice.code == doc.code, DailyPrice.date == trade_day))
```

## 有報・半期報の章

- 対象は有報（`doc_type_code=120`、`doc_type=annual`、`period_type=FY`）と半期報（`doc_type_code=160`、`doc_type=semiannual`、`period_type=Q2`）。章は `app/corpus/edinet.py` の `SECTIONS`（第一部 企業情報の文章の章と配当政策）。財務諸表と注記は入れない。様式の改正で名前が変わった章は、古い名前も別の行として並べる
- 章の HTML は ZIP の XBRL インスタンス（`XBRL/PublicDoc/*.xbrl`）の TextBlock から取る。iXBRL の HTML は読まない
- 表は落とす。ただし行のどれかのセルが文章（30 字以上で数字が 2 割未満）なら、その行のセルをつないで 1 行として残す。事業等のリスクを「リスク / 内容 / 対策」の表で書く会社が多く、表をすべて落とすと本文の大半が消えるため
- `(注)` で始まる行は落とす
- ZIP は `data/edinet` を先に見て、無ければ `edinet_archives` が `saved` の書類だけ OneDrive から `--chunk` 件ずつまとめて取り出す。1 件ずつの `rclone cat` は OneDrive の大きなフォルダで 1 件に数分かかる
- EDINET の API は呼ばない。ZIP は `edinet_xbrl` が取ったときに残っている

## 短信の章

短信の添付資料は経営成績・財政状態・業績予想・注記が続けて書いてあり、1 章のままでは検索にも前年との比較にも使いにくい。`app/corpus/tanshin_sections.py` の `split`（文章 → 章の dict）で見出しごとに章に分ける（KAB-724）。ZIP（`tanshin.py`）と PDF（`tanshin_pdf.py`）は同じ関数を通すので、前年の PDF と今年の ZIP が同じ章の名前で並ぶ。

- 章は `results`（経営成績）・`financial_position`（財政状態。キャッシュ・フローを含む）・`outlook`（業績予想・将来予測情報）・`dividend`（利益配分）・`notes`（財務諸表と注記）・`other`（その他）。名前は英小文字の識別子にし、日本語の名前は `SECTIONS` に置く
  - キャッシュ・フローは財政状態に入れる。四半期の短信は「財政状態に関する説明」の中にキャッシュ・フローを書き、本決算だけが別の見出しにするので、分けると四半期と本決算で章がそろわない
- 見出しと章の対応は `HEADINGS` の一覧で持つ。本番の短信で、番号や括弧を外した見出しらしい行を書類の数で数え、上位から章の名前を読んで入れる。言い回しから規則で当て推量にしない
  - 見出しの照合は NFKC にして空白を除き、頭の記号（○ など）・番号（`１．` `（１）` `①` など）・囲みの括弧（【】〔〕（）など）を外した文字列の完全一致
  - 「その他」「補足情報」「参考」は節の中の小見出し（セグメントの「（その他）」など）にも使われるので、`１．` の形の大見出しのときだけ `other` にする（`TOP_LEVEL_HEADINGS`）
  - 一覧に無い見出しは章を変えず、今いる章に入れる。最初の見出しより前の文章は `other` に入れる。文章を捨てない
  - 注記に入ったあとの経営成績・業績予想の見出しは章を変えない。後発事象などの注記の中に「今後の見通し」などの小見出しがあり、注記の文章が業績予想に混ざるため
- 落とす行は 4 種類だけ（`Drop`）。それ以外の行はどれかの章に入る
  - 目次: 点線とページ番号の行、「添付資料の目次」などの見出し、点線の無い目次（目次の見出しのあと、文の無い行で大見出しの番号が最初の番号以下に戻るまで）
  - 単位だけの行: `（単位：百万円）` など。表を落としたあとに残る
  - 中身の無い見出し: 一覧の見出しのすぐ後ろが別の章の見出しの行。目次の残りや、本文の無い節
  - 文の無い財務諸表の区間: 注記・その他の章で、貸借対照表・損益計算書などの見出し（`STATEMENTS`）から次の見出し（`HEADINGS`・`STATEMENTS`・注記の見出し `NOTE_HEADINGS`）までに `。` を含む行が 1 つも無いときは、見出しごと落とす。表を落としたあとに見出しと項目名だけが残る区間で、`。` がある区間（表示方法の変更の説明など）は残す
  - 経営成績・財政状態・業績予想・利益配分の章では、この区間を作らない。財政状態の説明に「（資産の部）」などの小見出しと `。` で終わらない文を書く会社があり、落とすと本文が消えるため
- 一覧は数えた上位から入れたので、珍しい言い回しの見出しは章を変えずに前の章に入る。足すときは `tools/corpus/tanshin_headings.py --unmapped`（本番は `./run.sh prod-run tools/corpus/tanshin_headings.py`）で数え直して `HEADINGS` に足し、`extractor` を上げる
- 古い版（`qualitative` の 1 章）の行は消さない。書類ごとの最新版は最後に足した版なので、新しい版が入った書類は読み出しにも索引にも章ごとの行だけが出る。`section_series` には古い `qualitative` も 1 系列として残し、新しい版がまだ無い書類どうしの前年比較に使う
- cron の `corpus/tanshin` は `extractions` を版ごとに見るので、版を上げると次の回に ZIP の全書類を新しい版で入れ直す。過去の PDF は `jobs/corpus/tanshin_pdf.py --limit 0` を手で流すまで古い版のまま

## 過去の短信 PDF

ZIP の無い 2021-08〜2026-08 の短信は、`tdnet_pdf_documents` の HTML（PDF の字を座標つきで置いたもの）から文章を作る（KAB-722、`app/corpus/tanshin_pdf.py`）。

- 前年の PDF と今年の ZIP を同じ SQL で比べるため、`source` は `tdnet`、章は ZIP と同じ関数で分けてそろえ、`extractor` だけを分ける
- `doc_id` も `xbrl_filings.doc_id`。PDF は 14 桁の開示番号、ZIP は頭に 4 字付いた 18 桁なので、`xbrl_filings` とは `doc_id` だけで結べ、期が引ける。同じ開示の ZIP と PDF は `xbrl_filings.disclosure_no` で結ぶ
- 対象は本決算と四半期だけ。業績予想・配当予想の修正には添付資料が無く、ZIP 側も章を作らない
- 同じ開示に ZIP の添付資料（`xbrl_documents` の `part='qualitative'`）がある書類は入れない。同じ書類が 2 つの版で並ばないように
- 添付資料は目次の見出し（「添付資料の目次」「〔目次〕」など）から始まるとみなす。見出しが無ければ点線の目次の最初の行から。どちらも無い書類（訂正の通知・画像だけの PDF・字が化けた PDF）は章を作らず、`extractions` に 0 章で残す
- PDF には表の印が無い。罫線の囲みに入る行、セルの間が 2 字より広い行、表の行に間を空けずに挟まれた短い行を表とみなして落とす。ZIP の文章が表を落としているのに合わせる
- 折り返しは、行が右端まで届き、次の行に字下げも見出しの記号も無いときだけつなぐ。右端が狭い枠や段組みの中の文は、行のまま残ることがある
- cron には載せない。過去の決まった書類なので一度流すだけ。抽出を直したら `extractor` を上げて流し直す
- `lake/tanshin_decisions` は `tdnet` の書類をすべて採点の候補にするので、PDF の約 8 万通も入る。`--limit 0` で流す前に件数を確かめる

## 全文検索

- `sections_fts` は FTS5（`tokenize='trigram'`）の外部コンテンツ表で、本文は `sections` から読む。日本語は語の切れ目が無いので、3 字ずつに切る trigram にした
- 索引に入れるのは書類ごとの最新版の行だけ。`sections` に行を足すトリガー `sections_latest_only` が、その書類で版が変わる行（直前の行と `extractor` が違う行）が入ったときだけ、1 つ前の版の行をまとめて索引から消す。同じ版の 2 行目以降では何も消さない。外部コンテンツ表は同じ行を 2 回 `'delete'` すると索引が壊れるため
- 古い版へ戻した行が入ったときは、その版の前の行も索引に入れ直す。索引の行数はいつも `latest_sections` の行数と同じになる
- トリガーは `open_engine` が毎回作り直す。`'rebuild'` を流すと古い版まで索引に入るので使わない
- `search` は空白で区切った語をすべて含む章を、`available_at` の新しい順に返す。3 字以上の語は索引で引き、2 字以下の語（「為替」など）は索引が使えないので本文を全部読む
- どちらの道でも最新版の条件を付けるので、結果に古い版は出ない
- `as_of` は `available_at` を `app/point_in_time.py` の `visible_sql` で切る。時刻の無い開示はその日の 23:59:59 から読める。MCP の `corpus_search` が同じ関数を読み取り専用で呼ぶ

## 書類ごとの期と章の系列（前年突き合わせ）

- `sections` は書き換えを止めてあるので、書類ごとの期は別表 `documents` に置く（KAB-723）。列は `(source, doc_id)`（主キー）・`code`・`period_type`（`FY / Q1 / Q2 / Q3`、取れない書類は `NULL`）・`period_end`・`is_amendment`・`available_at`
- 値は取込時に `stock.db` から写す。計算で作らない
  - 短信（`tdnet`）: `xbrl_filings.period_type` / `fiscal_year_end`（四半期短信も対象四半期の末日が入る）/ `is_amendment` / `submitted_at`
  - 有報・半期報（`edinet`）: 有報は `period_type = 'FY'`、半期報は `period_type = 'Q2'`、`edinet_documents.period_end`、`is_amendment = (doc_type_code in ('130', '170') or parent_doc_id is not None)`、`submit_datetime`
- 入れ済みの書類に `documents` を埋めるには `python jobs/corpus/documents.py` を流す（何度流しても同じ結果）。`tdnet` 側は `xbrl_filings.source IN ('tdnet', 'tdnet_pdf')` を引くので、過去の短信 PDF 由来の `doc_id` にも対応する
- 有報の章名と系列の対応は `app/corpus/edinet.py` の `SECTION_SERIES` に 1 か所で置き、`open_engine` が `corpus.db` の `section_series` 表へ同期する。様式改正で名前が変わった 3 系列をまとめる
  - `mda`: `OverviewOfBusinessResultsTextBlock`・`AnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock` → `ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock`
  - `issues`: `IssuesToAddressTextBlock` → `BusinessPolicyBusinessEnvironmentIssuesToAddressEtcTextBlock`
  - `contracts`: `CriticalContractsForOperationTextBlock` → `CriticalContractsTextBlock`
- 同じ `(source, code, period_type, period_end)` に 2 通以上あるときの代表 1 通（`canonical_documents` ビュー）は、本文が 1 章以上ある書類のうち **`is_amendment ASC, available_at ASC, doc_id ASC`（訂正でない初出を優先、本短信が無ければ最初の訂正）** を選ぶ
  - 理由 1: 決算発表日に市場が読んだ本文と `available_at` を保つため。後から出る訂正や期中レビュー完了を採ると開示時刻が数週間ずれる
  - 理由 2: 過去の短信 PDF の訂正には「一部訂正のお知らせ」だけで添付資料の本文が無い書類が混ざるため、訂正優先にすると本短信の本文が上書きされるのを防ぐ
  - 訂正を含めて全通を見たいときは `documents` と `sections` を直接読む
- MD&A の旧 2 章は、`section_yoy` ビューで `SECTIONS` の記載順（`OverviewOfBusinessResultsTextBlock` → `AnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock`）に空行（`\n\n`）で連結し、1 書類 1 系列 1 行にする。こうすることで旧 2 章同士や旧 2 章→新 1 章の突き合わせが 1 対 1 になり、行が 2 倍・4 倍に膨らまない。元の章名は `sections` 列にカンマ区切りで残る
- 前年の同じ章は `section_yoy` ビュー（書類単位は `document_yoy` ビュー）と `app.corpus.yoy()` で引く。同じ `(source, code, series, period_type)` で、`period_end` がちょうど 1 年前の同月同日、またはどちらも月末（うるう年の `02-28` と `02-29` を含む）の組を返す
