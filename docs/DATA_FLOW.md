# データの流れ（バッチ・API × テーブル）

テスト中に SQLite へ実際に流れた SQL を、呼んだバッチ・API に紐づけて集めたもの。

- 「書き込み」は INSERT / UPDATE / DELETE をした表（読み取ってもいる表を含む）。「読み取りだけ」は SELECT だけの表
- テストが通った道だけが載る。テストの無い分岐の読み書きは載らないので、表は**下限**として読む
- バッチは `jobs/` のうち `__main__` を持つファイル（銘柄ごとの `html_issuers` は除く）。`__main__` から関数の参照をたどって届く `app/` の読み書きも含む。別のプロセスで続けて走るもの（crontab で並べたジョブ）は別の行
- バッチが HTTP で API を呼ぶとき（月次の取込は loopback の API に POST する）は「呼ぶ API」に出し、その API の読み書きも足す
- API はルートごと
- 数えないもの: DDL（`CREATE` / `ALTER` など）、`init_db` のスキーマ直し、テストが下ごしらえで `upsert` などの汎用の関数を直に呼んだ分
- SQLAlchemy を通さず `sqlite3` で開く接続（`backup_db` など）も数える

## 見るところ

- 機能ごとのページ（図と表）: 下の表から。バッチ・API は `jobs/<機能>/` のフォルダと、書き込む表の多い機能で分ける
- 全体の表・テーブルを変えたときの影響: [ビューア](dataflow/viewer.html)（wiki で開く。行か列を選ぶと、つながるバッチ・API とテーブルだけを図にする）
- エージェントは機能ごとのページか、この下の表を読む。HTML は人が見る用

| 機能 | バッチ | API | テーブル |
|---|---|---|---|
| [株価・決算](dataflow/market.md) | 11 | 32 | `boj_observations`, `boj_series`, `briefing_documents`, `company_excel_urls`, `company_excel_versions`, `daily_prices`, `data_versions`, `earnings_date_fetches`, `earnings_date_pubs`, `earnings_events`, `fin_model_reports`, `fin_models`, `fred_observations`, `fred_series`, `fx_rates`, `homepages`, `index_bars`, `indicators`, `jmtba_releases`, `jmtba_values`, `lending_fees`, `lending_stops`, `limit_move_reasons`, `margin_alerts`, `margin_balances`, `market_breadth_daily`, `market_index_daily`, `pts_snapshots`, `screen_metrics`, `sector_short_selling`, `short_positions`, `statements`, `stock_class_intervals`, `stocks`, `tanshin_covers`, `topix`, `transcript_tags`, `transcripts` |
| [月次](dataflow/monthly.md) | 9 | 14 | `monthly_element_sources`, `monthly_elements`, `monthly_issuers`, `monthly_past_values`, `monthly_publications`, `monthly_tables`, `monthly_values` |
| [XBRL・決算書類](dataflow/xbrl.md) | 9 | 12 | `tdnet_disclosures`, `tdnet_pdf_documents`, `xbrl_contexts`, `xbrl_documents`, `xbrl_element_mappings`, `xbrl_elements`, `xbrl_facts`, `xbrl_filings`, `xbrl_financials`, `xbrl_geo_regions`, `xbrl_geo_status`, `xbrl_job_runs`, `xbrl_major_customer_status`, `xbrl_major_customers`, `xbrl_major_shareholders`, `xbrl_pdf_matches`, `xbrl_presentation_roles`, `xbrl_segments`, `xbrl_shareholder_filings`, `xbrl_shareholding_by_category`, `xbrl_std_items` |
| [EDINET・大量保有](dataflow/edinet.md) | 10 | 6 | `edinet_archives`, `edinet_buyback_resolutions`, `edinet_buybacks`, `edinet_documents`, `edinet_filers`, `edinet_list_days`, `edinet_tender_offer_docs`, `edinet_tender_offers`, `large_holding_reports`, `large_holdings` |
| [サプライ](dataflow/supply.md) | 1 | 2 | `material_monthly`, `material_trade_country` |
| [共通・運用](dataflow/common.md) | 16 | 0 |  |

## 設計の点検

表は下限なので、ここに出たものがすぐに誤りとは限らない（テストの無い道で読み書きするかもしれない）。

書き込むバッチ・API が観測されなかった表（読み取られるだけ）:

- `data_versions`

画面の API から読まれない表（バッチの中だけで使う表）:

- `company_excel_urls`
- `company_excel_versions`
- `fx_rates`
- `homepages`
- `lending_stops`
- `screen_metrics`
- `sector_short_selling`
- `tanshin_covers`
- `xbrl_job_runs`
- `xbrl_pdf_matches`
- `xbrl_shareholding_by_category`
- `edinet_archives`
- `edinet_list_days`
- `edinet_tender_offer_docs`
- `edinet_tender_offers`

`app/models.py` にあるのに、どのバッチ・API の読み書きにも出なかった表:

- （無し）

## SQL を観測しなかったバッチ・API

テストが通っていないか、DB を使わない（ファイルの取得・バックアップなど）。どちらかはこの表からは分からない。

- `jobs/lake/tanshin_decisions.py`
- `jobs/literature/literature.py`
- `jobs/market/check_api.py`
- `jobs/monthly/monthly_gap.py`
- `jobs/ops/backup_data.py`
- `jobs/ops/backup_db.py`
- `jobs/ops/vps_packages_r2.py`

- `GET /api/literature`
- `GET /api/literature/{work_id}`
- `GET /api/literature/{work_id}/figures/{name}`
- `GET /api/literature/{work_id}/pdf`
- `GET /api/literature/{work_id}/sections/{seq}`
- `GET /api/supply/companies`
- `GET /api/supply/graph`
- `GET /api/topix`
- `POST /api/literature/requests`
- `PUT /api/literature/{work_id}/upload`

## モデルに無いテーブル

`app/models.py` に無いのに SQL に出た名前。

- `batches`
- `citations`
- `daily_prices__old`
- `dbstat`
- `documents`
- `embeddings`
- `extractions`
- `json_each`
- `jstage`
- `judgements`
- `limit_move_reasons__old`
- `market_cells`
- `pages`
- `pages_fts`
- `pt_accounts`
- `pt_cash_ledger`
- `pt_cash_ledger_v2`
- `pt_corporate_actions`
- `pt_corporate_actions_v2`
- `pt_daily_nav`
- `pt_daily_nav_v2`
- `pt_deliveries`
- `pt_dividend_rights`
- `pt_dividend_rights_v2`
- `pt_fills`
- `pt_margin_lots`
- `pt_orders`
- `pt_orders_v2`
- `pt_positions`
- `pt_reads`
- `pt_tax_years`
- `requests`
- `research_attempts`
- `research_opening_members`
- `research_openings`
- `research_panels`
- `research_results`
- `research_seed`
- `research_trials`
- `research_verdicts`
- `section_series`
- `section_yoy`
- `sections`
- `sections_fts`
- `sections_fts_docsize`
- `similar`
- `work_ids`
- `works`
