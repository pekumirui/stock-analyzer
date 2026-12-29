# 取込と保存の規則: 株価・決算・説明資料

手順・引数・読み書きする表は [ジョブ設計](gen/market.md)。ここには外部の癖と、コードから読めない理由だけを書く。

## 日次バッチ

手順は `jobs/market/run_batch.py` の `main`。

- `run_batch` と `pts_snapshot` は同じ分に始まる回がある（時刻は [JOBS.md](../JOBS.md)）。`run_daily` が SQLite のロックでやり直すのはこのため（KAB-583。`app/market/ingest.py` の `DAILY_LOCK_*`）
- 夕方の回（`--prices-only`。KAB-886・KAB-926）は株価・TOPIX と「日付ごとに 1 回取るデータ」の当日分を取り、指標・市況・`screen_metrics` を当日分にする。当日の終値と規制で、17 時前に `stock_find` で候補を探せるようにするため。銘柄一覧と財務情報は J-Quants の更新が遅いので、夜の回だけが取る。当日の決算が関わる値も夜の回で決まる
- 夕方の回は、株価が 0 件か直近 5 営業日の中央値の半分未満、または TOPIX が無ければ、何も入れずに正常終了する。欠けの通知は夜の回だけが出す
- 夕方の回は、信用データを取れなくても株価の指標の計算を続ける。ログに出すのは例外の型名だけ。`JQuantsClient` の例外の文は Slack のアラートの型に当たるが、夜の回が埋めるので知らせなくてよい
- 当日の株価が足りないときの `gap daily_prices` の行は、`fail cron` の行と別に page する。ロックの失敗を静観しても、株価の欠けは埋もれない（KAB-584。`app/market/price_gap.py`）
- J-Quants の `adj_*` は取得した日の係数でしか調整されていない。後から分割した銘柄は過去分を計算し直す（`app/market/adjust.py`）
- 上場廃止のあと同じコードで再上場した銘柄（87290 は 2020-08-31 に廃止、2025-09-29 に再上場）は、前の上場の株価とつながない。移動平均・RS・ステージは再上場の日から数え直し、市況の指数と騰落数は再上場の日を前日比に入れない（KAB-894）。境目は `stock_class_intervals` で銘柄一覧から消えて戻った日とし、株価の空いた日数では推定しない。上場したまま何か月も値が付かない銘柄を切ってしまうため
- 指標を計算し直した回は、市況の指数と騰落数（`market_index_daily`・`market_breadth_daily`）も全期間を作り直す。規則は [市況タブ](../screen/market.md)

### 時価総額

`daily_prices.market_cap`（百万円）は、自己株を除いた株数で計算した J-Quants のバリュエーション指標 `/equities/valuation` の `MktCap`（KAB-952）。株価の API の `MktCap` は自己株を含み、削除が予告されている。取込は `app/market/ingest.py` と `app/market/market_caps.py`、テストは `tests/market/test_market_caps.py`。

- 自己株を除くのに前より大きくなる銘柄がある。NTT（9432）・JT（2914）・日本郵政（6178）・東京メトロ（9023）は、株価の API の値が発行済株式数より 3 割ほど少ない株数で計算されている。新しい値は短信の発行済株式数 − 自己株に合う（2026-12-25 の本番で確かめた）
- バリュエーション指標に行はあるが値が無い銘柄（最初の短信の前の新規上場や持株会社、一部の優先株・外国株）だけ、株価の API の値（自己株込み）を使う。列が消えたら NULL になる。取込のログの `自己株込み` がその数で、2026-12-25 は 26。NULL にすると、上場直後の持株会社などが指数とスクリーナーから最初の短信まで消える
- 値のある銘柄が株価のある銘柄の半分に満たない日は、バリュエーション指標が取れていないとみなす。全銘柄を株価の API の値には戻さず、株価だけを入れて `market_cap` は持っている値のまま（無ければ NULL）にする
  - 夕方の回は知らせず、夜の回が取り直す。夜の回のあとも無ければ `gap daily_prices market_cap` の行で知らせる
  - 指数の重みは前日の値なので、次の回が前の営業日の欠けを先に埋める。それより前の欠けは、下の過去分の道具で埋める
- `--backfill` と `--refetch-prices` は、バリュエーション指標が取れない日を失敗とし、次に流したときに取り直す
- 過去分は `tools/market/market_cap_backfill.py` が、月ごとの一括ファイル（当月は日ごと）の値で `market_cap` だけを書き換える。値の無い銘柄と、ファイルの無い日は触らない。一括ファイルは月の途中の日が API の 10 年の窓から外れても月ごと残る。手順は [`deploy/README.md`](../../deploy/README.md)「共有ファイル（data/）と手で流すバッチ」

### 銘柄の区分の区間

市況の指数が各日のその日の区分で数えるための表 `stock_class_intervals`（KAB-873）。規則は `app/market/stock_classes.py` の `record`、テストは `tests/market/test_stock_classes.py`。

