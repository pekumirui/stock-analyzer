---
name: edinet-zips-mostly-onedrive
description: 有報・半期報の ZIP は VPS の data/edinet に 30 日分しか無く、過去分は OneDrive にだけある
metadata:
  node_type: memory
  type: project
  originSessionId: 38e23a16-a36c-540e-b778-c9da5c6a7ffb
  modified: 2026-11-26T16:20:35.857Z
---

VPS の `data/edinet` に残る ZIP は保存から 30 日以内のものだけ（KAB-439、`jobs/ops/backup_data.py` が OneDrive に移して消す）。過去分は `onedrive:stock-analyzer-backups/data/edinet` にあり、`edinet_archives.status='saved'` が目印。2026-11-26 時点でローカルの有報は 20 件ほど。

**Why:** 有報本文の検索 MCP の要件で「data/edinet にある ZIP をその場で読む」案を出したが、ローカルに無いと分かって取り下げた。

**How to apply:** 過去の有報・半期報を読む設計は、OneDrive から一度取り出して持つ前提にする。一括の取り出しは VPS でなく box で。
