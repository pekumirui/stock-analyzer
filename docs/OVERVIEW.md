# 全体像

日本株の株価・決算・適時開示・EDINET 書類・月次 KPI・素材統計を 1 台の VPS に集め、ブラウザと MCP から読む個人用の株式分析ツールである。ユニットと nginx は [システム構成](overview/system.md)、import の依存は [モジュールの依存](overview/modules.md)（どちらも生成）にある。

## 外部データ

外部データは用途ごとに取得元を分ける。取り込んだものは `stock.db` と `data/` に入り、一部は OneDrive へ退避する。

| 取得元 | 取り込むデータ | 主な実装 |
|---|---|---|
| J-Quants API V2（Standard） | 上場銘柄マスタ、日足四本値、TOPIX、財務サマリ、決算発表予定、信用規制・日々公表残高、信用取引残高、公表指数、業種別の空売り代金、空売り残高の報告 | `app/market/jquants.py`, `jobs/market/run_batch.py` |
| TDnet | 決算短信 XBRL・原文 HTML、月次 PDF、決算説明資料 PDF、業績や株価に関わる種類の適時開示 PDF（種類は [`docs/jobs/corpus.md`](jobs/corpus.md)）、種類で選ばずに残す適時開示 PDF | `jobs/xbrl/tdnet_xbrl_r2.py`, `jobs/monthly/tdnet_monthly_r2.py`, `jobs/market/tdnet_briefing_r2.py`, `jobs/corpus/timely.py`, `jobs/corpus/timely_pdf.py` |
| EDINET API v2 | 提出者コード、有報・半期報・四半期報の財務3表とセグメント・大株主、大量保有報告書、公開買付け、自己株券買付状況報告書 | `jobs/edinet/` |
| 会社の IR ページ・eir-parts | 月次 KPI の HTML・Excel・JSON、決算説明資料 PDF | `jobs/monthly/ir_monthly_*.py`, `jobs/market/homepage_briefing.py` |
| ログミーファイナンス（`LOGMI_EMAIL`・`LOGMI_PASSWORD`） | 決算説明会・個人投資家向け説明会の書き起こし（会員でログイン。過去分は手動） | `jobs/corpus/logmi.py`, `tools/logmi/backfill.py` |
| IRBANK API（`IRBANK_API_KEY`） | TDnet の掲載期間を過ぎた過去の決算短信 PDF・適時開示の一覧と PDF（手動バックフィル。短信 PDF の取り直し（KAB-572）・適時開示の過去一覧の穴埋め（KAB-1026）・適時開示の PDF の過去分（KAB-935）は cron） | `jobs/xbrl/tdnet_pdf_ingest.py`, `tools/corpus/timely_irbank.py`, `jobs/corpus/timely_list_irbank.py`, `jobs/corpus/timely_pdf_irbank.py` |
| Gemini Decisions API | 決算短信の添付資料の採点（見通し・価格転嫁・コストの重さ）。`stock.db` でなく `data/lake/` に置き、画面に出さない（[レイク](jobs/lake.md)）。論文が市場予想に関係するかの判定と札（無料枠。[論文ライブラリ](jobs/literature.md)） | `jobs/lake/tanshin_decisions.py`, `jobs/literature/literature.py` |
| Gemini の埋め込み | 論文の題名と要旨から、内容の近い論文を選ぶ（`gemini-embedding-2`。無料枠。[論文ライブラリ](jobs/literature.md)） | `jobs/literature/literature.py` |
| arXiv | 市場予想の論文の書誌・要旨・本文（Web 版。無ければ PDF）・図。`stock.db` でなく `data/literature/` に置く | `jobs/literature/literature.py` |
| OpenAlex（`OPENALEX_API_KEY`） | 一流誌・国際会議・NBER・人工知能学会論文誌の論文の書誌・要旨・PDF と、論文どうしの引用。1 日 $1 の無料枠（[論文ライブラリ](jobs/literature.md)） | `jobs/literature/literature.py` |
| ジャパンリンクセンター（JaLC）の REST API | 日本の学会の論文の書誌。要旨は返らない（[論文ライブラリ](jobs/literature.md)） | `jobs/literature/literature.py` |
| J-STAGE（Web API と PDF） | 一覧に載せる日本の学会の論文のうち、OpenAlex に無いものの PDF。持ち主が取った許可の条件で、1 日 25 本まで（[論文ライブラリ](jobs/literature.md)） | `jobs/literature/literature.py` |
| Claude（Message Batches、`claude -p`） | Web 版の無い論文の PDF の書き起こし。過去分が済むまで cron では流さない（[論文ライブラリ](jobs/literature.md)） | `app/literature/batch.py`, `tools/literature/bulk_convert.py` |
| e-Stat・経済産業省 | 生産動態統計、石油統計、貿易統計 | `jobs/supply/material_stats.py` |
| 株探・Yahoo Finance・Frankfurter（ECB） | 夜間 PTS ランキング、1 分足（直近 7 日）、EUR 基準の為替レート | `jobs/market/pts_snapshot.py`, `jobs/market/intraday_1m.py`, `jobs/fx_rates.py` |
| FRED（セントルイス連銀。ALFRED の版） | 米金利・VIX・原油・銅・米 CPI・雇用・半導体生産、日本の長期金利・GDP・輸出（改定前の版も持つ） | `jobs/fred.py` |
| 日本銀行（時系列統計データ検索サイトの API） | マネタリーベース・短観・企業物価・マネーストック。系列は `config/macro/boj_series.json` | `jobs/boj.py` |
| 日本証券金融（日証金） | 東証の品貸料（逆日歩）と、貸借取引の申込停止の銘柄。直近の分だけが配られるので、毎晩 1 日分ずつ貯める | `app/market/lending_fees.py`, `app/market/lending_stops.py`, `jobs/market/run_batch.py` |
| 日本工作機械工業会 | 工作機械受注の速報と確報（内需の業種別、外需の国と地域別、販売額、受注残高。号ごとに持つ） | `jobs/jmtba.py` |
| 会社の IR ページ（Excel） | 会社が決算ごとに出す Dataset・ファクトブック（業種別の取扱高・顧客数・単価、コスト内訳の実額など）。原本を版ごとに残し、MCP がセル番地つきの表で返す。銘柄は `config/market/company_excel.json` | `jobs/market/company_excel.py` |

