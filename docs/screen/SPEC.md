# 画面仕様の共通規則

全タブに共通の見た目の判断と、画面仕様書の書き方を決める。画面の一覧・ルート・呼ぶ API は [画面設計](../SCREENS.md)（自動生成）にある。

## 共通見た目

金融情報の画面として情報密度を優先する。決まりの多くはテストが確かめる。色・枠・幅は `tests/nonfunctional/test_css_tokens.py`、一覧表は `test_table_sheet.py`、市場・業種の表記は `test_table_labels.py`、ヘッダーとメニューは `test_nav_drawer.py`、履歴は `test_screen_routes.py`・`test_history_back.py`、PC 版表示は `test_view_mode.py`、タブ部品は `test_stock_nav_tabs.py`、グラフの値の札は `test_chart_tip.py`。

- 背景は白一色にする。灰色の上に白いカードを浮かせず、タブ全体を枠で囲まない。
- `.loss` に `--up` を使わない。同じセルの上段の赤字と下段の前年比プラスが同じ赤に見えるためである（KAB-606）。
- スマホでも表をカードにせず、列も隠さず、横スクロールで見せる。幅で変えてよいのは、余白・文字サイズ・`position: sticky` の有無・同じ区画の中の折り返し・`shortName` で切る文字数だけである。
- 静的ファイルの URL は内容のハッシュで変える（`?v=`）。iOS Safari がメモリ上の古い CSS を再検証せずに使い続けるためである。復帰したときは `ETag` と URL の一覧の両方を比べる。プロキシが `ETag` を外す経路があるためである。
- 画面を覆う `position: fixed` の幕やドロワーは使わない。iOS Safari 26 が画面端の固定要素の色を枠に取り込み、閉じた後も残すためである。
- パンくずと `?from=` は置かない（KAB-621）。
- 銘柄のサブタブはスマホ幅でも 1 行に並べ、幅を等分せず文字数に応じて配る。サブタブ全部を、名前を縮めずに 390px 幅へ収めるためである（KAB-802。`tests/nonfunctional/test_stock_nav_tabs.py`）。

## 画面仕様書の書き方

`tests/nonfunctional/test_screen_docs.py` が置き場所と見出しを確かめる。

- タブ別の仕様書は `data-tab` と同じ名前で `docs/screen/<id>.md` に置く。スクリーナーは生成の `gen/screener.md` だけで足りる。サブ画面の `pts.md` と、上部タブに無い銘柄の `stock.md` も置く。
- 書くのはコードから読めない判断だけである。設計の理由、外のデータの癖、運用の手順を書く。ルート・DOM・文言・列・API の形はコードと生成文書にあるので書かない。
- 最初の `##` は `誰のための画面か`、最後の `##` は `対象外` にする。間の見出しは自由である。
- `docs/jobs/` には画面の節を作らず、画面仕様へのリンク 1 文だけを置く。
- PDF の列割り当て・`unit` の正規化・MCP の認証・バッチの起動時刻は、`docs/jobs/` と `deploy/README.md` に書く。実装しないものは未決のまま残さず `## 対象外` に書く。
