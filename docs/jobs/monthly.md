# 取込と保存の規則: 月次

手順・引数・読み書きする表は [ジョブ設計](gen/monthly.md)。行名は [月次の行名](monthly_labels.md)、画面は [月次](../screen/monthly.md)。ここには公表日の規則と、外部の事情、コードから読めない理由だけを書く。

## 月次表の保存

### 公表日（`monthly_publications`）

1 か月の最初の公表を、銘柄 × 暦年 × 月に 1 行で持つ。セルごとには持たない。同じ月をあとから訂正しても日付は動かさない。その月の値が全部消えたら行も消す。`as_of` は列の暦年割当にだけ使い、公表日にはしない。`monthly_element_sources.first_seen_at` は取り込み時刻であり、公表日にはしない。

| 列 | 意味 |
|---|---|
| `published_on` | JST の公表日。分からないときは `NULL`。月末や取り込み日を入れない |
| `published_time` | `HH:MM:SS`。出どころに時刻があるときだけ。無ければ `NULL` |
| `basis` | `tdnet`（開示日）/ `ir_page`（ページ・URL・表計算・JSON に書いてある暦日）/ `manual`（人がニュース記事などで調べた発表日。出どころは残さない）/ `first_seen`（ページに日付が無く、バッチがその月を最初に見た日。観測の上限）/ `unknown` |
| `unknown_reason` | `basis` が `unknown` のときだけ。`carried_history` / `manual` / `no_source` / `no_page_date` / `unspecified` |
| `confidence` | `exact`（題名の年月かページの暦日からその月だと特定できた）/ `estimated`（取得日という上限か、人や AI が推定として書いた日）/ `unknown`（日付なし） |
| `source_ref` | ファイル名、開示番号、URL |

同じ月に複数の候補が来たときは、`exact` が `estimated` に勝ち、`estimated` が `unknown` に勝つ。確かさが同じなら、より早い日付が勝ち、同じ日なら `tdnet`、`ir_page`、`manual`、`first_seen` の順、さらに時刻がある方が勝つ。`exact` を `estimated` や `unknown` に戻さない。戻すのは、人が `override` を付けて書いたときだけ（`app/monthly/publications.py` の `assign`）。

| 経路 | 記録 |
|---|---|
| TDnet の月次 PDF | ファイル名の `YYYYMMDD` を `tdnet`。時刻は隣の `.pdf.meta.json` の `pubdate` がその日と一致するときだけ。`via` は `ir_html` のまま |
| IR HTML | ページの「更新・公表・発表・開示・掲載・確定・現在・時点」の隣の暦日が `as_of` と同じ年なら `ir_page`。`as_of` が月末でなければその日を `ir_page`。`as_of` が月末ならファイル名の日付を `first_seen`。それも無ければ `unknown` / `no_page_date` |
| IR の表計算 | 明示の日付、URL の日付、セルの日付は `ir_page`。最終月の月末へのフォールバックは、ファイル名があれば `first_seen`、無ければ `unknown` / `no_page_date` |
| IR の JSON | 明示の日付か `last_updated` は `ir_page`。月の 1 日へのプレースホルダは、ライブ取得のときだけその日の `first_seen`。保存した JSON の再生では `unknown` / `no_page_date` |
| API・MCP が `publication` を付けない | `unknown` / `unspecified` |
| `PUT` の値・文書で新しい月ができる | `unknown` / `manual` |

1 回の投入で複数の月が初めて値を持つときは、いちばん新しい月だけに、今取り込んでいる資料の日付を付ける。それより前の月は、同じディレクトリの別の PDF が題名（題名に無ければ本文）でその月だと分かり、隣に `.pdf.meta.json` があるとき、その PDF のファイル名の `YYYYMMDD` と `pdf_id` を `exact` / `tdnet` にする。時刻は `pubdate` がその日と一致するときだけ付ける。該当する PDF が無い月は `unknown` / `carried_history` にする。今取り込んでいる資料の日付は前の月に付けない。題名からも本文からも月が読めず、45 日で推定しただけの PDF は使わない。

