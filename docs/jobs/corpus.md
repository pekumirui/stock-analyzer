# 取込と保存の規則: 開示の文章のコーパス

手順と引数は [ジョブ設計: 共通・運用](gen/common.md) の `corpus/tanshin` と `corpus/edinet`。書き込み・読み出し・検索は `app/corpus/__init__.py`、短信は `app/corpus/tanshin.py`、有報は `app/corpus/edinet.py`。ここにはコードから読めない理由だけを書く（KAB-714）。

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
