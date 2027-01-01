# agent_forecast

窓口は `/agent-forecast`（Cursor は `.cursor/skills/agent-forecast/SKILL.md`、Claude は `.claude/skills/agent-forecast`、Gemini / Antigravity は `.agents/skills/agent-forecast`）。

## 問い

決算予想をエージェントにさせるとき、締切時刻までに公表された開示（財務・セグメント・短信の文章・有報・説明資料・月次・株式分割）からどこまで正確に対象四半期単独の業績（売上高・粗利・販管費・営業利益・経常利益・純利益・EPS）を予想できるか。モデルや情報条件ごとの精度・消費トークン・費用を同じ台帳で比べる。株価や決算後のリターンはここでは扱わない。

## 締切時刻で切る（`pit.py` / `pit_mcp.py` / `pit_run.py`）

`(code, 対象の期, as_of)` を渡すと、`as_of` までに市場で読めた材料だけで別プロセスのモデルに予想させ、実行ごとに本番 VPS の台帳 `data/forecast/forecasts.db` に貯める。知識カットオフより後の決算のバックテストにも、まだ発表されていない決算の事前予想にも使う。

台帳と材料は VPS に置き、予想プロセスは手元で動かす。

| 何 | どこ |
|---|---|
| 台帳 `forecasts.db`・`targets/<id>/`（manifest・正解・実行ログ） | VPS の `data/forecast/` |
| 材料（本番の `stock.db` を締切で切る `pit_mcp.py`） | VPS。予想プロセスが ssh で stdio の MCP として起動する |
| 予想プロセス（Claude `claude -p`、Gemini `agy -p` など） | 手元 |
| 分析 | kabukpi MCP の `db_query` / `db_schema` に `db: "forecasts"`。sshfs の `data/forecast/` からも読める |

VPS には pit 用の鍵（`deploy/ssh/pit_authorized_keys`）で入り、できるのは `deploy/pit_command.sh` の命令だけ。`stock.db` の切り出しは要らない。手元の `~/.ssh/config` に `Host stock-vps-pit`（`IdentityFile` は pit 用の秘密鍵）を置く。

```bash
P="python analyzer/agent_forecast/pit_run.py"
ssh stock-vps-pit list 2026-07-01                      # 最初の短信がこれより後の決算。as_of は発表の 1 分前
$P run --code 6036 --period-type Q2 --period-end 2026-12-31 --as-of 2027-02-10T15:00 --vendor claude --model sonnet
$P run --code 6036 --period-type Q2 --period-end 2026-12-31 --as-of 2027-02-10T15:00 --vendor gemini --model gemini-4-carbon-high
$P batch --cutoff-after 2026-07-01 --until 2026-12-01 --codes 6036,2780 --limit 3 --vendor claude --model sonnet --condition mcp --repeat 3
ssh stock-vps-pit build 6036 Q2 2026-12-31 2027-02-10T15:00   # 発表後に流し直すと正解が入る
ssh stock-vps-pit score                                 # 正解のある決算の実行を採点する（何度流しても同じ）
ssh stock-vps-pit report                                # 決算ごとの誤差の中央値、基準線・版どうしの対の比較、費用・トークン、よく読まれた材料
```

`run` は 1 回ごとに、VPS で `start`（対象を作り、`running` の実行を台帳に入れて `run_id` とプロンプトを返す）→ 手元で隔離した予想プロセスを起動（MCP は `ssh stock-vps-pit mcp <run_id>`）→ VPS で `finish <run_id>`（実行ログを送る。正解を作り直して採点する）と進む。Claude の予想が書き終えたのに JSON を読めない（文法の誤りなど）ときは、`finish` の前に同じ会話へ 1 回だけ理由を返して出し直させ、2 回分の実行ログをつないで送る（台帳はトークン・費用・ターンを足し、JSON は新しいほうを読む）。差し戻しで実績などは渡さない。会話の記録は終わったら消す。途中で中断・例外が起きても `finish <run_id> interrupted`（または `runner_error`）を送って `running` を閉じ、手元には何も残さない。

プロンプトは `as_of`（日付と時刻）だけを埋め、`manifest.json` の `announced_at` は使わない。未発表の事前予想と発表後のバックテストで文面（`prompt_sha256`）が変わらず、締切より先の発表確定日も漏れない。ひな形 `prompt.md` の中身の sha256 を `template_sha256` に残し、`report` はこれでプロンプトの版を分ける（条件ごとの `sources` の文面は入れない。条件は `condition` で分かれる）。Claude は、CLI に足させない情報の名前（`claude_context.HIDDEN`）も合わせた sha256 にする。

