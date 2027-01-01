# 取込と保存の規則: XBRL

決算短信 XBRL、EDINET の有報・半期報・四半期報 XBRL、過去の決算短信 PDF を取り込み、正規化し、財務 3 表にまとめるときの判断の正本。システム全体は [全体像](../OVERVIEW.md)、実装の約束は [AGENTS.md](../../AGENTS.md)。ジョブの順番・引数は自動生成の [ジョブ設計](gen/xbrl.md)、表・列は [スキーマ](../schema/xbrl.md)、どのジョブがどの表を書くかは [データの流れ](../dataflow/xbrl.md)、状態列は [状態の遷移](../schema/states.md)、EDINET 側は [EDINET の取込](edinet.md)、画面と API は [銘柄](../screen/stock.md)。

不明点は推測で仕様を変えない。勘定科目のマッピングは会計の知識に依存するので、「初期定義（最小セット）」に無い科目は人に聞いてから足す。

## 全体

### 決めたこと

1. TDnet の短信 iXBRL（`source='tdnet'`）と EDINET の有報・半期報・四半期報（`source='edinet'`、KAB-73）は、同じパーサ・正規化・マッピングを使う。EDINET 側の取得と fact の絞り込みは [EDINET の取込](edinet.md)「有報・半期報の財務 XBRL」。
2. XBRL 層の企業キーは 5 桁の証券コードだけ。`stocks.edinet_code` は結合に使わない（[EDINET の取込](edinet.md)「提出者」）。短信は `stocks` にあるコードだけ、EDINET は開示時点のコードで、上場廃止で `stocks` に無いこともある（[EDINET の取込](edinet.md)「証券コードの紐付け」、KAB-80）。
3. 生データ層と正規化層は本 DB に同居させる。別ファイルに分けるのは行数が問題になってから。
4. 決算速報の正本は `statements`。短信 XBRL からは同じ開示番号の行を足すか、値のある数値列だけを上書きする。J-Quants の行をまとめて消さず、突合で削除もしない（「statements との関係」）。決算表の修正履歴だけは `rev_source=xbrl` で `xbrl_financials` を直接読める。
5. 対象は短信（通期・四半期・中間・訂正）と業績・配当予想修正の iXBRL。正規化するのは BS・PL・CF の標準科目、EPS・配当・予想（KAB-47）、有報の指標（KAB-78）、セグメント（KAB-77）。インフラファンド専用の勘定科目は持たない。

### 禁止事項

- `stocks` と二重になる `companies` 表を作らない。`stocks.edinet_code` を必須にしない。
- 勘定科目を列に横持ちした表を作らない。
- マッピングは YAML に置き、Python に書かない。名前空間は URI の完全一致で引かない。
- マッピングに無い要素も捨てない。捨てるのは `XBRL_TEXT_MAX_CHARS` を超える長文の fact だけ（その要素にほかの fact が無ければ `xbrl_elements` の行もできない）。
- `xbrl_financials` に行を入れるのは正規化（`app/xbrl/normalize.py`）だけ。filing を消す・取り下げる・読み直しで失敗にするときは、その filing の行をまとめて消す。XBRL の数値で `statements` を書くのは `jobs/xbrl/xbrl_statements.py` だけ（`tests/nonfunctional/test_statements_writers.py`）。
- `app/xbrlp/` を改変してコンテキストの解釈を混ぜない。ラッパの `app/xbrl/` に書く。`Arelle` を依存に足さない。

## 取得と解析

### パーサ（`xbrlp`）

`Arelle` は 1 ファイルに数秒かかり、依存も増える。`xbrlp`（`https://gist.github.com/kawasin73/346ed6a24382a2b238e1ff0d10f3f40c`）は標準ライブラリだけで約 20 倍速く読めるので、`app/xbrlp/` にコピーして版を固定する。改変はネットワークから取らなくした `file_loader.py`（KAB-60）だけ。

### ZIP とタクソノミ

