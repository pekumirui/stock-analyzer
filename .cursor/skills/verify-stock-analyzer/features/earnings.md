# 決算速報

決算速報 lists one day's filings and shows the picked issuer's tables. Spec is `docs/screen/earnings.md`. Screens, APIs and params are in `docs/screen/gen/earnings.md`. Code is `static/js/earnings.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- Schedule paths (`.cnt.sched`, `.cnt.pend`, `tr[data-code]`, 予定なし on a future day) need `earnings_date_pubs` and `earnings_date_fetches`, which `jobs/market/run_batch.py` fills. The ledger counts as ready only when `earnings_date_fetches` has a row for every day of about five years, so a partly filled ledger also makes every future day read 予定未取得. `.cnt.pend` also needs today's filings. Report each missing path as `verified-unreachable` with its prerequisite.
- The 取下 badge in 修正履歴 needs a withdrawn-forecast revision row (KAB-551).
- `?rev_source=xbrl` is API-only; the UI never sends it. It returns no revisions on a DB without TDnet `xbrl_financials` rows. EDINET rows alone also give none.

- **Capture.** Run `capture.py earnings --month YYYY-MM`. Without `--month` it uses the machine's local month. It picks the day with the most calendar cells, scheduled days included, so it can land on a future scheduled day, and it exits 1 only when the month has no cells at all. The calendar also uses the local month, not JST, so pass `--month` near a month boundary.
- **List proof.** Pick a calendar day with a `.cnt` count. A quiet day (開示なし, 予定なし, 予定未取得) is not a list proof.
- **Solo revisions.** `tr.fcrev` rows are forecast revisions filed on a day without that issuer's report. The `修正` box in `#earn-qf` hides them. 2026-12-23 has six.
- **Detail and news.** capture stops at the day list. Prove the rest in the browser: `#earn-view .ftab[data-view]` (累計/3か月/進捗率), `#fin-box .ftab[data-fin]` (修正履歴 is `rev`), `#earn-tabs .ftab[data-etab=news]` (calls `/api/stock/{code}/filings` and `/decks`), and `#earn-sym` search, which jumps to the issuer's day.
- **Proof.** Keep `calendar.json`, `body.json` and `request.txt`, which lists both requests. With CDP, add `ui.png` of `#earn-tbl` with the header.

## Gotchas

- Clicking the day's first row right after picking the day repeats the auto-selected request. A doubled `/api/earnings/detail/{code}` in the network log is expected.
- Product categories 013 (REIT) and 022 are left out of this tab, so an empty day can be real.
