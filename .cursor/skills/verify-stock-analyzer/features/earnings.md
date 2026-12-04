# 決算速報

The default tab lists one day's filings and shows the picked issuer's tables. Spec is `docs/screen/earnings.md`. Screens, APIs and params are in `docs/screen/gen/earnings.md`. Code is `static/js/earnings.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- Schedule paths (`.cnt.sched`, `.cnt.pend`, `tr[data-code]`, 予定なし on a future day) need `earnings_date_pubs` and `earnings_date_fetches`, which `jobs/market/run_batch.py` fills. With an empty ledger every future day reads 予定未取得. `.cnt.pend` also needs today's filings. Report each missing path as `verified-unreachable` with its prerequisite.
- The 取下 badge in 修正履歴 needs a withdrawn-forecast revision row (KAB-551).
- `?rev_source=xbrl` returns no revisions on a DB without TDnet `xbrl_financials` rows. EDINET rows alone also give none.

- **Capture.** Run `capture.py earnings --month YYYY-MM`. Without `--month` it uses the machine's local month and exits 1 when that month has no filings. The calendar also uses the local month, not JST, so pass `--month` near a month boundary.
- **List proof.** Pick a calendar day with a `.cnt` count. A quiet day (開示なし, 予定なし, 予定未取得) is not a list proof.
- **Proof.** Keep `calendar.json` and `body.json`. With CDP, add `ui.png` of `#earn-tbl` with the header.

## Gotchas

- Clicking an `#earn-view` tab also clears `.on` from the 銘柄 `#st-fs-pq` buttons until 業績詳細 is drawn again. `earnings.js` binds `.ftab[data-view]` across the whole page (KAB-669). It is a product bug, not a failure of the earnings proof.
- Clicking the day's first row right after picking the day repeats the auto-selected request. A doubled `/api/earnings/detail/{code}` in the network log is expected.
- REITs are left out of this tab, so an empty day can be real.
