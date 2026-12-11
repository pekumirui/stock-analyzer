# 大量保有報告書

大量保有報告書 lists large-holding filings for one `file_date`, searches issuers and holders across dates, and opens one holder's page. Spec is `docs/screen/holders.md`. Screens, APIs and params are in `docs/screen/gen/holders.md`. Code is `static/js/holders.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- Rows need parsed, latest, not withdrawn `large_holding_reports` whose holder has an EDINET code and whose issuer is in `stocks`. A production slice has the reports for its codes, but today's date list is usually empty while search has hits. Drive the rows and holder pages through search, for example `7203`. Report them as `verified-unreachable` only when the query you used returns no rows.

- **Capture.** Run `capture.py holders` for today's JST date list and one feed search, `/api/holders/activity?q=`, the same call the UI makes. The query is `7203` unless you pass `--code`.
- **Holder page.** Click a `.clicky` holder in `#hd-feed` to reach `#holders/E#####`, which fills `#hd-holdings`. `#hd-back` returns. 銘柄 › 株主 links land on the same page. A malformed EDINET code returns 400.
- **Search.** A one-character query is not a search, and the date list stays. Type at least two characters, a stock code or an EDINET code. While a search is active, `#hd-date` is disabled.

## Gotchas

- Filings whose holding ratio did not change are left out of the date list and the search feed, but they stay on the holder page. Counts from the two can differ.
- The holder page keeps only the last five years of history.
- The suggestion dropdown uses `/api/holders/search`, which does not drop unchanged ratios. Do not use it as proof of the feed.
