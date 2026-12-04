# 大量保有報告書

大量保有報告書 lists large-holding filings for one `file_date`, searches issuers and holders across dates, and opens one holder's page. Spec is `docs/screen/holders.md`. Screens, APIs and params are in `docs/screen/gen/holders.md`. Code is `static/js/holders.js`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- Rows need parsed, latest `large_holding_reports`. A production slice has the reports for its codes, but today's date list is usually empty while search has hits. Drive the rows and holder pages through search, for example `7203`. Report them as `verified-unreachable` only when the query you used returns no rows.

- **Capture.** Run `capture.py holders` for today's date list and one search.
- **Search.** A one-character query is not a search, and the date list stays. Type at least two characters, a stock code or an EDINET code.

## Gotchas

- Filings whose holding ratio did not change are left out of the date list and the search feed, but they stay on the holder page. Counts from the two can differ.