`claude -p` は、何もしないと今日の日付・モデルの知識の期限・作業フォルダをモデルに渡す。`claude_context.py` が環境変数で止め、`run` / `batch` の初めに CLI が送る中身を手元で受けて、今日の日付か作業フォルダがあれば回さない。この環境変数は公開の説明に無く、CLI の更新で効かなくなることがある。止める前の Claude の予想（2026-12-12 までの全部。版は「記録前」・`982f67a`・`6aff414`）では、モデルに実行した日が見えていた。予想の根拠と残っている思考の文に、その日付を使った跡は無かった。`agy` が日付を渡すかは確かめていない。

その他のベンダーで回すとき:

1. `ssh stock-vps-pit start <code> <期> <期末> <as_of> <vendor> <条件> [<model>]` で `run_id` とプロンプトを受け取る
2. 予想プロセスに渡す MCP は stdio の `ssh -T -o BatchMode=yes stock-vps-pit mcp <run_id>` 1 つだけ。kabukpi など他の MCP、シェル、Web、ファイルは渡さない。締切は `run_id` から VPS が決めるので、予想モデル側からは変えられない。`running` でない実行の MCP は開かない
3. 実行ログを `claude -p --output-format stream-json` と同じ形の JSONL にして `ssh stock-vps-pit finish <run_id> < log.jsonl` で送る。打ち切ったときは `finish <run_id> timeout`

`finish` は、実行ログで条件が許す以外のツールを呼んだ実行を `failed` にする（理由は `error` 列）。`report` は `done` だけを誤差集計に数える。

### 条件（`pit_run.CONDITIONS`）

条件は予想モデルに渡す道具の組み合わせで、`forecast_runs.condition` に入る。`start` は表に無い条件を断り、`finish` は台帳の条件から許すツールを決める。

| 条件 | 道具 |
|---|---|
| `mcp`（既定） | 締切で切った pit の MCP |
| `web` | Web 検索 `WebSearch`・ページ取得 `WebFetch` |
| `mcp_web` | 両方 |

Web は締切で切れない。過去の決算だと Web に実績や決算後の記事が残っていて、それを読めば当てられてしまう。そこで `web` / `mcp_web` は、まだ発表されていない決算を締切 = 今で回すときだけにする。VPS の `start` が自分の時計で確かめ、発表済みの決算（manifest の `announced_at` がある）か、締切が今より 15 分を超えて前・5 分を超えて後なら断る。発表前ならいつ回してもよく（前日、決算発表予定日が出た直後など）、締切は回した時刻になる。同じ決算を締切を変えて回すと別の対象として台帳に残る。

同じ未発表の決算で 3 条件の精度とトークンを比べるときは、`--as-of now`（実行ごとに今の分に直す）で条件を並べる。発表後に `build` と `score` で正解を入れ、`report` で条件ごとに見る。Web の条件は Claude だけ（`agy` の隔離は Web を通さない作りなので、Gemini では断る）。

```bash
$P run --code 6036 --period-type Q2 --period-end 2026-12-31 --as-of now --vendor claude --model opus \
  --condition mcp --condition web --condition mcp_web --repeat 2
```

### 予想モデルに渡すもの（`pit_mcp.py`）

予想プロセスは組み込みのツール（ファイル読み書き・シェル・Web など）を持たず、`pit_mcp.py` の MCP だけを使う。Web の条件だけ、組み込みの `WebSearch` / `WebFetch` を足す。

- Claude（`claude -p`）: `--tools ""`、`--strict-mcp-config`、`--allowedTools mcp__pit__*`、`--setting-sources ""`。Web の条件は `--tools WebSearch,WebFetch` と `--allowedTools` にその 2 つを足し、`web` では `--mcp-config` を渡さない
- Gemini（`agy -p`）: 一時作業フォルダに `tools: []` の専用エージェント（`--agent pit-only`）、グローバル MCP を無効化して `pit` の全ツールを `eager: true` で登録した `<work>/.agents/mcp_config.json`、`mcp_pit_*` 以外を拒否する `PreToolUse` フックと `--settings` の拒否ルールを置く。出力の `stream-json` は `pit_run.py` が台帳用の JSONL（`thinking_tokens` → `reasoning_tokens` を含む）に変換する

