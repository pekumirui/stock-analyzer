---
name: agent-forecast
description: >
  stock-analyzer の決算予想エージェント実験（analyzer/agent_forecast）を回す。銘柄×決算期の設定、材料、条件 A〜F の隔離ラン、採点まで。
  Use when the user invokes /agent-forecast, or asks to run analyzer/agent_forecast, claude -p や Cursor Grok 4.6 の決算予想、
  月次 PDF vs 月次 API の精度とトークン比較。
disable-model-invocation: true
---

# agent-forecast

正本は `analyzer/agent_forecast/README.md`。設定ファイル・材料・隔離・`run.py` での Claude の回し方・採点・コミットするものはそちら。ここに無い約束は作らない。このファイルは、`claude -p` が無いとき Cursor の Task で Grok 4.6 を回す手順だけ。

## 最初の行動

1. README を読む
2. ユーザー入力から銘柄・決算期・ベンダーを決める（例: `/agent-forecast 6036 FY2026Q4 grok`）。足りないものだけ聞く。設定ファイルがあれば材料から、材料があれば回すところから
3. 条件の指定が無ければ、まず A を 1 回回してから B〜F

## Grok 4.6（Cursor Task）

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
