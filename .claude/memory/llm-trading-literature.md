---
name: llm-trading-literature
description: LLM で開示を読ませて超過リターンと答え合わせする検証の、論文調査の結論と検証設計の約束
metadata:
  node_type: memory
  type: project
  originSessionId: 879af8a9-584f-5ed6-93e9-dd934f445b6b
  modified: 2026-12-02T07:41:46.024Z
---

2026-12-02 に LLM 売買の論文調査をした。レポートは Claude Doc「LLM を使った株式売買の学術研究レビュー」https://claude.ai/artifact/DWADJR6ujVisy5oxRBX3W3

要点: 開示を読ませて 5〜20 日の超過リターンを見た査読研究は見つからなかった（空白）。好成績の多くはモデルの記憶（カットオフ前）と試行の多さで説明できる。社名を伏せても記憶は消えない（Lopez-Lira, Tang & Zhu 2025）。Kim, Muhn & Nikolaev（財務諸表分析）は 2025-02 に取り下げ済みなので引用しない。

LLM でない機械売買（ルール・ML）は別の Claude Doc「機械売買（ルール・機械学習）の学術研究レビュー」https://claude.ai/artifact/Sfqat2HDcH271kvW8gcFfN 。開示後 5〜20 日は決算後ドリフト（PEAD）の領域で、日本でも 2002〜2020 年に弱まりつつ残る（Jinushi 2023）。XBRL の数値で PEAD のベースラインを先に作り、LLM はその上乗せだけを測る、が両レポートの結論。

**Why:** analyzer/agent_forecast を超過リターンの検証に広げる前提になる。

**How to apply:** その検証を設計するときは、カットオフ後の開示だけで本番集計・TDnet の開示時刻でつなぐ（15:00 以降は翌日寄り）・主仮説 1 つを事前にコミット・試行を台帳に数えて DSR・XBRL の数値サプライズをベースラインにする。