- 別の書類の一式が同梱された ZIP は、`config/xbrl/zip_manifest_only.json` に書類番号で載せる。規則で自動に見分けない（`5233` の訂正有報 `S100W2KO` に 2024-03 期の一式が入り、2020-03 期の値に混ざった。KAB-592）。読み方は `app/xbrl/zip_scope.py`。
- タクソノミは保存先（`XBRL_CACHE_DIR`）に無いファイルだけホストから一度落とす（KAB-628、`app/xbrl/parser.py`）。ホストに無い版（EDINET 2014-03-31 の `jpcrp`・`jppfs`、2016-02-29 の `jpsps`、2018-03-31 より前の `jpigp`。KAB-324）は落とせず、その filing は `failed` になる。ホストの障害なら `xbrl_parse.py --retry-failed` で戻る。保存先はホストから取り直せるのでバックアップしない。

### 解析の手順

手順は `app/xbrl/jobs.py`（`_plan_row`）・`app/xbrl/parser.py`・`app/xbrl/context.py`・`app/xbrl/presentation.py`。標準とみなす名前空間（`parser.py` の `STANDARD_NS_KEYS`）は確認なしに広げない。

## 正規化

### 標準勘定科目とマッピング

標準科目は `config/xbrl/std_items.yaml`、要素との対応は `config/xbrl/mappings/*.yaml`。`ns` には URI でなく `namespace_key` を書く（`tests/xbrl/test_mapping_yaml.py`）。YAML は正規化の前に毎回 DB へ入る（`jobs/xbrl/xbrl_normalize.py`）。未マッピングの要素は `xbrl_parse.py report-unmapped` で見て、マッピングは人に聞いてから足す。

### 初期定義（最小セット）

標準科目は `std_items.yaml` にあるものだけ。これ以外は聞いてから足す（合成が要る `interest_bearing_debt` も入れていない）。短信は BS・CF の薄い書類が多いので、`is_required` は `total_assets`・`net_sales`・`operating_income`・`net_income` だけに付ける。

- `capex_reported` は無形を含む発生ベースの額で、CF の `capex` とは別物。有報に丸めて書いた額（「221 億円」）も記載どおり入れる。
- 有報の `Prior1`〜`Prior4`、提出日現在の株数、セグメント別の従業員数、PER・配当性向・株主総利回りは取らない。
- `bps` に使う有報の `EquityToAssetRatioIFRSSummaryOfBusinessResults` は、名前に反してラベルが「１株当たり親会社所有者帰属持分」。

### IFRS・業種

- 要素名が `*IFRS` で終わるマッピングは、filing の基準が `JPGAAP` や空でも使う（KAB-55）。
- IFRS 会社の短信には日本基準の単体本表が同居する。IFRS の書類では `jppfs_*` を正規化に使わず、IFRS に対応の無い科目（経常利益など）は空にする（KAB-52）。
- 業種の差（銀行の経常収益、建設の完成工事高など）はマッピングの `priority` で吸収し、業種で分岐するコードを書かない。
- 売上高・営業収入・営業総収入を並べる会社（小売のフランチャイズ）は、XBRL も短信 PDF も合計の営業総収入を `net_sales` にする。`gross_profit` は売上総利益が先で、無い会社だけ営業総利益を使う（KAB-735）。ただし `net_sales` に営業総収入を選んだ書類は、売上と粗利の定義を揃えるため営業総利益を使う（`OPERATING_GROSS_PROFIT`、KAB-736）。

### 正規化の手順（`normalize`）

手順は `app/xbrl/normalize.py`。売上高・営業利益・経常利益・純利益の実績は、短信サマリーを本表より優先する。小売の営業収益と売上高の差や IFRS の 3 か月と累計の取り違えを避け、J-Quants の `statements` と値を揃えるため（KAB-375）。EDINET にはサマリーが無いので影響しない。

財務3表の主要科目（`LEGACY_PRIMARY_CODES`）の実績は書類に 1 行。連結の値があれば要素の優先順位に関わらず連結を採り、連結の要素が無い科目だけ個別の値を `is_consolidated=0` で入れる（KAB-903）。