| 出どころ | 月の決め方 | `confidence` |
|---|---|---|
| TDnet PDF | 先頭の `YYYYMMDD` が開示日。ファイル名の `○年○月度`・`○月期○月度`・月だけの `○月度`、または `○年○月`（`○月期` でも `○月○日` でもない）が読めればその月。読めなければ PDF 本文（先頭 2 ページ。数字と「月」「度」のあいだの空白は無視）の `○年○月度`・`○月期○月度`・`○月度`。月だけのときは開示日以前のいちばん新しいその月。1 ファイル 1 月。本文の `○年○月`（`月度` でない）は開示日の行と取り違えるので使わない。`予定` を含む行（「＜12月度 新規出店予定＞」など、公表月の予定）の月も使わない | `exact` |
| 題名にも本文にも月が読めない TDnet PDF | 月を推定しない。公表日の材料にしない | — |
| `statements` の表題 | PDF のファイル名と同じ。`○年○月度` / `○月期○月度` / `○月度` / `○年○月` が読めたときだけ | `exact` |
| IR HTML | ページの更新・公表などの隣の暦日、または月末でない `as_of` は `ir_page`。`as_of` が表の最終月の月末だけのときは公表日にしない。ファイル名は取得日なので、2026-09 以降に取得した 2026-09 以降の月だけ `first_seen`。それより前の IR だけの月は戻さない | ページの暦日は `exact`。取得日は `estimated` |

戻せない月は `unknown` / `no_source`。後の PDF が古い月を題名に含んでいても、その月の最初の開示より遅い日付では上書きしない。

埋め戻しのあと、`exact` でない月は MCP の `monthly_publications` で読む。調べた開示日は `monthly_set_publication` で、値を再取り込みせずにその月へ書く。`date` は開示日、`source` は `tdnet_pdf` か `ir_page`、ニュース記事の「○日の取引終了後に発表した○月度」などで調べた日は `manual`（時刻は入れない）、`doc_id` は開示番号、`url` は IR BANK や IR アーカイブの URL。既に `exact` の行は `override: true` のときだけ上書きする。同じ日で、既存に時刻が無く、新しい候補が `exact` で時刻を持つときは、`override` なしで `published_time` だけ補う（`published_on`・`basis`・`source_ref` はそのまま。status は updated）。日付が違うとき、既存に時刻があるときは kept のまま。

### 暦年と `unit`

- 月次の `year` は暦年。新規取込（`POST /api/v1/tables/{code}/ingest`）は `months` と `as_of` からサーバが年を決める。年を指定する `PUT` は既存セルの訂正専用（`app/monthly/ingest.py` の `_assign_years`）
- `unit` は原資料の見出しで決め、数値の大小から推測しない。原資料の書き方と入力の `unit` の対応は次のとおり
  - 符号なしで 100 前後の数値が並ぶ表は `yoy_index`
  - `▲`・`△` 付き、または見出しに `増減比`・`伸び率`・`増減率` があれば `yoy_pct`（`+100` して `yoy_index` で保存する）
  - 件数・金額は `number`
- 書き込めるのは `stocks` にある銘柄だけ。`stocks` に無い銘柄の月次行は自動で消さない。名証単独上場（`30320` など）の月次や、`stocks` が欠けたときの月次を失うため

### 差し替わる前の値（`monthly_past_values`、KAB-917）

`monthly_values` は今の値だけを持つ。会社が訂正や確報で値を差し替えると、前の値を、次の値が読めるようになった日時（`until`）と一緒に `monthly_past_values` へ移す。`as_of` を渡した読み取りは、`until` がその時刻より後の前の値のうちいちばん古いものを返す。無ければ今の値を返す。

- 取込（`POST /ingest`）は、`publication` の日時を `until` にする。日付の無い取込は、書いた時刻にする
- 手での書き換え（`PUT`・`PUT /doc`）は、値が変わるなら `change` が要る。会社が変えたなら `revised` と公表日、こちらの読み間違いなら `misread`。`misread` は前の値を残さない。その値は一度も公表されていないため
- すでに残してある `until` より古い日付の資料を読み直したときは、書いた時刻を `until` にする。前に見えていた値を書き換えないため
- 2026-12 より前の取込で確報に差し替わった値は残っていない

