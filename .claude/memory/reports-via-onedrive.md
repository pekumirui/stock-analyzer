---
name: reports-via-onedrive
description: 画像入りの検証レポートはスマホで見るため PDF にして OneDrive に置く。/tmp には残さない
metadata:
  node_type: memory
  type: feedback
  originSessionId: 79b7e2d6-c687-53ad-8c15-92639de48e96
  modified: 2026-11-03T12:32:38.033Z
---

画像入りのレポート（deck_reader の検証レポートなど）は、PDF にして `rclone` の `onedrive:` リモートの `deck-reader/` に置く。ユーザーはスマホの OneDrive で開く。置いたら /tmp の作業ファイルは消す。

**Why:** ユーザーはスマホで確かめたい。このセッションからはファイルを送れず、2MB ほどの HTML は grok bot 経由でも見られなかった（2026-11-03）。ユーザーは画像も見て確かめたい。手で回したとき、片付けの後にレポートを作り忘れたことがある（2026-11-03、v3 の 30 ページ）。

**How to apply:** 読み取りは `run.py ... --publish onedrive:deck-reader/<フォルダ> --clean`（レポートと結果 JSON を上げてから手元を消す）。既にある結果は `report.py <結果 JSON> --pdf <PDF> -o <x.pdf> --publish onedrive:deck-reader/<フォルダ>`。共有リンクは作らない。結果を消す前に、上げたかを確かめる。