### 営業利益に営業収益のタグを付けた開示（KAB-937）

会社が営業利益の欄に営業収益の要素（`OperatingRevenues`・`OperatingRevenuesIFRS`）を付けて出すことがある。営業収益は売上高より優先するので、そのままでは売上予想に営業利益が入り、営利予想が空になる。

- 原本で確かめた開示だけを `config/xbrl/revenue_tag_fixes.json` に載せ、開示番号・要素・値が一致した fact を営業利益として正規化する（`app/xbrl/normalize.py` の `_read_as`）。営業収益が正しい会社があるので、要素の優先順位は変えず、規則で自動に直さない。
- 一覧に無い開示で、同じ表（連単・期・今回か前回か）に営業収益とほかの売上の要素があり、営業利益の要素が無いものは、`WARNING xbrl revenue-tag-candidate` を出す（#alerts-batch）。売上は直さない。TDnet の PDF か、同じ会社の短信・有報の営業利益と照らし、営業利益なら一覧に足して正規化し直す。
- `revenue-tag-fix-mismatch` は、一覧にある開示の値が一覧と違う印。直さないので、原本を見て一覧を直す。

### セグメント注記

報告セグメントの売上・利益・資産は `xbrl_segments` に縦持ちで入れる（KAB-77、`app/xbrl/segments.py`、`config/xbrl/mappings/segments.yaml`）。地域ごとの情報は別に読む（[EDINET の取込](edinet.md)「有報の地域ごとの情報（KAB-687）」）。

- 単一セグメントの会社と米国基準は、セグメントの数値 fact が 0 行で正常。
- 書類の前年同期の欄の売上・利益も `is_prior` の行で入れる（KAB-1030）。会社が事業の分け方を変えると前年を組み直すので、1 年前の書類の値と比べると前年比が短信と合わない。1 年前の書類の行は書き換えない。資産（時点の値）は入れない。
- 画面と MCP（`segment_table`）は、後の書類が組み直した期の列をその値に替え、`restated_by` に書類の番号を出す。前年比は、その期の書類の値と、翌年の書類が載せた前年の値で計算する。財務モデル（`model_basis`）は累計の差から 3 か月を出すので、組み直した値を混ぜない。
- 売上を会社独自の要素で出す会社は、確かめた会社の名前空間の要素だけを `config/xbrl/mappings/segments_company.yaml` で対応させる（KAB-684 の 9 社）。標準の要素より priority を後ろにする。売上を数値で載せない会社と、外部顧客への売上高を載せない会社（ファーストリテイリング）は空のまま。
- IR Bank の `list_segments` の売上は外部顧客への売上高。利益は有報の注記どおり入れるので、IR Bank と違う会社がある（伊藤忠は株主帰属当期純利益、ソフトバンク G は税引前利益）。

## 保存

- タクソノミの改訂に列を足さずに追うため縦持ちにする。マッピングは `element_id` でなく `namespace_key + local_name` で結ぶ。
- 金額は `NUMERIC`。Postgres でも動く型だけを使う。外部キーは XBRL の表の間だけで、`stocks` へは張らない（`tests/nonfunctional/test_xbrl_schema_rules.py`）。
- 同じ開示番号の短信 ZIP が `parsed` になったら、短信 PDF の filing を消す（`app/xbrl/jobs.py` の `_retire_pdf_filing`。並びの全通りは formal-tdnet-pdf-retire スキル）。

### 短信の原文 HTML

短信を PDF と同じ並びで読むため、短信 ZIP の HTML を `xbrl_documents` に入れる（KAB-161）。`Summary/` と `Attachment/qualitative.htm` で PDF の並びが再現できる。EDINET は ZIP の作りが違うので対象外。数値層とは独立で、よく引く `xbrl_filings` に BLOB を載せないため別表にする。選び方と配信時の無害化は `app/xbrl/documents.py`。

### TDnet の開示一覧（`tdnet_disclosures`）

