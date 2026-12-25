# 一括ファイル（`data/bulk`）

全銘柄の過去で売買ルールを試すエージェントに、kabukpi だけが持つデータを J-Quants の一括ファイルと同じ書式で渡す（KAB-953）。種類・列・列の説明の正本は `app/bulk/datasets.py`、Key とファイルの作り方は `app/bulk/files.py`、作るジョブは `jobs/ops/bulk_files.py`（時刻は [JOBS.md](../JOBS.md)）、渡す口は `mcp/bulk_tools.py`。

## 使い方

分析用 MCP の `bulk_list` に `dataset`（と `from`・`to`）か `date` を渡し、返った `Key` を `bulk_get` に渡して（`keys` なら 1 回で 50 個まで） URL を受け取り、curl か requests で取る（`Python-urllib` は Cloudflare が 1010 で止めるので、`pandas.read_csv` に URL を直接渡せない）。応答の形は [MCP のツール](gen/mcp.md)。

```python
import pandas as pd

ids = {"Code": str, "DiscNo": str}
ranges = pd.read_csv("fins_forecast-ranges_202611.csv.gz", dtype=ids)
prices = pd.read_csv("equities_bars_daily_202611.csv.gz", dtype=ids)
joined = ranges.merge(prices, left_on=["Code", "DiscDate"], right_on=["Code", "Date"])
```

## J-Quants との分担

- J-Quants の一括ファイルにあるもの（株価、バリュエーション、銘柄一覧、決算サマリー、信用、空売り、指数など）は作らない。J-Quants から取る
- 大株主と大量保有報告書は J-Quants の API にもあるが、一括ファイルが無いので作る。適時開示の一覧の一括は別契約なので作る
- 列は、同じ意味のものが J-Quants にあれば名前・単位・値の書き方をそろえる。入れ子で返すものは 1 行 1 件に開く
- 会社予想の点の値と配当の実績は `/fins/summary` にあるので、`fins/financials` に入れない。レンジの予想だけ `fins/forecast-ranges` に置く

## 規則

- どの行も、読めるようになった日と時刻で始まる（決算・開示・月次は `DiscDate`・`DiscTime`、EDINET だけの種類は `SubDate`・`SubTime`）。規則は `app/point_in_time.py` で、時刻の無い日はその日の 23:59:59。分からなければ空
- 月と日はその日付で切る。過去の月は `historical/`、今月は 1 日ずつ `live/`、日付の無い行は `undated/`
- 訂正は別の行で、訂正前の行を残す。月次だけは同じ月の値が置き換わるので、置き換わった日時を `RevDate`・`RevTime` に出す
- 取り下げ・不開示になった EDINET の書類は、どの種類にも入れない。取込が財務の行を消す（[EDINET の取込](edinet.md)）ので、そろえた
- `xbrl_filings.fiscal_year_end` は、四半期報告書・半期報告書と四半期の短信では会計期間の末日が入っている。`CurFYEn` には使わず、短信は `statements`、有価証券報告書だけこの列から取る
- 月次の階層は、会社ごとの設定（`config/monthly/monthly_row_order.json`）がある会社だけ付ける。画面が行名から推測する階層は出さない。`ParentItem` は、上の階層に同じ指標・同じ単位の行がちょうど 1 つあるときだけ入れる

## 作り直し

毎回、全部の種類の全部の月を作り直し、中身が前と違うファイルだけを入れ替える。訂正・再解析・過去分の埋め込みがどの経路で入っても、次の回で反映される。変わった行を追う仕組みは持たない。

- `Size` と `LastModified` はファイルそのものから読む。URL は、発行したときの大きさと更新時刻に結び付ける。間に作り直されたら 403 になり、`bulk_get` で取り直す
- 作りかけは `.part` に書いてから入れ替える。途中で止まっても前のファイルが残る。最後に確かめ終えた時刻が `CheckedAt`
- 1 種類ごとに 1 本の読み取りで流し、行をためない

## URL

`https://kabukpi.com/analyst/bulk`。期限は 5 分。Key・口座・期限・大きさ・更新時刻に HMAC の署名を付ける。署名の鍵は初めて使うときに作り、`data/mcp/oauth.db` の `oauth_signing_keys` に置く。口座のトークンは URL に入らない。止めた口座の URL は使えない。

取ったファイルは口座ごとに `pt_reads` に残る（`tool` が `bulk_download`、`args` に `key` と `size`）。
