# サプライ

サプライ draws the material graph from `config/supply/` and a panel for the picked material or company. Spec is `docs/screen/supply.md`. Screens, APIs and params are in `docs/screen/gen/supply.md`. Code is `static/js/supply.js` and `app/supply/chain.py`.

## Driving it with verify-stock-analyzer

Preconditions:

- Doctor reports `ok`. The graph and the companies come from `config/supply/`, so they need no DB rows.
- 推移 and 輸入元 need `material_monthly` and `material_trade_country`, which a production slice has. If the DB has none, slice a side DB with `DATABASE_URL=sqlite:////abs/side.db .venv/bin/python -m tools.prodslice.load 72030`, run cleanup, and relaunch with that `DATABASE_URL` and another `VERIFY_PORT`. Call those two panes `verified-unreachable` only if that fails. Never run the ingest job on a shared DB.
- The map loads cytoscape and elkjs from unpkg. Offline, `#supply-map` shows 「読み込めませんでした」, which is not a code bug.

- **Capture.** Run `capture.py supply --id MATERIAL_ID`. A company id is rejected.
- **Ready signal.** Wait until `#supply-body` is non-empty. `#supply-msg` is removed before the layout runs, so it does not mean ready. The unpkg libraries can take well over 20 s.
- **Donut clicks.** Do not chain a share-row click after a company-donut click. The donut click switches to the company panel, and the share table disappears.
- **Proof.** Keep the JSON files under `artifacts/supply/`. With CDP, add `ui.png` of `/app#supply/ethylene` with the header.

## Gotchas

- Production keeps `/api/supply/` behind Cloudflare Access (nginx `auth_request /_cf_access`). Among the APIs only `/api/v1/tables` and its children are public. Local uvicorn has no auth.
- The server reads the supply config once per process. Restart it after editing `config/supply/`.