開示の文章（短信の添付資料、有報の章、適時開示、説明会の書き起こし）は `stock.db` とは別の `data/corpus/corpus.db` に章ごとに置き、採点と全文検索の入力にする（[コーパス](jobs/corpus.md)）。決算説明資料 PDF のページ目次・全文検索の索引は `data/corpus/briefings.db` に置き、画面の串刺し検索・目次表示と MCP・分析ツールから読む（`jobs/market/briefing_index.py`）。

## J-Quants V2 の取込方針

調整後株価は API で取り直さず、DB の調整前四本値と `adj_factor` から計算し直す（`app/market/adjust.py`）。取り直すと契約プランの取得期間より前の日足を失うため。

## 分析ロジック

指標・RS ランク・ステージ・決算後パフォーマンスは `app/market/analytics.py`、閾値と期間は `app/config.py` の `STAGE_PARAMS` と `EARNINGS_PARAMS`。

### 52 週高値・安値

画面・指標・ステージ判定・MCP のどれも同じ定義を使う（KAB-896）。期間は `app/config.py` の `SPAN_52W_DAYS` だけに置き、境目の日は `tests/market/test_high_low_52w.py` が全部の場所で確かめる。

- 52 週高値は、当日を含む 364 日（基準日 − 364 日 以降）の `adj_high` の最大。52 週安値は同じ期間の `adj_low` の最小
- 新高値は、当日の `adj_high` が前日までの同じ期間の最高値を上回った銘柄。新安値は逆。同値は数えない
- 上場からの日数に下限は無い。比べる前日の無い上場初日は、新高値・新安値に数えない

### 直近の実績の決算

どの画面・指標・財務モデル・MCP も `app/market/analytics.py` の `report_order` で選ぶ（KAB-958）。期末の日が先で、年度末の日は後に見る。年度末を先に見ると、決算期を早めた会社で、新しい本決算より前の年度の 3Q が選ばれるため。ほかの場所に並べ方を書くと `tests/nonfunctional/test_report_order_single.py` が落ちる。

### ミネルヴィニのステージ判定

`Stage 3` を `Stage 1` より先に判定する。上昇を終えた天井圏で 200 日線に沿って横ばいになった銘柄を、底固めと誤判定しないため。

### 決算日からの相対パフォーマンス

基準値（`base_price`）は、決算発表後に市場で実際に買える最初の価格とする。発表前の始値と、ストップ高・ストップ安で張り付いた買えない価格は使わない。発表時刻ごとの選び方は `compute_earnings_events` と `tests/market/test_earnings_minute_base.py`。

発表時刻ちょうどの 1 分足の始値は発表前の値なので使わない（KAB-646。`63010` の 14:30 の発表は、14:30 の足の始値 6,780 が発表前、14:31 の足の始値 6,521 が発表後の最初の値）。1 分足は 2026-10-20 から（[株価・決算の取込](jobs/market.md) の「分足」）で、それより前の決算は当日の終値のまま。

比例配分の約定だけの日と、寄った直後に張り付いて四本値が同値になった日は、日足では区別できない。どちらも張り付きとみなして基準日を先送りする（`app/market/price_limit.py`）。

## ホスティングと SQLite 運用

本番は KAGOYA VPS 1 台とローカルの SQLite（`stock.db`）で動かす。マネージド RDB の小規模プランには複数年分の全銘柄日足と XBRL ファクトが収まらず、バッチの大量書き込みのネットワーク往復も重い。そこでアプリとバッチが同じ SSD の `stock.db` と `data/` を直接読み書きする。SQLAlchemy なので `DATABASE_URL` を差し替えれば外部 RDB にもつながる。Web ワーカーと cron のジョブが同じ `stock.db` を共有するので、接続とロックの扱いは `app/db.py` に集める。

値の列挙と参照はアプリ側で縛る（`app/models.py` の Enum と列の `info={"ref": ...}`）。DB の CHECK・FK は、新しく作るテーブルか、別の理由で作り直すときだけ付ける。本番は止めて作り直すには大きく、`stocks` への参照には本番に違反が多い。外部が決める値（J-Quants・EDINET のコード、Claude の読み取り結果）は列挙にしない。列挙を足す前に本番で実際の値を数える（列挙外が 1 行でもあると ORM の読み出しが落ちる）。

## 対象外

以下の項目は現時点では実装しない。

- 米国株など日本株以外の市場データの取込
- Stage 2 移行や業績予想修正の外部通知（LINE・メール）
- PostgreSQL などの外部 RDB を使った本番運用