TDnet の開示 1 件に 1 行。キーは 14 桁の開示番号（PDF 名・ZIP 名の後ろ 14 桁。`statements.disclosure_no` と同じ）。短信・月次・説明資料・ETF も含め、表題で絞らずに全部入れる（KAB-840）。

- 種類の列は持たない。種類は表題から `app/disclosure_kinds.py` で決める。corpus.db の適時開示はこの表の行から作る（[`corpus.md`](corpus.md) の「適時開示」）。
- IRBANK の API の一覧は `tools/corpus/timely_irbank.py` が `origin=irbank` で入れる（PDF 名は持たない）。
- `pdf_name`・`xbrl_name` は拡張子を除く 18 字。ZIP 名の後ろ 14 桁が PDF 名と違う行は ZIP 名を入れない。
- `origin` は行を知った元で、強い順に `tdnet_list` → `irbank` → `xbrl` → `corpus_timely` → `tdnet_pdf` → `statements`。同じ開示番号では強い元の値を残し、弱い元は空の列（表題・PDF 名・ZIP 名）だけ埋める。同じ元どうしは新しい行が勝つので、一覧で表題が変わった開示は書き換わる（`app/xbrl/disclosures.py` の `merge`）。何度流しても同じ表になる（`tests/xbrl/test_tdnet_disclosures.py`）。
- 一覧は `jobs/xbrl/tdnet_list.py`。TDnet の連鎖の先頭でその日、corpus の連鎖の先頭で直近 7 日を読む（時刻は [JOBS.md](../JOBS.md)）。一覧を読むだけで PDF は取らない。開示番号か銘柄が読めない行は `skip` を出して捨てる。
- `origin` が `xbrl`・`corpus_timely`・`tdnet_pdf`・`statements` の行は、過去分を stock.db（`statements`・`xbrl_filings` の tdnet と tdnet_pdf・`tdnet_pdf_documents`）と corpus.db の適時開示から埋めたもの（KAB-842）。`statements` には表題が無く、`tdnet_pdf_documents`・`xbrl_filings`（source が tdnet_pdf の行は表題に種類名が入る）の表題が `statements.type_of_document` と同じ行は表題に使っていない。

## 過去の短信 PDF

短信 PDF は、ZIP の無い過去の短信の代わり。新しい短信は ZIP と EDINET から読む（新しい短信を PDF で取る cron は無い）。過去の決まった書類の集まりなので、読み取りの直しは過去の表を正すためだけに行い、新しい書き方への備えは足さない。

### 過去の短信を PDF から HTML にする

TDnet の ZIP は 2026-08-10 以降しか手元に無く、TDnet 上でも約 1 か月で消える。それ以前は IRBANK が保管する TDnet の PDF を、API（`GET /v1/disclosures/{14桁}/pdf`、鍵 `IRBANK_API_KEY`。KAB-753）で取って HTML にして（14 桁の番号は `statements.disclosure_no` と同じ） `tdnet_pdf_documents` に入れる（KAB-164・KAB-169）。取込は `jobs/xbrl/tdnet_pdf_ingest.py`、変換は `app/xbrl/pdf/convert.py`。

- 変換は pdfium（`pypdfium2`）。poppler の `pdftotext` は日本語パックが無いと、埋め込まれていないフォントの字を落とす。
- 1 日の上限は IRBANK のアカウントで数え、適時開示の過去分の取込（`tools/corpus/timely_irbank.py`・`jobs/corpus/timely_list_irbank.py`・`jobs/corpus/timely_pdf_irbank.py`）と共有する。上限と規約は [開示の文章のコーパス](corpus.md)「適時開示」。使い切ると `stopped=rate_limited` で止まる。1 分の上限は `retry-after` だけ待つ（`app/irbank_api.py`）
- `--redo` の取り直し（KAB-572）は cron で流す。対象は `config/xbrl/tdnet_pdf_redo.txt`。

### 短信 PDF の数値