- 日次バッチの銘柄一覧の取り込み（`ingest_master`）の応答を、その `Date` の一覧として開いている区間と比べる。業種（33）・市場区分・規模区分・商品区分・貸借区分のどれかが違えば閉じて開き、一覧から消えた銘柄は閉じ、新しい銘柄は開く。J-Quants の呼び出しは増やさない
- `stocks` には廃止銘柄を足さない（[EDINET](edinet.md) の案A と同じ理由）。区分の履歴はこの表だけが持つ
- 区間は [valid_from, valid_to) の半開区間で、開いている区間の `valid_to` は `9999-12-31`。`daily_prices.date` は NUMERIC 親和性なので、端を `'9999'` のような数字だけの文字列にすると JOIN が 0 行になる
- 表が空のときに入れた一覧は、それより前の日もその区分とみなす（`valid_from` が `0001-01-01`）。デプロイ後の最初の日次バッチで今の一覧から始まり、過去を埋めるまでの指数は今の区分で過去を数えた今までのものとほぼ同じになる（`stocks` に残っている廃止銘柄が数えられなくなる分だけ違う）。空の表のときだけ `stocks` で数える分かれ道は作らない。埋める前と後で数え方が 1 つで済む
- 表の最後の日より古い一覧は捨てる。同じ日の一覧を流し直しても表は変わらず、同じ日に一覧が直ったときは開いたばかりの区間を置き換える（中身の無い区間を残さない）
- 日付を付けずに休業日に取った一覧は翌営業日の一覧で、`Date` も翌営業日になる。その日から区間を開く
- 過去は J-Quants の `/equities/master?date=` を全営業日引いて一度だけ埋める。手順は [`deploy/README.md`](../../deploy/README.md)「共有ファイル（data/）と手で流すバッチ」。埋めた一覧は 2016-12-26 からで、それより前の日は最初の一覧の区分で数える
- 貸借区分（`margin_type`。KAB-891）は後から足した列なので、過去を埋め直すまでは NULL の区間が残る。NULL は「その日の区分を記録していない」で、`その他` とは違う

### 日付ごとに 1 回取るデータ

信用規制・信用残高・指数・業種別空売り・空売り残高は、`app/market/feeds.py` の `FEEDS` に並べた順に取る。足すときはここに 1 行足す。

- 夕方の回が当日の分を、夜の回が当日と前の営業日の分を取る。空売り残高だけは J-Quants の更新の目安が夕方の回より遅いので、夕方の回で 0 件でも異常ではない。前の営業日を取り直すのは、配信が遅れた日を次の回で埋めるため。応答が空なら、持っている行を残して 0 件で終わる
- 過去は `run_batch.py --backfill-feeds 10` で取る。取ってある日は飛ばすので、止まっても同じコマンドで続きから取る
- 空売り残高（`short_positions`。KAB-893）の報告には一意なキーが無く、全項目が同じ行もあり得る。公表日ごとに丸ごと入れ替え、応答の順番 `seq` を主キーにする。住所は持たない
- 空売り残高の行が無いことは、残高 0 を意味しない（0.5% 未満は報告されない）
- 指数（`index_bars`）は公表値で、自前の `market_index_daily` とは数え方が違う。混ぜない

### 信用規制と信用残高

信用規制・日々公表残高（`margin_alerts`）と全銘柄の信用取引残高（`margin_balances`）。KAB-891。テストは `tests/market/test_margin.py`。

- 信用規制の訂正は、同じ `(code, app_date)` に新しい `pub_date` の行が足され、訂正前の行も残る。だから `pub_date` まで主キーに入れ、上書きしない
- ある日に有効な規制は `app/market/margin.py` の `alerts_on(db, day)` で引く。その日までに公表された最新の申込日の一覧から、銘柄ごとに `pub_date` が最新の行を返す。銘柄ごとの最新行を引いてはいけない。規制を外れた銘柄は一覧から消えるだけなので、古い規制が残って見える
- `alerts_on` は `day` に公表された分を含む。公表は大引けの後なので、その日の寄り付き前の判断には前の営業日を渡す
- 前日比の `-` と上場比・取組比率の `*` は NULL にする。公表理由のフラグが欠けた行は「規制なし」と読まずに失敗させる
- `margin_balances.pub_date` が NULL の行（申込日 2026-09-24 以前の週末分）は、申込日の後の 2 営業日目から見えるとする（`balances_on`）。東証は翌週の第 2 営業日に公表していた。営業日は `topix` の日付で数える
- 「その日の夜に見えるもの」は `app/market/margin.py` だけで決める。貸借区分・規制・残高・空売り報告・業種別の空売り比率を使う側は、締切の条件を自分で書かない（KAB-911）。その日に公表された規制の一覧がもう入ったかは `has_alerts_published_on` で見る
- 空売り報告は、売り手（`seller`・`client`・`fund` の組）ごとに計算日が最新のものを今の残高とみなし、0.5% 未満なら出さない（`short_reports_on`）。訂正と取り消しは古い計算日の行として後から公表されるので、公表日の新しさで選ばない
  - 残高 0 で備考に取り消しとある行は、同じ計算日の前の報告を消す。0 になったという報告ではないので、その前の計算日の報告に戻る。備考に取り消しとあっても残高が 0 でない行は、訂正後の値として使う
  - 計算日が 1 年より前の報告は出さない。売り手の表記やファンド名が変わると、前の名前の最後の報告が 0.5% 以上のまま残る。2026-12-22 の本番では、最新の計算日が 1 年より前の 791 組のうち 502 組が、別の名前の報告に引き継がれていた
  - 個人は全員 `個人` と書かれるので、同じ銘柄に 2 人いても 1 人分しか出ない

