# ランキング

ランキング has two inner tabs, 決算後パフォーマンス (the default) and PTS (see `pts.md`). Spec is `docs/screen/ranking.md`. Screens, APIs and params are in `docs/screen/gen/ranking.md`. Code is `static/js/ranking.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- Rows need `earnings_events` with `is_first` and the matching `daily_prices`, which a production slice has. With none, the tab reads 決算のデータがまだありません.

- **Capture.** Run `capture.py ranking`, and add `--month YYYY-MM` for another month.
- **Proof.** With CDP, take shots of both directions at about 390px and on desktop, including the 騰落率 header.

## Gotchas

- Once PTS has been opened in a document, clicking the ランキング header returns to PTS, not to 決算後パフォーマンス. Reload `#ranking` to start from the default inner tab.
