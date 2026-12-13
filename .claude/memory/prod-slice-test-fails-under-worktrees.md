---
name: prod-slice-test-fails-under-worktrees
description: tests/ops/test_prod_slice.py の sandbox テストは .claude/worktrees/ の下で流すと main でも落ちる。変更のせいと疑わない
metadata:
  type: project
---

`tests/ops/test_prod_slice.py::test_sandboxed_script_reads_the_live_db_and_can_do_nothing_else` は、`.claude/worktrees/<名前>/` の下で流すと終了コード 226 で落ちる。変更の無い origin/main（f73f1cde）でも同じパスで落ち、`/tmp` に置いた worktree では通る（2026-12-13、KAB-825 で確かめた）。

**Why:** サンドボックスがこのパスで子プロセスを起こせない環境の問題で、コードの退行ではない。知らないと変更のせいだと思って調べ直す。

**How to apply:** Claude の worktree で `pytest tests/ops` を流すときは、この 1 件を `--deselect` するか、落ちても main と同じかを確かめて済ませる。この 1 件の当否を確かめたいときだけ `/tmp` に worktree を作って流す。
