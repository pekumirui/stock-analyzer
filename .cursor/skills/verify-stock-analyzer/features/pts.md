# PTS

PTS is the second inner tab of ランキング. It lists one night-session PTS ranking from 株探 for a session day and fetch time, beside the next trading day's open. Spec is `docs/screen/pts.md`. Screens, APIs and params are in `docs/screen/gen/ranking.md`. Code is `static/js/pts.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- Rows need `pts_snapshots`, which only the production cron fills (`jobs/market/pts_snapshot.py`). A production slice keeps only its own codes, so a day can have one or two rows. With no rows at all the pane reads 「PTS のデータがまだありません」. A day or ranking with no rows reads 「この日のランキングはありません」. Report the rows as `verified-unreachable`, or run `jobs/market/pts_snapshot.py` against a DB copy this run owns (it fetches 株探 for about 50 s). Never run it on a shared DB.
- 翌始値 needs `daily_prices` for the day after the session. `#pts-info` ends with 未取込 when no listed row has a next trading day in `daily_prices`, as before the daily batch lands.

- **Capture.** Run `capture.py pts`, and add `--ranking night_down` or `--date YYYY-MM-DD` for another view. capture has no option for the fetch time; prove `#pts-at` (the `at` param) in the browser or with `GET /api/pts?at=`.
- **Proof.** Keep `body.json`. With CDP, add `ui.png` of `#pts-tbl` with the header.

## Gotchas

- `session_date` is the day of the regular-session close the ranking compares against, not the fetch day. Before the evening session starts, 株探 still shows the previous session, so a Monday-morning fetch lands on Friday's session.
