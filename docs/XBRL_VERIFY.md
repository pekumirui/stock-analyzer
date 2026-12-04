# XBRL 検証 DB とゴールデン一致率

短信 XBRL の正規化層（`xbrl_financials`）を、本番の `stock.db` に書かずに別の SQLite へ取り込み、IR BANK のゴールデンと J-Quants の `statements` に突き合わせる手順。標準科目と正規化は [XBRL の取込](jobs/xbrl.md)、ゴールデンの形と期間・単位の前提は `data/xbrl_golden/README.md`。比較の規則は各ツール（`tools/xbrl/xbrl_match_rate.py`・`tools/xbrl/xbrl_vs_statements.py`）、本番 DB への出力を拒む条件は `tools/xbrl/copy_stocks_for_verify.py`。

J-Quants は過去期の訂正を持たない。MCP の `xbrl_diff_summary` が後の短信で出し直した過去期を `restated` に数えて分母から外すのはこのため。

IR Bank の MCP と突き合わせるときの違い（KAB-77・KAB-78）:

- `list_segments` の revenue は「外部顧客への売上高」。`xbrl_segments` の `seg_external_sales` と比べる。`fiscal_year=2025` は 2025/03 期。operating_income は会社の物差しと違うことがある（伊藤忠 8001、ソフトバンク G は null）
- `rd_expenses` は販管費の研究開発費だけの会社がある。`capital_expenditure` は IFRS の会社で CF の有形固定資産の取得に近い。`equity_ratio_computed` は計算値で、有報と 2% ほどずれる。EPS は全社一致（一部の銀行を除く）
- EPS 以外がずれてもすぐ誤りと決めず、有報 HTML の表示値（`ix:nonFraction`）で確かめる

## 検証手順

### 1. ZIP ツリーからのパース・正規化・一致率計測

```bash
VERIFY_DB=/absolute/path/stock_verify.db
DEST=/absolute/path/xbrl-verify-dest
GOLDEN=data/xbrl_golden

.venv/bin/python tools/xbrl/copy_stocks_for_verify.py --from /path/to/stock.db --to "$VERIFY_DB"
DATABASE_URL="sqlite:///$VERIFY_DB" .venv/bin/python jobs/migrate.py
DATABASE_URL="sqlite:///$VERIFY_DB" .venv/bin/python jobs/xbrl/xbrl_parse.py --dest "$DEST"
DATABASE_URL="sqlite:///$VERIFY_DB" .venv/bin/python jobs/xbrl/xbrl_normalize.py
.venv/bin/python tools/xbrl/fetch_xbrl_golden.py --input /path/to/irbank_or_mcp.json --out-dir "$GOLDEN"
.venv/bin/python tools/xbrl/xbrl_match_rate.py --db "$VERIFY_DB" --golden-dir "$GOLDEN" --out /tmp/xbrl_match_rate.json
```

### 2. `statements` との突合

1 でパースした DB に `--tables stocks,statements` で `statements` を足し、作り直してから突き合わせる。

```bash
.venv/bin/python tools/xbrl/copy_stocks_for_verify.py --from /path/to/stock.db --to "$VERIFY_DB" --tables stocks,statements
DATABASE_URL="sqlite:///$VERIFY_DB" .venv/bin/python jobs/migrate.py
DATABASE_URL="sqlite:///$VERIFY_DB" .venv/bin/python jobs/xbrl/xbrl_normalize.py --rebuild
.venv/bin/python tools/xbrl/xbrl_vs_statements.py --db "$VERIFY_DB" --out /tmp/xbrl_vs_statements.json
```

ZIP の無い手元では `tests/xbrl/test_xbrl_match_rate.py` と `tests/xbrl/test_xbrl_forecast.py` のフィクスチャで動きを確かめる。
