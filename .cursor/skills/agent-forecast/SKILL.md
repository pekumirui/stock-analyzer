---
name: agent-forecast
description: >
  stock-analyzer の決算予想の窓口。締切時刻までの開示だけで決算を予想させ、本番 VPS の台帳（forecasts.db）に貯め、採点・集計して答える。
  Use when the user or another AI invokes /agent-forecast, asks to 決算予想を回す・バックテストする・まだ出ていない決算を予想させる,
  予想の台帳・精度・費用を見る, Claude / Gemini / Grok など別のモデルでも同じ決算を予想させたい。
---

# agent-forecast

正本は `analyzer/agent_forecast/README.md`（「締切時刻で切る」）。仕組み・台帳の表・採点の決まりはそちら。ここは窓口の進め方だけ。

## 窓口の役割

人やほかの AI から依頼を受け、対象を決め、予想を回し、台帳を集計して答える。窓口は自分で予想せず、`pit_run.py` で別プロセスの予想モデル（`claude -p` や `agy -p`）を起動して予想させる。

- `pit_run.py` は窓口が自分で流す。予想を Task・Agent・サブエージェントで回さない。サブエージェントは窓口の道具（シェル・ファイル・kabukpi MCP）と文脈を引き継ぐので、締切より後の値や実績が漏れる
- 予想モデルに渡す道具は pit の MCP 1 つだけ。プロンプトは `start` が返したものをそのまま使い、書き換えない・実績や会話を足さない
- 台帳は `pit_run.py` と `ssh stock-vps-pit` を通してだけ書く。SQL で書き換えない
- 要るもの: `~/.ssh/config` の `Host stock-vps-pit`（pit 用の鍵）と、使うベンダーの CLI（Claude は `claude`、Gemini は `agy`）。無い環境（クラウドのエージェントなど）では回せないので、止まってそう言う

## 最初の行動

1. 依頼から、銘柄・期（`Q1`〜`Q3` / `FY`）・期末・締切・ベンダー（`claude` / `gemini`）/ モデル・回数を決める。足りないものだけ聞く
2. 対象が決まっていなければ候補を出す: `ssh stock-vps-pit list <この日より後に発表> [<コード,コード>] [<上限日時>]`。出る `as_of` は発表の 1 分前で、バックテストの締切の既定
3. モデルの知識の期限より後に発表された決算だけをバックテストに使う。期限が分からないモデルは、結果を答えるときにそう書く
4. 回す前に、件数 × 回数と目安の費用・利用枠（Claude Opus で 1 回 $0.3 前後、Sonnet で $0.1 前後、Gemini は `agy` の利用枠）を伝える。10 回を超えるときは OK をもらってから

## 回す（Claude / Gemini）

```bash
P="python analyzer/agent_forecast/pit_run.py"
$P run --code 7564 --period-type Q2 --period-end 2026-09-30 --as-of 2026-11-09T15:29 --vendor claude --model opus
$P run --code 7564 --period-type Q2 --period-end 2026-09-30 --as-of 2026-11-09T15:29 --vendor gemini --model gemini-4-carbon-high
$P batch --cutoff-after 2026-09-01 --until 2026-12-01 --codes 7564,2780 --vendor claude --model sonnet --repeat 2
```

1 回ごとに `<id> <run_id>: done|failed cost=… turns=…` が出る。`failed` は `error` 列を見て、理由を添えて答える。

## 回す（その他のベンダー）

README の「その他のベンダーで回すとき」の 3 段（`start` → 別プロセスで予想 → `finish`）。窓口が `start` と `finish` を流し、予想はそのベンダーの CLI を別プロセスで起動する。

- 予想プロセスに渡す MCP は `ssh -T -o BatchMode=yes stock-vps-pit mcp <run_id>` だけ。シェル・Web・ファイル・ほかの MCP は切る。切れないベンダーでは回さない
- 実行ログは `claude -p --output-format stream-json` と同じ形の JSONL にして `finish` に送る。`mcp__pit__` 以外のツールを呼んだ実行は `failed` になる
- `start` の `<vendor>` にベンダー名、`<model>` にモデル名を入れる（集計がベンダー・モデルごとに分かれる）

## 見る・答える

- まとめ: `ssh stock-vps-pit report`（ベンダー・モデル・条件・事前修正の有無ごとの誤差の中央値、同じ対象集合の会社予想・前年同期の基準線、トークンと費用、読んだ資料の種類）
- 発表後に正解を入れ直す: `ssh stock-vps-pit build <code> <期> <期末> <as_of>` のあと `ssh stock-vps-pit score`
- 個別の行: kabukpi MCP の `db_query` に `db: "forecasts"`（表は `forecast_targets` / `forecast_runs` / `forecast_reads` / `forecast_scores`）

