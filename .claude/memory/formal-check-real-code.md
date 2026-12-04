---
name: formal-check-real-code
description: 並びを受け取る純粋な関数の網羅検査は TLA+ の写しでなく、本物のコードを Python で全通り試す。TLA+ は並行・途中の失敗と /statechart 用
metadata:
  node_type: memory
  type: project
  originSessionId: c4a63ccc-6700-5cba-918a-2b14d533ca2b
  modified: 2026-11-25T09:59:38.324Z
---

予想の上書き（forecast_points）や実績の版選びのような「開示の並びを受け取って値を返す関数」の網羅検査は、本物のコードに並びを全部流す Python のテスト（tests/、CI）にする。TLA+ でコードを手で写した模型（CodeStep）は作らない。KAB-574 で TLA+ から移す（2026-11-25 起票）。

**Why:** 手で写した模型はコードが変わると古いまま緑になり、CI でも壊れたことに気付けない。KAB-559 は issue のタイトルが「TLA+ で」だったので本物のコードを試す check.py を消して TLA+ に作り直したが、道具を比べた記録は無かった。ユーザーは結果がピンとこず、正解のルール（SpecState）を AI が書いたことにも気付いていなかった。pstack の作者も「どの入力でも正しいか」は本物のコードを試せと書いている。

**How to apply:** TLA+ は、ジョブの途中の失敗・再実行・並行のように順番が悪いと壊れるもの（tdnet_pdf_retire など）と /statechart の図に使う。正解のルールは人が読める形で書き、合意を取ってから検査に使う。反例は業務の言葉の時系列・狂う画面の値・本物のコードでの再現・本番の件数で報告する。[[fix-by-allowlist-not-rule]]