`status='ok'` の HTML の座標から本表を読み、ZIP と同じ生データ層・正規化層に入れる（KAB-173、`app/xbrl/pdf/` の `sync_pdf_filing`）。座標の規則は `app/xbrl/pdf/_layout.py`・`_tanshin.py`、事例は `tests/xbrl/test_tdnet_pdf_kab*.py`。指紋に `READER_VERSION` が入るので、読み取りを変えたら上げる。

- 本表だけを読む。サマリー・配当・業績予想は読まない（KAB-644）。
- 1Q・3Q はセグメント情報の表も読む（下の「短信 PDF のセグメント表」）。
- LLM は終わった期間を一度埋めるときだけ使う。毎回の取り込みは XBRL を規則で読み、取り込みの失敗には規則の直しで対応する。
- 3 表の出どころは、本決算・2Q と 2024-03 までの 1Q・3Q が EDINET、2026-08-10 以降が TDnet ZIP、その間の 1Q・3Q が PDF。
- KAB-654 より前に読んだ PDF には前年同期欄が無い。要る銘柄は `tools/tdnet_pdf/financials.py --code <銘柄> --reparse` で読み直す。
- 基準の誤りと別基準の追加開示は、一覧（`config/xbrl/pdf_standard_fixes.json`・`pdf_other_standard.json`）で直す。規則で自動に直さない。
- 短信 PDF と ZIP の本表の突合は `tools/tdnet_pdf/verify_financials.py`。`--fetch-pdf` を付けると、手元に無い PDF を IRBANK の API から取る（KAB-900）。ZIP だけ・PDF だけの差は、減価償却費・設備投資・研究開発費の有無。
- 全件の読み直し `tools/tdnet_pdf/financials.py` は手で流す。cron に載せない。

### 短信 PDF のセグメント表

PDF しかない 1Q・3Q（2024-06〜2026-07 の開示）の事業別を埋める（KAB-688）。

- 1Q・3Q の短信 PDF の filing を正規化するとき（`normalize_segments`）、セグメント情報の表を規則で読み（`app/xbrl/pdf/segment_reader.py`）、照合（`app/xbrl/pdf/segment_gate.py`）を通ったものだけを `xbrl_segments` に入れる（`app/xbrl/pdf/segments.py`）。照合は、表の中でセグメント・計・その他・合計・調整額・計上額が積み上がり、売上の計上額がその filing の連結売上か J-Quants の売上に合い、利益の計上額（表の中か、すぐ後の差異調整表を足した値）が営業利益・経常利益・税引前利益などのどれかに合うこと。
- `xbrl_segments` は作り直す層なので、規則の読みは毎回 HTML から作る。規則で通らない書類は、一度だけ Haiku で読んだ値を `config/xbrl/pdf_segment_readings.json` に置き、同じ照合にかける。毎回の取込で LLM は呼ばない。
- PDF に要素名は無いので、member は `pdf:<行名>`。計・その他・合計・調整額が一列ずつなら標準の名前（`pdf:ReportableSegmentsMember` など）にして、会社の XBRL の行に重ねる。`source_fact_id` は NULL。
- 同じ期に XBRL（EDINET・TDnet ZIP）の filing があれば、画面（`segment_table`）はそちらを採る。行名・科目名・並びも XBRL の行を先に使う。
- PDF の行名を会社の XBRL の名前に揃えるのは、確かめた一覧 `config/xbrl/pdf_segment_label_fixes.json` の `rows`。名前が変わった行・組み替えた行は揃えない（KAB-719）。
- 前年同期の表も同じ規則で読み、1 年前の開示の売上・利益と合ったものだけを `is_prior` で入れる（KAB-1030）。全社の数字まで組み直した期は合わないので入らない。
- 既にある filing は `jobs/xbrl/pdf_segments.py` で読み直す（`--dry-run` は数えるだけ、`--from-json` は別の読みのファイルで試す）。単一セグメントの会社とセグメント情報の無い書類は対象外。

### 短信 PDF の回帰チェック

