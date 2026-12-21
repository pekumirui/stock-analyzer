# ランキング

ランキング opens on the Kabutan-style menu (`#rk-menu`) with a shared reference date selector (`#rk-date`) and links to 20 price rankings (`#rk-sub-move`), 決算発表後パフォーマンス (`#rk-sub-perf`), and 夜間 PTS (`#rk-sub-pts`, see `pts.md`). Spec is `docs/screen/ranking.md`. Screens, APIs and params are in `docs/screen/gen/ranking.md`. Code is `static/js/ranking.js` and `static/js/ranking-move.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- `#rk-menu` loads trading dates from `GET /api/ranking/dates` and renders links with `[data-rksub]`.
- Price rankings (`#ranking/up_1d`, `#ranking/stop_high`, `#ranking/high_52w`, etc.) load `GET /api/ranking/price` into `#rk-move-tbl` with `#rk-move-date` and `#rk-move-kind`. Stop-high and stop-low tables render `.rk-reason` cells from `limit_move_reasons`.
- 決算発表後パフォーマンス (`#ranking/perf`) reads `earnings_events` into `#rk-tbl`, `#rk-info`, and `#rk-month`, with `#rk-kind` (`data-dir`) switching 上昇率 / 下落率 in the browser.
- Back buttons `#rk-move-back`, `#rk-perf-back`, and `#rk-pts-back` return to `#rk-menu` (`#ranking`).

## Gotchas

- Selecting a date in `#rk-date` on `#rk-menu` updates the shared date for `#rk-sub-move` (`#rk-move-date`), and changing `#rk-move-date` inside a price ranking updates `#rk-menu` when navigating back.
- Clicking `nav button[data-tab="ranking"]` always returns to `#rk-menu` (`#ranking`). To jump straight to a sub-screen, set `location.hash` (for example `#ranking/stop_high`, `#ranking/perf`, `#ranking/pts`).