本番の `kabukpi` MCP と同じ実装を同じ引数で呼ぶ。見せ方は違い、本番は `read(tool,args)` にまとめた一覧、ここは 1 ツールずつ説明つきの一覧で出す（`catalog_server` を通さない）。

- 出すツールは `pit_mcp.POLICIES` の表だけ: `corpus_search` / `corpus_read`（短信の添付資料・有報の章・適時開示・ログミーファイナンスの説明会の書き起こし。書き起こしは記事の公開日時で切るので、説明会の当日には読めず、数日あとに読めるようになる）、`briefing_search` / `briefing_toc` / `briefing_page`（説明資料）、`financial_statements` / `segments` / `earnings_detail` / `share_actions`（財務・セグメント・短信の決算表と会社予想・株式分割と株式数）、`earnings_docs`（短信・開示の XBRL 原文と PDF、説明資料の一覧。既定は締切から 1 年前まで。`since` で古い書類も出る）、`monthly_list` / `monthly_get`、`fx_rate` / `fx_rates`、`macro_list` / `macro_series` / `macro_value`（FRED のマクロ指標と、日本工作機械工業会の工作機械受注）。生の SQL（`db_query`・`db_lookup`）、ファイル（`fs_*`）、書き込み、株価や決算後リターンが入る `stock_overview` / `earnings_day` / `market_context` は出さない
- `share_actions` は株価・時価総額を一切含まず、`as_of` までに効いた株式分割・併合等の権利落ち（`daily_prices` の `ex_rt`・`adj_factor`）と、直近の短信の期末発行済株式数・自己株式数・期中平均株式数だけを返す
- 起動時の `--as-of`（VPS では `--run-id` の実行の締切）で締切を固定する。呼び出しごとに引数の `as_of` を締切で上書きし、為替とマクロ指標の日付は締切の日までに詰める。マクロ指標は改定前の版（工作機械受注は速報と確報）も持ち、締切に見えた版を返す（`docs/jobs/common.md`「FRED のマクロ指標」「工作機械受注」）。モデルに見せるツールの説明と引数から `as_of` は外す
- 締切は本番のツール側の `as_of`（`app/point_in_time.py` の規則）で切る。締切より後の `doc_id` は、無い `doc_id` と同じエラーになる。まだ読めない `disclosure_no` は、無い番号と同じく締切までの最新の開示に落ちる
- 本番の `mcp/log_mcp.py` を同じプロセスで呼び、アプリの API は TestClient で読み取り専用の `stock.db` に向ける（ネットワークに出ない）
- 呼ばれたツールはすべて `forecasts.db` の `forecast_reads` に残る（ツール・引数・材料の種類・参照先・返した字数・エラー）。予想モデルには使った資料を申告させない

### 台帳（`forecasts.db`、`forecast_db.py`）

`stock.db` とは別の SQLite（本番 VPS の `data/forecast/forecasts.db`）。LLM の予想は開示に無い値なので `stock.db` には入れない。`analyzer/` で SQLite を書き込みで開くのは `forecast_db.py` だけ。

| 表 | 1 行 | 主な列 |
|---|---|---|
| `forecast_targets` | 対象の期と締切（`target_id` は期の id と `as_of`） | `as_of`・`announced_at`・`has_pre_revision`・`pack_sha256` |
| `forecast_runs` | 1 回の実行。上書きしない。起動前に `running` で入れ、終わると `done` / `failed` | ベンダー・条件・モデル・プロンプトのひな形の版（`template_sha256`。Claude は隠した情報も含む。記録を始める前の行は NULL）・トークン（`reasoning_tokens` 含む）・費用・ターン・拒否・モデルが返した思考（`thinking`。本文を返さないモデルでは要約か空）・根拠（`rationale_json`）・`error` |
| `forecast_reads` | 1 回のツール呼び出し（`seq` は呼んだ順）。pit の MCP は呼ばれたときに、`WebSearch` / `WebFetch` は `finish` が実行ログから `kind = web` で入れる | `tool`・`kind`・`ref_id`（doc_id、`WebFetch` は URL など）・`sub_ref`（章・ページ・年）・`args_json`・`result_chars`・`is_error` |
| `forecast_scores` | 実行 × 項目 | 予想・実績（未発表は NULL）・外した理由・会社予想と前年同期の基準線・誤差率・売上高比の誤差・尺度化誤差の分母（`seasonal_scale`。出せない項目と、分母を足す前に採点した行は NULL） |