### 品貸料（逆日歩）

日証金の `shina.csv` を `lending_fees` に入れる（KAB-919）。取込は `app/market/lending_fees.py`、テストは `tests/market/test_lending_fees.py`。

- 置いてあるのは直近の申込日の 1 日分だけで、申込日ごとに 1 度しか取れない。申込日 T の分は T の翌営業日の朝（2026-12-22 は 10:32）に出て、その次の営業日の朝に次の日の分へ替わる
- 夜の回の最初に取る。J-Quants の取込が失敗しても、その日の分は残る。取れなくても夜の回は続く
- `WARNING lending_fees missing` は、その `app_date` の行が無い印。最後の取引日の 1 つ前の申込日なら、翌営業日の朝にファイルが替わる前に `deploy/cron-run.sh jobs/market/run_batch.py --date <警告が出た日>` で取り直す。それより前の申込日は埋まらない
- `WARNING lending_fees failed` は、取れなかったか、見出し・日付・数が思っている形でない印。形が変わったら推測で読まない。読めなかった原本は `data/lending_fees/<回の日付>.csv` に残るので、`parse` を直してから `ingest(db, 回の日付, そのファイルの read_bytes)` で入れる。朝にファイルが替わった後でも間に合う
- `fee` は日数を掛けた後の値（1 株あたり）。保有した日ごとに足すだけでよく、`days` を掛けない
- 満額（株不足なし。`*****`）は `fee` を NULL にし、入札で決まった 0 円と分ける。決まった申込日の分は `app/market/margin.py` の `lending_fees_for(db, app_date)` で引く。`None` はその日を取っていない印で、0 円とみなさない
- ある日の夜に見える最新の申込日は `latest_lending_date(db, day)`、その日の行は `lending_fees_on(db, day)` で引く（KAB-922）。申込日の翌営業日になるまでは見えないとする。画面や MCP に出す 1 日あたりの額は `fee_per_day`（`fee ÷ days`）

### 貸借取引の申込停止

日証金の `seigenichiran.csv` のうち「申込停止」の行を `lending_stops` に入れる（KAB-943）。ペーパートレードの現引きを断るために使う。取込は `app/market/lending_stops.py`、テストは `tests/market/test_lending_stops.py`。

- 置いてあるのは今の一覧の 1 枚だけで、過去の分は取れない。だから `taken_on` は `--date` の値でなく、実際に取った日（JST）にする
- 夜の回で品貸料の次に取る。どちらかが取れなくても、もう片方と J-Quants の取込は続く
- 注意喚起と「最高料率10倍」の行は入れない。同じ銘柄が申込停止と別の措置の 2 行になることがある（2026-12-25 の 6072）
- `WARNING lending_stops failed` は、取れなかったか、見出し・値の種類・末尾の集計の件数が思っている形でない印。推測で読まない。読めなかった原本は `data/lending_stops/<取った日>.csv` に残るので、`parse` を直してから `ingest(db, 取った日, そのファイルの read_bytes)` で入れる
- 日付の列は「当初実施日」で、停止の範囲が「新規売り」から「新規売り・現引き」に広がっても変わらない。広がった日は一覧からは分からない
- ある営業日に現引きが止まる銘柄は `app/market/margin.py` の `genbiki_stops_for(db, session)` で引く。前の日までに取った最新の一覧で決め、当日の一覧からは当日に始まった停止だけを足す。当日の夕方に公表された広がりを、その日の注文にさかのぼって当てないため
- `None` は前の日までの一覧が 1 枚も無い印で、停止なしとみなさない。使った一覧の日付は `latest_lending_stops_date(db, session)`
- 画面と MCP のツールには出さない。サイトの条件が私的利用の範囲のため

### 銘柄を探すための指標

MCP の `stock_find` が読む `screen_metrics`（KAB-857）。計算は `app/market/screen_metrics.py`、テストは `tests/market/test_screen_metrics.py`。

