# 取込と保存の規則: 開示の文章のコーパス

手順と引数は [ジョブ設計: 共通・運用](gen/common.md) の `corpus/tanshin`・`corpus/tanshin_pdf`・`corpus/edinet`。書き込み・読み出し・検索は `app/corpus/__init__.py`、短信は `app/corpus/tanshin.py`、有報は `app/corpus/edinet.py`。ここにはコードから読めない理由だけを書く（KAB-714）。

## なぜ stock.db と別のファイルか

- 文章は数値の表より桁違いに大きい。`stock.db` に入れるとバックアップと本番の切り出しが重くなる
- 書き込みは取込のジョブだけで、`stock.db` のロックを取り合わない。消しても `stock.db` と OneDrive の ZIP から作り直せる
- 置き場は `data/corpus/corpus.db`（`SHARE_ROOT` があればその下）。ジョブは `--corpus` で替える

## 行と版

- `sections` の 1 行が 1 つの書類の 1 つの章。短信は添付資料まるごとを `qualitative` の 1 章にする
- `doc_id` は外の番号にする。短信は TDnet の書類 ID（`xbrl_filings.doc_id`）。`xbrl_filings.id` は DB を作り直すと変わるので使わない
- 一意キーは `(source, doc_id, section, extractor)`。`extractor` は抽出器の版で、文章の作り方を変えたら上げる。古い行は消さずに新しい行を足す
- 読み出しと検索は各 `(source, doc_id, section)` の最新版（最後に足した行）だけを見る
- `sections` は書き換えも削除もしない（トリガーで止める）
- `extractions` は書類ごとに読んだ記録。章が 1 つも無かった書類も残すので、再実行で同じ ZIP を読み直さない

## available_at

- その文章が市場で読めるようになった時刻（JST）。短信は `xbrl_filings.submitted_at`、有報は `edinet_documents.submit_datetime`（EDINET の提出日時）
- 有報で提出日時が無い書類は入れない。`file_date` の 0 時で埋めると、実際より前に読めたことになる
- 抽出した時刻（`created_at`）ではない。文章は開示のあと変わらないので、検索の `as_of` は `available_at` だけで切る

## 有報の章

- 対象の章は `app/corpus/edinet.py` の `SECTIONS`（第一部 企業情報の文章の章と配当政策）。財務諸表と注記は入れない。様式の改正で名前が変わった章は、古い名前も別の行として並べる
- 章の HTML は ZIP の XBRL インスタンス（`XBRL/PublicDoc/*.xbrl`）の TextBlock から取る。iXBRL の HTML は読まない
- 表は落とす。ただし行のどれかのセルが文章（30 字以上で数字が 2 割未満）なら、その行のセルをつないで 1 行として残す。事業等のリスクを「リスク / 内容 / 対策」の表で書く会社が多く、表をすべて落とすと本文の大半が消えるため
- `(注)` で始まる行は落とす
- ZIP は `data/edinet` を先に見て、無ければ `edinet_archives` が `saved` の書類だけ OneDrive から `--chunk` 件ずつまとめて取り出す。1 件ずつの `rclone cat` は OneDrive の大きなフォルダで 1 件に数分かかる
- EDINET の API は呼ばない。ZIP は `edinet_xbrl` が取ったときに残っている

## 過去の短信 PDF

ZIP の無い 2021-08〜2026-08 の短信は、`tdnet_pdf_documents` の HTML（PDF の字を座標つきで置いたもの）から文章を作る（KAB-722、`app/corpus/tanshin_pdf.py`）。

- 前年の PDF と今年の ZIP を同じ SQL で比べるため、`source` は `tdnet`、章は `qualitative` にそろえ、`extractor` だけを分ける
- `doc_id` も `xbrl_filings.doc_id`。PDF は 14 桁の開示番号、ZIP は頭に 4 字付いた 18 桁なので、`xbrl_filings` とは `doc_id` だけで結べ、期が引ける。同じ開示の ZIP と PDF は末尾 14 桁で結ぶ
- 対象は本決算と四半期だけ。業績予想・配当予想の修正には添付資料が無く、ZIP 側も章を作らない
- 同じ開示に ZIP の `qualitative` がある書類は入れない。同じ書類が 2 つの版で並ばないように
- 添付資料は目次の見出し（「添付資料の目次」「〔目次〕」など）から始まるとみなす。見出しが無ければ点線の目次の最初の行から。どちらも無い書類（訂正の通知・画像だけの PDF・字が化けた PDF）は章を作らず、`extractions` に 0 章で残す
- PDF には表の印が無い。罫線の囲みに入る行、セルの間が 2 字より広い行、表の行に間を空けずに挟まれた短い行を表とみなして落とす。ZIP の文章が表を落としているのに合わせる
- 折り返しは、行が右端まで届き、次の行に字下げも見出しの記号も無いときだけつなぐ。右端が狭い枠や段組みの中の文は、行のまま残ることがある
- 毎晩の cron には載せない。過去の決まった書類なので一度流すだけ。抽出を直したら `extractor` を上げて流し直す
- `lake/tanshin_decisions` は `tdnet` の `qualitative` をすべて採点の候補にするので、PDF の約 8 万通も入る。`--limit 0` で流す前に件数を確かめる

## 全文検索

- `sections_fts` は FTS5（`tokenize='trigram'`）の外部コンテンツ表で、本文は `sections` から読む。日本語は語の切れ目が無いので、3 字ずつに切る trigram にした
- 索引に入れるのは各章の最新版だけ。`sections` に行を足すトリガーが、同じ章の 1 つ前の版を索引から消してから新しい行を入れる。`'rebuild'` を流すと古い版まで索引に入るので使わない
- `search` は空白で区切った語をすべて含む章を、`available_at` の新しい順に返す。3 字以上の語は索引で引き、2 字以下の語（「為替」など）は索引が使えないので本文を全部読む
- どちらの道でも最新版の条件を付けるので、結果に古い版は出ない
- `as_of` は `available_at <= as_of` だけで切る。MCP の `corpus_search` が同じ関数を読み取り専用で呼ぶ
