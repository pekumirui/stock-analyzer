---
name: shrink-codebase-without-behavior-change
description: 2026-11-29 からの方針。動作を変えずに消せるものは消す。消す前に道具で同じことを示す
metadata:
  node_type: memory
  type: feedback
  originSessionId: 1c2274ea-50ae-5e07-a7f6-48c1dffaae16
  modified: 2026-11-29T13:25:52.055Z
---

ユーザーは、動作を変えずにコードベースを極限まで減らすことを求めている（2026-11-29、「消せるなら消す」「徹底的に」）。目的はエージェントに読ませる量を減らすことと、保守のしやすさ。

**Why:** リポジトリの大半が、同梱データ・残ったコメント・直接走らせる仕組みなどの、動作に効かない量だった。

**How to apply:** 消すときは、前後で同じことを道具で示す（AST の一致、OpenAPI の一致、pytest が集めるテストの一覧の一致、パーサーの出力の一致など）。テストは公開の入口を通して呼ぶ形にする。用途が消えるもの（実験・検証の道具・凍結中の機能・R2 の残り）は消す前に聞く。[[no-comments-generate-docs]] [[tdnet-pdf-statements-only]]
