# 取込と保存の規則: オルタナティブデータのレイク

手順と引数は [ジョブ設計: 共通・運用](gen/common.md) の `lake/tanshin_decisions`。書き込みと読み出しは `app/lake/__init__.py`、短信の採点は `app/lake/tanshin.py`。ここにはコードから読めない理由だけを書く（KAB-711）。

## なぜ stock.db に入れないか

- バックテストの特徴量の置き場で、画面の表ではない。行は「いつ知り得たか」で切って読むもので、最新の値で上書きする表と使い方が違う
- 採点のやり直し（質問やモデルを変えたとき）は古い行を消さずに新しい行を足す。同じ書類に版の違う値が並ぶので、`stock.db` の 1 行 1 値の表に合わない
- LLM のスコアは開示に無い値なので、画面にも `stock.db` にも出さない。開示や XBRL に無い値を表や画面に足さない約束の例外は、このレイクの中に閉じる

## 置き場の形

- `data/lake/<source>/dt=YYYY-MM-DD/part-<scored_at UTC>-<uuid 8 桁>.parquet`（zstd）。`SHARE_ROOT` があればその下
- 列と型は `app/lake/__init__.py` の `SCHEMA` だけで決める。`write` は合わない行を 1 行も書かずに落とす
- 縦持ち。1 行が 1 つの書類の 1 つの質問の値
- `probabilities` は段階ごとの確率。API は段階の番号（`"0"`〜`"4"`）をキーにした辞書で返すので、`criteria` の順の配列に並べ直して持つ。`value` はこの配列の番号を重みにした平均と一致する
- `input_sha256` は読ませた文章の sha256。`corpus.db` の `sections.sha256` と同じ値で、どの版の文章を採点したかを指す

## available_at

- その値を作るのに使った元データが、市場で読めるようになった時刻（JST）。短信は `xbrl_filings.submitted_at`
- 採点した時刻（`scored_at`）ではない。過去の短信を今日採点しても、`available_at` は短信が出た時刻のまま
- `dt` は `available_at` の JST の日付
- `read(source, as_of)` は `available_at <= as_of` かつ `scored_at <= as_of` の行だけを返す。`as_of` は時刻帯の付いた時刻で渡す
- `scored_at` でも切るのは、過去の短信を後から採点した値にモデルの記憶（その後の株価や業績）が混ざるため。後から埋めた値は、その時点では手に入らなかった値として扱う
- `backfill=True` は `scored_at` の条件を外す。仕組みが動くかの確認と、記憶がどれだけ効くかを測るときだけに使い、成績の根拠にしない

## 追記だけ

- 書いたファイルは書き換えない・消さない。`write` は一時ファイルに書いてから、同じ名前が無いときだけ置く
- `key`・`model`・`question_set`・`question` が同じ行が既にあれば書かない。同じジョブを何度流しても行は増えない
- `question_set` は質問の定義（キー・文言・段階）のハッシュ。文言を 1 字でも変えると別の版になり、全書類が未採点に戻る

## 短信の採点（`tanshin_decisions`）

- 入力は `corpus.db` の短信（`source='tdnet'`）1 通ごとの最新版の章を、足した順に改行でつないだ文章（`corpus.latest_documents` / `corpus.document_text`、[コーパス](corpus.md)）。`key` は TDnet の書類 ID（`xbrl_filings.doc_id`）
  - 章の名前で選ばない。短信を見出しで章に分けた版（KAB-724）のあとも、古い版しか無い書類も、同じ 1 通の文章として読むため
- 抽出器を直して文章の版が上がっても、採点済みの書類は採点し直さない。どの版を読んだかは `input_sha256` で分かる
- 質問は `app/lake/tanshin.py` の `QUESTIONS`。どれも 5 段階の score で、値は 0〜4（段階の番号を確率で重み付けした平均）。`confidence` は 0〜1
- API が 400 で断った書類（安全フィルタなど）は書かずに飛ばし、`rejected key=... reason=...` の行を出す。書かないので次の実行でまた試す
- 鍵は `GEMINI_API_KEY`。無ければ理由を出して終わる。cron には入れていない
