# stock-analyzer verification map

Read this index, then the matching feature file, before driving the app.

## Baseline preconditions

- Launch with `helpers/launch.py` at `http://127.0.0.1:8000` (or `VERIFY_PORT`). SPA entry is `GET /app` (`GET /` → public `/monthly`). Reuses an already-running SPA on that port (`adopted: true`).
- `stock.db` is the backfilled SQLite next to the repo (not a CI temp DB, not demo `0`-prefix codes).
- Run `helpers/doctor.py` and require `ok: true`, non-empty screener, and a トヨタ search hit.
- Drive the instance recorded in `.run/state.json` (adopted or launched).
- 月次 Detail needs a non-empty `GET /api/v1/tables`. Cloud Agent builds copy production `monthly_*` when `VPS_SSH_KEY` is set; empty monthly is `verified-unreachable` (see `features/monthly.md`).
- サプライ monthly / countries need `material_monthly` / `material_trade_country`. A production slice (`./run.sh prod`, the `.cursor/install.sh` default) has them; a backfilled or box DB copy usually does not. Empty is `verified-unreachable` only after trying a slice side DB (see `features/supply.md`).
- PTS rows need `pts_snapshots` (prod cron `jobs/market/pts_snapshot.py`). A production slice has them for its codes; a backfilled DB or DB copy may not; empty is 「PTS のデータがまだありません」 (see `features/pts.md`).
- 大量保有報告書 rows need `large_holding_reports` (`parsed` and `is_latest`). A production slice has the rows for its codes; empty is 「この日の大量保有報告書はありません。」 and `capture.py holders` prints `items=0 search=0` (see `features/holders.md`).
- 銘柄 needs `xbrl_filings` + `xbrl_documents` (TDnet XBRL from `jobs/xbrl/xbrl_parse.py`) or `tdnet_pdf_documents`. A plain DB copy may have none; on a copy you own, `jobs/xbrl/xbrl_parse.py parse --from D --to D --dest <xbrl dir>` fills one day (see `features/stock.md`).
- 銘柄の決算説明資料はニュースの行から開く（説明資料タブは無い）。本番の切り出しには、その銘柄の `briefing_documents` が入る。無い DB では行は出ず、`capture.py stock` は `decks=0`、中身と為替の折れ線は `verified-unreachable`（see `features/stock.md`）。
- 修正履歴 with `?rev_source=xbrl` needs `xbrl_financials` rows from TDnet filings (`source='tdnet'`; EDINET rows are not read); the default `jquants` source reads `statements` only.

## Driving conventions

- Boot restores the last tab (and the 銘柄 code + sub tab / news id / deck key, monthly code, supply id) from `location.hash` or `localStorage` key `ui.route` via `restoreRoute()` (`static/js/tabs.js`, called from `boot.js`). For a cold 決算速報 start, clear hash + `ui.route` then reload, or open a fresh profile. Bare `#stock/{code}/decks` restores ニュース.
- Prefer `nav button[data-tab]`, `#id`, and `data-fin` / `data-no` over pixel clicks. `#wiki-link` is an external tab, not a screen. `#view-mode-btn` is phone-only chrome (`screen.width` ≤ 720).
- Treat every command as literal.
- HTTP proofs use `helpers/capture.py <feature>` against the same `/api/*` the SPA calls (including `capture.py ranking` and `capture.py holders`).
- Browser proofs use `browser-use`: open `{url}/app` then click the tab handle. At ≤720px the tabs are in `#app-nav` until `#menu-btn` adds `.open` (in-flow under the header, not a fixed drawer); open it first (or call `selectTab`).
- Cleanup removes `.run/` only. Leave `artifacts/`.

## Proof and skip reporting

- Capture the user action and the resulting state, not only the final screen.
- UI proof includes a screenshot of the header (document title is `株式分析ツール`; no brand `h1`, no `#home`; ≤720px `#menu-btn` then `#cur-tab`).
- HTTP proof includes `request.txt` and `body.json`.
- Record the feature ID and entry point with every artifact.
- Report an unreachable path with the attempted command and the unmet precondition.
- Do not report a skipped entry point as verified through a different path.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with verify-stock-analyzer` starts with `Preconditions:` and uses labeled bullets that pair each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

## Features

- [決算速報](./earnings.md) calendar day list (累計 / 3か月 / 進捗率 view, 1Q–4Q filter; list metrics 売上 / 粗利 / 営利 / 経利 / 純利 + PTS, sortable), issuer search + sector chips (top 5 + 他N業種), row detail, `#earn-tabs` 業績 / ニュース (`#en-news` → `#en-detail`), 累計 / 3か月 / 進捗率 / 修正履歴 tabs.
- [銘柄](./stock.md) issuer search, common header (price, 時価総額, 次回決算), five folder tabs 概要 (指標 + 累計 / 3か月 / 進捗率 / 修正履歴) / 株価 / 業績詳細 (貸借対照表 / 損益計算書 / CF計算書 × 8期 / 20期; BS is 主要項目 with API `summary`, no 全科目 toggle; PL `#st-fs-pq` 累計 / 3か月単独; `#st-fs-chart` 推移図, hidden on golden empty; newest accounting-standard table `#st-fs-tbl`, older standards in `#st-fs-earlier`) / ニュース (決算短信の原文 in sandboxed iframes, 幅に合わせる / 中 / 原寸 zoom; 決算説明資料の行から中身) / 株主 (大量保有 + 自己株), `#stock/{code}/{sub}` and `#stock/{code}/decks/{key}` routes.
- [大量保有報告書](./holders.md) date list (`file_date`, default Asia/Tokyo today), search by issuer / holder without the date, holder page with holdings / history / estimates, `#holders/{edinet}`.
- [銘柄 › 株価](./chart.md) daily/weekly/monthly/yearly candles with volume overlay on one 440px pane, optional 営業利益 pane (+120px), 対TOPIX on the same pane, 決算発表後リターン, event overlays 決算発表 / 月次発表 (was the チャート tab until KAB-181; `gotoChart` lands here).
- [スクリーナー](./screener.md) Stage + RS filter table (UI defaults Stage 2, RS≥70).
- [PTS](./pts.md) night PTS ranking inside ランキング (値上がり / 値下がり / 出来高) per session and fetch time, with the next-day open gap and 追随率. Header has no PTS tab; old `#pts` opens ランキング › PTS.
- [ランキング](./ranking.md) inner tabs 決算後パフォーマンス / PTS. 決算後パフォーマンス is 上昇率 / 下落率 per 決算月, with `(対TOPIX)` in the 騰落率 column name.
- [月次](./monthly.md) issuer list + industry chips + TOP search via `/api/v1/tables` (SPA columns include 公表日; `/app` first paint is 新着 when any `is_new`, public `/monthly` is すべて), Detail with series select, one multi-year line chart (legend + month tooltip), one 横持ち `table.monthly-tl` (metric ▸ section tree, paired cells show 金額 with (前年比) under it, month-cell popup).
- [サプライ](./supply.md) material graph (原料 → 中間財 → 最終製品, plus リサイクル資源 and 回収 marks), material panel tabs (概要 / 企業 / 輸入元 / 推移) or company panel, capacity share donuts, import-country donut, monthly volume chart, phone bottom sheet, `#supply/{id}` route.
