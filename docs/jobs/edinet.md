# 取込と保存の規則: EDINET

EDINET API v2（`EDINET_API_KEY`）と金融庁の EDINET コードリスト（キー不要）から、TDnet・J-Quants に無い法定開示を取るときの判断の正本。財務 XBRL は TDnet の短信と同じ `app/xbrlp` で読む（[XBRL の取込](xbrl.md)）。ジョブの時刻・引数は自動生成の [ジョブ設計](gen/edinet.md)、書類種別ごとに書く表は [データの流れ](../dataflow/edinet.md)、表・列は [スキーマ](../schema/edinet.md)。取る書類種別は `app/edinet/` の各モジュール（`xbrl.py` の `DEFAULT_DOC_TYPES`、`buybacks.py`・`tender_offers.py`・`large_holdings.py` の `DOC_TYPES`）、縦覧期間は同じモジュールの `KEEP_YEARS` と `archive.py` の `_KEEP_YEARS`。

## 全体構成と対象書類

有価証券届出書・発行登録書など（`010`〜`110`）、臨時報告書（`180`）、親会社等状況報告書（`200`〜`210`）は一覧だけ残し、本文は取らない。募集・売出しの手続き、事由ごとの自由記述 1 つ、非上場の親会社の開示で、業績・株主の分析に使わないため。

## 共通基盤

`app/edinet_wrapper/` は vendor なので改変しない。ジョブ側の共通処理は `app/edinet/client.py`。

### 提出者

コードリストで `edinet_filers` と `stocks.edinet_code` を作る（`app/edinet/codes.py`）。TOKYO PRO Market の銘柄は EDINET コードが無く、ETF・ETN は運用会社の EDINET コードしか無いので、どちらも `NULL` にする。

### 書類一覧

- 取下げ・不開示・メタデータの修正は、その事象の日の一覧に同じ `doc_id` で再掲される。元の行を消さずに残すため、主キーは `(doc_id, file_date)`。
- 大量保有（`350`・`360`）と公開買付け（`240`〜`340`）の一覧の `sec_code` は、対象銘柄でなく提出者のもの。対象銘柄は各パーサが本文から取る。
- 取り直す日と確定の判定は `app/edinet/documents.py`、事後の事象を各表へ伝える規則は同じファイルの `apply_events`。

### 書類の ZIP

ZIP は `app/edinet/archive.py` の `download` が探す。手元の `data/edinet` にあればそれを読む。手元に無く（移動の設定で OneDrive へ移したなど）、縦覧期間切れか EDINET が 404 で、退避の記録があれば OneDrive から読む。OneDrive から読んだ ZIP は手元に戻さない。

## 書類種別ごとの取込規則

### 有報・半期報の財務 XBRL

対象の選び方とメタデータは `app/edinet/xbrl.py`。直らない欠損（404）は `failed` で終了コード `0`、5xx は `1`。

#### 1 書類だけ読み直す

`--doc-id <書類管理番号> --reparse` で、その 1 件だけ読み直す。指紋（`raw_sha256`）は記録するだけで判定に使わないので、`--reparse` が要る。別の書類の一式が入った ZIP は、先に `config/xbrl/zip_manifest_only.json` に載せる（KAB-592）。

```bash
python jobs/edinet/edinet_xbrl.py --doc-id S100W2KO --reparse
```

#### 前年度欄を残す（KAB-662）

当期以外の context は、次元の無い本表の数値（`jpcrp_cor` 以外）だけ残す（`app/edinet/xbrl.py` の `keep_fact`）。会計基準を変えた会社の過去の期を、後の書類の前年度欄で組み直すため（[XBRL の取込](xbrl.md)「財務3表」、KAB-654）。`jpcrp_cor` の「主要な経営指標等の推移」は、基準を変えた年に古い基準の年度も並ぶので捨てる。

KAB-662 より前に読んだ書類には前年度欄が無い。1 年前の期と会計基準が違う書類だけ読み直すには `--restating` を付ける。おおむね 2018 年以前の IFRS の書類は、値が `jpcrp_cor` の推移表にしか無いので、読み直しても前年度欄は増えない。

```bash
python jobs/edinet/edinet_xbrl.py --restating
```

#### TDnet 短信 XBRL との住み分け

TDnet の短信 XBRL（`source='tdnet'`）とは上書きし合わず、同じ期でも別の行で持つ。`statements` は発表直後の短信と粒度もタイミングも違うので、EDINET からは書かない（`tests/nonfunctional/test_statements_writers.py`）。財務 3 表で出どころを合わせる規則は `app/xbrl/three_statements.py`。

