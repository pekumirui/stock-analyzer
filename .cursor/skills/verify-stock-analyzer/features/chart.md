# 銘柄 › 株価

The 株価 tab of 銘柄 draws candles for the picked issuer, and 決算速報 `#e-chart` uses the same chart module. Spec is the 株価 part of `docs/screen/stock.md`. Screens, APIs and params are in `docs/screen/gen/stock.md` and `docs/screen/gen/common.md`. Code is `static/js/stock-price.js` and `static/js/chart-core.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- The code has price rows. Without them `/api/chart/{code}` returns 404.

- **Capture.** Run `capture.py chart --code CODE`. A 株価 proof needs a non-empty `t` in `body.json`.
- **Default view.** The controls keep their values across issuers, and `localStorage` `chart.view` restores them after a reload. Clear `chart.view` before asserting the default single 440px pane. A leftover 営業利益 pane opens at 560px with two panes, which is the restore working, not a broken default.
- **Issuer switch.** Switching in the same document to a code with no candles leaves the previous canvas in place. Do not read those leftover candles as the new code's data.
- **Proof.** Keep `body.json`. With CDP, add a screenshot with `#chart` tall enough to show candles, plus the 銘柄 header.

## Gotchas

- Chart prices are adjusted (`adj_*`), while `#st-quote` uses the raw close. Do not compare the raw close with the canvas.
- A 404 from `/api/chart/{code}` shows 「読み込めませんでした。」 in `#chart-msg`. 「株価データなし」 in `#st-quote` is a different field, the overview quote being null.
