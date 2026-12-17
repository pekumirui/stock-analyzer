---
name: verify-stock-analyzer
description: "Drive the stock-analyzer SPA (FastAPI + static/index.html + static/css/ + static/js/) the way a user does: launch uvicorn, open tabs, call the same /api/* the UI uses, capture evidence. Reach for this when proving 市況 / 決算速報 / 銘柄 (概要 / 株価 / 業績詳細 / 事業別 / ニュース / 株主 / モデル) / スクリーナー / 月次 / サプライ / 統計 / ランキング (PTS) / 大量保有報告書 after a UI or API change."
---

# verify-stock-analyzer

The SPA is `/app`. It fetches `/api/*`, and you prove a change through the same routes. `docs/SCREENS.md` lists the tabs and their JS. `docs/screen/gen/<tab>.md` lists each screen's hash, the APIs its JS calls, and their params. `docs/screen/<tab>.md` is the hand-written spec. Read selectors and routes there or in `static/`. Do not invent selectors or ports.

Commands below are for Linux. On Windows use `.venv\Scripts\python.exe` and backslash paths.

## Launch

A worktree has no `.venv` or `stock.db` of its own. Run `bash .cursor/install.sh` in it. It builds `stock.db` as a read-only production slice of 44 codes. Reuse the app on `:8000` when it is already up.

```bash
.venv/bin/python .cursor/skills/verify-stock-analyzer/helpers/launch.py
```

When launch starts a new server, run it as a long-lived background command. It prints one JSON line when ready and keeps the child alive. When it adopts a running server, it prints the JSON and exits. State goes to `.cursor/skills/verify-stock-analyzer/.run/state.json`. Keep the server up for the whole drive.

An adopted server may run another worktree's code and DB. Do not kill it, and do not stop `:8000`. Set `VERIFY_PORT` (and `DATABASE_URL`) when you need your own code or DB.

The 決算説明資料 contents list, page text and search read `corpus/briefings.db` under the shared data root, not `stock.db`. A worktree has none, so every deck shows 「目次・検索索引が未作成のため、原本 PDF を表示しています。」. When a copy of production `data/` is mounted, launch with `SHARE_ROOT=<that data/ dir>`. The app only reads it.

Do not run `./run.sh reset`. Do not point a second writer at the user's DB.

With no `stock.db`, the UI starts empty and doctor fails. `./run.sh prod <codes>` rebuilds `stock.db` from production rows. To keep `stock.db`, slice into a side DB with `DATABASE_URL=sqlite:////abs/side.db .venv/bin/python -m tools.prodslice.load <codes>`. For a frontend-only change, `./run.sh serve-prod` serves this branch's `static/` with `/api` relayed to production. Both need the read-only key (`deploy/README.md`「本番の読み取り」).

If launch prints `uvicorn exited 1`, read `.run/uvicorn.log`. `app.db.SchemaMismatch` means the DB is older than the code. Run `./run.sh migrate` only on a DB copy this run owns, never on a shared or production DB.

## Doctor

Read-only. Run it first, and again whenever anything looks off.

```bash
.venv/bin/python .cursor/skills/verify-stock-analyzer/helpers/doctor.py
```

If the screener check is empty, the server is up but the DB has no `indicators` rows. Say so and stop.

## Drive

Read the matching `features/<tab>.md` first. Cover every entry point the tab's spec lists, or report the skipped one with its unmet precondition.

Browser path: open `{url}/app` from `state.json`, then click `nav button[data-tab="..."]`. 銘柄 has no nav button: open it from the header search (`#sym-btn`, type into `#sym-q`, Enter) or set `location.hash` to `#stock/CODE/SUB`. Bare `{url}/` redirects to public `/monthly`, which is not the SPA. At 720px or narrower, open `#menu-btn` before clicking a tab. If Chrome remote debugging is denied, record that and finish with HTTP captures of the same routes.

Driving tips:

- Click by selector, not by coordinates.
- Several button groups share `.ftab` and reuse `data-*` names. Scope every `.ftab` selector by its parent id, for example `#earn-view .ftab[data-view]`.
- Setting `.value` from a script does not redraw. Dispatch `change` as the browser does. Enter on `#mas` does not fire `change`, because the field is not in a form.
- To prove the cold default tab, clear `location.hash` and `localStorage` `ui.route`, then reload.
- Assigning `location.hash` reroutes without a reload and sends that screen's requests. Reload only when the proof needs a cold load.
- Editing `static/` while a tab is open makes the page reload itself.

HTTP capture writes `artifacts/<feature>/`. `capture.py --help` lists the features and flags.

```bash
.venv/bin/python .cursor/skills/verify-stock-analyzer/helpers/capture.py screener
```

Screenshots use Playwright, which `install.sh` sets up. `shot.py` saves a PC and a phone shot as `artifacts/<name>-pc.png` and `artifacts/<name>-sp.png`. A script of your own should import `launch` from `helpers/shot.py`: the bundled Playwright browser may be missing, and `launch` falls back to the Chromium that is installed. Playwright's bundled node needs `libatomic1`. Serve a check on another port (e.g. 8765) with `DATABASE_URL` pointing at your own slice (`tools.prodslice.load`); never stop 8000.

```bash
.venv/bin/python .cursor/skills/verify-stock-analyzer/helpers/shot.py "#stock/68570/financials" --name fs-pl \
  --click '#st-fs-tabs [data-fs="PL"]' --target "#st-sub-financials"
```

## Evidence

HTTP evidence lives in `.cursor/skills/verify-stock-analyzer/artifacts/<feature>/`, screenshots directly under `artifacts/`. Cleanup must not delete it.

- Exercise the real `/app` and the `/api/*` the UI calls. Do not use TestClient, test fixtures, or test-only endpoints. Do not mock.
- Capture the action (request URL and status, or the click) and the resulting state (JSON body or screenshot), not only the final screen.
- Lists must show real names. API codes are 5 characters and never start with `0`.
- The UI is read-only. Do not write `stock.db`. If a run did write, say so.
- `serve` never calls J-Quants. Empty tables mean the DB lacks that data.
- Keep `request.txt` (method, URL, status) and `body.json` per HTTP proof. Add `ui.png` with the header when the browser path ran.
- Record the feature and the entry point with every artifact.
- Report an unreachable path as `verified-unreachable` with the command you tried and the unmet precondition. Do not report a skipped entry point as verified through a different path.

## Feature files

Each `features/<tab>.md` has an H1 title and one paragraph that points at the spec, the generated screen page, and the code. Then come exactly two H2 sections in this order.

1. `Driving it with verify-stock-analyzer` opens with a `Preconditions:` line and the data each path needs, then the capture command and the driving steps only this skill knows.
2. `Gotchas` lists traps that waste or invalidate a run.

`chart.md` is 銘柄 › 株価, `pts.md` is ランキング › PTS, and `stats.md` is 統計.

## Cleanup

```bash
.venv/bin/python .cursor/skills/verify-stock-analyzer/helpers/cleanup.py
```

It stops only a server this skill started and leaves adopted servers running. Never blanket-kill Python processes. After cleanup, confirm `artifacts/` still has this run's files.
