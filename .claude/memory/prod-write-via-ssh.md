---
name: prod-write-via-ssh
description: 本番 VPS（2026-12-06 に新しい VM）へ、Claude が ssh stock-vps-new で直接ジョブを流せる。書き込みは毎回ユーザーの確認を取ってから
metadata:
  node_type: memory
  type: reference
  originSessionId: 708737f4-05e4-5aba-b60b-9f68c6ee014b
  modified: 2026-12-07T00:54:44.429Z
---

2026-12-07 にユーザーが、Claude から本番のジョブを直接流せるようにした（KAB-688 の取り込みで使った）。

- 書き込みのできる経路は `ssh stock-vps-new`（ユーザー stock、`/home/stock/stock-analyzer`）。読み取りだけなら従来どおり `stock-vps-ro`（prodslice・prod-run）と kabukpi MCP
- 本番の DB に書くジョブは、流す前に `--dry-run` などで件数を見せ、ユーザーの確認を取る。流した後は MCP の db_query で件数を確かめる
- 長いジョブは VPS で nohup して、`pgrep -f "python -u jobs/xbrl/<名前>[.]py"` のように自分のコマンド行に一致しない形で終わりを待つ（素直に書くと ssh の bash -c 自身に一致して終わらない）
- grok bot に頼む経路も残っている。同じ作業を両方に頼まない