## 月次ファイルの取得と投入

共通の処理は `jobs/_r2common.py`。保存済みのファイルは消さない（`tests/nonfunctional/test_r2_no_delete.py`）。

### TDnet 月次 PDF

- 取得は `jobs/monthly/tdnet_monthly_r2.py`。インフラファンドは J-Quants の商品区分で REIT と見分けられないので、名前で外す。普通の REIT は残す（決算速報と違う）
- `MONTHLY_SKIP_CODES` の銘柄は外す。`8798` はグラフ画像だけ、`8739` は運用資産残高のストック表だけで月次の表を読めない。`8985` は月次を取る対象から外した。`1878` と `3088` は IR ページが VPS に 403 を返し、TDnet にも月次が無いので外した。取り込み済みの値は残す（KAB-932）
- 銘柄別のパーサは持たない。DB に値のある過去の PDF から行の位置を学習して sidecar を作る（`jobs/monthly/tdnet_monthly_pdf_sidecar.py`）
  - 学習は DB の値を正とするので、過去の手入力の誤りも引き継ぐ。速報値から確報値への訂正は、翌月の sidecar が全列を送り直して追いつく
  - 前回と形が違えば自動で書かず、手作業（`manual`）に回す
  - 各 PDF が何月分かは「月の決め方」の TDnet PDF と同じ読み方（題名、無ければ本文 2 ページ）で決め、読めなければ開示日の前月とする。本文で読んだ月が、それより前の開示の月より古ければ過去の速報への言及とみなし、前月とする
  - 月が列に並ばない当月だけの表（`当年 174 1 0 … 175` や `銀座店 -14.0`）は、行見出し・何番目の数か・数の個数・数の真上の見出しで欄を覚える。月を含む行見出し（`2026年9月` など）は月ごとに位置が動くので使わない。同じ行見出しの行の数・各行の数の個数が前回と違えば手作業に回す。DB に値のある前の開示（最大 3 本）のすべてで同じ欄が DB の値と合い、それらの月の値が 1 か月でも違うときだけ使う。同じ値の欄が複数あれば、今回も全部が同じ値のときだけ書く
  - 同じ値で学習できる行が複数あるときは、ほかの表の同じ行見出しの行も DB の値と合うものに絞る（上期と下期で表が分かれる `9202` など）。絞れなければ、今回も全部が同じ値のときだけ書く
  - 括弧付きの数（`319(166)`。括弧内は FC の内数・前年の値など銘柄ごとに違う）は、本体を行の値、括弧内を行見出しに `()` を付けた別の行として読み、どちらも DB の値と照合する。括弧内の数が前回に無かった行（`出店 5(1)` が初めて出た月など）は新しい行として手作業に回す

### 止まった銘柄の知らせ

`jobs/monthly/monthly_gap.py`（時刻は [JOBS.md](../JOBS.md)）が、直近 90 日の TDnet 月次 PDF のうち、題名か本文（先頭 2 ページ）で何月分か読めたものと、DB のその銘柄の最新の月を比べる。PDF の月のほうが新しく、開示から 3 日たっていれば `gap monthly` の行を出し、Slack に届く（KAB-791）。

- 開示日から推定しただけの月では知らせない。四半期ごとの月次（`2124`）が 1 か月先と読まれて鳴るため
- DB に一度も値の無い銘柄と `MONTHLY_SKIP_CODES` は見ない
- 月次の表ではない PDF（開示終了のお知らせなど）は、`config/monthly/monthly_gap_ignore.json` にファイル名を書いて外す。題名の言葉で見分けない
- 一部の行だけ空いたまま（`2687` の 2026-10 の連結営業利益(前年比)）は拾えない。PDF の多くの月が「‐」の行と見分けられないため

### 反映していない訂正の知らせ