VPS の `data/forecast/targets/<id>/` の中身。材料は `pit_mcp.py` が締切で切って返すので、ファイルには置かない。

| パス | 中身 |
|---|---|
| `manifest.json` | 対象の期・締切（`as_of`）・会社名・連結か・発表の時刻（`announced_at`、未発表は `null`）・前の短信から締切までの業績予想の修正（`forecast_revision`） |
| `answer/actual.json` | 発表された実績（累計と単独）と、採点の基準線 2 つ（時点で切った会社予想から出す値、前年同期の単独）、尺度化誤差の分母（`baselines.seasonal_scale`）。未発表なら `null` |
| `runs/<run_id>.jsonl` | `finish` で送られた実行ログ（`claude -p` の stream-json の形） |

`build` を流し直しても `runs/` は消さない。`forecast_targets.pack_sha256` は `manifest.json` のうち発表で変わらない項目（`announced_at` 以外）のハッシュで、同じ対象を発表の前と後で作り直しても変わらない。

採点の基準線も `as_of` までに読めた書類だけで出す。時刻の読み方は本番の API・ツールの `as_of` と同じ（[API の応答と規約](../../docs/screen/api.md)「時点指定（`as_of`）の読み方」）。

- 累計（`xbrl_financials`）は `as_of` までに読めた書類（`app/point_in_time.py` の規則。日付だけの書類は 23:59:59 から）から取り、同じ期・同じ項目は版の並びで最後の書類の値にする（訂正短信を含む）。版の並びは読めた時刻 → 短信を有報系より後 → 訂正を元より後 → `doc_id` で、`filing_id` は使わない（`tests/analyzer/test_pit_orders.py` が全通りの並びで確かめる）。`as_of` より後の短信の前年同期欄は使わない
- 会社予想（`statements`）は `disclosed_date` + `disclosed_time` が `as_of` 以下の最後の予想
- `financial_statements`（XBRL 3 表）は期首からの累計だけを返し、`earnings_detail`（短信サマリー）は累計に加えて `3か月`（前四半期との差で出した過去期の四半期単独）を返す。採点の正解（`answer/actual.json`）も累計の差で単独を出す
- 株価は扱わない（決算後の株価の反応は別の仕組みで作る）

採点（`answer/actual.json` と `pit_run.py score` / `report`）:

- 会社予想の基準線は、引き算だけで決まる期にだけ出す。4Q は「通期予想 − 3Q 累計」、2Q は第 2 四半期累計の予想を出している会社だけ「上期予想 − 1Q 累計」。どちらも `as_of` 以前に出た最後の予想。1Q・3Q と上期予想の無い会社の 2Q は `values: null`（通期 ÷ 4 などの按分は開示に無い値なので作らない）。その期の基準線は前年同期だけ
- `manifest.json` の `forecast_revision` に、「`as_of` までに読めた前の四半期の短信の時刻 < 業績予想の修正（`statements` の `EarnForecastRevision`）≤ `as_of`」の修正があったかを残す。まとめの表は修正の有無で分けて出す。発表直前の修正は実質の着地見込みで、引き算の基準線の誤差がほぼ 0 になるため
- 単独の値を累計の差で出すとき、差が壊れる期は値を直さず `excluded` に理由を書いて外す。規則は `pit.broken_difference` と `pit.answer`。差を取る相手は直前の四半期の累計だけで、それが `as_of` までの書類に無い期は単独を出さない（2 四半期分の差を単独にしない）
  - 前の累計と今回で連結・非連結が違う → 全項目を外す（範囲の違う累計の差になる）
  - 前の累計の開示と今回の開示の間に株式分割・併合の権利落ち日（`daily_prices` の `ex_rt` が 1・2、または `adj_factor != 1.0`）がある → EPS を外す（前の EPS は分割前、今回の累計 EPS は遡及した分割後の株数）
  - `as_of` 時点でまだ読めない株式分割・併合の権利落ち日が発表日までの間に入った場合（1Q を含む） → EPS を外す（締切時点と発表時点で株数がそろわない）
  - 権利落ち日が無くても、期末の発行済株式数（`statements` の `ShOutFY`）が 1.25 倍以上違う → EPS を外す
  - 前年同期の基準線と尺度化誤差の分母に使う過去の期は、その期の開示のあと `as_of` までに権利落ち日があれば EPS を外す（過去の EPS は分割前の株数）。過去の期の単独は `pit.quarter` が 1 か所で出す
  - 遡及の組み替え（原価と販管費の区分変更など）は見分けていない。前の累計は組み替え前の書類の値のまま差を取る