`app/xbrl/pdf/` か `config/xbrl/mappings/tdnet_pdf.yaml` を変える PR は、本表の値が変わらないことを実データで確かめる。 ZIP の無い回は、本番の共有フォルダ `data/tdnet_pdf_golden/html/` を実際の取込に通し、本表の `xbrl_financials` と facts が前後で一致するかを見る。ZIP のある回は `verify_financials.py` で突き合わせる（本番は prod-run）。原因ごとの小さな組は `tests/golden/tdnet_pdf/` を pytest が回す。

## 使う所

### statements との関係

`statements` は J-Quants の短信サマリー（`source='jquants'`）と短信 XBRL から作った行（`source='xbrl'`）を横持ちで持ち、決算速報と銘柄の概要の正本。`xbrl_financials` は全出どころを縦持ちで持ち、画面では決算表の修正履歴だけが選べる。

#### 短信 XBRL から `statements` 行を作る規則（KAB-383）

J-Quants の取込は日次バッチの 1 回だけ。TDnet の連鎖で入る短信 XBRL から、開示番号（`xbrl_filings.disclosure_no`。書くときに `doc_id` の末尾 14 桁を入れる）で先に `statements` 行を作る。作り方は `app/xbrl/statements.py`。届く順によらず同じ行になることは `tests/xbrl/test_statement_source_order.py` が確かめる。

- 数値は XBRL を優先し、XBRL に無い列だけ J-Quants の値を残す。期と書類の列は、J-Quants が届けば J-Quants の値にする（KAB-651）。
- 株式分割に伴う配当予想の修正は、年間の修正後が「－」で期末だけ残る。予想の取り下げではない（KAB-551）。
- レンジで出た予想（`xbrl_financials.range_side` が `lower`・`upper`）は、数値列と `raw_json` に中央値を入れ、下限と上限を `forecast_ranges` に `raw_json` のキーで持つ。1 本の短信でも項目ごとに点とレンジが混ざる。`forecast_ranges` は短信 XBRL だけが書き、取り直すたびに丸ごと置き換える。J-Quants はレンジを空欄で返すので、`raw_json` が J-Quants のものに替わった行は `parse_raw`（`app/market/forecast_range.py`）が中央値で埋める。来期予想と配当予想は `raw_json` にしか無いので、読むときは必ず `parse_raw` を通す（KAB-811）。

### 財務3表

`GET /api/stock/{code}/financials` は有報・短信 XBRL・短信 PDF の `xbrl_facts` から、リクエストごとに 1 銘柄の表を組む（`app/xbrl/three_statements.py`）。専用の表とバッチは足さない。応答は [銘柄](../screen/stock.md) と [API](../screen/api.md)。

- 会計基準を変えた銘柄の過去の期は、後の書類の前年同期欄で表ごと置き換える。置き換える期は決算の数字と同じ（KAB-654。[株価・決算](market.md)「Q単独値の算出」）。有報の前年度欄は [EDINET](edinet.md)「前年度欄を残す」。
- 書類が別の区分の要素で載せた値は `config/xbrl/row_place_fixes.json`、PDF の行の誤りは `config/xbrl/pdf_row_fixes.json` に書類ごとに載せて直す。規則で自動に直さない。載せるのは主要項目の値が変わるものだけ。
- 直すのは PDF だけの期で実際に誤っている書類だけで、載せる前に確かめる。
- 全社の標準ラベルの辞書（`config/xbrl/standard_labels.json`、`tools/xbrl/label_dictionary.py`）は四半期に 1 回、全銘柄で作り直し、`xbrl_pdf_matches` も全銘柄で付け直す。
- 自動で対応できないもの: 四半期に新しくできた科目、`0` の行、米国基準の PDF、推定の振り分けに合わない独自の並び、会社独自の区分合計の要素（`ext:`）。主要項目では CF の期首残高の行は出さない（`xbrl_facts` には残る）。

#### 開示明細（KAB-797）

`GET /api/stock/215A/financials?statement=BS&detail=full&consolidated=true` または MCP の `financial_statements(code="215A", statement="BS", detail="full")` で取得する。省略時は従来の主要項目（`summary`）。

