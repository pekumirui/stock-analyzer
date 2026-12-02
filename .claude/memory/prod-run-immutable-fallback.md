---
name: prod-run-immutable-fallback
description: prod-run が unable to open database file で落ちるとき、immutable=1 で開けば読める
metadata:
  type: reference
---

prod-run の `DATABASE_URL`（`mode=ro`）は、本番に `stock.db-shm` が無い間は開けない。アプリが active でも、接続が 1 本も無い間は `-wal`・`-shm` が消えているので、昼間に何十分も続くことがある（2026-12-02）。

スクリプトの中で `sqlite:///file:{PROD_RO_DB}?mode=ro&immutable=1&uri=true` の engine を自分で作れば開ける。書き込み中のページは読めないことがあるので、新旧の比較は 2 本を同時に流し、違った銘柄だけ流し直して確かめる。[[shrink-codebase-without-behavior-change]]
