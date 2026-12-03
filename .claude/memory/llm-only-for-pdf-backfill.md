---
name: llm-only-for-pdf-backfill
description: Haiku などの LLM は PDF しかない過去の期を一度埋めるのに使う。毎回の取り込みには入れない（2026-12-03）
metadata:
  node_type: memory
  type: project
  originSessionId: 708737f4-05e4-5aba-b60b-9f68c6ee014b
  modified: 2026-12-03T12:34:56.155Z
---

毎日・毎回の取り込みは XBRL を規則で読むだけにする。LLM（Haiku）は、短信 PDF しかない 2024-06〜2026-07 の 1Q・3Q（KAB-688）のような、終わった期間を一度埋めるときだけ使う。2026-12-03 にユーザーと確認。

- 有報の「地域ごとの情報」で規則で読めない残り（全体の約 0.4%、年 20 通ほど）は「読めず」のまま。欲しい会社が出たら個別に規則を足す（KAB-697）
- LLM で読んだ値も、合計と連結の値が合ったものだけ入れる

**Why:** 量が少なく、毎回の取り込みに LLM を入れると費用・失敗・鍵の管理が増える。2026-08 以降は TDnet の XBRL があり、PDF しかない期間は増えない。
**How to apply:** 取り込みの失敗を LLM で拾う提案は、過去分の一度きりに限る。毎回の流れには規則の直しで対応する。[[tdnet-pdf-statements-only]]
