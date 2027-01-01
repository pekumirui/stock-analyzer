# API の応答

各 API が 200 で返す JSON の形。FastAPI の OpenAPI（ルートの `response_model`）から `python -m tools.screen.render` が作る。応答の型が無い JSON のルートは `tests/nonfunctional/test_api_responses.py` が落とす。

- null: 値が null になりうる。省略: キーそのものが無いことがある
- API ごとに応答の一番外の型の表を載せる。型の欄の名前は下の「型」の表へのリンク
- 決算速報の一覧・大量保有の保有者・財務 3 表・株価・TOPIX は、作った本文をそのまま返す。型は形を書くだけで、FastAPI は確かめない

## API

### GET /api/chart/{code}

応答: [Chart](#chart)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `t` | string の配列 |  |  |
| `o` | number の配列 |  |  |
| `h` | number の配列 |  |  |
| `l` | number の配列 |  |  |
| `c` | number の配列 |  |  |
| `v` | integer の配列 |  |  |
| `tv` | integer の配列 |  |  |
| `mc` | integer / null の配列 |  |  |
| `earnings_dates` | string の配列 |  |  |
| `monthly_publications` | [PublicationMark](#publicationmark) の配列 |  |  |
| `fund` | [ChartFund](#chartfund) |  |  |
| `actual_fy` | [ActualFyEps](#actualfyeps) の配列 |  | ○ |

### GET /api/earnings

応答: [EarningsDay](#earningsday)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `kind` | `actual` / `scheduled` / `mixed` |  |  |
| `actuals` | [EarningsDayActual](#earningsdayactual) の配列 |  |  |
| `revisions` | [EarningsDayRevision](#earningsdayrevision) の配列 |  |  |
| `scheduled` | [EarningsDayScheduled](#earningsdayscheduled) の配列 |  |  |
| `ready` | `false` |  | ○ |

### GET /api/earnings-performance/{code}

応答: [EarningsPerformance](#earningsperformance) の配列

| キー | 型 | null | 省略 |
|---|---|---|---|
| `disclosed_date` | string |  |  |
| `reacts_next_day` | boolean |  |  |
| `return_1d` | number | ○ |  |
| `alpha_1d` | number | ○ |  |
| `return_5d` | number | ○ |  |
| `alpha_5d` | number | ○ |  |
| `return_20d` | number | ○ |  |
| `alpha_20d` | number | ○ |  |
| `return_60d` | number | ○ |  |
| `alpha_60d` | number | ○ |  |
| `return_to_date` | number | ○ |  |
| `alpha_to_date` | number | ○ |  |

### GET /api/earnings/calendar

応答: [EarningsCalendarDay](#earningscalendarday) の辞書

| キー | 型 | null | 省略 |
|---|---|---|---|
| `kind` | `actual` / `scheduled` / `mixed` |  |  |
| `n` | integer |  |  |
| `pending` | integer |  | ○ |

### GET /api/earnings/detail/{code}

応答: [EarningsDetail](#earningsdetail)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `disclosure_no` | string |  |  |
| `disclosed_date` | string |  |  |
| `disclosed_time` | string | ○ |  |
| `period` | string | ○ |  |
| `fiscal_year_end` | string | ○ |  |
| `unit` | `yen` |  |  |
| `metrics` | `net_sales` / `gross_profit` / `operating_profit` / `ordinary_profit` / `profit` / `eps` の配列 |  |  |
| `progress` | [EarningsProgressRow](#earningsprogressrow) の配列 |  |  |
| `label` | string |  |  |
| `cumulative` | [EarningsCumulativeRow](#earningscumulativerow) の配列 |  |  |
| `half_plan` | [EarningsHalfPlanRow](#earningshalfplanrow) の配列 |  |  |
| `quarterly` | [EarningsQuarterlyRow](#earningsquarterlyrow) の配列 |  |  |
| `notes` | [EarningsDetailNotes](#earningsdetailnotes) |  |  |
| `revisions` | [EarningsRevisionRow](#earningsrevisionrow) の配列 |  |  |
| `revision_source` | `jquants` / `xbrl` |  |  |

### GET /api/holders/activity

応答: [HolderActivity](#holderactivity)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `items` | [HoldingMove](#holdingmove) の配列 |  |  |
| `file_date` | string | ○ |  |
| `q` | string |  |  |
| `has_more` | boolean |  |  |

### GET /api/holders/search

応答: [HolderSearch](#holdersearch)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `q` | string |  |  |
| `results` | [HolderHit](#holderhit) の配列 |  |  |

### GET /api/holders/{edinet}

応答: [HolderPage](#holderpage)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `edinet_code` | string |  |  |
| `name` | string |  |  |
| `holdings` | [Holding](#holding) の配列 |  |  |
| `activity` | [HoldingMove](#holdingmove) の配列 |  |  |

### GET /api/literature

応答: [LiteratureList](#literaturelist)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `total` | integer |  |  |
| `views` | [LiteratureViews](#literatureviews) |  |  |
| `abstract_only` | boolean |  |  |
| `facets` | [LiteratureFacet](#literaturefacet) の配列 |  |  |
| `items` | [LiteratureItem](#literatureitem) の配列 |  |  |

### POST /api/literature/requests

応答: [LiteratureRequested](#literaturerequested)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `outcome` | `queued` / `listed` / `already` |  |  |
| `number` | [LiteratureId](#literatureid) |  |  |
| `work_id` | integer | ○ |  |
| `note` | string |  |  |

### GET /api/literature/{work_id}

応答: [LiteratureWork](#literaturework)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `work_id` | integer |  |  |
| `title` | string |  |  |
| `authors` | string の配列 |  |  |
| `published` | string |  |  |
| `venue` | string |  |  |
| `venue_name` | string |  |  |
| `tags` | [NamedTag](#namedtag) の配列 |  |  |
| `marks` | [NamedMark](#namedmark) の配列 |  |  |
| `abstract` | string |  |  |
| `landing_url` | string | ○ |  |
| `source_pdf_url` | string | ○ |  |
| `pdf_url` | string | ○ |  |
| `attach` | [LiteratureAttach](#literatureattach) | ○ |  |
| `credit` | [LiteratureCredit](#literaturecredit) | ○ |  |
| `ids` | [LiteratureId](#literatureid) の配列 |  |  |
| `has_text` | boolean |  |  |
| `text_note` | string |  |  |
| `toc` | [LiteratureHeading](#literatureheading) の配列 |  |  |
| `related` | [LiteratureRelated](#literaturerelated) |  |  |

### GET /api/literature/{work_id}/sections/{seq}

応答: [LiteratureSection](#literaturesection)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `seq` | integer |  |  |
| `title` | string |  |  |
| `kind` | `abstract` / `body` / `references` |  |  |
| `text` | string |  |  |

### PUT /api/literature/{work_id}/upload

応答: [LiteratureUploaded](#literatureuploaded)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `work_id` | integer |  |  |
| `state` | `has_pdf` / `ready` |  |  |

### GET /api/market/breadth

応答: [MarketBreadth](#marketbreadth)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `days` | integer の配列 |  |  |
| `markets` | [BreadthRow](#breadthrow) の配列 の辞書 |  |  |

### GET /api/market/heatmap

応答: [MarketHeatmap](#marketheatmap)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `date` | string | ○ |  |
| `sectors` | integer の辞書 |  |  |
| `stocks` | [string, string, string, string, integer / null, integer / null, integer / null] の配列 |  |  |

### GET /api/market/indices

応答: [MarketIndices](#marketindices)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `dates` | string の配列 |  |  |
| `topix` | number / null の配列 |  |  |
| `series` | integer / null の配列 の辞書 の辞書 |  |  |

### GET /api/models

応答: [ModelList](#modellist)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `models` | [ModelListItem](#modellistitem) の配列 |  |  |

### GET /api/pts

応答: [Pts](#pts)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `dates` | string の配列 |  |  |
| `ranking` | `night_up` / `night_down` / `night_volume` |  |  |
| `date` | string | ○ |  |
| `snapshots` | [PtsSnapshotTime](#ptssnapshottime) の配列 |  |  |
| `fetched_at` | string | ○ |  |
| `as_of` | string | ○ |  |
| `rows` | [PtsRow](#ptsrow) の配列 |  |  |
| `summary` | [PtsSummary](#ptssummary) | ○ |  |

### GET /api/ranking/dates

応答: [RankingDates](#rankingdates)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `dates` | string の配列 |  |  |
| `date` | string | ○ |  |
| `latest_date` | string | ○ |  |
| `stop_high_count` | integer |  |  |
| `stop_low_count` | integer |  |  |

### GET /api/ranking/earnings-perf

応答: [EarningsPerf](#earningsperf)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `months` | string の配列 |  |  |
| `month` | string | ○ |  |
| `as_of` | string | ○ |  |
| `rows` | [EarningsPerfRow](#earningsperfrow) の配列 |  |  |

### GET /api/ranking/limit-reasons

応答: [LimitReasonList](#limitreasonlist)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `dates` | string の配列 |  |  |
| `date` | string | ○ |  |
| `rows` | [LimitTargetRow](#limittargetrow) の配列 |  |  |

### POST /api/ranking/limit-reasons

応答: [LimitReasonSaved](#limitreasonsaved)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `date` | string |  |  |
| `side` | `upper` / `lower` |  |  |
| `dry_run` | boolean |  |  |
| `saved` | boolean |  |  |
| `unchanged` | boolean |  |  |
| `id` | integer | ○ |  |
| `saved_at` | string | ○ |  |

### DELETE /api/ranking/limit-reasons/{reason_id}

応答: [LimitReasonDeleted](#limitreasondeleted)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | integer |  |  |
| `code` | string |  |  |
| `date` | string |  |  |
| `side` | `upper` / `lower` |  |  |
| `saved_at` | string |  |  |
| `deleted` | boolean |  |  |

### GET /api/ranking/price

応答: [PriceRanking](#priceranking)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `kind` | `up_1d` / `up_wtd` / `up_1w` / `up_mtd` / `up_1m` / `up_ytd` / `up_1y` / `down_1d` / `down_wtd` / `down_1w` / `down_mtd` / `down_1m` / `down_ytd` / `down_1y` / `stop_high` / `stop_low` / `high_52w` / `low_52w` / `high_ytd` / `low_ytd` |  |  |
| `dates` | string の配列 |  |  |
| `date` | string | ○ |  |
| `latest_date` | string | ○ |  |
| `base_date` | string | ○ |  |
| `total` | integer |  |  |
| `rows` | [PriceRankingRow](#pricerankingrow) の配列 |  |  |

### GET /api/screener

応答: [Screener](#screener) / 空の配列

| キー | 型 | null | 省略 |
|---|---|---|---|
| `date` | string |  |  |
| `results` | [ScreenerRow](#screenerrow) の配列 |  |  |

### GET /api/screener/dividend-raises

応答: [DividendRaises](#dividendraises)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `date` | string | ○ |  |
| `results` | [DividendRaiseRow](#dividendraiserow) の配列 |  |  |

### GET /api/stats

応答: [StatsList](#statslist)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `rows` | [StatsRow](#statsrow) の配列 |  |  |
| `news` | [StatsNews](#statsnews) の配列 |  |  |

### GET /api/stats/{series_id}

応答: [StatsPage](#statspage)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | string |  |  |
| `label` | string |  |  |
| `name` | string |  |  |
| `group` | string |  |  |
| `source` | string |  |  |
| `unit` | string |  |  |
| `digits` | integer |  |  |
| `freq` | `daily` / `monthly` / `quarterly` / `annual` |  |  |
| `next` | [StatsNext](#statsnext) | ○ |  |
| `latest` | [StatsPoint](#statspoint) | ○ |  |
| `parts` | [StatsPart](#statspart) の配列 |  |  |
| `chart` | [StatsChartLine](#statschartline) の配列 |  |  |
| `breakdowns` | [StatsBreakdown](#statsbreakdown) の配列 |  |  |
| `revisions` | [StatsRevisionRow](#statsrevisionrow) の配列 |  |  |
| `recent` | [StatsPoint](#statspoint) の配列 |  |  |

### GET /api/stock/transcripts/{doc_id}

応答: [StockTranscript](#stocktranscript)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `doc_id` | string |  |  |
| `source` | `logmi` |  |  |
| `code` | string |  |  |
| `company_name` | string | ○ |  |
| `title` | string |  |  |
| `subtitle` | string | ○ |  |
| `label` | string |  |  |
| `published_at` | string |  |  |
| `held_on` | string | ○ |  |
| `url` | string |  |  |
| `attribution` | string |  |  |
| `tags` | string の配列 |  |  |
| `sections` | [TranscriptSection](#transcriptsection) の配列 |  |  |

### GET /api/stock/{code}/customers

応答: [StockCustomers](#stockcustomers)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `consolidated` | boolean |  |  |
| `periods` | [StockCustomerPeriod](#stockcustomerperiod) の配列 |  |  |
| `customers` | [StockCustomer](#stockcustomer) の配列 |  |  |

### GET /api/stock/{code}/decks

応答: [Decks](#decks)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `decks` | [Deck](#deck) の配列 |  |  |

### GET /api/stock/{code}/decks/search

応答: [DeckSearchResult](#decksearchresult)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `query` | string |  |  |
| `total_decks` | integer |  |  |
| `indexed_decks` | integer |  |  |
| `no_text_decks` | [NoTextDeck](#notextdeck) の配列 |  |  |
| `hits` | [DeckSearchHit](#decksearchhit) の配列 |  |  |

### GET /api/stock/{code}/decks/{key}

応答: [DeckDetail](#deckdetail)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `document` | [DeckHead](#deckhead) |  |  |
| `pages` | [DeckPage](#deckpage) の配列 |  |  |

### GET /api/stock/{code}/decks/{key}/pages/{page}

応答: [DeckPageText](#deckpagetext)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `document_id` | string |  |  |
| `key` | string |  |  |
| `page` | integer |  |  |
| `total_pages` | integer |  |  |
| `heading` | string |  |  |
| `text` | string |  |  |
| `chars` | integer |  |  |
| `page_kind` | `text_only` / `text_with_image` / `short_divider` / `title_only_with_image` / `no_text` |  |  |
| `has_large_image` | boolean |  |  |
| `no_text` | boolean |  |  |

### GET /api/stock/{code}/facilities

応答: [StockFacilities](#stockfacilities)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `status` | `ok` / `zip_missing` / `no_annual_report` |  |  |
| `doc_id` | string | ○ |  |
| `period_end` | string | ○ |  |
| `submitted_at` | string | ○ |  |
| `sections` | [FacilitySection](#facilitysection) の配列 |  |  |

### GET /api/stock/{code}/filings

応答: [StockFilings](#stockfilings)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `market` | string | ○ |  |
| `sector33` | string | ○ |  |
| `filings` | [StockFiling](#stockfiling) の配列 |  |  |

### GET /api/stock/{code}/financials

応答: [StockFinancials](#stockfinancials) / [StockFinancialsNone](#stockfinancialsnone)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `statement` | `BS` / `PL` / `CF` |  |  |
| `cumulative` | boolean |  |  |
| `unit` | `JPY` |  |  |
| `consolidated` | boolean | ○ |  |
| `basis` | `連結` / `個別` / `連結・個別` |  |  |
| `accounting_standards` | `JPGAAP` / `IFRS` / `USGAAP` の配列 |  |  |
| `periods` | [StockFinancialPeriod](#stockfinancialperiod) の配列 |  |  |
| `summary` | `general` / `ifrs` / `financial` / `bank` / `plain` / `full` |  |  |
| `rows` | [StockFinancialRow](#stockfinancialrow) の配列 |  |  |
| `earlier` | [StockFinancialTable](#stockfinancialtable) の配列 |  |  |
| `empty` | null | ○ |  |
| `chart` | [StockFinancialChart](#stockfinancialchart) |  |  |

### GET /api/stock/{code}/holders

応答: [StockHolders](#stockholders)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `large_holders` | [StockLargeHolder](#stocklargeholder) の配列 |  |  |
| `major_shareholders` | [MajorShareholders](#majorshareholders) | ○ |  |
| `treasury` | [StockTreasury](#stocktreasury) | ○ |  |

### GET /api/stock/{code}/model

応答: [ModelGet](#modelget)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `model_key` | string |  |  |
| `revision` | integer |  |  |
| `saved_at` | string |  |  |
| `creator_ai` | string | ○ |  |
| `author_ai` | string | ○ |  |
| `revisions` | [ModelRevision](#modelrevision) の配列 |  |  |
| `series` | [ModelSeriesInfo](#modelseriesinfo) の配列 |  |  |
| `doc` | オブジェクト |  |  |
| `plan` | オブジェクト | ○ |  |
| `market` | オブジェクト | ○ |  |
| `actuals` | オブジェクト | ○ |  |
| `computed` | オブジェクト | ○ |  |
| `issues` | [ModelIssue](#modelissue) の配列 |  |  |

### PATCH /api/stock/{code}/model

応答: [ModelSaved](#modelsaved)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `model_key` | string |  |  |
| `dry_run` | boolean |  |  |
| `saved` | boolean |  |  |
| `unchanged` | boolean |  |  |
| `revision` | integer | ○ |  |
| `saved_at` | string | ○ |  |
| `author_ai` | string | ○ |  |
| `issues` | [ModelIssue](#modelissue) の配列 |  |  |
| `summary` | [ModelSummary](#modelsummary) |  |  |
| `changes` | [ModelChanges](#modelchanges) | ○ | ○ |

### PUT /api/stock/{code}/model

応答: [ModelSaved](#modelsaved)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `model_key` | string |  |  |
| `dry_run` | boolean |  |  |
| `saved` | boolean |  |  |
| `unchanged` | boolean |  |  |
| `revision` | integer | ○ |  |
| `saved_at` | string | ○ |  |
| `author_ai` | string | ○ |  |
| `issues` | [ModelIssue](#modelissue) の配列 |  |  |
| `summary` | [ModelSummary](#modelsummary) |  |  |
| `changes` | [ModelChanges](#modelchanges) | ○ | ○ |

### GET /api/stock/{code}/model/context

応答: [ModelContext](#modelcontext)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `as_of` | string | ○ |  |
| `consolidation` | `consolidated` / `non_consolidated` |  |  |
| `market` | オブジェクト | ○ |  |
| `actuals` | オブジェクト | ○ |  |

### GET /api/stock/{code}/models

応答: [StockModelSummary](#stockmodelsummary)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `currentFy` | string | ○ |  |
| `fiscalYearEndMonth` | integer | ○ | ○ |
| `nextQuarterId` | string | ○ | ○ |
| `nextQuarterActual` | number / null の辞書 | ○ | ○ |
| `market` | オブジェクト | ○ |  |
| `actualQuarters` | [SummaryQuarter](#summaryquarter) の配列 |  |  |
| `guidance` | オブジェクト | ○ |  |
| `models` | [SummaryModelItem](#summarymodelitem) の配列 |  |  |

### GET /api/stock/{code}/overview

応答: [StockOverview](#stockoverview)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `market` | string | ○ |  |
| `sector33` | string | ○ |  |
| `quote` | [StockQuote](#stockquote) | ○ |  |
| `next_earnings` | [StockNextEarnings](#stocknextearnings) | ○ |  |
| `metrics` | [StockMetrics](#stockmetrics) |  |  |
| `margin` | [StockMargin](#stockmargin) |  |  |

### GET /api/stock/{code}/regions

応答: [StockRegions](#stockregions)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `consolidated` | boolean |  |  |
| `periods` | [StockRegionPeriod](#stockregionperiod) の配列 |  |  |
| `regions` | [StockRegion](#stockregion) の配列 |  |  |
| `overseas` | [StockRegionOverseas](#stockregionoverseas) |  |  |
| `total` | [StockRegionTotal](#stockregiontotal) |  |  |

### GET /api/stock/{code}/reports

応答: [ReportList](#reportlist)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `reports` | [ReportListItem](#reportlistitem) の配列 |  |  |

### PATCH /api/stock/{code}/reports

応答: [ReportSaved](#reportsaved)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `model_key` | string | ○ |  |
| `model_revision` | integer | ○ |  |
| `dry_run` | boolean |  |  |
| `saved` | boolean |  |  |
| `unchanged` | boolean |  |  |
| `id` | integer | ○ |  |
| `saved_at` | string | ○ |  |
| `author_ai` | string |  |  |
| `changes` | [ReportChanges](#reportchanges) | ○ | ○ |

### POST /api/stock/{code}/reports

応答: [ReportSaved](#reportsaved)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `model_key` | string | ○ |  |
| `model_revision` | integer | ○ |  |
| `dry_run` | boolean |  |  |
| `saved` | boolean |  |  |
| `unchanged` | boolean |  |  |
| `id` | integer | ○ |  |
| `saved_at` | string | ○ |  |
| `author_ai` | string |  |  |
| `changes` | [ReportChanges](#reportchanges) | ○ | ○ |

### DELETE /api/stock/{code}/reports/{report_id}

応答: [ReportDeleted](#reportdeleted)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | integer |  |  |
| `code` | string |  |  |
| `model_key` | string |  |  |
| `model_revision` | integer |  |  |
| `author_ai` | string |  |  |
| `saved_at` | string |  |  |
| `deleted` | boolean |  |  |

### GET /api/stock/{code}/reports/{report_id}

応答: [ReportGet](#reportget)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | integer |  |  |
| `code` | string |  |  |
| `model_key` | string |  |  |
| `model_revision` | integer |  |  |
| `author_ai` | string |  |  |
| `saved_at` | string |  |  |
| `doc` | オブジェクト |  |  |
| `section_titles` | string の辞書 |  |  |

### GET /api/stock/{code}/segments

応答: [StockSegments](#stocksegments)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `view` | `annual` / `quarterly` |  |  |
| `consolidated` | boolean |  |  |
| `other_view_available` | boolean |  |  |
| `item_labels` | [StockSegmentItemLabels](#stocksegmentitemlabels) |  |  |
| `periods` | [StockSegmentPeriod](#stocksegmentperiod) の配列 |  |  |
| `segments` | [StockSegment](#stocksegment) の配列 |  |  |

### GET /api/stocks/search

応答: [StockHit](#stockhit) の配列

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `market` | string | ○ |  |

### GET /api/supply/companies

応答: [SupplyCompanies](#supplycompanies)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `sources` | [SupplySource](#supplysource) の辞書 |  |  |
| `companies` | [SupplyCompany](#supplycompany) の配列 |  |  |
| `makes` | [SupplyMake](#supplymake) の配列 |  |  |
| `capacities` | [SupplyCapacity](#supplycapacity) の配列 |  |  |
| `trade` | [SupplyTrade](#supplytrade) の配列 |  |  |

### GET /api/supply/countries/{material_id}

応答: [MaterialCountries](#materialcountries)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `material_id` | string |  |  |
| `flow` | `import` / `export` |  |  |
| `unit` | string | ○ |  |
| `from` | string | ○ |  |
| `to` | string | ○ |  |
| `sokuho` | boolean |  |  |
| `total` | number |  |  |
| `countries` | [TradeCountry](#tradecountry) の配列 |  |  |

### GET /api/supply/graph

応答: [SupplyGraph](#supplygraph)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `materials` | [Material](#material) の配列 |  |  |
| `flows` | [string, string] の配列 |  |  |
| `returns` | [string, string] の配列 |  |  |

### GET /api/supply/monthly/{material_id}

応答: [MaterialMonthlySeries](#materialmonthlyseries)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `material_id` | string |  |  |
| `series` | [MaterialSeries](#materialseries) の配列 |  |  |

### GET /api/topix

応答: [TopixSeries](#topixseries)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `t` | string の配列 |  |  |
| `c` | number の配列 |  |  |

### GET /api/v1/tables

応答: [MonthlyTableListItem](#monthlytablelistitem) の配列

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `years` | integer の配列 |  |  |
| `market` | string | ○ |  |
| `sector33` | string | ○ |  |
| `industry` | string |  |  |
| `last_ingested_at` | string | ○ |  |
| `is_new` | boolean |  |  |
| `ingested_today` | boolean |  |  |
| `all_store_yoy` | number | ○ |  |
| `existing_store_yoy` | number | ○ |  |
| `latest_publication` | [PublicationMark](#publicationmark) | ○ |  |

### GET /api/v1/tables/publications

応答: [MonthlyPublicationPage](#monthlypublicationpage)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `rows` | [MonthlyPublicationRow](#monthlypublicationrow) の配列 |  |  |
| `limit` | integer |  |  |
| `offset` | integer |  |  |
| `total` | integer |  |  |
| `next_offset` | integer | ○ |  |

### PUT /api/v1/tables/publications/{code}/{year}/{month}

応答: [MonthlyPublicationPut](#monthlypublicationput)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `month` | integer |  |  |
| `published_on` | string | ○ |  |
| `published_time` | string | ○ |  |
| `basis` | `tdnet` / `ir_page` / `manual` / `first_seen` / `unknown` |  |  |
| `confidence` | `exact` / `estimated` / `unknown` |  |  |
| `unknown_reason` | string | ○ |  |
| `source_ref` | string | ○ |  |
| `status` | `inserted` / `updated` / `kept` |  |  |

### GET /api/v1/tables/{code}

応答: [MonthlyTableYears](#monthlytableyears)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `years` | integer の配列 |  |  |

### PUT /api/v1/tables/{code}/industry

応答: [MonthlyIndustry](#monthlyindustry)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `industry` | string |  |  |

### POST /api/v1/tables/{code}/ingest

応答: [MonthlyIngestResult](#monthlyingestresult)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `fy_end_month` | integer |  |  |
| `layout` | `calendar` / `fiscal` / `partial` |  |  |
| `as_of` | string |  |  |
| `mapping` | integer の辞書 / [MonthlyIngestColumn](#monthlyingestcolumn) の配列 |  |  |
| `updated` | [MonthlyIngestUpdated](#monthlyingestupdated) の配列 |  |  |
| `dry_run` | boolean | ○ | ○ |

### GET /api/v1/tables/{code}/{year}

応答: [MonthlyTableYear](#monthlytableyear)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `elements` | [MonthlyTableRow](#monthlytablerow) の配列 |  |  |
| `tree` | [MonthlyTreeNode](#monthlytreenode) の配列 |  |  |
| `tree_metrics` | string の配列 |  |  |
| `tree_metric_parent` | string の辞書 | ○ | ○ |
| `tree_auto` | boolean | ○ | ○ |
| `assumed_months` | integer の配列 | ○ | ○ |

### GET /api/v1/tables/{code}/{year}/doc

応答: [MonthlyDoc](#monthlydoc)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `version` | string |  |  |
| `elements` | [MonthlyDocRow](#monthlydocrow) の配列 |  |  |

### PUT /api/v1/tables/{code}/{year}/doc

応答: [MonthlyDocPut](#monthlydocput)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `dry_run` | boolean |  |  |
| `changes` | [MonthlyDocChanges](#monthlydocchanges) |  |  |
| `warnings` | [MonthlyDocWarning](#monthlydocwarning) の配列 |  |  |
| `version` | string | ○ | ○ |

### DELETE /api/v1/tables/{code}/{year}/elements

応答: [MonthlyElementDeleted](#monthlyelementdeleted)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `element` | string |  |  |
| `deleted` | boolean |  |  |

### POST /api/v1/tables/{code}/{year}/elements

応答: [MonthlyElementPost](#monthlyelementpost)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `element` | string |  |  |
| `unit` | `number` / `yoy_index` |  |  |
| `created` | boolean |  |  |

### PUT /api/v1/tables/{code}/{year}/elements

応答: [MonthlyElementPut](#monthlyelementput)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `element` | string |  |  |
| `unit` | `number` / `yoy_index` |  |  |

### PUT /api/v1/tables/{code}/{year}/values

応答: [MonthlyValuesUpdated](#monthlyvaluesupdated)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `element` | string |  |  |
| `updated` | integer の配列 |  |  |

### PUT /api/v1/tables/{code}/{year}/values/batch

応答: [MonthlyValuesUpdated](#monthlyvaluesupdated)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `element` | string |  |  |
| `updated` | integer の配列 |  |  |

### GET /static/ir_monthly_codes.json

応答: [IrMonthlyCodes](#irmonthlycodes)

| キー | 型 | null | 省略 |
|---|---|---|---|
| `codes` | string の配列 |  |  |

## 型

### ActualFyEps

| キー | 型 | null | 省略 |
|---|---|---|---|
| `start` | string |  |  |
| `end` | string |  |  |
| `disclosed` | string |  |  |
| `eps` | number | ○ |  |

### BreadthRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `date` | string |  |  |
| `up` | integer |  |  |
| `down` | integer |  |  |
| `ratios` | number / null の配列 |  |  |
| `new_high` | integer | ○ |  |
| `new_low` | integer | ○ |  |
| `topix` | number | ○ |  |
| `topix_chg` | number | ○ |  |
| `topix_tr` | number | ○ |  |
| `topix_tr_chg` | number | ○ |  |
| `volume` | integer |  |  |
| `turnover` | integer |  |  |

### Chart

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `t` | string の配列 |  |  |
| `o` | number の配列 |  |  |
| `h` | number の配列 |  |  |
| `l` | number の配列 |  |  |
| `c` | number の配列 |  |  |
| `v` | integer の配列 |  |  |
| `tv` | integer の配列 |  |  |
| `mc` | integer / null の配列 |  |  |
| `earnings_dates` | string の配列 |  |  |
| `monthly_publications` | [PublicationMark](#publicationmark) の配列 |  |  |
| `fund` | [ChartFund](#chartfund) |  |  |
| `actual_fy` | [ActualFyEps](#actualfyeps) の配列 |  | ○ |

### ChartFund

| キー | 型 | null | 省略 |
|---|---|---|---|
| `t` | string の配列 |  |  |
| `eps` | number / null の配列 |  |  |
| `op_q` | number / null の配列 |  |  |
| `op_ttm` | number / null の配列 |  |  |

### Deck

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | string |  |  |
| `document_id` | string |  |  |
| `pubdate` | string |  |  |
| `title` | string |  |  |
| `url` | string | ○ |  |
| `pdf_url` | string |  |  |
| `indexed` | boolean |  |  |
| `pages` | integer | ○ |  |
| `text_status` | `mostly_native_text` / `text_ok_with_image_charts` / `partial_no_text` / `all_no_text_scan_or_image` / `all_no_text_outlined` | ○ |  |
| `has_no_text` | boolean |  |  |
| `no_text_pages` | integer | ○ |  |

### DeckDetail

| キー | 型 | null | 省略 |
|---|---|---|---|
| `document` | [DeckHead](#deckhead) |  |  |
| `pages` | [DeckPage](#deckpage) の配列 |  |  |

### DeckHead

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | string |  |  |
| `document_id` | string |  |  |
| `pubdate` | string |  |  |
| `title` | string |  |  |
| `url` | string | ○ |  |
| `pdf_url` | string |  |  |
| `indexed` | boolean |  |  |
| `pages` | integer | ○ |  |
| `text_status` | `mostly_native_text` / `text_ok_with_image_charts` / `partial_no_text` / `all_no_text_scan_or_image` / `all_no_text_outlined` | ○ |  |
| `has_no_text` | boolean |  |  |
| `no_text_pages` | integer | ○ |  |
| `image_pages` | integer | ○ |  |

### DeckPage

| キー | 型 | null | 省略 |
|---|---|---|---|
| `page` | integer |  |  |
| `heading` | string |  |  |
| `chars` | integer |  |  |
| `page_kind` | `text_only` / `text_with_image` / `short_divider` / `title_only_with_image` / `no_text` |  |  |
| `has_large_image` | boolean |  |  |
| `no_text` | boolean |  |  |
| `excerpt` | string |  |  |

### DeckPageText

| キー | 型 | null | 省略 |
|---|---|---|---|
| `document_id` | string |  |  |
| `key` | string |  |  |
| `page` | integer |  |  |
| `total_pages` | integer |  |  |
| `heading` | string |  |  |
| `text` | string |  |  |
| `chars` | integer |  |  |
| `page_kind` | `text_only` / `text_with_image` / `short_divider` / `title_only_with_image` / `no_text` |  |  |
| `has_large_image` | boolean |  |  |
| `no_text` | boolean |  |  |

### DeckSearchHit

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | string |  |  |
| `document_id` | string |  |  |
| `pubdate` | string |  |  |
| `title` | string |  |  |
| `page` | integer |  |  |
| `heading` | string |  |  |
| `snippet` | string |  |  |
| `page_kind` | `text_only` / `text_with_image` / `short_divider` / `title_only_with_image` / `no_text` |  |  |
| `has_large_image` | boolean |  |  |
| `no_text` | boolean |  |  |
| `pdf_url` | string |  |  |

### DeckSearchResult

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `query` | string |  |  |
| `total_decks` | integer |  |  |
| `indexed_decks` | integer |  |  |
| `no_text_decks` | [NoTextDeck](#notextdeck) の配列 |  |  |
| `hits` | [DeckSearchHit](#decksearchhit) の配列 |  |  |

### Decks

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `decks` | [Deck](#deck) の配列 |  |  |

### DisclosureBrief

| キー | 型 | null | 省略 |
|---|---|---|---|
| `disclosure_no` | string |  |  |
| `disclosed_at` | string | ○ |  |
| `title` | string | ○ |  |

### DividendRaiseRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `disclosed_date` | string |  |  |
| `age` | integer |  |  |
| `close` | number |  |  |
| `dividend` | number |  |  |
| `basis` | string |  |  |
| `before_dividend` | number |  |  |
| `after_dividend` | number |  |  |
| `raise_pct` | number |  |  |
| `yield_pct` | number |  |  |
| `turnover20` | number |  |  |

### DividendRaises

| キー | 型 | null | 省略 |
|---|---|---|---|
| `date` | string | ○ |  |
| `results` | [DividendRaiseRow](#dividendraiserow) の配列 |  |  |

### EarningsCalendarDay

| キー | 型 | null | 省略 |
|---|---|---|---|
| `kind` | `actual` / `scheduled` / `mixed` |  |  |
| `n` | integer |  |  |
| `pending` | integer |  | ○ |

### EarningsCumulativeRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `label` | string |  |  |
| `range` | string |  |  |
| `kind` | `actual` / `actual_current` / `forecast_h` / `forecast_fy` / `actual_fy_prev` |  |  |
| `fiscal_year_end` | string |  |  |
| `period` | string | ○ |  |
| `disclosed_date` | string |  |  |
| `accounting_standard` | `JPGAAP` / `IFRS` / `USGAAP` / `FOREIGN` | ○ |  |
| `irregular` | boolean |  |  |
| `values` | [EarningsCumulativeValues](#earningscumulativevalues) |  |  |
| `bounds` | [EarningsForecastBounds](#earningsforecastbounds) |  | ○ |
| `growth` | [EarningsGrowth](#earningsgrowth) | ○ |  |

### EarningsCumulativeValues

| キー | 型 | null | 省略 |
|---|---|---|---|
| `net_sales` | number | ○ |  |
| `gross_profit` | number | ○ | ○ |
| `operating_profit` | number | ○ |  |
| `ordinary_profit` | number | ○ |  |
| `profit` | number | ○ |  |
| `eps` | number | ○ |  |

### EarningsDay

| キー | 型 | null | 省略 |
|---|---|---|---|
| `kind` | `actual` / `scheduled` / `mixed` |  |  |
| `actuals` | [EarningsDayActual](#earningsdayactual) の配列 |  |  |
| `revisions` | [EarningsDayRevision](#earningsdayrevision) の配列 |  |  |
| `scheduled` | [EarningsDayScheduled](#earningsdayscheduled) の配列 |  |  |
| `ready` | `false` |  | ○ |

### EarningsDayActual

| キー | 型 | null | 省略 |
|---|---|---|---|
| `restated` | boolean |  |  |
| `forecast_revision` | [EarningsForecastRevision](#earningsforecastrevision) | ○ |  |
| `disclosure_no` | string |  |  |
| `code` | string |  |  |
| `name` | string | ○ |  |
| `disclosed_time` | string | ○ |  |
| `period` | string | ○ |  |
| `fiscal_year_end` | string | ○ |  |
| `fy_label` | string |  |  |
| `qoq` | [EarningsGrowth](#earningsgrowth) | ○ |  |
| `yoy` | [EarningsGrowth](#earningsgrowth) | ○ |  |
| `single` | [EarningsMetrics](#earningsmetrics) | ○ |  |
| `cumulative` | [EarningsMetrics](#earningsmetrics) |  |  |
| `forecast_fy` | [EarningsForecastFy](#earningsforecastfy) |  |  |
| `progress` | [EarningsListProgress](#earningslistprogress) | ○ |  |
| `sector33` | string | ○ |  |
| `pts` | [EarningsPts](#earningspts) | ○ |  |

### EarningsDayRevision

| キー | 型 | null | 省略 |
|---|---|---|---|
| `scope` | `fy` / `h` |  |  |
| `mark` | `up` / `down` / `revised` / `withdrawn` |  |  |
| `disclosure_no` | string |  |  |
| `code` | string |  |  |
| `name` | string | ○ |  |
| `disclosed_time` | string | ○ |  |
| `fiscal_year_end` | string |  |  |
| `fy_label` | string |  |  |
| `values` | [EarningsForecastValues](#earningsforecastvalues) |  |  |
| `bounds` | [EarningsForecastBounds](#earningsforecastbounds) |  | ○ |
| `growth` | [EarningsRevisionGrowth](#earningsrevisiongrowth) | ○ |  |
| `op_pct` | number | ○ |  |
| `progress` | [EarningsListProgress](#earningslistprogress) | ○ |  |
| `sector33` | string | ○ |  |
| `pts` | [EarningsPts](#earningspts) | ○ |  |

### EarningsDayScheduled

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string |  |  |
| `periods` | [EarningsSchedulePeriod](#earningsscheduleperiod) の配列 |  |  |
| `sector33` | string | ○ |  |
| `latest` | [EarningsLatest](#earningslatest) | ○ |  |
| `pts` | [EarningsPts](#earningspts) | ○ |  |

### EarningsDetail

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `disclosure_no` | string |  |  |
| `disclosed_date` | string |  |  |
| `disclosed_time` | string | ○ |  |
| `period` | string | ○ |  |
| `fiscal_year_end` | string | ○ |  |
| `unit` | `yen` |  |  |
| `metrics` | `net_sales` / `gross_profit` / `operating_profit` / `ordinary_profit` / `profit` / `eps` の配列 |  |  |
| `progress` | [EarningsProgressRow](#earningsprogressrow) の配列 |  |  |
| `label` | string |  |  |
| `cumulative` | [EarningsCumulativeRow](#earningscumulativerow) の配列 |  |  |
| `half_plan` | [EarningsHalfPlanRow](#earningshalfplanrow) の配列 |  |  |
| `quarterly` | [EarningsQuarterlyRow](#earningsquarterlyrow) の配列 |  |  |
| `notes` | [EarningsDetailNotes](#earningsdetailnotes) |  |  |
| `revisions` | [EarningsRevisionRow](#earningsrevisionrow) の配列 |  |  |
| `revision_source` | `jquants` / `xbrl` |  |  |

### EarningsDetailNotes

| キー | 型 | null | 省略 |
|---|---|---|---|
| `no_ordinary` | boolean |  |  |
| `single_unavailable` | boolean |  |  |
| `half_forecast` | `given` / `unknown` / `fy_only` / `none` | ○ |  |

### EarningsForecastBounds

| キー | 型 | null | 省略 |
|---|---|---|---|
| `net_sales` | [number, number] |  | ○ |
| `operating_profit` | [number, number] |  | ○ |
| `ordinary_profit` | [number, number] |  | ○ |
| `profit` | [number, number] |  | ○ |
| `eps` | [number, number] |  | ○ |

### EarningsForecastFy

| キー | 型 | null | 省略 |
|---|---|---|---|
| `net_sales` | number | ○ |  |
| `gross_profit` | null | ○ |  |
| `operating_profit` | number | ○ |  |
| `ordinary_profit` | number | ○ |  |
| `profit` | number | ○ |  |
| `eps` | number | ○ |  |

### EarningsForecastRevision

| キー | 型 | null | 省略 |
|---|---|---|---|
| `direction` | `up` / `down` |  |  |
| `pct` | number |  |  |

### EarningsForecastValues

| キー | 型 | null | 省略 |
|---|---|---|---|
| `net_sales` | number | ○ |  |
| `operating_profit` | number | ○ |  |
| `ordinary_profit` | number | ○ |  |
| `profit` | number | ○ |  |
| `eps` | number | ○ |  |

### EarningsGrowth

| キー | 型 | null | 省略 |
|---|---|---|---|
| `net_sales` | [EarningsGrowthCell](#earningsgrowthcell) |  |  |
| `gross_profit` | [EarningsGrowthCell](#earningsgrowthcell) |  |  |
| `operating_profit` | [EarningsGrowthCell](#earningsgrowthcell) |  |  |
| `ordinary_profit` | [EarningsGrowthCell](#earningsgrowthcell) |  |  |
| `profit` | [EarningsGrowthCell](#earningsgrowthcell) |  |  |
| `eps` | [EarningsGrowthCell](#earningsgrowthcell) |  |  |

### EarningsGrowthCell

| キー | 型 | null | 省略 |
|---|---|---|---|
| `pct` | number | ○ |  |
| `state` | `up` / `down` / `turn_loss` / `turn_profit` / `loss` / `na` |  |  |

### EarningsHalfPlanRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `kind` | `initial` / `latest` |  |  |
| `disclosed_date` | string |  |  |
| `values` | [EarningsForecastValues](#earningsforecastvalues) |  |  |
| `bounds` | [EarningsForecastBounds](#earningsforecastbounds) |  | ○ |
| `achieved` | [EarningsProgressPct](#earningsprogresspct) |  |  |

### EarningsLatest

| キー | 型 | null | 省略 |
|---|---|---|---|
| `disclosure_no` | string |  |  |
| `period` | string | ○ |  |
| `fiscal_year_end` | string | ○ |  |
| `fy_label` | string |  |  |
| `qoq` | [EarningsGrowth](#earningsgrowth) | ○ |  |
| `yoy` | [EarningsGrowth](#earningsgrowth) | ○ |  |
| `single` | [EarningsMetrics](#earningsmetrics) | ○ |  |
| `cumulative` | [EarningsMetrics](#earningsmetrics) |  |  |
| `forecast_fy` | [EarningsForecastFy](#earningsforecastfy) |  |  |
| `progress` | [EarningsListProgress](#earningslistprogress) | ○ |  |

### EarningsListProgress

| キー | 型 | null | 省略 |
|---|---|---|---|
| `cur` | [EarningsProgressPct](#earningsprogresspct) |  |  |
| `prev` | [EarningsProgressPct](#earningsprogresspct) | ○ |  |

### EarningsMetrics

| キー | 型 | null | 省略 |
|---|---|---|---|
| `net_sales` | number | ○ |  |
| `gross_profit` | number | ○ |  |
| `operating_profit` | number | ○ |  |
| `ordinary_profit` | number | ○ |  |
| `profit` | number | ○ |  |
| `eps` | number | ○ |  |

### EarningsPerf

| キー | 型 | null | 省略 |
|---|---|---|---|
| `months` | string の配列 |  |  |
| `month` | string | ○ |  |
| `as_of` | string | ○ |  |
| `rows` | [EarningsPerfRow](#earningsperfrow) の配列 |  |  |

### EarningsPerfRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string |  |  |
| `market` | string | ○ |  |
| `sector33` | string | ○ |  |
| `disclosed_date` | string |  |  |
| `disclosed_time` | string | ○ |  |
| `session` | `after` / `intraday` |  |  |
| `base_date` | string | ○ |  |
| `base_price` | number | ○ |  |
| `return_to_next` | number | ○ |  |
| `alpha_to_next` | number | ○ |  |
| `next_disclosed_date` | string | ○ |  |
| `end_date` | string | ○ |  |
| `bdays` | integer | ○ |  |
| `rank` | integer |  |  |

### EarningsPerformance

| キー | 型 | null | 省略 |
|---|---|---|---|
| `disclosed_date` | string |  |  |
| `reacts_next_day` | boolean |  |  |
| `return_1d` | number | ○ |  |
| `alpha_1d` | number | ○ |  |
| `return_5d` | number | ○ |  |
| `alpha_5d` | number | ○ |  |
| `return_20d` | number | ○ |  |
| `alpha_20d` | number | ○ |  |
| `return_60d` | number | ○ |  |
| `alpha_60d` | number | ○ |  |
| `return_to_date` | number | ○ |  |
| `alpha_to_date` | number | ○ |  |

### EarningsProgressPct

| キー | 型 | null | 省略 |
|---|---|---|---|
| `net_sales` | number | ○ |  |
| `operating_profit` | number | ○ |  |
| `ordinary_profit` | number | ○ |  |
| `profit` | number | ○ |  |
| `eps` | number | ○ |  |

### EarningsProgressRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `label` | string |  |  |
| `range` | string |  |  |
| `kind` | `actual` / `actual_current` |  |  |
| `fiscal_year_end` | string |  |  |
| `period` | `1Q` / `2Q` / `3Q` |  |  |
| `disclosed_date` | string |  |  |
| `accounting_standard` | null | ○ |  |
| `irregular` | `false` |  |  |
| `values` | [EarningsMetrics](#earningsmetrics) |  |  |
| `growth` | null | ○ |  |
| `base` | [EarningsMetrics](#earningsmetrics) | ○ |  |
| `base_bounds` | [EarningsForecastBounds](#earningsforecastbounds) |  | ○ |
| `progress` | [EarningsProgressPct](#earningsprogresspct) | ○ |  |

### EarningsPts

| キー | 型 | null | 省略 |
|---|---|---|---|
| `price` | number | ○ |  |
| `chg_pct` | number | ○ |  |
| `base_close` | number | ○ |  |
| `as_of` | string | ○ |  |

### EarningsQuarterlyRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `label` | string |  |  |
| `range` | string |  |  |
| `kind` | `single` |  |  |
| `fiscal_year_end` | string |  |  |
| `period` | `1Q` / `2Q` / `3Q` / `4Q` / `FY` |  |  |
| `disclosed_date` | string |  |  |
| `accounting_standard` | `JPGAAP` / `IFRS` / `USGAAP` / `FOREIGN` | ○ |  |
| `irregular` | boolean |  |  |
| `consolidated` | boolean | ○ |  |
| `values` | [EarningsMetrics](#earningsmetrics) |  |  |
| `growth` | [EarningsGrowth](#earningsgrowth) | ○ |  |

### EarningsRevisionCell

| キー | 型 | null | 省略 |
|---|---|---|---|
| `pct` | number | ○ |  |
| `state` | `up` / `down` / `flat` / `turn_loss` / `turn_profit` / `loss` / `na` |  |  |

### EarningsRevisionGrowth

| キー | 型 | null | 省略 |
|---|---|---|---|
| `net_sales` | [EarningsRevisionCell](#earningsrevisioncell) |  |  |
| `operating_profit` | [EarningsRevisionCell](#earningsrevisioncell) |  |  |
| `ordinary_profit` | [EarningsRevisionCell](#earningsrevisioncell) |  |  |
| `profit` | [EarningsRevisionCell](#earningsrevisioncell) |  |  |
| `eps` | [EarningsRevisionCell](#earningsrevisioncell) |  |  |

### EarningsRevisionRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `label` | string |  |  |
| `range` | string |  |  |
| `kind` | `forecast_withdrawn` / `forecast_initial` / `forecast` / `forecast_revised` / `actual_fy` |  |  |
| `fiscal_year_end` | string |  |  |
| `period` | null | ○ |  |
| `disclosed_date` | string |  |  |
| `values` | [EarningsForecastValues](#earningsforecastvalues) |  |  |
| `growth` | [EarningsRevisionGrowth](#earningsrevisiongrowth) | ○ |  |

### EarningsSchedulePeriod

| キー | 型 | null | 省略 |
|---|---|---|---|
| `fq` | `1Q` / `2Q` / `3Q` / `FY` |  |  |
| `fye` | string |  |  |
| `label` | string |  |  |

### FacilityCell

| キー | 型 | null | 省略 |
|---|---|---|---|
| `text` | string |  |  |
| `colspan` | integer |  |  |
| `rowspan` | integer |  |  |

### FacilitySection

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | `major` / `plan` |  |  |
| `title` | string |  |  |
| `blocks` | [FacilityText](#facilitytext) / [FacilityTable](#facilitytable) の配列 | ○ |  |

### FacilityTable

| キー | 型 | null | 省略 |
|---|---|---|---|
| `kind` | `table` |  |  |
| `rows` | [FacilityCell](#facilitycell) の配列 の配列 |  |  |

### FacilityText

| キー | 型 | null | 省略 |
|---|---|---|---|
| `kind` | `text` |  |  |
| `text` | string |  |  |

### HolderActivity

| キー | 型 | null | 省略 |
|---|---|---|---|
| `items` | [HoldingMove](#holdingmove) の配列 |  |  |
| `file_date` | string | ○ |  |
| `q` | string |  |  |
| `has_more` | boolean |  |  |

### HolderHit

| キー | 型 | null | 省略 |
|---|---|---|---|
| `edinet_code` | string |  |  |
| `name` | string |  |  |

### HolderPage

| キー | 型 | null | 省略 |
|---|---|---|---|
| `edinet_code` | string |  |  |
| `name` | string |  |  |
| `holdings` | [Holding](#holding) の配列 |  |  |
| `activity` | [HoldingMove](#holdingmove) の配列 |  |  |

### HolderSearch

| キー | 型 | null | 省略 |
|---|---|---|---|
| `q` | string |  |  |
| `results` | [HolderHit](#holderhit) の配列 |  |  |

### Holding

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string | ○ |  |
| `name` | string | ○ |  |
| `market` | string | ○ |  |
| `sector33` | string | ○ |  |
| `shares_held` | integer | ○ |  |
| `holding_ratio` | number | ○ |  |
| `holding_ratio_prev` | number | ○ |  |
| `obligation_date` | string | ○ |  |
| `file_date` | string | ○ |  |
| `purpose` | string | ○ |  |
| `price` | number | ○ |  |
| `price_date` | string | ○ |  |
| `market_value` | number | ○ |  |
| `avg_cost` | number | ○ |  |
| `unrealized` | number | ○ |  |
| `history` | [HoldingPoint](#holdingpoint) の配列 |  |  |

### HoldingMove

| キー | 型 | null | 省略 |
|---|---|---|---|
| `kind` | `below` / `new` / `buy` / `sell` |  |  |
| `edinet_code` | string | ○ |  |
| `holder_name` | string | ○ |  |
| `code` | string | ○ |  |
| `issuer_name` | string | ○ |  |
| `market` | string | ○ |  |
| `sector33` | string | ○ |  |
| `obligation_date` | string | ○ |  |
| `file_date` | string | ○ |  |
| `holding_ratio` | number | ○ |  |
| `holding_ratio_prev` | number | ○ |  |
| `shares_held` | integer | ○ |  |

### HoldingPoint

| キー | 型 | null | 省略 |
|---|---|---|---|
| `date` | string | ○ |  |
| `shares` | integer | ○ |  |
| `ratio` | number | ○ |  |
| `file_date` | string | ○ |  |

### IrMonthlyCodes

| キー | 型 | null | 省略 |
|---|---|---|---|
| `codes` | string の配列 |  |  |

### LimitReasonDeleted

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | integer |  |  |
| `code` | string |  |  |
| `date` | string |  |  |
| `side` | `upper` / `lower` |  |  |
| `saved_at` | string |  |  |
| `deleted` | boolean |  |  |

### LimitReasonList

| キー | 型 | null | 省略 |
|---|---|---|---|
| `dates` | string の配列 |  |  |
| `date` | string | ○ |  |
| `rows` | [LimitTargetRow](#limittargetrow) の配列 |  |  |

### LimitReasonSaved

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `date` | string |  |  |
| `side` | `upper` / `lower` |  |  |
| `dry_run` | boolean |  |  |
| `saved` | boolean |  |  |
| `unchanged` | boolean |  |  |
| `id` | integer | ○ |  |
| `saved_at` | string | ○ |  |

### LimitReasonSource

| キー | 型 | null | 省略 |
|---|---|---|---|
| `title` | string |  |  |
| `url` | string |  |  |
| `date` | string | ○ | ○ |
| `note` | string | ○ | ○ |

### LimitTargetRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `rank` | integer |  |  |
| `code` | string |  |  |
| `name` | string |  |  |
| `market` | string | ○ |  |
| `sector33` | string | ○ |  |
| `close` | number | ○ |  |
| `base_close` | number | ○ |  |
| `base_date` | string | ○ |  |
| `chg` | number | ○ |  |
| `chg_pct` | number | ○ |  |
| `extremum` | number | ○ | ○ |
| `prev_extremum` | number | ○ | ○ |
| `volume` | number | ○ |  |
| `turnover` | number | ○ |  |
| `market_cap` | number | ○ |  |
| `reason_id` | integer | ○ | ○ |
| `reason` | string | ○ | ○ |
| `reason_saved_at` | string | ○ | ○ |
| `reason_sources` | [LimitReasonSource](#limitreasonsource) の配列 | ○ | ○ |
| `side` | `upper` / `lower` |  |  |
| `disclosures` | [DisclosureBrief](#disclosurebrief) の配列 |  |  |

### LiteratureAttach

| キー | 型 | null | 省略 |
|---|---|---|---|
| `again` | boolean |  |  |
| `max_mb` | integer |  |  |

### LiteratureCredit

| キー | 型 | null | 省略 |
|---|---|---|---|
| `name` | string |  |  |
| `url` | string |  |  |

### LiteratureFacet

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | string |  |  |
| `name` | string |  |  |
| `options` | [LiteratureOption](#literatureoption) の配列 |  |  |

### LiteratureHead

| キー | 型 | null | 省略 |
|---|---|---|---|
| `work_id` | integer |  |  |
| `title` | string |  |  |
| `authors` | string の配列 |  |  |
| `published` | string |  |  |
| `venue` | string |  |  |
| `venue_name` | string |  |  |
| `tags` | [NamedTag](#namedtag) の配列 |  |  |
| `marks` | [NamedMark](#namedmark) の配列 |  |  |

### LiteratureHeading

| キー | 型 | null | 省略 |
|---|---|---|---|
| `seq` | integer |  |  |
| `title` | string |  |  |
| `kind` | `abstract` / `body` / `references` |  |  |
| `chars` | integer |  |  |

### LiteratureId

| キー | 型 | null | 省略 |
|---|---|---|---|
| `kind` | `arxiv` / `doi` / `openalex` |  |  |
| `value` | string |  |  |

### LiteratureItem

| キー | 型 | null | 省略 |
|---|---|---|---|
| `work_id` | integer |  |  |
| `title` | string |  |  |
| `authors` | string の配列 |  |  |
| `published` | string |  |  |
| `venue` | string |  |  |
| `venue_name` | string |  |  |
| `tags` | [NamedTag](#namedtag) の配列 |  |  |
| `marks` | [NamedMark](#namedmark) の配列 |  |  |
| `match` | [LiteratureMatch](#literaturematch) | ○ |  |

### LiteratureList

| キー | 型 | null | 省略 |
|---|---|---|---|
| `total` | integer |  |  |
| `views` | [LiteratureViews](#literatureviews) |  |  |
| `abstract_only` | boolean |  |  |
| `facets` | [LiteratureFacet](#literaturefacet) の配列 |  |  |
| `items` | [LiteratureItem](#literatureitem) の配列 |  |  |

### LiteratureMatch

| キー | 型 | null | 省略 |
|---|---|---|---|
| `seq` | integer |  |  |
| `section` | string |  |  |
| `snippet` | string |  |  |
| `sections` | integer |  |  |

### LiteratureOption

| キー | 型 | null | 省略 |
|---|---|---|---|
| `value` | string |  |  |
| `name` | string |  |  |
| `count` | integer |  |  |

### LiteratureRelated

| キー | 型 | null | 省略 |
|---|---|---|---|
| `similar` | [LiteratureRelatedGroup](#literaturerelatedgroup) |  |  |
| `cites` | [LiteratureRelatedGroup](#literaturerelatedgroup) |  |  |
| `cited_by` | [LiteratureRelatedGroup](#literaturerelatedgroup) |  |  |

### LiteratureRelatedGroup

| キー | 型 | null | 省略 |
|---|---|---|---|
| `total` | integer |  |  |
| `items` | [LiteratureHead](#literaturehead) の配列 |  |  |

### LiteratureRequested

| キー | 型 | null | 省略 |
|---|---|---|---|
| `outcome` | `queued` / `listed` / `already` |  |  |
| `number` | [LiteratureId](#literatureid) |  |  |
| `work_id` | integer | ○ |  |
| `note` | string |  |  |

### LiteratureSection

| キー | 型 | null | 省略 |
|---|---|---|---|
| `seq` | integer |  |  |
| `title` | string |  |  |
| `kind` | `abstract` / `body` / `references` |  |  |
| `text` | string |  |  |

### LiteratureUploaded

| キー | 型 | null | 省略 |
|---|---|---|---|
| `work_id` | integer |  |  |
| `state` | `has_pdf` / `ready` |  |  |

### LiteratureViews

| キー | 型 | null | 省略 |
|---|---|---|---|
| `listed` | integer |  |  |
| `borderline` | integer |  |  |

### LiteratureWork

| キー | 型 | null | 省略 |
|---|---|---|---|
| `work_id` | integer |  |  |
| `title` | string |  |  |
| `authors` | string の配列 |  |  |
| `published` | string |  |  |
| `venue` | string |  |  |
| `venue_name` | string |  |  |
| `tags` | [NamedTag](#namedtag) の配列 |  |  |
| `marks` | [NamedMark](#namedmark) の配列 |  |  |
| `abstract` | string |  |  |
| `landing_url` | string | ○ |  |
| `source_pdf_url` | string | ○ |  |
| `pdf_url` | string | ○ |  |
| `attach` | [LiteratureAttach](#literatureattach) | ○ |  |
| `credit` | [LiteratureCredit](#literaturecredit) | ○ |  |
| `ids` | [LiteratureId](#literatureid) の配列 |  |  |
| `has_text` | boolean |  |  |
| `text_note` | string |  |  |
| `toc` | [LiteratureHeading](#literatureheading) の配列 |  |  |
| `related` | [LiteratureRelated](#literaturerelated) |  |  |

### MajorHolder

| キー | 型 | null | 省略 |
|---|---|---|---|
| `rank` | integer |  |  |
| `name` | string |  |  |
| `shares_held` | integer | ○ |  |
| `ratio` | number | ○ |  |
| `previous` | [MajorHolderPosition](#majorholderposition) | ○ |  |
| `name_repeated` | boolean |  |  |

### MajorHolderFiling

| キー | 型 | null | 省略 |
|---|---|---|---|
| `doc_id` | string |  |  |
| `doc_type` | `annual` / `semiannual` / `quarterly` |  |  |
| `is_amendment` | boolean |  |  |
| `as_of` | string | ○ |  |
| `submitted_date` | string |  |  |
| `recorded` | boolean |  |  |

### MajorHolderPosition

| キー | 型 | null | 省略 |
|---|---|---|---|
| `rank` | integer |  |  |
| `name` | string |  |  |
| `shares_held` | integer | ○ |  |
| `ratio` | number | ○ |  |

### MajorShareholders

| キー | 型 | null | 省略 |
|---|---|---|---|
| `latest` | [MajorHolderFiling](#majorholderfiling) | ○ |  |
| `newer_unrecorded` | [MajorHolderFiling](#majorholderfiling) の配列 |  |  |
| `previous` | [MajorHolderFiling](#majorholderfiling) | ○ |  |
| `holders` | [MajorHolder](#majorholder) の配列 |  |  |
| `dropped` | [MajorHolderPosition](#majorholderposition) の配列 |  |  |
| `splits` | [ShareSplit](#sharesplit) の配列 |  |  |

### MarketBreadth

| キー | 型 | null | 省略 |
|---|---|---|---|
| `days` | integer の配列 |  |  |
| `markets` | [BreadthRow](#breadthrow) の配列 の辞書 |  |  |

### MarketHeatmap

| キー | 型 | null | 省略 |
|---|---|---|---|
| `date` | string | ○ |  |
| `sectors` | integer の辞書 |  |  |
| `stocks` | [string, string, string, string, integer / null, integer / null, integer / null] の配列 |  |  |

### MarketIndices

| キー | 型 | null | 省略 |
|---|---|---|---|
| `dates` | string の配列 |  |  |
| `topix` | number / null の配列 |  |  |
| `series` | integer / null の配列 の辞書 の辞書 |  |  |

### Material

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | string |  |  |
| `name` | string |  |  |
| `kind` | `raw` / `mid` / `prod` / `recycled` |  |  |
| `note` | string | ○ |  |

### MaterialCountries

| キー | 型 | null | 省略 |
|---|---|---|---|
| `material_id` | string |  |  |
| `flow` | `import` / `export` |  |  |
| `unit` | string | ○ |  |
| `from` | string | ○ |  |
| `to` | string | ○ |  |
| `sokuho` | boolean |  |  |
| `total` | number |  |  |
| `countries` | [TradeCountry](#tradecountry) の配列 |  |  |

### MaterialMonthlySeries

| キー | 型 | null | 省略 |
|---|---|---|---|
| `material_id` | string |  |  |
| `series` | [MaterialSeries](#materialseries) の配列 |  |  |

### MaterialSeries

| キー | 型 | null | 省略 |
|---|---|---|---|
| `metric` | string |  |  |
| `unit` | string |  |  |
| `sources` | string の配列 |  |  |
| `points` | [string, number, integer] の配列 |  |  |

### ModelChanges

| キー | 型 | null | 省略 |
|---|---|---|---|
| `replaced` | string の配列 |  |  |
| `added` | string の配列 |  |  |
| `deleted` | string の配列 |  |  |
| `set` | string の配列 |  |  |

### ModelContext

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `as_of` | string | ○ |  |
| `consolidation` | `consolidated` / `non_consolidated` |  |  |
| `market` | オブジェクト | ○ |  |
| `actuals` | オブジェクト | ○ |  |

### ModelGet

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `model_key` | string |  |  |
| `revision` | integer |  |  |
| `saved_at` | string |  |  |
| `creator_ai` | string | ○ |  |
| `author_ai` | string | ○ |  |
| `revisions` | [ModelRevision](#modelrevision) の配列 |  |  |
| `series` | [ModelSeriesInfo](#modelseriesinfo) の配列 |  |  |
| `doc` | オブジェクト |  |  |
| `plan` | オブジェクト | ○ |  |
| `market` | オブジェクト | ○ |  |
| `actuals` | オブジェクト | ○ |  |
| `computed` | オブジェクト | ○ |  |
| `issues` | [ModelIssue](#modelissue) の配列 |  |  |

### ModelIssue

| キー | 型 | null | 省略 |
|---|---|---|---|
| `level` | `error` / `warning` |  |  |
| `code` | string |  |  |
| `message` | string |  |  |

### ModelList

| キー | 型 | null | 省略 |
|---|---|---|---|
| `models` | [ModelListItem](#modellistitem) の配列 |  |  |

### ModelListItem

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `model_key` | string |  |  |
| `name` | string | ○ |  |
| `as_of_date` | string | ○ |  |
| `revision` | integer |  |  |
| `saved_at` | string |  |  |
| `creator_ai` | string | ○ |  |
| `author_ai` | string | ○ |  |

### ModelRevision

| キー | 型 | null | 省略 |
|---|---|---|---|
| `revision` | integer |  |  |
| `saved_at` | string |  |  |
| `author_ai` | string | ○ |  |

### ModelSaved

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `model_key` | string |  |  |
| `dry_run` | boolean |  |  |
| `saved` | boolean |  |  |
| `unchanged` | boolean |  |  |
| `revision` | integer | ○ |  |
| `saved_at` | string | ○ |  |
| `author_ai` | string | ○ |  |
| `issues` | [ModelIssue](#modelissue) の配列 |  |  |
| `summary` | [ModelSummary](#modelsummary) |  |  |
| `changes` | [ModelChanges](#modelchanges) | ○ | ○ |

### ModelSeriesInfo

| キー | 型 | null | 省略 |
|---|---|---|---|
| `model_key` | string |  |  |
| `revision` | integer |  |  |
| `saved_at` | string |  |  |
| `creator_ai` | string | ○ |  |
| `author_ai` | string | ○ |  |

### ModelSummary

| キー | 型 | null | 省略 |
|---|---|---|---|
| `rows` | integer |  |  |
| `quarters` | integer |  |  |
| `scenarios` | integer |  |  |
| `currentFy` | string |  |  |
| `valuations` | オブジェクト |  |  |

### MonthlyDoc

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `version` | string |  |  |
| `elements` | [MonthlyDocRow](#monthlydocrow) の配列 |  |  |

### MonthlyDocCells

| キー | 型 | null | 省略 |
|---|---|---|---|
| `set` | integer |  |  |
| `cleared` | integer |  |  |

### MonthlyDocChanges

| キー | 型 | null | 省略 |
|---|---|---|---|
| `renamed` | [MonthlyDocRenamed](#monthlydocrenamed) の配列 |  |  |
| `created` | [MonthlyDocCreated](#monthlydoccreated) の配列 |  |  |
| `deleted` | [MonthlyDocDeleted](#monthlydocdeleted) の配列 |  |  |
| `unit_changed` | [MonthlyDocUnitChanged](#monthlydocunitchanged) の配列 |  |  |
| `cells` | [MonthlyDocCells](#monthlydoccells) |  |  |

### MonthlyDocCreated

| キー | 型 | null | 省略 |
|---|---|---|---|
| `element` | string |  |  |
| `unit` | `number` / `yoy_index` |  |  |

### MonthlyDocDeleted

| キー | 型 | null | 省略 |
|---|---|---|---|
| `element` | string |  |  |
| `cells` | integer |  |  |

### MonthlyDocPut

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `dry_run` | boolean |  |  |
| `changes` | [MonthlyDocChanges](#monthlydocchanges) |  |  |
| `warnings` | [MonthlyDocWarning](#monthlydocwarning) の配列 |  |  |
| `version` | string | ○ | ○ |

### MonthlyDocRenamed

| キー | 型 | null | 省略 |
|---|---|---|---|
| `was` | string |  |  |
| `element` | string |  |  |
| `cells` | integer |  |  |

### MonthlyDocRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `element` | string |  |  |
| `unit` | `number` / `yoy_index` |  |  |
| `values` | number / null の辞書 |  |  |
| `tree` | string の配列 | ○ | ○ |

### MonthlyDocUnitChanged

| キー | 型 | null | 省略 |
|---|---|---|---|
| `element` | string |  |  |
| `from` | `number` / `yoy_index` |  |  |
| `to` | `number` / `yoy_index` |  |  |

### MonthlyDocWarning

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | `NOT_IN_TREE` |  |  |
| `elements` | string の配列 |  |  |
| `message` | string |  |  |

### MonthlyElementDeleted

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `element` | string |  |  |
| `deleted` | boolean |  |  |

### MonthlyElementPost

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `element` | string |  |  |
| `unit` | `number` / `yoy_index` |  |  |
| `created` | boolean |  |  |

### MonthlyElementPut

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `element` | string |  |  |
| `unit` | `number` / `yoy_index` |  |  |

### MonthlyIndustry

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `industry` | string |  |  |

### MonthlyIngestColumn

| キー | 型 | null | 省略 |
|---|---|---|---|
| `month` | integer |  |  |
| `year` | integer |  |  |

### MonthlyIngestResult

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `fy_end_month` | integer |  |  |
| `layout` | `calendar` / `fiscal` / `partial` |  |  |
| `as_of` | string |  |  |
| `mapping` | integer の辞書 / [MonthlyIngestColumn](#monthlyingestcolumn) の配列 |  |  |
| `updated` | [MonthlyIngestUpdated](#monthlyingestupdated) の配列 |  |  |
| `dry_run` | boolean | ○ | ○ |

### MonthlyIngestUpdated

| キー | 型 | null | 省略 |
|---|---|---|---|
| `year` | integer |  |  |
| `element` | string |  |  |
| `months` | integer の配列 |  |  |

### MonthlyPublicationPage

| キー | 型 | null | 省略 |
|---|---|---|---|
| `rows` | [MonthlyPublicationRow](#monthlypublicationrow) の配列 |  |  |
| `limit` | integer |  |  |
| `offset` | integer |  |  |
| `total` | integer |  |  |
| `next_offset` | integer | ○ |  |

### MonthlyPublicationPut

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `month` | integer |  |  |
| `published_on` | string | ○ |  |
| `published_time` | string | ○ |  |
| `basis` | `tdnet` / `ir_page` / `manual` / `first_seen` / `unknown` |  |  |
| `confidence` | `exact` / `estimated` / `unknown` |  |  |
| `unknown_reason` | string | ○ |  |
| `source_ref` | string | ○ |  |
| `status` | `inserted` / `updated` / `kept` |  |  |

### MonthlyPublicationRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `month` | integer |  |  |
| `published_on` | string | ○ |  |
| `published_time` | string | ○ |  |
| `basis` | `tdnet` / `ir_page` / `manual` / `first_seen` / `unknown` |  |  |
| `confidence` | `exact` / `estimated` / `unknown` |  |  |
| `unknown_reason` | string | ○ |  |
| `source_ref` | string | ○ |  |

### MonthlyRowLabel

| キー | 型 | null | 省略 |
|---|---|---|---|
| `display` | string |  |  |
| `group` | string |  |  |
| `metric_kind` | `sales` / `customers` / `spend` / `open` / `close` / `adj` / `stores` / `count` / `rate` / `other` |  |  |
| `series_kind` | `all_store` / `existing` / `stores` | ○ |  |
| `country` | string |  |  |
| `segment` | string |  |  |
| `time_axis` | `` / `単月` |  |  |
| `channel` | string |  |  |
| `scope` | string |  |  |
| `metric` | string |  |  |
| `breakdown` | string |  |  |
| `breakdown_depth` | integer |  |  |

### MonthlyRowTree

| キー | 型 | null | 省略 |
|---|---|---|---|
| `path` | string の配列 |  |  |
| `leaf` | string |  |  |
| `metric` | string | ○ |  |
| `order` | integer | ○ | ○ |
| `unknown_metric` | boolean | ○ | ○ |
| `has_scope_or_channel` | boolean | ○ | ○ |

### MonthlyTableListItem

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `years` | integer の配列 |  |  |
| `market` | string | ○ |  |
| `sector33` | string | ○ |  |
| `industry` | string |  |  |
| `last_ingested_at` | string | ○ |  |
| `is_new` | boolean |  |  |
| `ingested_today` | boolean |  |  |
| `all_store_yoy` | number | ○ |  |
| `existing_store_yoy` | number | ○ |  |
| `latest_publication` | [PublicationMark](#publicationmark) | ○ |  |

### MonthlyTableRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `element` | string |  |  |
| `unit` | `number` / `yoy_index` |  |  |
| `label` | [MonthlyRowLabel](#monthlyrowlabel) |  |  |
| `values` | number / null の辞書 |  |  |
| `tree` | [MonthlyRowTree](#monthlyrowtree) | ○ | ○ |

### MonthlyTableYear

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `elements` | [MonthlyTableRow](#monthlytablerow) の配列 |  |  |
| `tree` | [MonthlyTreeNode](#monthlytreenode) の配列 |  |  |
| `tree_metrics` | string の配列 |  |  |
| `tree_metric_parent` | string の辞書 | ○ | ○ |
| `tree_auto` | boolean | ○ | ○ |
| `assumed_months` | integer の配列 | ○ | ○ |

### MonthlyTableYears

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `years` | integer の配列 |  |  |

### MonthlyTreeNode

| キー | 型 | null | 省略 |
|---|---|---|---|
| `name` | string |  |  |
| `heading` | boolean |  |  |
| `part` | boolean |  |  |
| `elements` | string の配列 |  |  |
| `children` | [MonthlyTreeNode](#monthlytreenode) の配列 |  |  |

### MonthlyValuesUpdated

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `year` | integer |  |  |
| `element` | string |  |  |
| `updated` | integer の配列 |  |  |

### NamedMark

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | `borderline` / `title_only` / `no_text` / `needs_review` / `withdrawn` |  |  |
| `name` | string |  |  |

### NamedTag

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | string |  |  |
| `value` | string |  |  |
| `name` | string |  |  |

### NoTextDeck

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | string |  |  |
| `document_id` | string |  |  |
| `pubdate` | string |  |  |
| `title` | string |  |  |
| `text_status` | `mostly_native_text` / `text_ok_with_image_charts` / `partial_no_text` / `all_no_text_scan_or_image` / `all_no_text_outlined` |  |  |

### PriceRanking

| キー | 型 | null | 省略 |
|---|---|---|---|
| `kind` | `up_1d` / `up_wtd` / `up_1w` / `up_mtd` / `up_1m` / `up_ytd` / `up_1y` / `down_1d` / `down_wtd` / `down_1w` / `down_mtd` / `down_1m` / `down_ytd` / `down_1y` / `stop_high` / `stop_low` / `high_52w` / `low_52w` / `high_ytd` / `low_ytd` |  |  |
| `dates` | string の配列 |  |  |
| `date` | string | ○ |  |
| `latest_date` | string | ○ |  |
| `base_date` | string | ○ |  |
| `total` | integer |  |  |
| `rows` | [PriceRankingRow](#pricerankingrow) の配列 |  |  |

### PriceRankingRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `rank` | integer |  |  |
| `code` | string |  |  |
| `name` | string |  |  |
| `market` | string | ○ |  |
| `sector33` | string | ○ |  |
| `close` | number | ○ |  |
| `base_close` | number | ○ |  |
| `base_date` | string | ○ |  |
| `chg` | number | ○ |  |
| `chg_pct` | number | ○ |  |
| `extremum` | number | ○ | ○ |
| `prev_extremum` | number | ○ | ○ |
| `volume` | number | ○ |  |
| `turnover` | number | ○ |  |
| `market_cap` | number | ○ |  |
| `reason_id` | integer | ○ | ○ |
| `reason` | string | ○ | ○ |
| `reason_saved_at` | string | ○ | ○ |
| `reason_sources` | [LimitReasonSource](#limitreasonsource) の配列 | ○ | ○ |

### Pts

| キー | 型 | null | 省略 |
|---|---|---|---|
| `dates` | string の配列 |  |  |
| `ranking` | `night_up` / `night_down` / `night_volume` |  |  |
| `date` | string | ○ |  |
| `snapshots` | [PtsSnapshotTime](#ptssnapshottime) の配列 |  |  |
| `fetched_at` | string | ○ |  |
| `as_of` | string | ○ |  |
| `rows` | [PtsRow](#ptsrow) の配列 |  |  |
| `summary` | [PtsSummary](#ptssummary) | ○ |  |

### PtsRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `rank` | integer |  |  |
| `code` | string |  |  |
| `name` | string | ○ |  |
| `market` | string | ○ |  |
| `base_close` | number | ○ |  |
| `pts_price` | number | ○ |  |
| `pts_chg_pct` | number | ○ |  |
| `volume` | integer | ○ |  |
| `next_date` | string | ○ |  |
| `next_open` | number | ○ |  |
| `open_gap_pct` | number | ○ |  |
| `open_vs_pts_pct` | number | ○ |  |
| `follow_ratio` | number | ○ |  |

### PtsSnapshotTime

| キー | 型 | null | 省略 |
|---|---|---|---|
| `fetched_at` | string |  |  |
| `as_of` | string | ○ |  |

### PtsSummary

| キー | 型 | null | 省略 |
|---|---|---|---|
| `n` | integer |  |  |
| `avg_open_vs_pts_pct` | number | ○ |  |
| `median_follow_ratio` | number | ○ |  |

### PublicationMark

| キー | 型 | null | 省略 |
|---|---|---|---|
| `date` | string |  |  |
| `confidence` | `exact` / `estimated` / `unknown` |  |  |
| `year` | integer |  |  |
| `month` | integer |  |  |

### RankingDates

| キー | 型 | null | 省略 |
|---|---|---|---|
| `dates` | string の配列 |  |  |
| `date` | string | ○ |  |
| `latest_date` | string | ○ |  |
| `stop_high_count` | integer |  |  |
| `stop_low_count` | integer |  |  |

### ReportChanges

| キー | 型 | null | 省略 |
|---|---|---|---|
| `sections` | string の配列 |  |  |
| `set` | string の配列 |  |  |

### ReportDeleted

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | integer |  |  |
| `code` | string |  |  |
| `model_key` | string |  |  |
| `model_revision` | integer |  |  |
| `author_ai` | string |  |  |
| `saved_at` | string |  |  |
| `deleted` | boolean |  |  |

### ReportGet

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | integer |  |  |
| `code` | string |  |  |
| `model_key` | string |  |  |
| `model_revision` | integer |  |  |
| `author_ai` | string |  |  |
| `saved_at` | string |  |  |
| `doc` | オブジェクト |  |  |
| `section_titles` | string の辞書 |  |  |

### ReportList

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `reports` | [ReportListItem](#reportlistitem) の配列 |  |  |

### ReportListItem

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | integer |  |  |
| `model_key` | string |  |  |
| `model_revision` | integer |  |  |
| `author_ai` | string |  |  |
| `saved_at` | string |  |  |
| `stance` | `bullish` / `neutral` / `cautious` |  |  |
| `stance_reason` | string |  |  |

### ReportSaved

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `model_key` | string | ○ |  |
| `model_revision` | integer | ○ |  |
| `dry_run` | boolean |  |  |
| `saved` | boolean |  |  |
| `unchanged` | boolean |  |  |
| `id` | integer | ○ |  |
| `saved_at` | string | ○ |  |
| `author_ai` | string |  |  |
| `changes` | [ReportChanges](#reportchanges) | ○ | ○ |

### Screener

| キー | 型 | null | 省略 |
|---|---|---|---|
| `date` | string |  |  |
| `results` | [ScreenerRow](#screenerrow) の配列 |  |  |

### ScreenerRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `sector` | string | ○ |  |
| `close` | number | ○ |  |
| `rs_rank` | integer | ○ |  |
| `stage` | integer | ○ |  |
| `ma50` | number | ○ |  |
| `ma150` | number | ○ |  |
| `ma200` | number | ○ |  |
| `pct_from_low52` | number | ○ |  |
| `pct_from_high52` | number | ○ |  |

### ShareSplit

| キー | 型 | null | 省略 |
|---|---|---|---|
| `ex_date` | string |  |  |
| `adj_factor` | number |  |  |

### StatsBreakdown

| キー | 型 | null | 省略 |
|---|---|---|---|
| `title` | string |  |  |
| `period` | string |  |  |
| `badge` | string | ○ |  |
| `rows` | [StatsPart](#statspart) の配列 |  |  |

### StatsChange

| キー | 型 | null | 省略 |
|---|---|---|---|
| `value` | number |  |  |
| `unit` | string |  |  |
| `published` | boolean |  |  |

### StatsChartLine

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | string |  |  |
| `label` | string |  |  |
| `points` | [string, number] の配列 |  |  |
| `provisional` | string の配列 |  |  |

### StatsList

| キー | 型 | null | 省略 |
|---|---|---|---|
| `rows` | [StatsRow](#statsrow) の配列 |  |  |
| `news` | [StatsNews](#statsnews) の配列 |  |  |

### StatsNews

| キー | 型 | null | 省略 |
|---|---|---|---|
| `kind` | `release` / `scheduled` |  |  |
| `date` | string |  |  |
| `series_id` | string |  |  |
| `label` | string |  |  |
| `freq` | `daily` / `monthly` / `quarterly` / `annual` |  |  |
| `unit` | string |  |  |
| `digits` | integer |  |  |
| `period` | string |  |  |
| `release` | string | ○ |  |
| `at` | string | ○ |  |
| `point` | [StatsPoint](#statspoint) | ○ |  |
| `revisions` | [StatsRevision](#statsrevision) の配列 |  |  |

### StatsNext

| キー | 型 | null | 省略 |
|---|---|---|---|
| `at` | string |  |  |
| `release` | string |  |  |
| `period` | string |  |  |

### StatsPage

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | string |  |  |
| `label` | string |  |  |
| `name` | string |  |  |
| `group` | string |  |  |
| `source` | string |  |  |
| `unit` | string |  |  |
| `digits` | integer |  |  |
| `freq` | `daily` / `monthly` / `quarterly` / `annual` |  |  |
| `next` | [StatsNext](#statsnext) | ○ |  |
| `latest` | [StatsPoint](#statspoint) | ○ |  |
| `parts` | [StatsPart](#statspart) の配列 |  |  |
| `chart` | [StatsChartLine](#statschartline) の配列 |  |  |
| `breakdowns` | [StatsBreakdown](#statsbreakdown) の配列 |  |  |
| `revisions` | [StatsRevisionRow](#statsrevisionrow) の配列 |  |  |
| `recent` | [StatsPoint](#statspoint) の配列 |  |  |

### StatsPart

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | string |  |  |
| `label` | string |  |  |
| `point` | [StatsPoint](#statspoint) | ○ |  |

### StatsPoint

| キー | 型 | null | 省略 |
|---|---|---|---|
| `period` | string |  |  |
| `value` | number |  |  |
| `badge` | string | ○ |  |
| `published` | string |  |  |
| `first` | [StatsRelease](#statsrelease) | ○ |  |
| `change` | [StatsChange](#statschange) | ○ |  |
| `yoy` | [StatsChange](#statschange) | ○ |  |

### StatsRelease

| キー | 型 | null | 省略 |
|---|---|---|---|
| `label` | string |  |  |
| `value` | number | ○ |  |
| `published` | string |  |  |

### StatsRevision

| キー | 型 | null | 省略 |
|---|---|---|---|
| `label` | string | ○ |  |
| `period` | string |  |  |
| `before` | number | ○ |  |
| `after` | number | ○ |  |
| `since` | string | ○ |  |

### StatsRevisionRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `period` | string |  |  |
| `first` | [StatsRelease](#statsrelease) |  |  |
| `latest` | [StatsRelease](#statsrelease) |  |  |
| `diff` | number | ○ |  |
| `count` | integer |  |  |

### StatsRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | string |  |  |
| `label` | string |  |  |
| `name` | string |  |  |
| `group` | string |  |  |
| `depth` | integer |  |  |
| `unit` | string |  |  |
| `digits` | integer |  |  |
| `freq` | `daily` / `monthly` / `quarterly` / `annual` |  |  |
| `point` | [StatsPoint](#statspoint) | ○ |  |

### StockBuybackResolution

| キー | 型 | null | 省略 |
|---|---|---|---|
| `resolution_date` | string | ○ |  |
| `acquire_to` | string |  |  |
| `limit_shares` | integer | ○ |  |
| `cumulative_shares` | integer | ○ |  |
| `progress_shares` | number | ○ |  |

### StockCustomer

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | string |  |  |
| `name` | string |  |  |
| `segment` | string | ○ |  |
| `values` | integer / null の配列 |  |  |
| `share` | number / null の配列 |  |  |

### StockCustomerPeriod

| キー | 型 | null | 省略 |
|---|---|---|---|
| `period_start` | string | ○ |  |
| `period_end` | string |  |  |
| `label` | string |  |  |
| `period_type` | `FY` / `Q1` / `Q2` / `Q3` |  |  |
| `status` | `parsed` / `none` / `no_table` / `failed` / `mismatch` |  |  |
| `reason` | string | ○ |  |
| `sales` | integer | ○ |  |
| `unit_guessed` | boolean |  |  |
| `source_label` | `有報` |  |  |
| `doc_id` | string |  |  |
| `submitted_at` | string | ○ |  |
| `accounting_standard` | `JPGAAP` / `IFRS` / `USGAAP` | ○ |  |
| `irregular` | boolean |  |  |

### StockCustomers

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `consolidated` | boolean |  |  |
| `periods` | [StockCustomerPeriod](#stockcustomerperiod) の配列 |  |  |
| `customers` | [StockCustomer](#stockcustomer) の配列 |  |  |

### StockFacilities

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `status` | `ok` / `zip_missing` / `no_annual_report` |  |  |
| `doc_id` | string | ○ |  |
| `period_end` | string | ○ |  |
| `submitted_at` | string | ○ |  |
| `sections` | [FacilitySection](#facilitysection) の配列 |  |  |

### StockFiling

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | string |  |  |
| `source` | `tdnet` / `edinet` / `monthly` / `logmi` |  |  |
| `disclosure_no` | string | ○ |  |
| `doc_id` | string | ○ |  |
| `submitted_at` | string |  |  |
| `title` | string | ○ |  |
| `category` | `earnings` / `revision` / `briefing` / `monthly` / `edinet` / `timely` / `transcript` / `other` |  |  |
| `label` | string |  |  |
| `is_amendment` | boolean |  |  |
| `attribution` | string | ○ |  |
| `documents` | [StockFilingDocument](#stockfilingdocument) の配列 |  |  |
| `link` | string | ○ |  |

### StockFilingDocument

| キー | 型 | null | 省略 |
|---|---|---|---|
| `seq` | integer |  |  |
| `part` | `summary` / `qualitative` / `attachment` / `pdf` |  |  |
| `url` | string |  |  |
| `file_name` | string | ○ |  |
| `pages` | integer | ○ |  |

### StockFilings

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `market` | string | ○ |  |
| `sector33` | string | ○ |  |
| `filings` | [StockFiling](#stockfiling) の配列 |  |  |

### StockFinancialCell

| キー | 型 | null | 省略 |
|---|---|---|---|
| `value` | number |  |  |
| `source` | `tdnet` / `edinet` / `tdnet_pdf` |  |  |
| `elements` | string の配列 | ○ | ○ |
| `quarter` | number | ○ | ○ |

### StockFinancialChart

| キー | 型 | null | 省略 |
|---|---|---|---|
| `series` | [StockFinancialSeries](#stockfinancialseries) |  |  |
| `quarter` | [StockFinancialQuarter](#stockfinancialquarter) | ○ | ○ |

### StockFinancialEmpty

| キー | 型 | null | 省略 |
|---|---|---|---|
| `reason` | `no_material` |  |  |
| `message` | string |  |  |
| `other_basis_available` | boolean |  |  |

### StockFinancialHead

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | string |  |  |
| `name` | string |  |  |

### StockFinancialPeriod

| キー | 型 | null | 省略 |
|---|---|---|---|
| `period_end` | string |  |  |
| `label` | string |  |  |
| `period_type` | `FY` / `Q1` / `Q2` / `Q3` | ○ |  |
| `source` | `tdnet` / `edinet` / `tdnet_pdf` |  |  |
| `source_label` | `有報` / `XBRL` / `PDF` |  |  |
| `doc_id` | string |  |  |
| `submitted_at` | string | ○ |  |
| `accounting_standard` | `JPGAAP` / `IFRS` / `USGAAP` | ○ |  |
| `consolidated` | boolean |  |  |
| `mixed_quarter` | boolean |  |  |
| `irregular` | boolean |  |  |

### StockFinancialQuarter

| キー | 型 | null | 省略 |
|---|---|---|---|
| `net_sales` | number / null の配列 |  |  |
| `gross_profit` | number / null の配列 |  |  |
| `operating_income` | number / null の配列 |  |  |
| `ordinary_income` | number / null の配列 |  |  |
| `net_income` | number / null の配列 |  |  |

### StockFinancialRow

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | string |  |  |
| `label` | string |  |  |
| `unit` | `money` / `per_share` |  |  |
| `role` | `item` / `subtotal` / `total` / `grand` |  |  |
| `kind` | `pick` / `rest` |  |  |
| `elements` | string の配列 |  |  |
| `heads` | [StockFinancialHead](#stockfinancialhead) の配列 |  |  |
| `cells` | [StockFinancialCell](#stockfinancialcell) / null の配列 |  |  |

### StockFinancialSeries

| キー | 型 | null | 省略 |
|---|---|---|---|
| `net_sales` | number / null の配列 | ○ | ○ |
| `gross_profit` | number / null の配列 | ○ | ○ |
| `operating_income` | number / null の配列 | ○ | ○ |
| `ordinary_income` | number / null の配列 | ○ | ○ |
| `net_income` | number / null の配列 | ○ | ○ |
| `current_assets` | number / null の配列 | ○ | ○ |
| `noncurrent_assets` | number / null の配列 | ○ | ○ |
| `total_assets` | number / null の配列 | ○ | ○ |
| `current_liabilities` | number / null の配列 | ○ | ○ |
| `noncurrent_liabilities` | number / null の配列 | ○ | ○ |
| `total_liabilities` | number / null の配列 | ○ | ○ |
| `net_assets` | number / null の配列 | ○ | ○ |
| `operating_cf` | number / null の配列 | ○ | ○ |
| `investing_cf` | number / null の配列 | ○ | ○ |
| `financing_cf` | number / null の配列 | ○ | ○ |
| `cash_end` | number / null の配列 | ○ | ○ |

### StockFinancialTable

| キー | 型 | null | 省略 |
|---|---|---|---|
| `consolidated` | boolean | ○ |  |
| `basis` | `連結` / `個別` / `連結・個別` |  |  |
| `accounting_standards` | `JPGAAP` / `IFRS` / `USGAAP` の配列 |  |  |
| `periods` | [StockFinancialPeriod](#stockfinancialperiod) の配列 |  |  |
| `summary` | `general` / `ifrs` / `financial` / `bank` / `plain` / `full` |  |  |
| `rows` | [StockFinancialRow](#stockfinancialrow) の配列 |  |  |

### StockFinancials

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `statement` | `BS` / `PL` / `CF` |  |  |
| `cumulative` | boolean |  |  |
| `unit` | `JPY` |  |  |
| `consolidated` | boolean | ○ |  |
| `basis` | `連結` / `個別` / `連結・個別` |  |  |
| `accounting_standards` | `JPGAAP` / `IFRS` / `USGAAP` の配列 |  |  |
| `periods` | [StockFinancialPeriod](#stockfinancialperiod) の配列 |  |  |
| `summary` | `general` / `ifrs` / `financial` / `bank` / `plain` / `full` |  |  |
| `rows` | [StockFinancialRow](#stockfinancialrow) の配列 |  |  |
| `earlier` | [StockFinancialTable](#stockfinancialtable) の配列 |  |  |
| `empty` | null | ○ |  |
| `chart` | [StockFinancialChart](#stockfinancialchart) |  |  |

### StockFinancialsNone

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `statement` | `BS` / `PL` / `CF` |  |  |
| `cumulative` | boolean |  |  |
| `unit` | `JPY` |  |  |
| `consolidated` | boolean |  |  |
| `basis` | `連結` / `個別` |  |  |
| `accounting_standards` | `JPGAAP` / `IFRS` / `USGAAP` の配列 |  |  |
| `periods` | [StockFinancialPeriod](#stockfinancialperiod) の配列 |  |  |
| `rows` | [StockFinancialRow](#stockfinancialrow) の配列 |  |  |
| `summary` | null | ○ |  |
| `earlier` | [StockFinancialTable](#stockfinancialtable) の配列 |  |  |
| `empty` | [StockFinancialEmpty](#stockfinancialempty) |  |  |
| `chart` | [StockFinancialChart](#stockfinancialchart) |  |  |

### StockHit

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `market` | string | ○ |  |

### StockHolderPoint

| キー | 型 | null | 省略 |
|---|---|---|---|
| `date` | string | ○ |  |
| `ratio` | number | ○ |  |

### StockHolders

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `large_holders` | [StockLargeHolder](#stocklargeholder) の配列 |  |  |
| `major_shareholders` | [MajorShareholders](#majorshareholders) | ○ |  |
| `treasury` | [StockTreasury](#stocktreasury) | ○ |  |

### StockLargeHolder

| キー | 型 | null | 省略 |
|---|---|---|---|
| `filer_edinet_code` | string | ○ |  |
| `filer_name` | string | ○ |  |
| `holding_ratio` | number | ○ |  |
| `holding_ratio_prev` | number | ○ |  |
| `obligation_date` | string | ○ |  |
| `file_date` | string |  |  |
| `purpose` | string | ○ |  |
| `history` | [StockHolderPoint](#stockholderpoint) の配列 |  |  |

### StockLendingFee

| キー | 型 | null | 省略 |
|---|---|---|---|
| `per_day` | number |  |  |
| `max_per_day` | number |  |  |

### StockMargin

| キー | 型 | null | 省略 |
|---|---|---|---|
| `margin_type` | string | ○ |  |
| `alerts_date` | string | ○ |  |
| `alert` | [StockMarginAlert](#stockmarginalert) | ○ |  |
| `balance` | [StockMarginBalance](#stockmarginbalance) | ○ |  |
| `short_reports` | [StockShortReport](#stockshortreport) の配列 |  |  |
| `lending_fees_date` | string | ○ |  |
| `lending_fee` | [StockLendingFee](#stocklendingfee) | ○ |  |

### StockMarginAlert

| キー | 型 | null | 省略 |
|---|---|---|---|
| `app_date` | string |  |  |
| `pub_date` | string |  |  |
| `reg_class` | string |  |  |
| `restricted` | boolean |  |  |
| `daily_publication` | boolean |  |  |
| `monitoring` | boolean |  |  |
| `restricted_by_jsf` | boolean |  |  |
| `precaution_by_jsf` | boolean |  |  |
| `unclear_or_sec_on_alert` | boolean |  |  |

### StockMarginBalance

| キー | 型 | null | 省略 |
|---|---|---|---|
| `app_date` | string |  |  |
| `pub_date` | string | ○ |  |
| `short_vol` | number | ○ |  |
| `long_vol` | number | ○ |  |
| `short_std_vol` | number | ○ |  |
| `short_neg_vol` | number | ○ |  |
| `long_std_vol` | number | ○ |  |
| `long_neg_vol` | number | ○ |  |
| `ratio` | number | ○ |  |

### StockMetrics

| キー | 型 | null | 省略 |
|---|---|---|---|
| `per` | number | ○ |  |
| `pbr` | number | ○ |  |
| `dividend_yield` | number | ○ |  |
| `roe` | number | ○ |  |
| `equity_ratio` | number | ○ |  |

### StockModelSummary

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `currentFy` | string | ○ |  |
| `fiscalYearEndMonth` | integer | ○ | ○ |
| `nextQuarterId` | string | ○ | ○ |
| `nextQuarterActual` | number / null の辞書 | ○ | ○ |
| `market` | オブジェクト | ○ |  |
| `actualQuarters` | [SummaryQuarter](#summaryquarter) の配列 |  |  |
| `guidance` | オブジェクト | ○ |  |
| `models` | [SummaryModelItem](#summarymodelitem) の配列 |  |  |

### StockNextEarnings

| キー | 型 | null | 省略 |
|---|---|---|---|
| `date` | string | ○ |  |
| `fq` | string | ○ |  |

### StockOverview

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `market` | string | ○ |  |
| `sector33` | string | ○ |  |
| `quote` | [StockQuote](#stockquote) | ○ |  |
| `next_earnings` | [StockNextEarnings](#stocknextearnings) | ○ |  |
| `metrics` | [StockMetrics](#stockmetrics) |  |  |
| `margin` | [StockMargin](#stockmargin) |  |  |

### StockQuote

| キー | 型 | null | 省略 |
|---|---|---|---|
| `date` | string |  |  |
| `close` | number |  |  |
| `change` | number | ○ |  |
| `change_pct` | number | ○ |  |
| `market_cap` | number | ○ |  |

### StockRegion

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | string |  |  |
| `label` | string |  |  |
| `is_domestic` | boolean | ○ |  |
| `kind` | `region` / `subtotal` |  |  |
| `values` | integer / null の配列 |  |  |
| `share` | number / null の配列 |  |  |
| `yoy` | number / null の配列 |  |  |

### StockRegionOverseas

| キー | 型 | null | 省略 |
|---|---|---|---|
| `values` | integer / null の配列 |  |  |
| `share` | number / null の配列 |  |  |

### StockRegionPeriod

| キー | 型 | null | 省略 |
|---|---|---|---|
| `period_start` | string | ○ |  |
| `period_end` | string |  |  |
| `label` | string |  |  |
| `period_type` | `FY` / `Q1` / `Q2` / `Q3` |  |  |
| `status` | `parsed` / `omitted_domestic_90` / `in_segments` / `no_table` / `failed` / `mismatch` |  |  |
| `source_label` | `有報` |  |  |
| `doc_id` | string |  |  |
| `submitted_at` | string | ○ |  |
| `accounting_standard` | `JPGAAP` / `IFRS` / `USGAAP` | ○ |  |
| `irregular` | boolean |  |  |

### StockRegionTotal

| キー | 型 | null | 省略 |
|---|---|---|---|
| `values` | integer / null の配列 |  |  |

### StockRegions

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `consolidated` | boolean |  |  |
| `periods` | [StockRegionPeriod](#stockregionperiod) の配列 |  |  |
| `regions` | [StockRegion](#stockregion) の配列 |  |  |
| `overseas` | [StockRegionOverseas](#stockregionoverseas) |  |  |
| `total` | [StockRegionTotal](#stockregiontotal) |  |  |

### StockSegment

| キー | 型 | null | 省略 |
|---|---|---|---|
| `key` | string |  |  |
| `label` | string |  |  |
| `kind` | `bottom` / `segment` |  |  |
| `values` | [StockSegmentValues](#stocksegmentvalues) |  |  |
| `margin` | number / null の配列 |  |  |
| `yoy` | [StockSegmentYoy](#stocksegmentyoy) |  |  |
| `roa` | number / null の配列 |  |  |

### StockSegmentItemLabels

| キー | 型 | null | 省略 |
|---|---|---|---|
| `seg_net_sales` | string | ○ | ○ |
| `seg_external_sales` | string | ○ | ○ |
| `seg_profit` | string | ○ | ○ |
| `seg_assets` | string | ○ | ○ |

### StockSegmentPeriod

| キー | 型 | null | 省略 |
|---|---|---|---|
| `period_start` | string |  |  |
| `period_end` | string |  |  |
| `label` | string |  |  |
| `period_type` | `FY` / `Q1` / `Q2` / `Q3` |  |  |
| `source` | `tdnet` / `edinet` / `tdnet_pdf` |  |  |
| `source_label` | `有報` / `半期報` / `四半期報` / `短信` |  |  |
| `doc_id` | string |  |  |
| `submitted_at` | string | ○ |  |
| `accounting_standard` | `JPGAAP` / `IFRS` / `USGAAP` | ○ |  |
| `restated_by` | string | ○ |  |
| `irregular` | boolean |  |  |

### StockSegmentValues

| キー | 型 | null | 省略 |
|---|---|---|---|
| `seg_net_sales` | number / null の配列 | ○ | ○ |
| `seg_external_sales` | number / null の配列 | ○ | ○ |
| `seg_profit` | number / null の配列 | ○ | ○ |
| `seg_assets` | number / null の配列 | ○ | ○ |

### StockSegmentYoy

| キー | 型 | null | 省略 |
|---|---|---|---|
| `seg_net_sales` | number / null の配列 | ○ | ○ |
| `seg_external_sales` | number / null の配列 | ○ | ○ |
| `seg_profit` | number / null の配列 | ○ | ○ |

### StockSegments

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string | ○ |  |
| `view` | `annual` / `quarterly` |  |  |
| `consolidated` | boolean |  |  |
| `other_view_available` | boolean |  |  |
| `item_labels` | [StockSegmentItemLabels](#stocksegmentitemlabels) |  |  |
| `periods` | [StockSegmentPeriod](#stocksegmentperiod) の配列 |  |  |
| `segments` | [StockSegment](#stocksegment) の配列 |  |  |

### StockShortReport

| キー | 型 | null | 省略 |
|---|---|---|---|
| `calc_date` | string |  |  |
| `disc_date` | string |  |  |
| `seller` | string | ○ |  |
| `client` | string | ○ |  |
| `fund` | string | ○ |  |
| `ratio` | number |  |  |
| `shares` | number | ○ |  |

### StockTranscript

| キー | 型 | null | 省略 |
|---|---|---|---|
| `doc_id` | string |  |  |
| `source` | `logmi` |  |  |
| `code` | string |  |  |
| `company_name` | string | ○ |  |
| `title` | string |  |  |
| `subtitle` | string | ○ |  |
| `label` | string |  |  |
| `published_at` | string |  |  |
| `held_on` | string | ○ |  |
| `url` | string |  |  |
| `attribution` | string |  |  |
| `tags` | string の配列 |  |  |
| `sections` | [TranscriptSection](#transcriptsection) の配列 |  |  |

### StockTreasury

| キー | 型 | null | 省略 |
|---|---|---|---|
| `report_month` | string | ○ |  |
| `issued_shares` | integer | ○ |  |
| `treasury_shares` | integer | ○ |  |
| `treasury_ratio` | number | ○ |  |
| `active` | [StockBuybackResolution](#stockbuybackresolution) の配列 |  |  |

### SummaryModelItem

| キー | 型 | null | 省略 |
|---|---|---|---|
| `model_key` | string |  |  |
| `revision` | integer |  |  |
| `saved_at` | string |  |  |
| `creator_ai` | string | ○ |  |
| `author_ai` | string | ○ |  |
| `as_of_date` | string | ○ |  |
| `currentFy` | string | ○ |  |
| `nextQuarter` | number / null の辞書 | ○ | ○ |
| `annual` | number / null の辞書 |  |  |
| `valuation` | オブジェクト |  |  |
| `errors` | integer |  |  |
| `warnings` | integer |  |  |

### SummaryQuarter

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | string |  |  |
| `fy` | string | ○ | ○ |
| `consolidated` | boolean | ○ | ○ |
| `values` | number / null の辞書 |  |  |

### SupplyCapacity

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | string |  |  |
| `materials` | string の配列 |  |  |
| `label` | string |  |  |
| `unit` | string |  |  |
| `as_of` | string |  |  |
| `source` | string |  |  |
| `url` | string | ○ |  |
| `note` | string | ○ |  |
| `rows` | [string, number] の配列 |  |  |

### SupplyCompanies

| キー | 型 | null | 省略 |
|---|---|---|---|
| `sources` | [SupplySource](#supplysource) の辞書 |  |  |
| `companies` | [SupplyCompany](#supplycompany) の配列 |  |  |
| `makes` | [SupplyMake](#supplymake) の配列 |  |  |
| `capacities` | [SupplyCapacity](#supplycapacity) の配列 |  |  |
| `trade` | [SupplyTrade](#supplytrade) の配列 |  |  |

### SupplyCompany

| キー | 型 | null | 省略 |
|---|---|---|---|
| `id` | string |  |  |
| `name` | string |  |  |
| `code` | string | ○ |  |
| `status` | `listed` / `private` / `foreign` |  |  |
| `parent_id` | string | ○ |  |
| `owners` | [string, number] の配列 |  |  |
| `note` | string | ○ |  |
| `source` | string | ○ |  |

### SupplyGraph

| キー | 型 | null | 省略 |
|---|---|---|---|
| `materials` | [Material](#material) の配列 |  |  |
| `flows` | [string, string] の配列 |  |  |
| `returns` | [string, string] の配列 |  |  |

### SupplyMake

| キー | 型 | null | 省略 |
|---|---|---|---|
| `company` | string |  |  |
| `material` | string |  |  |
| `source` | string | ○ |  |

### SupplySource

| キー | 型 | null | 省略 |
|---|---|---|---|
| `title` | string |  |  |
| `url` | string | ○ |  |
| `checked` | string |  |  |

### SupplyTrade

| キー | 型 | null | 省略 |
|---|---|---|---|
| `seller` | string |  |  |
| `buyer` | string |  |  |
| `source` | string | ○ |  |

### TopixSeries

| キー | 型 | null | 省略 |
|---|---|---|---|
| `t` | string の配列 |  |  |
| `c` | number の配列 |  |  |

### TradeCountry

| キー | 型 | null | 省略 |
|---|---|---|---|
| `code` | string |  |  |
| `name` | string |  |  |
| `value` | number |  |  |
| `share` | number |  |  |

### TranscriptSection

| キー | 型 | null | 省略 |
|---|---|---|---|
| `name` | string |  |  |
| `text` | string |  |  |