- 規制・逆日歩・`shortable` は `screen_metrics` に持たず、問い合わせのときに `app/market/margin.py` から読む（KAB-922）。`shortable` は注文エンジンの `app/paper_trade/margin.py` の `opening_terms` で決める。条件を書き足さない。発注の可否と同じになることは `tests/paper_trade/test_shortable.py` が確かめる。貸借区分は次の営業日の区間で見る（`tradable_margin_types`）。休業日の夜には翌営業日の区分がもう入っていて、発注もその日の区分で決まるため
- 信用残高 ÷ 出来高（`margin_long_days`・`margin_short_days`）は、残高も出来高も計算日の株数に直してから割る。J-Quants の残高は権利落ち日の申込分から分割後の株数になり、さかのぼって直されない（KAB-911）
- 夕方の回（株価が揃ったとき）と夜の回の最後に全部を入れ替える。先に全銘柄を計算してから消して入れるので、途中で失敗すると前の日の値が残る。古さは `price_date` と `computed_at` で分かる
- 対象は、区分の区間が開いている（いま上場している）普通株のうち日足のあるもの。売買の無い日は日足の行そのものが無いので、「最後の日に行があるか」では選ばない。TOKYO PRO MARKET は日足が無いので入らない
- 前年同期比・進捗率は決算速報の画面、PER・PBR・配当利回り・ROE・自己資本比率は銘柄の画面（`app/market/valuation.py`）と同じ関数で出す
- 会計基準を変えた年は、画面と同じく、前年だけを新しい基準の値に置き換えて比べる。その前の年は古い基準のままなので、複数年の成長率には基準の違いが混じる
- 連続増配は 1 株配当を株式分割で調整してから比べる。短信の年間配当は、期末の権利日の株数が基準とみなす。期の途中の分割で年間の合計が空の年は、四半期ごとの配当をそれぞれの権利日から調整して足す

### 期の誤りの補正

候補の検知は `app/market/period_fixes.py` の `period_candidates`。規則 `future` の警告は、`config/market/statement_period_fixes.json` に載せるまで日次バッチのたびに page する。

一覧に載せるときの約束は次のとおり。

- 原本で提出者の誤りと確かめた開示だけ載せる。確かめた内容は各行の `evidence` に書く
- `drop` は、訂正短信なのに J-Quants の行が壊れている開示に使う。元の開示は残る
- `values` は、捨てるとその期の唯一の行や最初の決算短信が無くなる開示に使う。値は書類から写し、計算で作らない
- 会社が自分で後日訂正した最初の短信は、その日に出た数字として残す
- `type_of_period` は、期の種類も違う開示に `dates` と一緒に書く（KAB-903）。四半期の速報値が `FY` の行で返り、配当予想も持つために `drop` にできない開示にも使う
- DB の既存行は `python -m tools.market.fix_statement_periods` を `--write` なしで流して確かめてから直す

### 総資産・現金・キャッシュフローの誤りの補正

`TA`・`CashEq`・`CFO`・`CFI`・`CFF` は `statements` の列に無く、`raw_json` だけが持つ。研究の行列（`app/research/panel.py`）と一括ファイル（`app/bulk/datasets.py`）もここを読む。補正は `app/market/raw_fixes.py`、一覧は `config/market/statement_raw_fixes.json`、テストは `tests/market/test_statement_raw_fixes.py`（KAB-987）。

- 原本で確かめた開示だけ載せる。直すのは、開示番号と一覧の `recorded`（いま入っている誤った値）が両方一致したときだけ。`correct` は書類から写し、計算で作らない。確かめた内容は各行の `evidence` に書く
- 会社のサマリーの単位誤りや増減額の取り違えと、J-Quants だけがずらした値の両方を載せる。J-Quants が後から直して `recorded` と違う値を返したら `WARNING jquants statements raw-fix-mismatch` を出し、その項目は触らない
- 期の補正と違い、会社が後日訂正した最初の短信でも、残っている `raw_json` が使えないものは直す。訂正の行が既に正しければ触らない
- 候補の検知は `cash-neg`（現金が負）、`cash-gt-ta`（現金が総資産より大きい）、`eq-gt-ta`（純資産が総資産より大きい）。一覧に無い開示は、直るまで日次バッチのたびに `WARNING jquants statements raw-candidate` で page する。`|CFO| > TA` は本番で 70 件超あり、正常な会社も混ざるので使わない
- DB の既存行は `python -m tools.market.fix_statement_raw` を `--write` なしで流して確かめてから直す。派生の列は無いので、書くのは `raw_json` だけ

### 予想の取り下げの印

列は `statements.withdrawn_forecasts`。読む側は `app/market/withdrawals.py` の `withdrawn_items`。

- J-Quants の空欄は「触れていない」と「取り下げ・未定」を見分けられない。印を付けるのは短信 XBRL（`jobs/xbrl/xbrl_statements.py`）と、原本で確かめた一覧（`config/market/forecast_withdrawals.json`）だけ
- 予想を開示ごとに畳む層は `app/market/forecasts.py`。読み方の理由は次の 3 つ
  - 同じ期の 2 本目の決算短信は、変わった項目だけを上書きする。訂正短信は予想の欄を空にしたり元の予想を載せ直したりするので、全部を置き換えると予想が消える（KAB-555・KAB-567）
  - 既に見た最新より古い決算短信は読まない。年度の始まりと年度末の両方で比べる。決算期変更で年度末が早まる会社と、`fiscal_year_start` が 1 行だけ誤っている会社があるため（KAB-565）
  - 最後に使った決算短信の年度より前の予想修正は読まない（KAB-566）

