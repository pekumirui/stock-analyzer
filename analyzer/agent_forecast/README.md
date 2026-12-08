# agent_forecast

窓口は `/agent-forecast`（Cursor は `.cursor/skills/agent-forecast/SKILL.md`、Claude は `.claude/skills/agent-forecast`、Gemini / Antigravity は `.agents/skills/agent-forecast`）。旧方式で Grok を Cursor の Task で回す手順もそちら。

## 問い

決算予想をエージェントにさせるとき、締切時刻までに公表された開示（財務・セグメント・短信の文章・有報・説明資料・月次・株式分割）からどこまで正確に対象四半期単独の業績（売上高・粗利・販管費・営業利益・経常利益・純利益・EPS）を予想できるか。モデルや情報条件ごとの精度・消費トークン・費用を同じ台帳で比べる。株価や決算後のリターンはここでは扱わない。

## 締切時刻で切る（`pit.py` / `pit_mcp.py` / `pit_run.py`）

`(code, 対象の期, as_of)` を渡すと、`as_of` までに市場で読めた材料だけで別プロセスのモデルに予想させ、実行ごとに本番 VPS の台帳 `data/forecast/forecasts.db` に貯める。設定ファイルと IR Bank の手作業は要らない。知識カットオフより後の決算のバックテストにも、まだ発表されていない決算の事前予想にも使う。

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
ssh stock-vps-pit report                                # ベンダー・モデル・条件・事前修正の有無ごとの誤差の中央値と基準線、費用・トークン、よく読まれた材料
```

`run` は 1 回ごとに、VPS で `start`（対象を作り、`running` の実行を台帳に入れて `run_id` とプロンプトを返す）→ 手元で隔離した予想プロセスを起動（MCP は `ssh stock-vps-pit mcp <run_id>`）→ VPS で `finish <run_id>`（実行ログを送る。正解を作り直して採点する）と進む。途中で中断・例外が起きても `finish <run_id> interrupted`（または `runner_error`）を送って `running` を閉じ、手元には何も残さない。

プロンプトは `as_of`（日付と時刻）だけを埋め、`manifest.json` の `announced_at` は使わない。未発表の事前予想と発表後のバックテストで文面（`prompt_sha256`）が変わらず、締切より先の発表確定日も漏れない。

その他のベンダーで回すとき:

1. `ssh stock-vps-pit start <code> <期> <期末> <as_of> <vendor> <条件> [<model>]` で `run_id` とプロンプトを受け取る
2. 予想プロセスに渡す MCP は stdio の `ssh -T -o BatchMode=yes stock-vps-pit mcp <run_id>` 1 つだけ。kabukpi など他の MCP、シェル、Web、ファイルは渡さない。締切は `run_id` から VPS が決めるので、予想モデル側からは変えられない。`running` でない実行の MCP は開かない
3. 実行ログを `claude -p --output-format stream-json` と同じ形の JSONL にして `ssh stock-vps-pit finish <run_id> < log.jsonl` で送る。打ち切ったときは `finish <run_id> timeout`

`finish` は、実行ログで `mcp__pit__` 以外のツールを呼んだ実行を `failed` にする（理由は `error` 列）。`report` は `done` だけを誤差集計に数える。

### 予想モデルに渡すもの（`pit_mcp.py`）

予想プロセスは組み込みのツール（ファイル読み書き・シェル・Web など）を持たず、`pit_mcp.py` の MCP だけを使う。

- Claude（`claude -p`）: `--tools ""`、`--strict-mcp-config`、`--allowedTools mcp__pit__*`、`--setting-sources ""`
- Gemini（`agy -p`）: 一時作業フォルダに `tools: []` の専用エージェント（`--agent pit-only`）、グローバル MCP を無効化して `pit` の全ツールを `eager: true` で登録した `<work>/.agents/mcp_config.json`、`mcp_pit_*` 以外を拒否する `PreToolUse` フックと `--settings` の拒否ルールを置く。出力の `stream-json` は `pit_run.py` が台帳用の JSONL（`thinking_tokens` → `reasoning_tokens` を含む）に変換する

普段の本番の `kabukpi` MCP と同じツール名・引数・出力の文字で読むので、バックテストと本番の予想で道具がずれない。

- 出すツールは `pit_mcp.POLICIES` の表だけ: `corpus_search` / `corpus_read`（短信の添付資料・有報の章）、`briefing_search` / `briefing_toc` / `briefing_page`（説明資料）、`financial_statements` / `segments` / `earnings_detail` / `share_actions`（財務・セグメント・短信の決算表と会社予想・株式分割と株式数）、`monthly_list` / `monthly_get`、`fx_rate` / `fx_rates`。生の SQL（`db_query`・`db_lookup`）、ファイル（`fs_*`）、書き込み、株価や決算後リターンが入る `stock_overview` / `earnings_day` / `market_context` は出さない
- `share_actions` は株価・時価総額を一切含まず、`as_of` までに効いた株式分割・併合等の権利落ち（`daily_prices` の `ex_rt`・`adj_factor`）と、直近の短信の期末発行済株式数・自己株式数・期中平均株式数だけを返す
- 起動時の `--as-of`（VPS では `--run-id` の実行の締切）で締切を固定する。呼び出しごとに引数の `as_of` を締切で上書きし、為替の日付は締切の日までに詰める。モデルに見せるツールの説明と引数から `as_of` は外す
- 締切は本番のツール側の `as_of`（`app/point_in_time.py` の規則）で切る。締切より後の `doc_id` は、無い `doc_id` と同じエラーになる。まだ読めない `disclosure_no` は、無い番号と同じく締切までの最新の開示に落ちる
- 本番の `mcp/log_mcp.py` を同じプロセスで呼び、アプリの API は TestClient で読み取り専用の `stock.db` に向ける（ネットワークに出ない）
- 呼ばれたツールはすべて `forecasts.db` の `forecast_reads` に残る（ツール・引数・材料の種類・参照先・返した字数・エラー）。予想モデルの自己申告（`files_used`）ではない

### 台帳（`forecasts.db`、`forecast_db.py`）

`stock.db` とは別の SQLite（本番 VPS の `data/forecast/forecasts.db`）。LLM の予想は開示に無い値なので `stock.db` には入れない。`analyzer/` で SQLite を書き込みで開くのは `forecast_db.py` だけ。

| 表 | 1 行 | 主な列 |
|---|---|---|
| `forecast_targets` | 対象の期と締切（`target_id` は期の id と `as_of`） | `as_of`・`announced_at`・`has_pre_revision`・`pack_sha256` |
| `forecast_runs` | 1 回の実行。上書きしない。起動前に `running` で入れ、終わると `done` / `failed` | ベンダー・条件・モデル・トークン（`reasoning_tokens` 含む）・費用・ターン・拒否・思考の全文（`thinking`）・根拠（`rationale_json`）・`error` |
| `forecast_reads` | 1 回のツール呼び出し（`seq` は呼んだ順） | `tool`・`kind`・`ref_id`（doc_id など）・`sub_ref`（章・ページ・年）・`args_json`・`result_chars`・`is_error` |
| `forecast_scores` | 実行 × 項目 | 予想・実績（未発表は NULL）・外した理由・会社予想と前年同期の基準線・誤差率・売上高比の誤差 |

VPS の `data/forecast/targets/<id>/` の中身。材料は `pit_mcp.py` が締切で切って返すので、ファイルには置かない。

| パス | 中身 |
|---|---|
| `manifest.json` | 対象の期・締切（`as_of`）・会社名・連結か・発表の時刻（`announced_at`、未発表は `null`）・前の短信から締切までの業績予想の修正（`forecast_revision`） |
| `answer/actual.json` | 発表された実績（累計と単独）と、採点の基準線 2 つ（時点で切った会社予想から出す値、前年同期の単独）。未発表なら `null` |
| `runs/<run_id>.jsonl` | `finish` で送られた実行ログ（`claude -p` の stream-json の形） |

`build` を流し直しても `runs/` は消さない。`forecast_targets.pack_sha256` は `manifest.json` のうち発表で変わらない項目（`announced_at` 以外）のハッシュで、同じ対象を発表の前と後で作り直しても変わらない。

採点の基準線も `as_of` までに読めた書類だけで出す。時刻の読み方（日付だけ・00:00:00 はその日の 23:59:59 から読める）は `app/point_in_time.py` にあり、本番のツールの `as_of` と同じ。

- 累計（`xbrl_financials`）は `xbrl_filings.submitted_at` が `as_of` 以下の書類から取り、同じ期・同じ項目は最後の書類の値にする（訂正短信を含む）。`as_of` より後の短信の前年同期欄は使わない
- 会社予想（`statements`）は `disclosed_date` + `disclosed_time` が `as_of` 以下の最後の予想。時刻が無ければその日の 23:59:59
- `financial_statements`（XBRL 3 表）は期首からの累計だけを返し、`earnings_detail`（短信サマリー）は累計に加えて `3か月`（前四半期との差で出した過去期の四半期単独）を返す。採点の正解（`answer/actual.json`）も累計の差で単独を出す
- 株価は扱わない（決算後の株価の反応は別の仕組みで作る）

採点（`answer/actual.json` と `pit_run.py score` / `report`）:

- 会社予想の基準線は、引き算だけで決まる期にだけ出す。4Q は「通期予想 − 3Q 累計」、2Q は第 2 四半期累計の予想を出している会社だけ「上期予想 − 1Q 累計」。どちらも `as_of` 以前に出た最後の予想。1Q・3Q と上期予想の無い会社の 2Q は `values: null`（通期 ÷ 4 などの按分は開示に無い値なので作らない）。その期の基準線は前年同期だけ
- `manifest.json` の `forecast_revision` に、「前の四半期の短信の時刻 < 業績予想の修正（`statements` の `EarnForecastRevision`）≤ `as_of`」の修正があったかを残す。まとめの表は修正の有無で分けて出す。発表直前の修正は実質の着地見込みで、引き算の基準線の誤差がほぼ 0 になるため
- 単独の値を累計の差で出すとき、差が壊れる期は値を直さず `excluded` に理由を書いて外す。規則は `pit.broken_difference` と `pit.answer`
  - 前の累計と今回で連結・非連結が違う → 全項目を外す（範囲の違う累計の差になる）
  - 前の累計の開示と今回の開示の間に株式分割・併合の権利落ち日（`daily_prices` の `ex_rt` が 1・2、または `adj_factor != 1.0`）がある → EPS を外す（前の EPS は分割前、今回の累計 EPS は遡及した分割後の株数）
  - `as_of` 時点でまだ読めない株式分割・併合の権利落ち日が発表日までの間に入った場合（1Q を含む） → EPS を外す（締切時点と発表時点で株数がそろわない）
  - 権利落ち日が無くても、期末の発行済株式数（`statements` の `ShOutFY`）が 1.25 倍以上違う → EPS を外す
  - 前年同期の基準線は、前年同期の開示のあと `as_of` までに権利落ち日があれば EPS を外す（前年の EPS は分割前の株数）
  - 遡及の組み替え（原価と販管費の区分変更など）は見分けていない。前の累計は組み替え前の書類の値のまま差を取る
- 複数の対象をまとめる `report` の表は、ベンダー・モデル・条件・事前修正の有無ごとに誤差の絶対値の中央値で出し（平均は使わない）、同じ採点対象集合での会社予想基準線・前年同期基準線の誤差中央値も横に並べる。利益の項目は `(予想 − 実績) / |実績|` のほかに `(予想 − 実績) / 実績の売上高`（売上高利益率で何ポイント外したか）も出す。実績の利益がほぼ 0 の決算で誤差率が数千 % になっても比べられるようにするため

切れない・入らないもの:

- 月次の値は訂正で上書きされた最新の値で、行（要素）も後から足したものを含む。公表の時刻で月は切れるが、値の版は切れない
- 過去の短信 PDF からは本表だけを読んでいるので、PDF しかない期の EPS は短信サマリー（`statements`）の値を使う
- コンセンサス、株価・出来高、適時開示のうち短信・説明資料・月次以外（自己株買い・M&A など）は予想モデルに渡していない

## 旧方式: 条件 A〜F をファイルで渡す実験

月次（PDF そのもの / stock-analyzer の月次 API）や説明資料の有無だけを条件 A〜F で比較した初期の実験方式（`run.py`・`targets/*.json`）。台帳 `forecasts.db` には入らない。

### やり方と条件

- 銘柄 × 決算期を 1 つ選び、発表の前日を締切にする。締切までに公表された情報だけを渡して、対象四半期の単独の売上高・粗利・販管費・営業利益・経常利益・純利益（百万円）と EPS（円）を予想させる（経常利益以下はコメ兵 1Q の F_opus_all から。それ以前の回は 4 項目）
- 渡す情報の組み合わせ（条件 A〜F）ごとに、別プロセスの `claude -p` を 1 回ずつ起動する
- 実績の短信と比べた誤差、会社予想から逆算した値（4Q のみ）、トークン数・費用を表にする

| 条件 | 財務 JSON | 月次 PDF | 月次 API（MCP） | 説明資料 |
|---|---|---|---|---|
| A | ○ | | | |
| B | ○ | ○ | | |
| C | ○ | | ○ | |
| D | ○ | | | ○ |
| E | ○ | ○ | | ○ |
| F | ○ | | ○ | ○ |

- 財務 JSON: 短信 XBRL から作る。累計・四半期単独（累計の差）・セグメント・各四半期末の BS・会社予想。同じ期は新しい短信（翌年の前年同期比較）を採る
- 月次 PDF: 月次速報など（TDnet）
- 月次 API: 本番の `/api/v1/tables` を締切の月で切ったスナップショット。`monthly_mcp.py` が本番の月次 MCP と同じ `monthly_list` / `monthly_get` で返す
- 説明資料: 決算説明（会）資料・決算補足資料・中期経営計画など（TDnet）

### 隔離（旧方式）

- 予想プロセスが読めるのは `cond_<X>/` の中だけ。道具は Read / Glob / Grep（C・F は月次 MCP も）で、Bash・Web・書き込みは渡さない。Claude では `run.py` が `claude -p` の許可ルールで縛り、リポジトリの指示・メモリ・他の MCP も読ませない。許可外の操作は `permission_denials` に残る（採点表の「拒否」）
- 全許可モードは使わない。ログイン情報は複製しない（元の HOME のまま動かす）
- 正解（`answer/`）と月次スナップショット（`mcp/`）は `cond_<X>/` の外に置く。条件フォルダをシンボリックリンクで作らない（外を指す）
- 予想を回している間、親は `answer/` と実績の数字をプロンプトに載せない。読むのは採点のときだけ
- 本番の `monthly_*` MCP はつながない。締切後の月が混ざるためスナップショットだけ渡す
- この実験のために `app/` や `tests/monthly/test_monthly_ingest.py` に銘柄の分岐を足さない
- モデルの知識の期限が締切より後だと、学習データから漏れうる。結果を読むときに確認する

### 1. 設定ファイルを作る（`targets/<code4>_FY<YYYY>Q<n>.json`）

材料と結果はリポジトリの外（既定 `/workspace/forecast-exp/<id>/`、`<id>` は設定ファイル名）に置く。PDF はコミットしない。`fetch_docs.py` 以外は標準ライブラリだけ。説明資料は索引にあればそこから読み、無ければ IR Bank。

`targets/6036_FY2026Q4.json` を写して書き換える。開示の一覧は IR Bank MCP の `list_disclosures`（`edinet_code` は `get_organization` か EDINET コードリスト）で、締切までの分を拾う。IR Bank MCP は名前空間 `IRBANK Connect` で、呼ぶ前に `GetDynamicTools` が要る。`list_disclosures` に `document_type` を付けない（TDnet の開示は種別が NULL なので落ちる）。

| キー | 中身 |
|---|---|
| `name` / `code`（5 桁）/ `edinet_code` / `profile` | 会社名、コード、プロンプトに出す説明（例「証券コード 6036、非連結、6 月決算」） |
| `cutoff` / `announce` | 締切（発表の前日）と発表日 |
| `target` | `fiscal_year_end`（決算期末 `YYYY-MM`）と `quarter`（1〜4） |
| `tanshin` | 短信の `date` / `doc_id` / `stem`。stem は `FY<決算期末>_Q<1|2|3|FY>`。対象期の前の四半期まで、3 年分くらい |
| `monthly` / `briefing` | 渡す PDF の `date` / `doc_id`（TDnet）/ `title`。英語版は入れない。訂正は入れる |
| `monthly_api_range` | 月次 API を渡す範囲 `["YYYY-MM", "YYYY-MM"]`。終わりは締切までに公表された月。月次が無い銘柄は消す（C・F は作られない） |
| `cost_reclass` | 原価と販管費の区分変更があれば、境目の短信の日付 `from` とプロンプトに足す `note`。無ければ消す |
| `segment_labels` | XBRL のセグメント名（英語）→ 日本語。省略すると英語のまま |
| `readme` | 条件フォルダの README に書く各資料の説明 |

### 2. 材料をそろえる

```bash
T=targets/6036_FY2026Q4.json; R=/workspace/forecast-exp/6036_FY2026Q4; cd analyzer/agent_forecast
```

1. 短信 XBRL: エージェントが IR Bank MCP の `get_disclosure(doc_id, include=["xbrl_facts"])` を短信ごとに呼び、応答をそのまま `$R/raw/xbrl/<stem>.json` に置く（MCP なのでスクリプトにできない）
2. 実績: 発表日の短信 zip（`data/xbrl/<code4>/`。MCP `fs_*` の `root=data`、または box の `/mnt/vps/data`）を `$R/answer/` に置く。条件フォルダからは読めない
3. 残りはスクリプト

```bash
python3 fetch_docs.py --target $T              # 月次は IR Bank。説明資料は索引（無ければ IR Bank）
python3 build_financials.py --target $T        # raw/financials.json。組替があれば「注意」が出る → cost_reclass を書く
python3 build_monthly_snapshot.py --target $T  # 本番の月次 API を切る（月次がある銘柄だけ）
python3 build_conditions.py --target $T        # cond_A〜F と mcp/
```

プロンプトは `prompt.md` から `common.render_prompt` が作る。条件ごとに文面を手で変えない。

### 3. 回して採点する

実行ログと結果はベンダーごとに `$R/results/<vendor>/` に分ける。`run.py` は Claude（`claude -p`）用。他のベンダーのエージェントで回すときは、同じ条件フォルダ・同じプロンプト（`$R/results/prompt.md`）・同じ隔離（作業フォルダの外を読めない、シェルと Web なし）で起動し、ログを `$R/results/<vendor>/` に置く。

Cursor の Grok は `claude -p` が無いので、条件フォルダを `/tmp` にコピーして Task サブエージェント（`cursor-grok-4.6-high`）を 1 条件ずつ起動する。C・F の月次 MCP はスナップショット JSON の Read で代用する。返ってきた予想は `pack_cursor_log.py` で score.py が読める JSONL にする（トークンは読んだファイルの文字数からの推定）。

使ったモデルは、ログの init と `modelUsage` から `score.py` が取って表に出す。

```bash
python3 run.py --target $T A                  # まず 1 条件で確かめる。費用は claude.ai の利用枠から。ログは $R/results/claude/
python3 run.py --target $T B C D E F
python3 run.py --target $T --tag _2 E F       # 同じ条件をもう一度（ぶれを見る）
python3 slim_logs.py --target $T --vendor claude   # 軽量版の実行ログ → $R/results/claude/<id>_logs/
python3 score.py --target $T --vendor claude --markdown $R/results/claude/<id>.md   # 画面にはモデル名も出る。結果を OneDrive に送る
# Cursor Grok 4.6: 条件フォルダを隔離して Task で回し、返ってきた予想を JSONL にする
python3 pack_cursor_log.py --target $T --cond A --text-file out.txt --meta-file meta.json
python3 slim_logs.py --target $T --vendor grok
python3 score.py --target $T --vendor grok --markdown $R/results/grok/<id>.md
```

`score.py` は採点のあと、`$R/results/` と `$R/raw/financials.json`（材料のうち作り直しに MCP が要るのはこれだけ）を下の OneDrive に送る。送れなければ失敗で止まる。リポジトリにコミットするのは、新しい `targets/<id>.json` と下の表の 1 行だけ。

## 結果

結果の一式は `onedrive:agent-bench/<code4>-<name>/agent_forecast/<id>/`。

| 対象 | 実行日 | 結論 |
|---|---|---|
| ＫｅｅＰｅｒ技研 2026/6 期 4Q（Claude） | 2026-10-07 | 売上は月次で決まり（誤差 −20%→−5%）、営業利益は月次＋説明資料で −52%→−11〜13%。月次は API の方が PDF より少ないトークン（E・F 3 回平均で −23%）で同じ精度、結果も安定。E・F 以外は 1 回 |
| ＫｅｅＰｅｒ技研 2026/6 期 4Q（Grok 4.6） | 2026-10-07 | 売上は月次で決まり（A −21%→B/C/E/F −5%）。営業利益は月次で −47%→−19〜25% まで改善し、説明資料の上乗せは小さい（E/F −18〜19%）。月次 API は PDF より推定トークンが少ない。各条件 1 回 |
| コメ兵ホールディングス 2027/3 期 1Q（Claude） | 2026-10-07 | 売上は月次で決まり 8 回とも誤差 ±0.6% 以内。営業利益は Sonnet（E +1.9/−0.9、F −5.2/−0.5）が Opus（E −6.6/+0.5、F −12.3/−6.6）より近い。Opus は説明資料の販管費計画で 1Q の販管費を多めに置いた。費用は Sonnet が 1/3〜1/5。E・F を Opus / Sonnet で 2 回ずつ |
| 締切時刻で切った 4 決算（`pit_run.py batch`、Claude Sonnet 5.5、各 1 回） | 2026-12-07 | 2026-09-01 以降に発表の 2780 2Q・3093 2Q・6036 1Q・7564 2Q。売上の誤差の中央値 0.2%、営業利益 5.2%（売上高比 0.44pt）、純利益 9.7%。会社予想からの基準線（営業利益 19.0%）と前年同期（22.5%）より近い。6036 は 2026-10-29 の株式分割が材料に無く、EPS を分割前の株数で 81% 外した（のちに `share_actions` を追加）。費用は 4 件で $0.79 |
