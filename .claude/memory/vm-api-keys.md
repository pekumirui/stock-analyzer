---
name: vm-api-keys
description: Azure VM で LLM などの API を手元で試すときの鍵の場所（~/.secrets.env）
metadata:
  type: reference
---

Azure VM の API の鍵は `~/.secrets.env` にある。Gemini は `GEMINI_API_KEY`（無料枠）と `GEMINI_API_KEY_PAID`（有料枠）。シェルには自動で入らないので、環境変数が空でも「鍵が無い」と決めずにここを見る。値は出力しない。

リポジトリの `.env` の `ANTHROPIC_API_KEY` は 2026-12-26 に 401 だった。手元で Claude を試すときは `claude -p`（契約枠）を使う。[[paper-agent-ssh]]
