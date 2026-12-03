---
name: verify-stock-analyzer
description: "Drive the stock-analyzer SPA (FastAPI + static/index.html + static/css/ + static/js/) the way a user does: launch uvicorn, open tabs, call the same /api/* the UI uses, capture evidence. Reach for this when proving 決算速報 / 銘柄 (概要 / 株価 / 業績詳細 / 事業別 / ニュース / 株主) / スクリーナー / 月次 / サプライ / ランキング (PTS) / 大量保有報告書 after a UI or API change."
---

# verify-stock-analyzer

Personal Japan-equity viewer. The Basic SPA is `/app` (`static/index.html` + `static/css/` + `static/js/`). `GET /` 301s to public `/monthly`. REST under `/api/*` is what the SPA fetches. Batch scripts ingest data. They are not the user UI.

Do not invent selectors or ports.

## Launch

Repo root, `.venv` already created (`.\setup.ps1` on Windows, `./setup.sh` on Linux/mac). A git worktree does not share `.venv` or `stock.db` with the main checkout: run `bash .cursor/install.sh` in it, or link the main checkout's `.venv` and build the DB with `./run.sh prod <codes>`. Prefer the already-running app on `:8000` when Cloud Agent `start` (or the user's `./run.sh serve`) has it up. Otherwise the helper starts uvicorn on `VERIFY_PORT` (default **8000**).

Prefer a helper that picks the right interpreter (`.venv\Scripts\python.exe` on Windows, `.venv/bin/python` on Linux/mac). Run launch as a **long-lived background command** when it starts a new process (it prints one JSON line when ready, then waits so the child is not reaped). If it **adopts** an existing `:8000`, it prints JSON and exits:

```powershell
# Windows
.\.venv\Scripts\python.exe .cursor\skills\verify-stock-analyzer\helpers\launch.py
```

```bash
# Linux / mac
.venv/bin/python .cursor/skills/verify-stock-analyzer/helpers/launch.py
```

Default URL: `http://127.0.0.1:8000`. Override with env `VERIFY_PORT`. Ready when stdout JSON appears and `GET /app` returns 200 whose HTML contains `<title>株式分析ツール</title>`. The header has no brand title and no `#home`: its children are `#menu-btn`, `#cur-tab`, `nav#app-nav`, `#sym-btn`, `#sym-pop` (6 tabs: 決算速報 / スクリーナー / 月次 / サプライ / ランキング / 大量保有報告書; 銘柄 is `#sym-btn` 銘柄検索, not a nav tab — KAB-365. PTS moved into ランキング in KAB-265, チャート into 銘柄 › 株価 in KAB-181). `GET /app` injects `#wiki-link` at the end of `#app-nav` (label `wiki`, new tab; public `/monthly` omits it). `meta[name=theme-color]` is `#ffffff` and the header has no top blue line (KAB-184); ≤720px `#menu-btn` is first then `#cur-tab`. There is no breadcrumb (`nav#crumbs` was removed in KAB-621). Native phone (`screen.width` ≤ 720) also shows `#view-mode-btn` 「PC版を表示」 at the page end. `GET /` は `/monthly` へ 301。 State is `.cursor/skills/verify-stock-analyzer/.run/state.json` (`pid`, `port`, `url`, `adopted`, `db`). Adopted servers have `"adopted": true`, `pid: null`, and `db: null` (their DB is unknown; a leftover server from another worktree can be on a different DB and older code). Do not kill them. Pick another `VERIFY_PORT` when you need your own code or DB. A started server inherits `DATABASE_URL`, and `db` records it (else the repo `stock.db`). Set `VERIFY_WAIT=0` only if you confirmed the child survives after launch.py exits.

Uses the repo's `stock.db` (read-only for UI proofs). Do not `.\run.ps1 reset` / `./run.sh reset`. Do not point `DATABASE_URL` at the user's DB from a second writer. If the port is taken by a non-SPA process, launch exits non-zero. Free the port or pick another `VERIFY_PORT`.

If `stock.db` is missing, launch still starts (empty UI). Doctor then fails until a DB exists: `./run.sh prod <codes>` (about 1 min for the 44 default codes in `.cursor/install.sh` `STOCK_CODES`; read-only slice of production incl. XBRL, briefings, holders, PTS, monthly and `material_*`; needs the read-only key, `deploy/README.md`「本番の読み取り」) or `./run.sh backfill 2` (all codes, ~40 min). To keep `stock.db`, slice into a side DB: `DATABASE_URL=sqlite:////abs/path/side.db .venv/bin/python -m tools.prodslice.load <codes>`.