#### タクソノミが足りないとき

タクソノミは足りない分だけ自動で落とす（[XBRL の取込](xbrl.md)「ZIP とタクソノミ」）。新しい年度の版は手で足さなくてよい。ホストの障害などで `failed` が残ったら読み直す。

```bash
python jobs/edinet/edinet_xbrl.py --retry-failed
```

### 有報の地域ごとの情報（KAB-687）

「地域ごとの情報」は XBRL に数字として無く、表（TextBlock）でだけ載る。`app/xbrl/geo_regions.py` が規則で読み、`app/edinet/geo_regions.py` が入れる。半期報にはほぼ載らないので有報だけ読む。状態の意味は [スキーマ](../schema/xbrl.md) の `xbrl_geo_status`。

読み取りの規則を変えたら、ZIP の見本で `python tools/geo_regions/measure.py <ZIP のフォルダ> --out <md>` を流し、状態の件数と照合の率が下がらないことを確かめる。

### 有報の大株主の状況・所有者別状況

正規化は `app/xbrl/shareholders.py`。所有者別の比率は小数（`0.2780` が 27.80%）で持つ。

### 大量保有報告書

読み取りは `app/edinet/large_holdings.py`、画面向けの引き方は `app/holders.py`。後から古い時点の報告書を訂正しても、報告義務発生日の新しい報告書を現在の保有として残す（KAB-647）。

#### 報告義務発生日の誤記補正

提出者が年を取り違えて未来の日付を書き、訂正も出さない事例がある（KAB-372）。確かめた誤記は `config/large_holding_date_fixes.json` に `doc_id` と正しい `obligation_date` を載せ、`python jobs/edinet/edinet_large_holdings.py --reparse-fixes` で反映する。未登録の未来日は通常実行が `WARNING edinet lvh obligation-date-future` を出す。

### 自己株券買付状況報告書

読み取りは `app/edinet/buybacks.py`。株主総会と取締役会の決議は同じ枠のことも別の枠のこともあるので、月次・累計は決議枠の和でなく、その月に動いた行の合計（累計は最大値）にする。決議ごとの内訳は `edinet_buyback_resolutions` に持つ。

### 公開買付け

買付者と対象会社が別々に書類を出すので、書類ごとの行（`edinet_tender_offer_docs`）を案件 1 行（`edinet_tender_offers`）に束ねる。公開買付報告書（`270`）と意見表明報告書（`290`）には届出書（`240`）への `parent_doc_id` が入らない。束ね方は `app/edinet/tender_offers.py` の `refresh_offers`。

## 運用

### cron とログ

直らない欠損（縦覧期間切れ・404）は DB に `failed` を残して終了コード `0`、通信障害（5xx・タイムアウト）とパース失敗は `1` にして Slack に通知させる。

### EDINET のメンテ

金融庁は日曜深夜や四半期末に API を止め、`503` を返す。ジョブは `app/edinet/client.py` の `skip_on_maintenance` で 1 行の `WARN` を出して終了コード `0` で抜ける。翌日以降の通常実行が一覧を取り直すので、手で埋めなくてよい。

### ZIP の退避と過去分の取り直し

日次の `jobs/ops/backup_data.py` が `data/edinet` の ZIP を OneDrive へ写す。手元からは消さない（KAB-717）。ディスクが埋まってきたら `BACKUP_OFFSITE_MOVE=1` で OneDrive へ移す動き（KAB-439）に戻す（[SQLite バックアップ](../DESIGN_backup.md)）。移した ZIP は縦覧期間が切れても `download` が OneDrive から読むので、読み直せる。まとめて手元に戻すときは `app/edinet/archive.py` の `rclone_copy` で種別のフォルダごと戻してからジョブを流す。

### 初回投入の手順

空の環境では、銘柄マスタ（`run_batch.py`）が入った状態で次の順に流す。

```bash
python jobs/edinet/edinet_codes.py
python jobs/edinet/edinet_documents.py --backfill-years 5
```

そのあとは日次の cron が `--limit` 件ずつ消化する。まとめて全件読むときは、各ジョブ（`edinet_xbrl.py`・`edinet_large_holdings.py`・`edinet_buybacks.py`・`edinet_tender_offers.py`）に `--limit 0` を付けて手で流す。
