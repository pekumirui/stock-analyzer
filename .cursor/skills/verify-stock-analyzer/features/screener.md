# スクリーナー

スクリーナー lists the issuers that match a Minervini stage and an RS rank on the latest `indicators` date. It has no hand-written spec. Screens, APIs and params are in `docs/screen/gen/screener.md`. Code is `static/js/screener.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`. Doctor has already called the UI default `GET /api/screener?stage=2&rs_min=70`.

- **Capture.** Run `capture.py screener`. Every row has `stage` 2 and `rs_rank` of at least 70, sorted by `rs_rank` descending, at most 100 rows.
- **UI default.** Prove `stage=2&rs_min=70`, the query the UI sends. A bare `GET /api/screener` is not what the UI calls.
- **Controls.** `#sc-stage` 全て sends no `stage`, and an empty `#sc-rs` sends `rs_min=0`; the 検索 button refetches. Clicking a name opens 銘柄. The tab fetches only while `#sc-tbl` is empty, so clicking the tab again sends nothing.
- **Proof.** Keep `body.json`, with the action URL in `request.txt`. With CDP, add `ui.png` of `#sc-tbl` with its rows.

## Gotchas

- A name missing from the table can still be in search, because the screener keeps only product category `011` (when any stock has it). The rule that codes never start with `0` is DB hygiene, not a screener filter.
