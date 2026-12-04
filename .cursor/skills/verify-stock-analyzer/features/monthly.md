# 月次

月次 lists the issuers that have monthly sales data and opens one issuer's Detail, a line chart over a 横持ち timeline. Spec is `docs/screen/monthly.md`. Screens, APIs and params are in `docs/screen/gen/monthly.md`. Code is `static/js/monthly.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- `GET /api/v1/tables` returns a non-empty list. An empty list (「登録された月次データはありません」) means this DB has no monthly data. Report it as `verified-unreachable` and do not fake rows.
- A DB copy taken before a label change shows the old tree. Before #615, 99970 rows all fall under ▸その他の項目. Before #865, 30280 and 75140 lack the store rows that ingest merges into the sales table. Re-ingest or refresh the copy. It is not a render bug.

- **Capture.** Run `capture.py monthly`, and add `--code CODE` for one issuer's Detail. It keeps only 20 list rows, so `is_new` can look absent in the artifact while the live 新着 chip still has rows.
- **Tree shapes.** The expected tree for each configured issuer is pinned in `tests/monthly/test_monthly_tree.py`, and the SPA rows in `tests/monthly/test_monthly_spa_js.py`. Read the expectation there instead of guessing from the screen.
- **Proof.** Keep the list `body.json` and, with `--code`, the year files. With CDP, add `ui.png` of Detail or the list with the header.

## Gotchas

- Public `/monthly/{code}` sends per-year tables in the server HTML for crawlers, then `monthly.js` redraws them as the timeline. An HTTP-only proof of public Detail sees the server tables, not the timeline. Public `/monthly` is a separate surface, so do not use it as proof of `/app`.
- The SPA only reads `/api/v1/tables` and its children. Do not use the write routes (ingest, industry, values, doc) in a verify run. They belong to MCP and ingest.