## 決算の数字の扱い

### J-Quants 決算データの癖

| 項目 | J-Quants V2 の仕様 |
|---|---|
| 実績値（`Sales`・`OP`・`OdP`・`NP`・`EPS`） | 1Q・2Q・3Q・FY のすべてが期首からの累計値 |
| 予想値（`F*`・`NxF*`） | 開示時点の最新の予想だけが入り、修正前の予想は同じ行に無い |
| 予想修正の単独開示（`*ForecastRevision*`） | 実績列は空。`EarnForecastRevision` で `CurPerType` が `1Q`・`3Q` のものは四半期の速報値で、`F*` に通期予想でなくその四半期の累計が入る（KAB-553） |
| 訂正開示 | 元の行は消えず、新しい `disclosure_no` の行が足される。訂正の印は無く、記載の無い項目は空 |
| 会計基準の変更 | 同じ期の数値が新しい基準の `DocType` で出し直されることがある |

扱いは `app/market/analytics.py`（`is_quarter_flash_revision`・`disclosure_state`・`find_statement`）。

- 分割のあとに出た訂正短信の EPS は、分割前の株数のままのことがある。利益 ÷ EPS の株数を同じ期の最初の短信と比べ、分割前に近ければ最初の短信の開示日から分割を掛ける（`share_basis_days`。KAB-906）
- 速報一覧は期ごとに 1 行、月間カレンダーは銘柄数を数える。同じ日に複数の期を出した銘柄は、一覧で複数行、カレンダーで 1 件になる
- 過去の期の行の発表日は、その期の最初の決算短信の日にする。`earnings_events` の `is_first` と同じ起点にそろえるため（KAB-570）

### Q単独値の算出

計算は `app/market/analytics.py` の `single_from`・`attach_standards`・`attach_restated`・`irregular_years`。全通りの検査は `tests/market/test_period_marks.py`・`test_restated_periods.py`・`test_yoy_fiscal_year_change.py`。

- 会計基準は XBRL から決める。J-Quants の `type_of_document` の末尾は 1 四半期だけ違うことがあるので、XBRL が無い期だけ使う（KAB-650）
- 基準を変えた四半期の Q 単独値は出さない。新しい基準の累計 − 古い基準の累計になるため（KAB-650）
- 後の書類が前年同期欄に新しい基準で組み直した値を載せた期は、その値で置き換える。基準を変えた期だけで、基準を変えていない会社の遡及修正・組替は使わない（KAB-654）
- YoY は、前年の期が同じ期間を覆うときだけ出す。開始日と終了日のずれがどちらも 15 日以内なら同じとみなす。20 日締めと月末締めの違いを通すため（KAB-649）
- 変則決算は、年度の長さが前後の年度のどちらとも違う年度（KAB-650）

### 予想修正の検知

一覧のバッジは `app/market/analytics.py` の `forecast_revision`。`type_of_document` の `*ForecastRevision*` を使わないのは、四半期短信と同時に出した予想修正を拾えないため。

短信と別の日に単独で出た修正の行は `app/market/revisions.py` の `forecast_change` が作る（KAB-936）。前回の予想は修正履歴と同じ `app/revisions.py` の `RevisionStep` から取り、中間の予想も同じ規則で畳む（`app/market/forecasts.py` の `ForecastSpan`）。`forecast_revision` とは前回の決め方が次のように違う。

- 本決算の来期予想: `forecast_revision` は読まない（1Q 短信までの修正は前回なしになる）。修正履歴は前回とする
- 予想が空欄の短信のあと: `forecast_revision` は前回なし。修正履歴は空欄の前の予想を前回とする
- 同じ日の別の修正: `forecast_revision` は前回としない。修正履歴は先に出たほうを前回とする

全通りの検査は `tests/market/test_solo_revisions.py`。

## 決算説明資料

TDnet と各社の IR ページから集め、`briefing_documents` にまとめる。表題の採否は `app/market/briefing_title.py` の `title_decision`。

