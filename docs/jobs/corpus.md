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

## 株価と結ぶ営業日

- 文章を読んでから取引できる最初の営業日は `app/market/trading_days.py` の `first_trading_day(available_at, trading_days)` で引く（KAB-725）
- 営業日の表は `load_trading_days(db)` で `stock.db` の `daily_prices.date` から読む。祝日を計算で作らない
- 東証現物の取引終了時刻は `CLOSE_TIMES` に日付ごとの表で持つ。`2024-11-04` 以前は `15:00`、`2024-11-05` 以降は `15:30`（東証の取引時間延伸）。大納会・大発会の半日立会は 2009-12-30・2010-01-04 で廃止済みのため、対象期間に半日取引の例外日は無い
- 開示時刻が終了時刻ちょうど・それ以降のときは翌営業日を返す（終了時刻ちょうどは当日の終値に間に合わない）。休場日の開示は休場明けの最初の営業日、`daily_prices` の日付範囲外（最古日より前、または翌営業日がまだ未取得）は `None` を返す

```python
from sqlalchemy import select
from app import corpus
from app.corpus import Source
from app.db import SessionLocal
from app.market.trading_days import first_trading_day, load_trading_days
from app.models import DailyPrice

with SessionLocal() as db:
    days = load_trading_days(db)
    for entry in corpus.latest(corpus.read_engine(), Source.TDNET, "qualitative"):
        trade_day = first_trading_day(entry.available_at, days)
        if trade_day is None:
            continue
        price = db.scalar(select(DailyPrice).where(DailyPrice.code == entry.code, DailyPrice.date == trade_day))
```

## 有報の章

- 対象の章は `app/corpus/edinet.py` の `SECTIONS`（第一部 企業情報の文章の章と配当政策）。財務諸表と注記は入れない。様式の改正で名前が変わった章は、古い名前も別の行として並べる
- 章の HTML は ZIP の XBRL インスタンス（`XBRL/PublicDoc/*.xbrl`）の TextBlock から取る。iXBRL の HTML は読まない
- 表は落とす。ただし行のどれかのセルが文章（30 字以上で数字が 2 割未満）なら、その行のセルをつないで 1 行として残す。事業等のリスクを「リスク / 内容 / 対策」の表で書く会社が多く、表をすべて落とすと本文の大半が消えるため
- `(注)` で始まる行は落とす
- ZIP は `data/edinet` を先に見て、無ければ `edinet_archives` が `saved` の書類だけ OneDrive から `--chunk` 件ずつまとめて取り出す。1 件ずつの `rclone cat` は OneDrive の大きなフォルダで 1 件に数分かかる
- EDINET の API は呼ばない。ZIP は `edinet_xbrl` が取ったときに残っている

## 全文検索

- `sections_fts` は FTS5（`tokenize='trigram'`）の外部コンテンツ表で、本文は `sections` から読む。日本語は語の切れ目が無いので、3 字ずつに切る trigram にした
- 索引に入れるのは各章の最新版だけ。`sections` に行を足すトリガーが、同じ章の 1 つ前の版を索引から消してから新しい行を入れる。`'rebuild'` を流すと古い版まで索引に入るので使わない
- `search` は空白で区切った語をすべて含む章を、`available_at` の新しい順に返す。3 字以上の語は索引で引き、2 字以下の語（「為替」など）は索引が使えないので本文を全部読む
- どちらの道でも最新版の条件を付けるので、結果に古い版は出ない
- `as_of` は `available_at <= as_of` だけで切る。MCP の `corpus_search` が同じ関数を読み取り専用で呼ぶ
