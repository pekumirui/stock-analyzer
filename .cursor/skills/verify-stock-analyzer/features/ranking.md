# ランキング

ランキング has two inner tabs, 決算後パフォーマンス (the default) and PTS (see `pts.md`). Spec is `docs/screen/ranking.md`. Screens, APIs and params are in `docs/screen/gen/ranking.md`. Code is `static/js/ranking.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- Rows need `earnings_events` with `is_first` and the `return_to_next` the daily batch writes, which a production slice has. `daily_prices` only sets the 終値まで date in `#rk-info`. With no events the tab reads 決算のデータがまだありません. A month with none reads この月の決算はありません, and a direction with none reads この月の上昇率はありません or この月の下落率はありません.

- **Capture.** Run `capture.py ranking`, and add `--month YYYY-MM` for another month.
- **Direction.** `#rk-kind [data-dir=up|down]` filters in the browser and sends no request.
- **Proof.** With CDP, take shots of both directions at about 390px and on desktop, including the 騰落率 header.

## Gotchas

- Once PTS has been opened in a document, clicking the ランキング header returns to PTS, not to 決算後パフォーマンス. Reload `#ranking` to start from the default inner tab.