- TDnet の開示一覧は約 1 か月しか遡れない。それより前の資料は 2026-11-11 までに IRBANK から取り終えた（`source=irbank`。KAB-330）。この行はもう増えない
- 各社の IR ページは `config/market/briefing_pages.json` に登録する（`jobs/market/homepage_briefing.py`）。JavaScript で描画するページでは、公式ページが実際に読み込んだ日本語の配信 URL を確かめる。eir-parts の `V4Public/EIR` と `V4Public/eir` はどちらも対象。`announcement_<N>.js` の番号は会社やページごとに違い、0 もある。古い配信先が止まっていても、別の番号に最新の資料が入る場合がある
- 配信先の `ir_material` 系で `type=url` のものは、`eir_url_host` に指定したホストの HTTPS の PDF に限る。IRpocket は `xml.irpocket.com/<コード>/JS/ir-*.js` の公開時刻と同じ銘柄の PDF を使う。XJ-Storage は会社 ID が一致する PDF に限る。公開時刻に 00:00:01 などが入るので、日付だけを採用する。ソフトバンク（9434）は決算説明会ページの年度と各四半期の日本語 TSV から決算プレゼンテーションを読む。未発表の四半期の 404 は飛ばす
- 会社ごとの例外は設定に書き、パーサーに銘柄コードを書かない。`eir_press_re` に合う題名なら、eir の `press` のうち同じ銘柄の eir-parts の PDF も取る（4265 の決算と業績予想の修正をまとめた資料）。`path_title_re` と `path_title` は、リンクの文字が容量だけのページで、URL 全体に合うリンクだけを取り、題名を URL から作る（三菱地所 8802）。`pdf_url_re` は `.pdf` で終わらない PDF の URL を許す（東急リアル・エステート 8957）
- 表題の採否は、IRpocket と XJ-Storage でも `title_decision` に `link_re` を足したもので決める。XJ-Storage は「決算概要」「決算説明会」のような題名で資料を出す会社が多く、`link_re` で会社ごとに足している
- `require_re` はすべての経路でリンクの文字や配信タイトルを絞る。この指定がある会社では、個人投資家向け、会社説明会、総会、訂正、告知なども除く。混在ページでは抽出した過去分も点検する
- 一覧に詳細ページへのリンクしか無く、PDF がその先にある会社は `follow_re` を書く。一覧のリンクの文字が `follow_re` に合い、同じホストの PDF でないページを、先頭から `MAX_FOLLOW` 件まで 1 段だけ開き、そこにある PDF を同じ規則で拾う。HTML の `index_url` だけに使える（カーメイト 7297 の IR トップ、ユアテック 1934 のニュースリリースの一覧。KAB-808）
- VPS で掲載元と PDF がともに 403 になる会社（大和ハウス工業、ビックカメラ、しまむら、日本航空）は、本番に運ぶ経路が無いので登録しない。調べた URL は KAB-804 にある
- 新しく登録する定期処理の `index_url` には、年度や日付の入ったページを書かない。来期に 404 になるか、新しい資料が出なくなる。年度別のページは、最新の年度へ転送される親のページか IR のトップを書く
- ANA（9202）の IR ページは HTML である。eir-parts のフィードではない。`link_re` に `^解説$` を書くと、リンクの文字が「解説」だけの列を取る。「決算説明会資料」と「Q&A」は `title_decision` が既定で取る
- 短信の表紙が「補足説明資料：有」で説明資料が無い会社は、公式の掲載元から日本語版 PDF を取得し、対象期を確かめて登録する。IR トップの最新分だけを登録すると、過去の資料はそこから消えた時点で取り込めなくなる
- 設定にある会社で、資料ありの短信から 30 日たっても説明資料が無いと `stale` を出してアラートにする。設定に無い会社で直近 7 日の資料ありの短信に説明資料が無いと `missing` を出す（登録の候補）。どちらも資料の時刻は `visible_at`（無ければ `pubdate`）を短信の 2 日前と比べる。会社の IR ページの PDF は短信の数日前に作られることがあり、`pubdate` で比べると入っている資料を数えない（KAB-814）
- 短信の表紙が「決算補足説明資料：無」の会社は、TDnet の連鎖の `--pending` で見に行かない。表紙は無でも IR ページに資料を載せる会社（サムコ 6387）は `"ignore_cover": true` を付け、表紙に関係なく決算のあとに見に行く（KAB-745）
- `data/briefing` の PDF の OneDrive への送り方は `BACKUP_OFFSITE_MOVE` で決まる（KAB-717。[SQLite バックアップ](../DESIGN_backup.md)「共有ファイルの退避」）。移すのは `jobs/market/briefing_offsite.py` で、移した資料の置き場を `onedrive` に書き換える
- `source=irbank` の `document_id` は、TDnet の PDF 名と同じ 18 桁（`1401` + API の 14 桁の番号。KAB-900）
- IRBANK の API の一覧は、TDnet の予約開示（朝の公開）も公開の時刻で返す。2026-11 までに一覧のページから取った資料は、題名の末尾に「（8:00）」が付いたものがある（KAB-733）
- 時刻の無い公表日（00:00:00）の資料は、`as_of` と比べるときだけ API の時刻の無い開示と同じに読む（[API の応答と規約](../screen/api.md)「時点指定（`as_of`）の読み方」。`app/market/briefing_index.py` の `visible_as_of` と `available_at`。KAB-733）。日付しか書かないページや URL の日付から取った資料が当たる。表示する pubdate は変えない
- 会社の IR ページの資料の pubdate は、HTML のページなら PDF の中の日時（ModDate・CreationDate）から付く。会社は公開前にファイルを置くことが多く、短信より何時間〜数日早い。サーバーの Last-Modified も同じで使えない。そこで `as_of` と比べるときは `visible_at` を使う（`app/market/briefing_visible.py`。KAB-746）。表示する pubdate は変えない
- 配信データ（eir・IRpocket・XJ-Storage・ソフトバンクの TSV）の資料は、配信の掲載日時と PDF の中の日時を比べ、遅いほうを pubdate にする（`file_pubdate`。日付だけの掲載日はその日の 23:59:59 として比べ、取った時刻より後の PDF の日時は読まない）。会社は同じ URL のファイルを訂正版に差し替えても掲載日時を変えないので、過去分をまとめて取ると訂正版に元の発表時刻が付いて先読みになる（日本リート 3296 の決算説明資料など）。まとめて保存し直しただけのファイルも遅く見えるが、先読みにならない側を取る（KAB-816）
  - 下限: pubdate の前後 14 日にあるその会社の短信のうち、近いものの開示時刻。決算の資料は適時開示より先に出ない。pubdate と下限の遅いほうを推定とする。短信の時刻は `tanshin_covers`（2026-06 から、TDnet の連鎖で入る）と `earnings_events` の `is_first`（2021-08 から、日次バッチで入る）を合わせて使う
  - 見つけた時刻（`saved_at`）が推定から 8 日以内なら、見つけた時刻を使う（定期の取込で見つけた資料。必ず実際より後）。8 日を超えるのは過去分の取込なので推定を使う
  - 取込のときに計算して `briefing_documents.visible_at` に入れ、索引ジョブが `briefings.db` に写す。null の行（TDnet・IR BANK）は pubdate で比べる
  - 決算と関係ない資料（決算以外の説明会の Q&A など）が短信の少し前にあると、下限で読めない期間ができる。確かめた資料は `config/market/briefing_floor_exceptions.json` に document_id と pubdate の組で書き、両方が一致したときだけ下限をかけない。過去分の取込で 1 日を超える下限がかかると `far_floor` を出してアラートにするので、確かめて一覧に足すか、そのままにする（KAB-748）
  - pubdate をそのまま公開時刻として使える経路は TDnet と IR BANK だけ（`briefing_store.PUBDATE_IS_PUBLIC`）。ほかの経路は `visible_at` が無いと `record_briefing` が保存を拒む。新しい経路（Q&A・書き起こしなど）を足すときは、その経路の日時が早い側・遅い側のどちらにずれるかを確かめ、見つけた時刻を含めて `visible_at` の決め方を先に決める
  - 同じ URL・同じ表題で中身を差し替えられても取り直さない。持っている中身と時刻は最初の版のまま食い違わない。「訂正」を含む表題は `title_decision` が弾くので、訂正版は取り込まれない
