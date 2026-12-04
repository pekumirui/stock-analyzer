---
name: tdnet-pdf-statements-only
description: 短信 PDF から読むのは本表（BS/PL/CF）とセグメントの表（2026-12-03 に追加）。サマリー・業績/配当予想修正の読み取りは 2026-11-29 に消した（KAB-644）
metadata:
  node_type: memory
  type: project
  originSessionId: 1c2274ea-50ae-5e07-a7f6-48c1dffaae16
  modified: 2026-12-02T22:48:31.959Z
---

短信 PDF（tdnet_pdf）の読み取りは本表（3表）だけ。目的は「決算速報に売上総利益」と「業績タブで3表の推移」（2026-10-29 ユーザーと確認）。

- サマリー・業績予想修正・配当予想修正の読み取りは 2026-10-29 に凍結し、2026-11-29 に消した（KAB-644）。予想・配当・EPS・進捗率は J-Quants の statements から出す
- サマリーの見出しは、本表の区切りと候補選びにだけ使う（見出しの判定は残した）。予想修正の PDF も取り込んで原文は見せるが、数値は読まない
- 本番の DB には以前の `pdf-sum` の facts とサマリー層の xbrl_financials が残っている。財務3表は `EXCLUDED_NS` で `pdf-sum` を除くので、この除外は消さない
- golden_check と expected.json も消した。本表の変更は、本番の共有フォルダ `data/tdnet_pdf_golden/html/`（407 回分）を実際の取込の流れに通し、本表の xbrl_financials と facts が前後で一致するかで確かめる
- 3表の出どころ: 本決算・2Q と 2024-03 までの 1Q・3Q は EDINET、2026-08-10 以降は TDnet ZIP、その間の 1Q・3Q（2024-06 末〜2026-07）は PDF
- KAB-258: 本表を EDINET と 380 回比べ、READER_VERSION=19 で読み取りの誤り 0

- 2026-12-03 にユーザーと決めて、セグメント情報の表も PDF から読む範囲に入れた（KAB-686 の事業別タブで、PDF しかない 1Q・3Q を埋めるため）。規則で読み、読めない残りだけ Haiku。どちらも「セグメントの合計 + 調整額 = 連結の値」が合ったものだけ入れる

**Why:** どの画面も PDF 由来のサマリーの値を読んでおらず、J-Quants と同じ数字だった。
**How to apply:** 短信 PDF の作業は本表とセグメントの表に限る。サマリー・予想の読み取りを戻す提案はしない。[[shrink-codebase-without-behavior-change]]
