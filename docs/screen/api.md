# API の応答と規約

REST API の、コードからは読めない約束だけを書く。各 API の引数はタブごとの `gen/<tab>.md`「API の引数」（[画面設計](../SCREENS.md) から辿る）、応答の形は [API の応答](gen/api.md)（ルートの `response_model` から生成）、月次の書き込み API の動きは MCP のツール説明（[MCP のツール](../jobs/gen/mcp.md)）にある。

## 公開範囲

- 認証なしで公開するのは月次の読み取り（`GET /api/v1/tables`・`/{code}`・`/{code}/{year}`）だけである（テストは `tests/ops/test_nginx_public.py`・`tests/monthly/test_public_monthly.py`）。
- 月次の書き込みは、同じホストの MCP からだけ呼ぶ。プロキシを通った要求は `403` で断る（`forbid_proxied_monthly_write`）。
- 残りの `/api/*` は、本番では Cloudflare Access の背後に置く。

## 決算速報

- 会計基準を変えた銘柄の過去の期は、後の書類の前年同期欄で新しい基準に組み直して返す（KAB-654）。
- 同じ期の 2 本目の短信（訂正）を開くと、変わっていない空欄の実績と予想を元の値で埋める（KAB-576）。
- `forecast_revision` は、同じ年度の直前の予想から `±0.1%` 以上動いたときだけ `up`・`down` を返す。
- `GET /api/earnings/detail/{code}` の `as_of`（`YYYY-MM-DD` か `YYYY-MM-DDTHH:MM[:SS][+09:00]`、オフセット無しは JST、日付だけは 0:00）を渡すと、その時刻までに読めた開示と XBRL だけで組んだ応答を返す（KAB-732）。読めた時刻の規則は `app/point_in_time.py`（時刻の無い開示はその日の 23:59:59 から読める）。まだ読めない `disclosure_no` は、無い番号と同じく最新の開示に落ちる。形が違えば `400`。`as_of` が無ければ応答は前と同じ。

## 財務 3 表

- 主要項目だけの表である。会社独自の要素と、対応の付かない PDF の行は足さない（`BS` は「その他」に入る）。

## 月次の公表日

- 書き込みで渡した `publication` は、値を載せた一番新しい月が初めて値を持つときだけ、その月の公表日になる。ほかに初めて値が付いた月は `unknown` / `carried_history` にする。`publication` が無ければ新しい月は `unknown` にする。

## エラー

- `ApiError` は `{"error": {"code": "...", "message": "..."}}` で返す。月次のほか、銘柄と大量保有の API も使う。
- コードとステータスの一覧は `tests/nonfunctional/test_api_errors.py` が持ち、コードが増減すると落ちる。1 つのコードは 1 つのステータスにだけ使う。