- TDnet の連鎖の `--pending` は、短信から 7 日のあいだ、資料を見つけたあとも 20 時間に 1 回見に行く。あとから足される質疑応答などを、`--pending` を付けない全件の回まで待たずに拾う（KAB-746）
- 資料のページ目次・全文検索の索引（`jobs/market/briefing_index.py`）は `pypdfium2` で差分を取り込み、`stock.db` とは別の `data/corpus/briefings.db` に保存する（LLM 不使用、KAB-730）。文字数が少ない・無いページや大判画像のあるページにフラグを付け、検索漏れになりうる資料を事前判別する
  - 読めない PDF は毎回 `failed` に数えてアラートになる。元から壊れていて取り直しても直らないと確かめた資料は、`config/market/briefing_broken.json` に document_id と sha256 の組で書く。両方が一致した資料は読まずに飛ばし `known_broken` に数える。IR BANK のファイルが末尾で切れていた 3 本のうち、2 本は eir-parts の TDnet の写しと会社のページから取り直して差し替えた。取り戻せない TSI ホールディングスの 1 本が残る（KAB-751）。会社の IR ページで、一覧にリンクが残ったまま PDF の代わりに同じ HTML を返す資料も、document_id と返ってくる中身の sha256 の組で同じファイルに書く。`homepage_briefing` は両方が一致したときだけ `failed` に数えず `known_broken` に数える（日揮 1963 の 2022年3月期第1四半期の決算概要。KAB-814）

## 会社の Excel（Dataset・ファクトブック）

会社が決算ごとに IR ページに置く Excel を取り込む（`jobs/market/company_excel.py`。KAB-800）。業種別の取扱高・顧客数・単価やコスト内訳の実額など、短信にも XBRL にも無く、説明資料ではグラフの画像にしか無い数字が入る。2026-12 に全社の IR ページを巡回した結果では、KPI まで載る Excel を出す会社は約 100 社（ほぼプライム）、決算の数字だけの Excel は約 90 社だった。