Concrete values in this skill and `features/*.md` marked golden (counts, dates, prices, empty panes) were recorded on the retired golden DB (data up to 2026-10, removed in KAB-631; re-pinning is KAB-632). A production slice has newer data and fills panes golden left empty, so treat those values as the shape to expect, not as pass/fail numbers.

If launch prints `uvicorn exited 1`, read `.run/uvicorn.log`. `app.db.SchemaMismatch` (e.g. `xbrl_financials: value_kind, range_side, target_period, source_layer`, or `stocks: edinet_code` / `xbrl_contexts: member_labels_json` from the EDINET ingest #793/#804, or `xbrl_filings: documents_status` / `xbrl_std_items: unit` / `xbrl_element_mappings: part` from the 銘柄 tab and XBRL work after #881) means the DB is older than the code. `./run.sh migrate` (`jobs/migrate.py`) adds the columns; run it only on a DB this run owns (a copy), never on a shared or production DB. On start the app also `create_all`s missing tables (e.g. empty `pts_snapshots`, `large_holding_reports` / `large_holdings` from #815, `xbrl_documents` / `tdnet_pdf_documents` / `edinet_buybacks` / `edinet_tender_offers` after #881), so a DB missing only tables starts without SchemaMismatch.

Teardown: see Cleanup. Keep the server up for the whole drive.

## Doctor

Read-only. Run first whenever anything looks off.

```powershell
# Windows
.\.venv\Scripts\python.exe .cursor\skills\verify-stock-analyzer\helpers\doctor.py
```

```bash
# Linux / mac
.venv/bin/python .cursor/skills/verify-stock-analyzer/helpers/doctor.py
```

Exit 0 only when:

- `.run/state.json` pid is alive (a launched server, `adopted: false`; an adopted one skips the pid check and prints `pid_alive: null`) and `GET {url}/app` is 200 with `<title>株式分析ツール</title>`
- `GET /api/screener?stage=2&rs_min=70` returns JSON `{date, results}` and `results` is a non-empty list (this DB has been backfilled)
- `GET /api/stocks/search?q=トヨタ` returns at least one hit and no hit whose `code` starts with `0` (one `0`-prefix hit fails doctor)

Stdout is JSON. If screener is empty, the instance is up but the DB was not backfilled (with no `indicators` rows the API returns a bare `[]`, not `{date, results}`, and the スクリーナー tab throws a page error). Say so and stop.

## Drive

HTTP against the same routes the SPA uses, plus the browser when CDP is available.

**Route memory (#130):** `boot.js` starts `selectDate(todayISO()).then(calPrefetch)` and calls `restoreRoute()` in the same turn (it does not wait for the list). Today's earnings still load in the background when another tab is restored. Hash / `localStorage` `ui.route` forms are `earnings` | `screener` | `stock` | `monthly` | `supply` | `ranking` | `ranking/pts` | `holders` | `stock/{code}` | `stock/{code}/{summary|price|financials|segments|news|holders}` | `stock/{code}/news/{news_id}` (`^[a-z][0-9A-Za-z]{1,40}$`; `x{xbrl_filings.id}` or `p{disclosure_no}`) | `stock/{code}/decks/{deck_key}` (`^d[0-9a-f]{20}$`; deck detail opened from a ニュース row, ニュース tab stays `.on`) | `monthly/{code}` | `supply/{id}` (material or company id, `^[a-z][a-z0-9_]*$`) | `holders/{edinet}` (`E` + 5 digits). An unknown sub falls back to `summary`. Bare `stock/{code}/decks` and a deck key that fails `DECK_KEY_RE` rewrite to `stock/{code}/news` (there is no 説明資料 list). Old `chart/{code}` (hash or `ui.route`) is rewritten to `stock/{code}/price`, bare `chart` to `stock`. Old `pts` is rewritten to `ranking/pts`. Clear them when proving the cold default tab. Routing runs on boot and on `popstate` (`restoreRoute({pop:true})` always; screener skips the fetch on `pop` when `#sc-tbl` already has HTML); there is no `hashchange` handler, but a hash-only change in the same document also fires `popstate`, so assigning `location.hash` switches the tab, issuer, monthly code, supply id or holder and sends that screen's requests. Reload only when the proof needs a cold load. Routes carry no `?from=` query (KAB-621).

**SPA handles (do not use coordinates):**

| User control | Handle |
|---|---|
| 決算速報 tab | `nav button[data-tab="earnings"]` (fallback default when no `ui.route`/hash; `#tab-earnings` visible) |
| Header ≤720px | `#menu-btn` (三本線, left of `#cur-tab`) toggles `nav#app-nav.open`. The nav is `display:none` until then, then `display:flex` in-flow under the header (`position:static`; not a fixed drawer). Esc / `#menu-btn` / a tab pick / opening `#sym-btn` close it. There is no `#nav-backdrop` and no swipe-to-close. `#cur-tab` always shows the current tab name. While open, `#menu-btn` stays visible. Above 720px `#menu-btn` and `#cur-tab` are `display:none`, the nav is one row. Nav also has `#wiki-link` (not a tab) on `/app` |
| 月次 tab | `nav button[data-tab="monthly"]` |
| 銘柄 tab | Not in `#app-nav` (KAB-365). Opened from the header search `#sym-btn` (right end of the header, magnifier + 銘柄検索) → `#sym-pop` with `#sym-q` + `#sym-suggest`, or from issuer names on other tabs. No code → `#st-msg` 右上の「銘柄検索」から銘柄を選んでください。 `#st-head` (hidden until the overview loads): `#st-title`, `#st-quote`, folder tabs `#st-tabs.nav-tabs .ftab[data-sub="summary"|"price"|"financials"|"segments"|"news"|"holders"]` (概要 / 株価 / 業績詳細 / 事業別 / ニュース / 株主; selected `.on` is bordered, not filled) → `#st-sub-*`. `#st-msg` for 銘柄が見つかりません。 / 読み込めませんでした。 / ニュースがありません。 There is no `data-sub="decks"` tab. See `features/stock.md` |
| 銘柄 › 概要 | `#st-metrics` (PER（予想） / PBR（実績） / 配当利回り（予想） / ROE（実績） / 自己資本比率), `#st-fin-tabs .ftab[data-stfin="cum"|"q"|"prog"|"rev"]` → `#st-cum-tbl` / `#st-q-tbl` / `#st-prog-tbl` / `#st-rev-tbl` |
| 銘柄 › 業績詳細 | `#st-fs-tabs .ftab[data-fs="BS"|"PL"|"CF"]` (貸借対照表 / 損益計算書 / CF計算書) and `#st-fs-periods .ftab[data-periods="8"|"20"]` (8期 / 20期). PL also shows `#st-fs-pq` (累計 / 3か月単独; hidden on BS/CF). `#st-fs-chart` is the 推移図 (hidden when `periods` is empty; no open/close button, its own `[data-fsc]` buttons: PL `pq` 4半期 / 累計 and `pr` 金額 / 利益率, BS `br` 金額 / 構成比, CF none). All three statements are the 主要項目 table (`fs_summary`), not the full account list. Newest accounting-standard block is `#st-fs-tbl` (`table.sheet.fin.fs`); period headers carry `.qb.qb-std` `I` / `S` and `.qb.qb-irr` `変` (there is no `.fs-std`); older standards (API `earlier`) append into `#st-fs-earlier` as `p.sub.fs-earlier` + `table.sheet.fin.fs`. Empty golden `#st-fs-tbl` 「データなし」 (`empty.reason=no_material`); `#st-fs-earlier` empty (`earlier: []`); `#st-fs-chart` hidden |
| 銘柄 › 事業別 | Row 1 `#st-seg-kind .ftab[data-segkind="segments"|"regions"]` (セグメント / 地域). セグメント: `#st-seg-view .ftab[data-segview="annual"|"quarterly"]` (通期 / 四半期), `#st-seg-periods` (8期 / 20期), `#st-seg-donuts` (売上構成 / 利益構成), `#st-seg-item` (売上 / 利益) over `#st-seg-chart`, `#st-seg-tbl`; one `GET /api/stock/{code}/segments?view=…&periods=…` per pair. 地域: `#st-geo-pane` (`#st-geo-donut`, `#st-geo-chart`, `#st-geo-tbl`, `#st-geo-note`); one `GET /api/stock/{code}/regions?periods=…` per 期数. See `features/stock.md` `stock-segments` |
| 銘柄 › 株価 | `#tf` (日足/週足/月足/年足), `#mas`, `#chart-sub`, `#chart-fund`, `#chart-hl`, `#chart-band`, `#chart-log`, `#rel`, `#chart-msg`, `.chart-ohlc` (date + OHLC + change, above the plot), `#chart` (+ `.chart-legend` for MA/volume, `.chart-nav` below), `.evt-toggles`, `#perf-tbl`. No 表示 button; controls redraw without a request. See `features/chart.md` |
| 銘柄 › ニュース | `table#st-news` `tr.go[data-id]` → `#st-news-detail`: `#st-back` (← ニュース), `#st-zoom .ftab[data-zoom="fit"|"mid"|"actual"]`, `#st-news-head`, `#st-src`, `#st-doc` (one sandboxed iframe per document). A deck row (`tr.go[data-open="deck"]`) opens `#st-sub-decks` `#st-deck-detail` (`#st-deck-back` ← ニュース returns to the news list). ニュース stays `.on`. There is no `data-sub="decks"` tab and no `#st-deck-list` |
| スクリーナー tab | `nav button[data-tab="screener"]` |
| ランキング tab | `nav button[data-tab="ranking"]` (`#tab-ranking`). Inner `#rk-subs .ftab[data-rksub="perf"|"pts"]` → `#rk-sub-perf` / `#rk-sub-pts`. PTS is not a header tab |
| サプライ tab | `nav button[data-tab="supply"]` |
| 大量保有報告書 tab | `nav button[data-tab="holders"]` (after ランキング). Date `#hd-date` (Asia/Tokyo today). Search `#hd-sym` + `#hd-suggest`. Home `#hd-top` / `#hd-feed`. Detail `#hd-detail` `#holders/{edinet}`. See `features/holders.md` |
| wiki (`/app` only) | `#app-nav a#wiki-link` (injected by `app.assets.inject_wiki_nav`, label `wiki`, `target="_blank"` `rel="noopener noreferrer"`). Public `/monthly` omits the URL. Not a tab; do not click it to switch screens |
| PC版 (native phone) | `#view-mode` / `#view-mode-btn` at the page end (`static/js/view-mode.js`). Shown only when `screen.width` ≤ 720. Label `PC版を表示` / `スマホ版に戻す`. `localStorage` `ui.pcView`. Sets viewport to `width=1280` then reloads. Wide screens keep `#view-mode` hidden. `/app` and public `/monthly` |
| Earnings calendar | `#cal-btn` opens `#cal-pop`; `#cal-pop .row button.btn` ◀/▶ (`calMove(±1)`, siblings of `#cal-title`) change month and refetch `/api/earnings/calendar?month=YYYY-MM&today=YYYY-MM-DD` (`today` is `todayISO()`). A month already fetched is drawn from `calCells` first, then refetched; boot prefetches this month after the first list (`calPrefetch`). Day cells are `#cal .d` with `onclick="selectDate('YYYY-MM-DD')"`. A day with filings or a schedule shows `.cnt` (`cell.n` plus `件`). Future schedules add `.cnt.sched`. Today with names still scheduled adds `.cnt.pend` as `+N`. Esc / `#cal-backdrop` / a day click / a click outside `#cal-wrap` close the popover. |
| Earnings row | `#earn-tbl tr[data-no]` for a filing. `#earn-tbl tr[data-code]` for a scheduled issuer (time is `–`; metrics are `latest` when present, else `–`; 決算期 then reads `1Q実績` etc.). The first row of the day is auto-selected. One header row: 時刻 / 決算期 / 銘柄 / 売上 / 粗利 / 営利 / 経利 / 純利 / PTS (9 cells). Metric and PTS headers are `th.sort[data-sort]` (none → ▼ → ▲ → none; no refetch). The five metric cells follow `#earn-view` (amount with the rate under it in `.g`, or 進捗率 with the prior year's in `.prev`). `gross_profit` is not in `progress`, so 進捗率 `粗利` is `–`. Golden PTS cells are `–` |
| Earnings list view / Q filter | `#earn-view .ftab[data-view="cum"]` 累計 (default) / `[data-view="q"]` 3か月 / `[data-view="prog"]` 進捗率 (no refetch). Scope it with `#earn-view`: 銘柄 `#st-fs-pq` buttons are `.ftab[data-view="quarter"]` too. `#earn-qf input[value="1Q"…"4Q"]` checkboxes (FY / 5Q count as 4Q); kept across `selectDate` |
| Earnings search | `#earn-sym` (placeholder `銘柄名 or コード`), suggestions `#earn-suggest` from `/api/stocks/search`. A pick jumps the list to that issuer's latest filing day |
| Earnings sector chips | `#earn-groups .mchip[data-sector]` (すべて = `""`, then the top 5 `sector33` by issuer count, count in `.n`, then `.mchip.more[data-more="1"]` 「他 N業種」; open shows all plus `[data-more="0"]` 閉じる). Filters `#earn-tbl`; reset on every `selectDate` |
| Earnings 業績 / ニュース | `#earn-tabs .ftab[data-etab="fin"]` 業績 (default) / `[data-etab="news"]` ニュース. ニュース hides `#fin-box` and shows `#news-wrap` (`#en-news` / `#en-msg`). A `#en-news tr.go` opens `#en-detail` (`#en-back` ← ニュース, `#en-head`, `#en-doc` iframes or `#en-deck`; no zoom — scale follows `localStorage` `stock.zoom`). Golden empty is `#en-msg` 「ニュースがありません。」 with `#en-detail` hidden |
| 累計 / 3か月 / 進捗率 / 修正履歴 | `.ftab[data-fin="cum"]` (default on) / `[data-fin="q"]` / `[data-fin="prog"]` / `[data-fin="rev"]` → `#cum-wrap` / `#q-wrap` / `#prog-wrap` / `#rev-wrap`. Headers use the same shorts as the list (`売上` / `粗利` / `営利` / `経利` / `純利`; 進捗率 / 修正履歴 omit 粗利). Use `[data-fin]`: the PTS ranking, ランキング `#rk-subs` / `#rk-kind`, 銘柄 `[data-stfin]` / `[data-zoom]` buttons are filled `.fin-tabs` `.ftab` too. 銘柄 `[data-sub]` is `.ftab` inside `#st-tabs.nav-tabs` (folder, not filled) |
| Earnings embedded chart | `#e-chart` / `.a-chart` (same `/api/chart` as 銘柄 › 株価). The issuer name in `#e-chart-title` (`.clicky`) → `gotoChart` |
| Event overlays | `.evt-toggles` on earnings + 銘柄 › 株価 (`input[data-evt="earnings"]` 決算発表 and `input[data-evt="monthly"]` 月次発表). Golden 72030 `/api/chart` has `earnings_dates` and empty `monthly_publications` |
| Timeframe | `#tf` (`D` / `W` / `M` / `Y`) |
| MA list | `#mas` (default `50,150,200`; redraws on `change`. `#mas` is not in a form, so Enter does not fire `change`; blur or a dispatched `change` does) |
| 対TOPIX | `#rel` checkbox |
| `gotoChart(code)` | 決算速報 title, スクリーナー / PTS / ランキング / 大量保有報告書 name `.clicky`, サプライ `#supply-chart-link` 「株価を開く」 → 銘柄 › 株価, hash `#stock/{code}/price`. `stock-news-detail` and `stock-deck-detail` are dropped. |
| Screener stage | `#sc-stage` (default `2`) |
| Screener RS | `#sc-rs` (default `70`) |
| Screener 検索 | `#tab-screener button.btn` (label 検索) |
| Ranking controls | `#rk-subs .ftab[data-rksub]` (`perf` 決算後パフォーマンス default / `pts` PTS), then `#rk-kind .ftab[data-dir]` (`up` 上昇率 default / `down` 下落率), `#rk-month`, `#rk-info`, `#rk-share`, `#rk-tbl` (name `.clicky` → `gotoChart`) |
| PTS controls (ランキング › PTS) | `#rk-subs .ftab[data-rksub="pts"]`, then `#pts-date` (session day), `#pts-ranking .ftab[data-ranking]` (`night_up` 値上がり / `night_down` 値下がり / `night_volume` 出来高), `#pts-at` (取得時刻), `#pts-info`, `#pts-summary`, `#pts-tbl` (name `.clicky` → `gotoChart`) |
| Monthly list | `#monthly-groups`, `#monthly-list` (host), `#monthly-tbl` (SPA columns include 公表日; `/app` first paint is 新着 when any `is_new`, public `/monthly` is すべて and omits 市場/業種) |
| Monthly issuer search | `#monthly-sym` (placeholder `銘柄名 or コード`), suggestions `#monthly-suggest` from loaded monthly issuers (not `/api/stocks/search`). Enter or suggestion pick filters `#monthly-tbl`; company-name click opens Detail |
| Monthly detail | `#monthly-detail`, `#monthly-series`, `#monthly-chart` (`.monthly-legend` + a `.monthly-line-chart` DIV wrapping one SVG, `rect.monthly-hit[data-m]` → `.monthly-tip`), `#monthly-table-wrap`, `#monthly-back` |
| Monthly timeline | `#monthly-table-wrap table.monthly-tl` (the only Detail table on `/app` and public `/monthly`). Tree toggles are `td.tl-name.tl-tog`. Month cells are `td.num[data-m]` and open `#monthly-pop`. Paired amount/yoy rows show both in the cell (`.tl-sub`) |
| Supply map | `#supply-map` (Cytoscape; nodes are material ids, `.sel` / `.dim` / `.ret`; path edges get `.hl`). Country pane control is `.supply-tabs [data-tab="ctry"]` (created `hidden`; not a `.ctry` node class). Tap a box to pick; empty map or `#supply-reset` (全体表示) clears. `#supply-merge` (線をまとめる) re-lays out |
| Supply search | `#supply-q` + `datalist#supply-names`; commits on `change` (exact label → 4-digit code → material name part → company name part) |
| Supply panel | `#supply-panel`: material chips `.supply-chip[data-id]`, company chips `.supply-chip.co[data-co]`, `.supply-share` donut + rows, `.supply-group`, `#supply-countries`, `#supply-monthly` (`tr.supply-row[data-i]`, `#supply-chart`), company `#supply-chart-link` |

**SPA → API (prove the same payloads the UI renders):**

| UI action | Request |
|---|---|
| Open 決算速報 calendar | `GET /api/earnings/calendar?month=YYYY-MM&today=YYYY-MM-DD` |
| Click a day | `GET /api/earnings?date=YYYY-MM-DD&today=YYYY-MM-DD` |
| Select a filing row | `GET /api/earnings/detail/{code}?disclosure_no=...` (also carries `revisions` for 修正履歴) and `GET /api/chart/{code}` into `#e-chart` (same `chart-core.js` module; skipped when that code was loaded in the last 10 minutes) |
| Earnings search pick | `GET /api/stocks/search?q=...` while typing; a pick sends `GET /api/earnings/detail/{code}` (no `disclosure_no`), then `GET /api/earnings?date={disclosed_date}&today=...`, then the detail again with `disclosure_no` (+ `GET /api/chart/{code}`) |
| 決算速報 ニュース tab | `GET /api/stock/{code}/filings` and `GET /api/stock/{code}/decks` for the selected row's issuer; a deck row adds `GET /api/stock/{code}/decks/{key}` |
| Select a scheduled row | `GET /api/chart/{code}`. When `latest` is set, also `GET /api/earnings/detail/{code}?disclosure_no=` for that prior filing. With no prior filing the four fin tables read `まだ開示されていません` |
| Open 銘柄 tab | nothing until a code is picked |
| 銘柄 search typeahead | `GET /api/stocks/search?q=...` |
| 銘柄 pick / reload on `#stock/{code}` | `GET /api/stock/{code}/overview` (`{code, name, market, sector33, quote{date, close, change, change_pct, market_cap}, next_earnings{date, fq}|null, metrics{per, pbr, dividend_yield, roe, equity_ratio}}`; 404 `銘柄がありません。`), then the open sub tab's request. 概要: `GET /api/earnings/detail/{code}` (no `disclosure_no`). 業績詳細: `GET /api/stock/{code}/financials?statement=BS&periods=8&consolidated=auto` (each `statement` × `periods` pair once per code; the body is `{statement, cumulative, unit, consolidated, basis, accounting_standards, summary, periods, rows, earlier, empty, chart}`, periods carry `accounting_standard` / `irregular` / `mixed_quarter`; a DB with no material gives `periods: []` / `earlier: []` / `empty.reason=no_material` → 「データなし」) |
| 銘柄 › 株価 (first open per code, UI defaults) | `GET /api/chart/{code}` (daily columns, may include `earnings_dates`; skipped when the code was loaded in the last 10 minutes) and `GET /api/earnings-performance/{code}` in parallel. Controls send nothing, except the first `#rel` tick (`GET /api/topix`). Reopening the tab for the same code sends nothing unless the last chart call 404'd (`stockPriceCode` cleared; golden 31160) |
| 銘柄 › ニュース | `GET /api/stock/{code}/filings` and `GET /api/stock/{code}/decks` once per code (mixed by date). A 短信 row loads each iframe `GET /api/stock/filings/{id}/documents/{seq}` (HTML, CSP + ETag, 304 on `If-None-Match`) or `/api/stock/pdf/{disclosure_no}`. A 決算説明資料 row opens `#stock/{code}/decks/{key}` with ニュース still `.on`, then `GET /api/stock/{code}/decks/{key}` (no PDF endpoint). Missing key is 404 JSON `説明資料がありません。` (the screen writes 「説明資料が見つかりません。」) |
| 銘柄 › 株主 | `GET /api/stock/{code}/holders` |
| 大量保有報告書 search / pick | `GET /api/holders/search?q=` then `GET /api/holders/{edinet}`. Two or more characters (or `E`+digits / a 4–5 character code) also `GET /api/holders/activity?q=` with no `file_date`. One character keeps `file_date` and leaves `#hd-date` enabled |
| Open 大量保有報告書 (first time, or reload on `#holders`) | `GET /api/holders/activity?file_date=YYYY-MM-DD&limit=1000` (Asia/Tokyo today) |
| Screener 検索 (UI defaults) | `GET /api/screener?stage=2&rs_min=70` |
| Open ランキング (first time, or reload on `#ranking`) | `GET /api/ranking/earnings-perf`. Sub-tab 決算後パフォーマンス (`#rk-subs [data-rksub="perf"]`) is `.on` |
| Open PTS (ランキング › PTS, first time, or reload on `#ranking/pts` or old `#pts`) | `GET /api/pts?ranking=night_up`. `#rk-subs [data-rksub="pts"]` is `.on` |
| Ranking 上昇率 / 下落率 | no refetch; client filters the same payload |
| PTS ranking / session day / 取得時刻 | `GET /api/pts?ranking=...&date=YYYY-MM-DD` (+ `&at=YYYY-MM-DD HH:MM:SS` from `#pts-at`) |
| 月次 TOP list | `GET /api/v1/tables` |
| 月次 Detail years | `GET /api/v1/tables/{code}` (the first Detail of a page load also fetches `/static/monthly_row_order.json`) |
| 月次 Detail year table | `GET /api/v1/tables/{code}/{year}` (includes `tree` / `tree_metrics`) |
| 月次 month-cell popup | `GET /api/v1/tables/{code}/{year}` for each year ≥ 2024 not loaded yet |
| Open サプライ (first time per page) | `GET /api/supply/graph` + `GET /api/supply/companies` (+ cytoscape / elkjs from unpkg) |
| Pick a material | `GET /api/supply/monthly/{id}` (every pick) and `GET /api/supply/countries/{id}` (once per id per page). Picking a company calls nothing |

HTTP capture:

```powershell
# Windows
.\.venv\Scripts\python.exe .cursor\skills\verify-stock-analyzer\helpers\capture.py screener
```

```bash
# Linux / mac
.venv/bin/python .cursor/skills/verify-stock-analyzer/helpers/capture.py screener
```

Writes under `artifacts/<feature>/`. For a calendar day, pass `capture.py earnings --date YYYY-MM-DD`. Across a month boundary, or when the current month has no occupied days (golden November 2026 is empty; October is 08 / 13 / 14), pass `--month YYYY-MM` (machine local month, same as `renderCal`). For monthly Detail, pass `capture.py monthly --code CODE`. For サプライ, pass `capture.py supply --id MATERIAL_ID` (default `ethylene`). `capture.py chart --code CODE` captures the 銘柄 › 株価 payloads (`body.json` + `performance.json`). For PTS, pass `capture.py pts [--ranking night_up|night_down|night_volume] [--date YYYY-MM-DD]`; it exits 0 on an empty DB and prints `dates=` / `rows=`. For ランキング, pass `capture.py ranking [--month YYYY-MM]` (`GET /api/ranking/earnings-perf`, optional month; prints `month=` / `months=` / `rows=`). For 大量保有報告書, pass `capture.py holders` (`GET /api/holders/activity?file_date=` Asia/Tokyo today plus `GET /api/holders/search?q=ブラックロック`; exits 0 on an empty DB and prints `items=` / `search=`). For 銘柄, pass `capture.py stock --code CODE` (default `72030`); it writes `overview.json` (exits 1 on 404), `financials.json` (`GET /api/stock/{code}/financials?statement=BS&periods=8&consolidated=auto`; golden prints `financials=0 earlier=0`), `filings.json` (+ `document.html` of the first document), and `decks.json` (`GET /api/stock/{code}/decks`). It exits 0 with `filings=0` / `decks=0` / `financials=0` when that code has no 短信 documents / no saved briefing rows / no 財務3表 periods.

**Screenshots (Playwright).** `bash .cursor/install.sh` installs the Python `playwright` (`tools/requirements.txt`) and `libatomic1`, and downloads Chromium only when none is already on the machine (`/opt/pw-browsers`, `~/.cache/ms-playwright`). `helpers/shot.py` opens `{url}/app#<route>`, clicks the `--click` selectors in order, and saves `artifacts/<name>-pc.png` (1280×900) and `-sp.png` (390×844). It falls back to any cached Chromium when the package's own revision is missing; `PLAYWRIGHT_CHROMIUM` forces a path. It prints JSON `{url, shots, errors}` and exits 1 when the page threw.

```bash
.venv/bin/python .cursor/skills/verify-stock-analyzer/helpers/shot.py "#stock/68570/financials" --name fs-pl \
  --click '#st-fs-tabs [data-fs="PL"]' --target "#st-sub-financials"
```

Real data: `./run.sh prod 6857 7203` rebuilds `stock.db` from production rows for those codes (backend changes are exercised), and `./run.sh serve-prod` serves the branch's `static/` with `/api` relayed to production (all codes, frontend-only changes). Both need the read-only key (`deploy/README.md`「本番の読み取り」).

**Browser (user path).** When `browser-use` / CDP works: open `{url}/app` from state.json (`new_tab(url + "/app")`), `wait_for_load()`, click `nav button[data-tab="..."]`, then the feature file. Bare `{url}/` is public `/monthly` (301), not the Basic SPA. Do not `goto_url` for the first navigation. Screenshots via `capture_screenshot()` saved into `artifacts/<feature>/`. If Chrome remote debugging is denied, record that and finish the proof with the HTTP captures of the same routes.

`GET /app` rewrites `/static/...` URLs to `?v=<content hash>` and sends `ETag`. `/static/*` and `/app` get `Cache-Control: no-cache`. `boot.js` reloads on a bfcache restore. After 60 s hidden it refetches `/app` and reloads when the page `ETag` or a `?v=` asset hash in that HTML changed. Expect a reload when you edit `static/` while a tab is open.

Read `features/README.md` and the matching feature file before driving. Cover every entry point the file lists, or report the skipped one with the unmet precondition.

## Evidence

Directory: `.cursor/skills/verify-stock-analyzer/artifacts/<feature>/`. Cleanup must not delete this tree.

Proof standards:

- Exercise the real SPA routes (`/app` + `/api/*` the UI calls). Do not hit TestClient, `tests/test_smoke.py` fixtures, or invent test-only endpoints.
- Capture the **action** (request URL + status, or the click) and the **resulting state** (JSON body and/or screenshot), not only a final screen.
- Screener / search / earnings lists must show real names. API `code` is 5 characters and must not start with `0`. Table labels use the first 4 (`code.slice(0,4)`: 7203 / 262A), not the stored 5-digit string. Display names use `shortName`: 10 characters at `min-width: 721px`, 5 below.
- 株価 proof needs `t` length > 0 in `/api/chart/{code}`.
- Side effects: this UI is read-only. Do not write `stock.db`. If a run did write, say so.
- No mocks. J-Quants is not called by `serve`; empty tables mean the DB was never backfilled.

Minimum files per feature:

- `request.txt`: method, URL, status
- `body.json`: response (truncate lists to 20 rows if huge, keep `date` / counts)
- `ui.png`: only when the browser path ran. Document title is `株式分析ツール`. Header has no brand `h1` and no `#home`; ≤720px `#menu-btn` is on the left then `#cur-tab`

## Cleanup

```powershell
# Windows
.\.venv\Scripts\python.exe .cursor\skills\verify-stock-analyzer\helpers\cleanup.py
```

```bash
# Linux / mac
.venv/bin/python .cursor/skills/verify-stock-analyzer/helpers/cleanup.py
```

Kills **only** a pid this skill started (`adopted: false` in `.run/state.json`). Adopted `:8000` (Cloud Agent `start` / user's serve) is left running. Removes `.run/`. Does **not** remove `artifacts/`, `stock.db`, or `.venv`. Never `taskkill /IM python.exe` or blanket-kill all Python processes.

After cleanup, confirm `artifacts/` still has the files from this run.

## Helpers

All run from the repo root with the venv interpreter (`.venv\Scripts\python.exe` or `.venv/bin/python`). `launch.py` resolves that path itself when spawning uvicorn.

| Script | What |
|---|---|
| `helpers/launch.py` | Adopt or start uvicorn on `VERIFY_PORT` (default 8000), wait for `GET /app`, write `.run/state.json` |
| `helpers/doctor.py` | Read-only health JSON. Exit 1 if screener is empty or the SPA is not up |
| `helpers/capture.py <feature> [--date YYYY-MM-DD] [--month YYYY-MM] [--code CODE] [--id MATERIAL_ID] [--ranking RANKING]` | GET the SPA `/api/*` routes into `artifacts/<feature>/` (features: screener / search / earnings / chart / stock / pts / ranking / monthly / supply / holders). `stock` also writes `decks.json` and `financials.json` (prints `financials=` / `earlier=`) |
| `helpers/cleanup.py` | Stop a pid we started; leave adopted servers alone; keep artifacts |
