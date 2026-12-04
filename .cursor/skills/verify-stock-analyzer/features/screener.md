# スクリーナー

スクリーナー lists the issuers that match a Minervini stage and an RS rank on the latest `indicators` date. It has no hand-written spec. Screens, APIs and params are in `docs/screen/gen/screener.md`. Code is `static/js/screener.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`. Doctor has already called the UI default `GET /api/screener?stage=2&rs_min=70`.

- **Capture.** Run `capture.py screener`. Every row has `stage` 2 and `rs_rank` of at least 70.
- **UI default.** Prove `stage=2&rs_min=70`, the query the UI sends. A bare `GET /api/screener` is not what the UI calls.
- **Proof.** Keep `body.json`, with the action URL in `request.txt`. With CDP, add `ui.png` of `#sc-tbl` with its rows.

## Gotchas

- A name missing from the table can still be in search, because the screener keeps only some product categories. The rule that codes never start with `0` is DB hygiene, not a screener filter.