- 銘柄は `config/market/company_excel.json` に手で足す。一覧のページ `index_url` から、URL が `link_re` に合い、リンクの文字が `text_re` に合うリンクを取る（片方だけでもよい）。ファイル名が乱数の会社（eir-parts の `00.xlsx`、CMS がハッシュを付ける会社）は `text_re` で選ぶ。会社ごとの読み方（見出しの行・期の列）は書かない
- 決算のときに更新する会社が多いので、TDnet の連鎖の回は短信から 7 日の銘柄だけを見る（`--pending 7`。短信の時刻は `tanshin_covers` と `earnings_events`）。`--pending` を付けない回は全銘柄を見て、決算以外の更新（ファクトブックを決算と別の日に出す会社、月次、差し替え）を拾う
- 取ったことの無い URL だけを取る。取ったことのある URL（`company_excel_urls`）は、`--pending` の回では 20 時間、全銘柄の回では 6 日たってから取り直して中身を確かめる。過去分のリンクを何十本も並べる会社でも、毎回すべてを取り直さない
- セルは DB に入れない。原本を `data/company_excel/<code>/<取得日>_<ファイル名>` に残し、`company_excel_versions` には版（URL・sha256・見える時刻）だけを持つ。形が会社ごとに違い、解釈しないで入れたセルは SQL で会社をまたいで使えないため。`backup_data` が OneDrive へ写す
- MCP の `company_excel` が原本を開き、シートを行番号 × 列の記号の表で返す。期・項目・単位は読む側（AI）が表の見出しから読み、答えにセル番地を添える。% の書式のセルは % を付けて出す。読む範囲は rows・cols・query で絞り、query や cols のときも先頭の見出しの行と、文字だけの列（項目名）は残す
- 取ったファイルの中身（sha256）を持っていなければ新しい版にする。同じ URL で中身が差し替わっても新しい版になり、前の版は消さない
- 旧形式の `.xls` は xlrd で読み、値だけを `.xlsx` に写して `<ファイル名>.xlsx` として置く（原本の `.xls` も残す）。書式（% など）は写さない。xlsx としても xls としても開けないファイルは版にせず、`failed=` に数えて終了コード 1 にする。一覧に `link_re`・`text_re` のどちらかに合うリンクが無いときも同じ
- 新着だけを並べる一覧（アイティメディアのトップの「IRトピック」は最新 5 件だけで、IR ライブラリは JavaScript で描く）は `"recent_only": true` にする。リンクが無くても失敗にせず、代わりに最新の短信から 7 日たっても、その短信より後に取った版が無ければ失敗にする（KAB-882）。決算のあとは `--pending 7` の回が一覧を見るので、新着から押し出される前に拾う
- 本番のサーバーから読めない会社は足さない。SANKYO（6417）は本番からだと Incapsula の確認ページが返る
- 見える時刻 `visible_at` は、本当に掲載された時刻より必ず後になる値（上限）のうち、いちばん早いものにする（`app/market/company_excel.py` の `visible`）。会社は公開前にファイルを置くことがあり、Last-Modified（`uploaded_at`）は使わない
  - 取り込んだ時刻（`seen`）。いつでも上限になる
  - 一覧のリンクの文字にある掲載日の 23:59:59（`text`）。「2026.10.30」「2026年7月15日」など日まで書いたもの。「〜現在」「〜時点」「〜末」が続く日付は基準日なので使わない
  - URL の置き場の年月（`/2026/11/`・`/2026-11/`）の月末 23:59:59（`url`）
  - ファイル名の日付は上限にしない。データの基準日（`factbook_20260930` など）のことがあり、掲載はその 1〜2 か月後になる。代わりに下限にする。ファイル名の日付（`YYYYMMDD`・`YYMMDD`）と置き場の年月の 1 日より前の上限は、一覧の文字の誤り（デジタルガレージの 2023 年 5 月のファイルに「2023.02.10」と書いてある）として捨てる
  - 人が確かめた公表日時を config の `published` に URL ごとに書けば、それを使う（`file`。日付だけならその日の 23:59:59）
  - 取込済みの版は `--revisit-visible` で一覧のページを取り直し、`seen` の版だけ当て直す。`--apply` で書く。一度当てた版は動かさない

## PTS・分足

### PTS ランキング

`jobs/market/pts_snapshot.py` が株探から取る。取込では ETF や上場廃止の銘柄を落とさず、`/api/pts` が読むときに外す。

### 分足

`jobs/market/intraday_1m.py` と `app/market/intraday.py`。

- 取るのは内国株の普通株（5 桁コードの末尾が 0）だけ。Yahoo の記号は先頭 4 字で作るので、優先株（`94345` など）は普通株の値が返る
- Yahoo の直近数日の 1 分足は、取得した時点の分割比率で調整し直される。保存済みの日を分割をまたいで書き直さない（`writable`）
- 分足の取得（`intraday_1m`）は日次バッチ（`run_batch`）が終わったあとに置く。場中の決算の基準値は、当日は終値で入り、次の日次バッチで分足の値に置き換わる

## ホームページ URL・短信の表紙

規則は `app/market/homepages.py` と `app/market/tanshin_cover.py`。