- `full` は取り込んだ本表の金額と 1 株当たりの数値を要素別に並べる。注記とセグメントは対象外。PL は包括利益を含む。同一要素の重複は 1 行にまとめる。直近列の順序に過去の科目を挿入し、表示期間に数値のない行は出さない。
- 書類選択・PDF の突合・会計基準の切替は主要項目と共通。主要項目向けの別名・合算・差引きは使わない。企業独自は `ext:`、未対応の PDF 行は `pdf:` で始まる。列の書類 ID は主書類を示し、補足したセルの出典区分は API の `cells[].source` に入る。
- 短信 PDF の CF で要素に当たらなかった期首残高の行は出さない（KAB-458 と同じ）。
- 要素の付け替えで同じ科目が 2 行に割れても直さない。直しの一覧（`row_place_fixes.json` など）にも載せない。見出しの行も無い。
- CF の表示リンクに `periodStartLabel` がある場合、同じ書類・要素・単位・連単の、期首前日付の残高を `@start` 行に載せる。セグメント別の値は除く。該当値がない場合や複数の金額がある場合は埋めない。期末から逆算しない。
- API の金額は円。MCP の金額は明細が千円（円の桁まで）、主要項目が百万円。1 株当たりはどちらも円。空欄と 0 は区別する。

#### BS の主要項目（KAB-626）

決算分析に使う主要項目だけを、全銘柄で同じ定義にそろえた表にする（`app/xbrl/fs_summary.py`、要素は `config/xbrl/bs_summary.yaml`、検算は `tools/xbrl/bs_summary_check.py`）。

- 表の型は業種コードでなく要素で決める。保険の書類にも銀行の要素が混ざる（`8750`）ので、銀行は貸出金・預金の要素で見る。
- 合計の無い期の「その他」は空にし、計算で埋めない。PDF の行名から拾う規則は作らない。
- 会社独自の要素は `config/xbrl/bs_summary_aliases.json` に載せたものだけ標準の要素として扱う。A/B の別名は全部載せる（KAB-653）。
- 業種の様式（KAB-664）: 電力の有形固定資産は 電気事業固定資産 ＋ その他の固定資産 ＋ 固定資産仮勘定。電気通信は 電気通信事業 と 附帯事業 を足す。電力・ガスの 1 年以内に期限到来の固定負債は短期の有利子負債に入れる。電力の 未払税金 は法人税以外を含むので未払法人税等に入れない。
- 有利子負債は借入金・社債・CP。リースは入れず別の行にする。証券の信用取引借入金、鉄道・運輸機構の長期未払金も入れない。
- 流動と固定の両方に出る引当金は載せない（「その他」に入る）。名前が流動でも固定に載せた書類がある要素（債務保証損失引当金・訴訟損失引当金）も載せない。
- 売上債権・仕入債務は営業の債権・債務。未収入金・未払金は入れない。IFRS の投資有価証券は、同じ行名の要素（`InvestmentSecuritiesNCAIFRS`）だけ入れる（KAB-671）。

#### PL・CF の主要項目（KAB-666）

BS と同じ作り（`fs_summary.py` の `BOOKS`、要素は `config/xbrl/pl_summary.yaml`・`cf_summary.yaml`・`pl_summary_aliases.json`、検算は `tools/xbrl/pl_cf_summary_check.py`）。

- 営業収益と売上高が両方ある会社（`8267` の連結など）は、営業収益が合計で売上高はその内訳。推移図の `net_sales` は売上高が先なので、推移図の売上高は表より小さく出る。
- 有形固定資産の取得による支出は有形だけ。有形と無形をまとめた要素は取らず、それしか無い会社は空。
- 主要項目の表に期首残高とフリー CF は出さない（KAB-458）。
- CF の期末残高は、書類の CF で最後に来る現金の行。BS の値で終わる会社と `IfDifferent` で終わる会社は、要素の優先順では両方を出せない（KAB-672）。

