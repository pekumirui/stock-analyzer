# 銘柄

銘柄 shows one issuer under a common header, over eight folder tabs: 概要, 株価 (see `chart.md`), 業績詳細, 事業別, 設備, ニュース, 株主 and モデル. Spec is `docs/screen/stock.md`. Screens, APIs and params are in `docs/screen/gen/stock.md`. Code is `static/js/stock.js` and the `stock-*.js` files beside it.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`.
- ニュース rows need `xbrl_filings` with `xbrl_documents`, or `tdnet_pdf_documents`. A production slice has them for its codes. On a DB copy this run owns, `DATABASE_URL=sqlite:////abs/copy.db .venv/bin/python jobs/xbrl/xbrl_parse.py parse --from D --to D --dest <xbrl dir>` fills one day from the `xbrl/` folder of the shared `data/` mount. Never run it on a shared DB. Without data, report the document paths as `verified-unreachable`.
- 決算説明資料 rows need `briefing_documents` for the code. A production slice has them. Without them `capture.py stock` prints `decks=0`, and the deck view is `verified-unreachable`. The contents list (`.dk-toc-item`), the スライド/PDF/テキスト modes (`.dk-mode[data-mode]`) and `#st-deck-q` search also need `corpus/briefings.db` (see Launch, `SHARE_ROOT`). Without it every deck falls back to the original PDF with 「目次・検索索引が未作成のため、原本 PDF を表示しています。」.
- 事業別 › 地域 reads `xbrl_geo_status` and `xbrl_geo_regions`, from the 有報「地域ごとの情報」.
- 事業別 › 主要顧客 (KAB-829) reads `xbrl_major_customer_status` and `xbrl_major_customers`. A slice taken before these tables reached production has no rows, so every code shows 「主要な顧客の情報がありません。」. Fill a DB this run owns with `DATABASE_URL=sqlite:////abs/side.db .venv/bin/python jobs/edinet/major_customers.py --zips <dir of 120/<doc_id>_type1.zip>`; it only matches ZIPs whose `doc_id` is already an annual row in `xbrl_filings`.
- 設備 (KAB-817) reads the latest 有報 ZIP from `EDINET_ARCHIVE_DIR` on every request. A worktree has no ZIPs, so every code shows 「この書類の ZIP が手元にありません。」. Serve on your own port with `EDINET_ARCHIVE_DIR` pointing at a directory holding `120/<doc_id>_type1.zip` (copy them from the shared `data/edinet/120/` mount; reading the mount directly works but is slower than production's local disk).

- **Capture.** Run `capture.py stock --code CODE` for the overview, 業績詳細, ニュース and deck payloads. 株主 (`/api/stock/{code}/holders`), 事業別 and deck pages are not captured; prove them in the browser or with GET.
- **Way in.** There is no nav button. Use `#sym-btn` → `#sym-q` → Enter, or the hash `#stock/CODE/SUB`. A deck opens from a `#st-news tr.go[data-open=deck]` row as `#stock/CODE/decks/KEY`, keeps ニュース highlighted, and `#st-deck-back` returns to ニュース.
- **設備.** `#stock/CODE/facilities` calls `/api/stock/{code}/facilities`. Spot-check 62840 (S100ZMZX): the 提出会社 table has 本社 with 土地 `783` over `(158)` spanning two rows, and 合計 `1,803` spanning two rows.
- **事業別 › 地域.** Switch with `#st-seg-kind [data-segkind=regions]`, which calls `/api/stock/{code}/regions`.
- **事業別 › 主要顧客.** Switch with `#st-seg-kind [data-segkind=customers]`, which calls `/api/stock/{code}/customers`. Spot-check 45190 (中外製薬): 25.12 エフ・ホフマン・ラ・ロシュ・ リミテッド 724,053 at 57.6%, 22.12 厚生労働省 203,655 at 16.2%.
- **Data spot-check.** On the default slice, 99830 26.08 通期 事業別 shows 国内ユニクロ事業 売上 1,084,843 and 利益 196,652. 地域 shows 日本 1,426,468, 合計 3,963,389 and 海外比率 64.0%.
- **モデル (KAB-819).** `#stock/CODE/model` reads `/api/stock/{code}/model`, and `/api/models` when the code has no model. A slice has no models. On a DB copy this run owns, save the `schemaVersion: "2.0"` example from `app/fin_model/guide.md` through the loopback write (`PUT http://127.0.0.1:$VERIFY_PORT/api/stock/9556/model` with `{"doc": ...}`). Editing a blue forecast cell (`#fm-tbl td.fm-in`) updates the table, guidance diff and PER/EV multiples in `#fm-strip` without any network request. A request with `X-Forwarded-For` gets 403, so the write only works straight to uvicorn.
- **Zoom and fit (KAB-175).** At 1400×1000 on a fresh reload of a news detail, the iframe `style.width` equals `#st-doc.clientWidth`, and `#st-doc.scrollWidth` equals its `clientWidth` (nothing clipped). At 390px, 幅に合わせる scales the iframe down to the width of `#st-doc`.

## Gotchas

- Right after switching issuers, `#st-fs-earlier` and `#st-fs-legend` can still show the previous issuer until the new 業績詳細 request returns. That flash is not a filled table.
- The news iframes are sandboxed with `allow-same-origin` and no scripts, so links inside do nothing. Measuring their height needs same-origin access, so do not load documents from another origin.
- A sanitizer change without a `SANITIZE_VERSION` bump keeps returning 304 with the old HTML.
- A height-only resize, such as the mobile address bar hiding, does not re-measure the iframes.
- EDINET 有報 are not listed in ニュース. Only TDnet XBRL and converted PDFs are.