同じジョブが、直近 90 日の PDF のうちファイル名に「訂正」があり、どの値にも反映していないものを `gap monthly correction` の行で出す（KAB-917）。訂正の書き方は会社ごとに違い、自動の取込は入っている値を訂正の PDF で上書きしないため、人か AI が直す。

- 値を直すときは `monthly_put_values` の `change` を `revised` にし、`ref` に PDF のファイル名を入れる。`monthly_past_values.replaced_by` にその名前が残ると、知らせが止まる
- 値に関わらない訂正（注記、店舗名の一覧など）と、別の経路ですでに直っていた訂正は、読んで確かめてから `config/monthly/monthly_corrections_checked.json` にファイル名と理由を書く
- DB に値の無い銘柄と `MONTHLY_SKIP_CODES` は見ない。題名に「訂正」と書かずに過去の月を改めた開示は拾えない

### IR の表計算・JSON

表計算（`jobs/monthly/ir_monthly_xls_ingest.py`）は `config/monthly/ir_monthly_xls.json` の宣言だけで読む。汎用のパーサも銘柄別のクラスも作らない。JSON（`jobs/monthly/ir_monthly_json_ingest.py`）も同じで、HTML のパーサの一覧に混ぜない。

### IR の eir フィードの PDF

`config/monthly/ir_monthly.json` の `issuers` で `"source": "eir"` の銘柄は、`ir_monthly_r2` が eir-parts のフィード（`announcement_{eir_n}.js`）から、題名が `eir_title_re` に当たる PDF のうち掲載時刻が最も新しい 1 本を取る（KAB-754）。

- ファイル名の日付と `.pdf.meta.json` の `pubdate` は、取得日ではなくフィードの掲載時刻。中身が同じなら保存しない
- ANA（`9202`）の月次輸送実績は年度ごとに 1 本の PDF で、毎月同じ URL に上書きされる。フィードの時刻は最後の上書きの時刻だけで、過去の各月の公表時刻は残らない。取り逃した月の公表日は戻せないので、cron の回ごとに取る
- ANA の表は、数値と括弧の前年比が別々の語で出る（`816,378 （ +5.0 ）`）。sidecar は数値・`(`・前年比・`)` を 1 つの括弧付きの数として読む。まだ来ない月の `####`・`#DIV/0!`・`+.` は、括弧付きの数の中でだけ空とみなす（KAB-885）
- ANA は国内線・国内貨物の前月の速報値を、翌月の PDF で確報値に直す。下期の表で DB と重なる月が前月だけのときは、この訂正で DB と食い違い `manual` になる。そのときの投入は MCP の `monthly_ingest` で手で行う

### IR 月次 HTML

銘柄別のパーサは `jobs/monthly/html_issuers/`。

- 再試行の上限は `http_get` より増やさない
- `<!DOCTYPE html` か `<html` がある文書は、末尾が `</html>` か `</body>` で終わっていなければ途中切断とみなす（7421 のページは `</html>` を出さない）。保存・`.ingest.json`・投入はせず、取得だけやり直す（KAB-889）。eir の断片 HTML は `<html` が無いのでこの判定の対象外
- 「2026年度」「2026年」だけの見出しは、会社の決算月（`statements.fiscal_year_end`。投入のときと同じ `resolve_fy_end_month`）で年を決める。12 月決算は 2026 年 12 月まで、ほかは 2027 年の決算月まで。決算月が DB に無ければ推定せず、その銘柄は失敗にして前の `.ingest.json` を残す
- ページに年度の見出しのある表があれば、年の書かれていない表（`8016` の下期）は最新の表に選ばない
- 自動投入の `409` は、人が確かめてから `--force --only <code>` で入れる（`jobs/monthly/ir_monthly_html_ingest.py`）
- IR の HTML が TDnet と違う値を出すセルは、`config/monthly/ir_monthly.json` の `exclude_cells` に入れる。例: `7564` の 2026 年 4 月の客数は、IR の HTML が 112.0、TDnet の PDF が 122.0