#### 当てはめの規則を変えるときの答え合わせ（`tools/xbrl/pdf_match_check.py`）

`three_statements.py` の当てはめか標準ラベルの辞書を変える PR は、本番の全銘柄で `pdf_match_check.py check --old <古い版>` を流して前後を比べる。合成のテストが通っても、実データで付いていた行が外れることがある。`broke` と `lost_ok` が悪くなった数。全銘柄は数時間かかる。`matches.py`・`financials.py` と同時に流さない（`database is locked` になる）。

### 出どころをまたいで要素名で引く

「財務3表」の対応を `xbrl_pdf_matches` に保存し、ビュー `xbrl_statement_values`（`app/xbrl/statement_values.py`）で有報・短信 XBRL・短信 PDF を同じ要素名で SQL から引く。画面・API は使わない。

付け直しは `tools/tdnet_pdf/matches.py`。cron に入れず、PDF の読み直し（`financials.py` が最後に流す）・`three_statements.py` の変更・四半期ごとの有報の出そろい・辞書の作り直しのあとに流す。

## 運用

### cron と CLI

順番は `deploy/crontab` と [ジョブ設計](gen/xbrl.md)。fetch が失敗しても未解析の ZIP を処理できるよう、後続を走らせる。単独の `:10`・`:20` の cron は置かない。

`xbrl_normalize.py --rebuild` は `xbrl_financials`・`xbrl_segments`・大株主の行を消し、取り込み済みの書類（短信 PDF を含む）を `xbrl_facts` から今のマッピングで作り直す。`xbrl_facts` は消さないので、財務3表は変わらない。最初に全行を消すので、終わるまで修正履歴と売上総利益が空になる。絞れるときは `--since` を使う。

cron の `xbrl_normalize.py` は、まだ正規化していない書類と、正規化のあとに読み直した書類だけを処理する。終えた印は `xbrl_filings.normalized_at` で、行が 1 つも出なかった書類にも付く（KAB-956）。マッピングを変えても終えた書類は拾わないので、`--since` か `--rebuild` を流す。

### 毎晩の答え合わせ（`xbrl_gap.py`）

取れなかった書類は、どの取込ジョブの失敗にも数えられない（KAB-764 は 441 件の抜けに 27 日気づかなかった）。その日の連鎖が終わったあとに、別の出どころと比べて `gap xbrl` の行を Slack に出す（KAB-957）。読むだけで、直さない。

- `missing`: 直近 30 日に、TDnet の一覧で XBRL のある開示か、J-Quants の決算の行があるのに、`xbrl_filings` に無い。日ごとに 1 行。`unlisted` は一覧にも無かった数で、多ければ一覧の読み落とし
- `stuck`: 最後に成功した正規化より前に解析したのに、まだ正規化の待ちに残っている（KAB-956 の空回りの形）
- `empty`: 短信の ZIP なのに、`xbrl_financials` に 1 行も無い

`stocks` に無いコード（名証などだけに上場する会社）とインフラファンドは、取込がわざと飛ばすので数えない。出てから 2 時間たたない開示も数えない（夜遅くの開示は翌日の回が拾う）。直るまで毎晩出る。

### 過去の書類の表示リンクを埋める

`jobs/xbrl/xbrl_presentation.py` は cron に載せず手で流す。

- EDINET から取った ZIP は `data/edinet` に溜まり、cron の `backup_data.py` が OneDrive へ送る（1 回 50 分まで）。だから `--limit` で 1 日の件数を区切る。
- `gone`・`failed` をやり直すときは、その filing の `presentation_status` を `NULL` に戻してから流す。

### 設定と非機能

- 環境変数と既定値は `app/config.py`。必須のキーは増やさない。
- 同じ ZIP を読み直しても fact の件数と正規化の結果は変わらない。filing ごとにコミットし、途中の fact を残さない（`tests/xbrl/test_xbrl_parse.py`）。
- ログは標準出力に出し、`doc_id` と `code` を含める。