```sql
SELECT t.code, t.period_type, t.period_end, r.vendor, r.model, s.metric, s.pred_value, s.actual_value, s.error_pct
FROM forecast_scores s JOIN forecast_runs r USING (run_id) JOIN forecast_targets t USING (target_id)
WHERE r.status = 'done' ORDER BY t.code, s.metric, r.vendor, r.model
```

答えるときは、件数（1 回だけか）、ベンダー・モデル、締切、外れた項目と理由（`excluded_reason`）、会社予想・前年同期の基準線との比較を添える。1 回ずつの差を精度の差と言い切らない。

## 旧方式: 条件 A〜F を Cursor の Grok で回す

材料をファイルで渡す旧方式（`run.py`・`targets/*.json`）は README の「旧方式: 条件 A〜F をファイルで渡す実験」。`claude -p` が無いとき Cursor の Task で Grok 4.6 を回す手順は次のとおり。台帳には入らない。

プロンプトを `$R/results/prompt.md` に出す（`run.py` も同じファイルを書く）:

```bash
cd analyzer/agent_forecast
python3 -c "from pathlib import Path; from common import load_target, render_prompt, root_of; t=load_target(Path('$T')); r=root_of(t,None); r.joinpath('results').mkdir(parents=True, exist_ok=True); r.joinpath('results/prompt.md').write_text(render_prompt(t))"
```

条件ごとに別の Task を 1 本。`subagent_type`: `generalPurpose`。`model`: `cursor-grok-4.6-high`。`run_in_background` は使わない。`environment`: `cloud` にしない。並列にしない。

準備（親。条件 `$C`）:

```bash
rm -rf /tmp/grok-forecast/$C
mkdir -p /tmp/grok-forecast
cp -a "$R/cond_$C" "/tmp/grok-forecast/$C"
mkdir -p /tmp/grok-forecast/mcp
test -d "$R/mcp/snapshot" && cp -a "$R/mcp/snapshot" /tmp/grok-forecast/mcp/snapshot
find "/tmp/grok-forecast/$C" -type f | sort
```

Glob は `/tmp` を辿れず `/workspace` を返すことがある。ファイル一覧を Task プロンプトに貼り、子に Glob させない。PDF が多い条件（B / D / E / F）は対象四半期の月次のファイル名も挙げる。

子に渡してよいのは `/tmp/grok-forecast/$C/**` と、C / F だけ `/tmp/grok-forecast/mcp/snapshot/*.json`（`monthly_list` / `monthly_get` の代わり）。`$R`・`/workspace`・`answer/`・他の条件・`results/`・実績の数字・親のメモリは渡さない。

Task の本文は `$R/results/prompt.md` の全文と、次の隔離文（条件名とファイル一覧を埋める）:

```
あなたは隔離された予想ランです。条件 $C。

読んでよいのは次だけ:
- /tmp/grok-forecast/$C/ 以下（一覧をプロンプトに貼ってある。Glob するな。/workspace のヒットは開くな）
- （C/F のみ）/tmp/grok-forecast/mcp/snapshot/index.json と <year>.json。これが monthly_list / monthly_get の代用。本番 MCP は呼ぶな

Bash / Web / 書き込み / 他条件 / /workspace / answer は使うな。今日より後の出来事は使うな。
最後に prompt 指定の JSON を 1 つだけ出す。
```

子の返答（```json ブロック）を `$R/results/grok/${C}${TAG}_out.txt` に、親が見た読み取りを `$R/results/grok/${C}${TAG}_meta.json`（`files_read` / `monthly_calls` / `denied_attempts`）に書く:

- `files_read` は cond の中の相対パス。C / F の snapshot の Read は入れず、`monthly_calls` に `{"tool":"monthly_get","code":"<code4>","year":2026}` の形で入れる（トークンが二重になる）
- `/workspace` を開こうとした・Glob がワークスペースを返した、は `denied_attempts` に一文で残す
- 子が `/workspace` や `$R` を読んだらその回は無効。フォルダを作り直して打ち直す

```bash
python3 pack_cursor_log.py --target $T --cond $C --tag "$TAG" --text-file $R/results/grok/${C}${TAG}_out.txt --meta-file $R/results/grok/${C}${TAG}_meta.json
```

あとは README の `slim_logs.py` / `score.py` を `--vendor grok` で流す。
