# 月次

月次 lists the issuers that have monthly sales data and opens one issuer's Detail, a line chart over a 横持ち timeline. Spec is `docs/screen/monthly.md`. Screens, APIs and params are in `docs/screen/gen/monthly.md`. Code is `static/js/monthly.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- `GET /api/v1/tables` returns a non-empty list. An empty list (「登録された月次データはありません」) on an empty API response means this DB has no monthly data. The same string shows when the API call fails or the active chip has no rows, so check the API body before concluding. Report it as `verified-unreachable` and do not fake rows.
- A DB copy taken before a label change shows the old tree. Before #615, 99970 rows all fall under ▸その他の項目. Before #865, 30280 and 75140 lack the store rows that ingest merges into the sales table. Re-ingest or refresh the copy. It is not a render bug.

- **Capture.** Run `capture.py monthly`, and add `--code CODE` for one issuer's Detail. Pick a code from the list; most codes are not monthly issuers. `--code` writes `years.json` and the newest year as `year.json`, while the SPA loads up to three years. It keeps only 20 list rows, so `is_new` can look absent in the artifact while the live 新着 chip still has rows.
- **Tree shapes.** The expected tree for each configured issuer is pinned in `tests/monthly/test_monthly_tree.py`, and the SPA rows in `tests/monthly/test_monthly_spa_js.py`. Read the expectation there instead of guessing from the screen.
- **Proof.** Keep the list `body.json` and, with `--code`, `years.json` and `year.json`. With CDP, add `ui.png` of Detail or the list with the header.

## Gotchas

- Public `/monthly/{code}` sends per-year tables in the server HTML for crawlers, then `monthly.js` redraws them as the timeline. An HTTP-only proof of public Detail sees the server tables, not the timeline. Public `/monthly` is a separate surface, so do not use it as proof of `/app`.
- The SPA only reads `/api/v1/tables` and its children. Do not send anything but GET there in a verify run. The write routes (ingest, industry, values, doc, elements, publications) belong to MCP and ingest.
- The 新着 chip is chosen only when some row has `is_new`; otherwise the first industry is. The NEW badge on a row comes from `ingested_today`, not `is_new`.