- 尺度化誤差の分母（`baselines.seasonal_scale`、`pit.seasonal_scale`）は、その会社・その項目の四半期単独について、`as_of` までに読めた書類だけで出した前年同期との差 |X_t − X_{t−4}| の平均。対象の期より前の期から直近の最大 8 組を使い、4 組に満たない項目は `values` に入れず `excluded` に理由を残す（`pairs` は使った組数）。単独が出ない期（上の `excluded`）は組に使わない。按分などで値は作らない。尺度化誤差そのもの（|予想 − 実績| / 分母）は表に持たず `report` で割る
- `report` は同じ決算（`target_id`）を何度か回した実行を、誤差の絶対値の平均で 1 決算 1 観測にまとめる。件数は決算の数
- 誤差の中央値の表は、ベンダー・モデル・条件・事前修正の有無・版（`template_sha256` の先頭 7 文字、NULL は「記録前」）ごとに、誤差の絶対値の中央値で出し（平均は使わない）、同じ決算の集合での会社予想基準線・前年同期基準線の誤差中央値と、尺度化誤差の中央値も並べる。利益の項目は `(予想 − 実績) / |実績|` のほかに `(予想 − 実績) / 実績の売上高`（売上高利益率で何ポイント外したか）も出す。実績の利益がほぼ 0 の決算で誤差率が数千 % になっても比べられるようにするため
- 「基準線との対の比較」は、同じ区分 × 項目 × 基準線（会社予想・前年同期）で、同じ決算の LLM と基準線の尺度化誤差の差（LLM − 基準線。負なら LLM が良い）を並べ、決算数・会社数・勝ち負け引き分け・差の中央値・95% の幅を出す。分母の無い決算は外し、外した数を出す。「版どうしの比較」は同じベンダー・モデル・条件で 2 つの版の両方で回した決算だけを、新しい版 − 古い版（最初に回した時刻の順）で同じように比べる。共通の決算が無ければ表を出さない
- 95% の幅は会社をかたまりにしたブートストラップ（会社を復元抽出し、その会社の決算をすべて入れる。2000 回、乱数の種は固定）で、5 社未満なら出さない。幅が 0 をまたげば差があるとは言えない。対の比較は `forecast_db.paired` の 1 か所

切れない・入らないもの:

- 月次の値は訂正で上書きされた最新の値で、行（要素）も後から足したものを含む。公表の時刻で月は切れるが、値の版は切れない
- 公表日の分からない月は、その銘柄の公表日のある月の遅れ（月末から公表まで。年度末の月とそれ以外で別）の最大に 3 日足しただけ待って見せる（`assumed_months`、規則は [API の応答](../../docs/screen/api.md) の月次の時点指定）
- 過去の短信 PDF からは本表だけを読んでいるので、PDF しかない期の EPS は短信サマリー（`statements`）の値を使う
- コンセンサス、株価・出来高は予想モデルに渡していない。適時開示は `corpus_search` / `corpus_read` の `section=body` で、修正・M&A・資金調達・特別損益や営業外損益・事故・設備投資・自社株買い・配当など `corpus.db` に取り込んだ種類だけを読める（人事や自己株式の取得状況などは無い）。種類は KAB-899 で増やしたので、その前と後の予想の成績は材料が違い、単純に比べられない

## 結果

| 対象 | 実行日 | 結論 |
|---|---|---|
| 締切時刻で切った 4 決算（`pit_run.py batch`、Claude Sonnet 5.5、各 1 回） | 2026-12-07 | 2026-09-01 以降に発表の 2780 2Q・3093 2Q・6036 1Q・7564 2Q。売上の誤差の中央値 0.2%、営業利益 5.2%（売上高比 0.44pt）、純利益 9.7%。会社予想からの基準線（営業利益 19.0%）と前年同期（22.5%）より近い。6036 は 2026-10-29 の株式分割が材料に無く、EPS を分割前の株数で 81% 外した（のちに `share_actions` を追加）。費用は 4 件で $0.79 |
