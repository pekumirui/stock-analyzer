# 統計

統計 lists every series registered under `config/macro/` (FRED, 日本銀行, 工作機械受注) with a 新着 feed, and opens one series' detail page with a chart, breakdowns and revisions. Spec is `docs/screen/stats.md`. Screens, APIs and params are in `docs/screen/gen/stats.md`. Code is `static/js/stats.js`, `app/api/stats.py` and `app/stats.py`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- Rows need `fred_series`, `fred_observations`, `jmtba_releases` and `jmtba_values`. A production slice copies all four in full, so no job needs to run. On a DB without them, every row reads 「まだ値がありません」.

- **Capture.** Run `capture.py stats`, and add `--id SERIES_ID` for another detail page. The default `jmtba.orders.total` has parts, breakdowns and a next release, so it fills every section. `DGS10` is a plain daily line.
- **Detail.** Click `#stats-tbl tr[data-id="..."]`, then wait for `#stats-page` to show. Range buttons are `#stats-range .ftab[data-years]` and do not refetch. `#stats-back` returns to the list.
- **Not found.** `#stats/nope` shows 「その統計はありません。」, and `GET /api/stats/nope` returns 404.
- **Proof.** Keep `body.json` and `page.json`. With CDP, add a shot of `#tab-stats` on the detail page.

## Gotchas

- Series ids are not stock codes. They contain `.` and `_`, and the lookup ignores case, so `#stats/dgs10` opens `DGS10`.
- The list is fetched once per page load. Returning to `#stats` sends no request; reload to prove a new one.
- `tr.stats-row` is used both in `#stats-tbl` and in the detail breakdown tables. Scope it by `#stats-tbl` or `#stats-body`.
- 予定 items in the 新着 feed and the detail 次回 disappear once their time has passed, so the counts change with the clock.
