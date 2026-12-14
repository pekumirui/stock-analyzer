# analyzer

`stock.db` を読むだけのオフライン分析。読み取り専用で開くことと、ほかから import されないことは `tests/nonfunctional/test_analyzer_isolated.py` が確かめる。

## 約束

- 1 つの問いに 1 フォルダ。`<テーマ>/` に実行スクリプトと結果の `README.md` を置く
- 結果の `README.md` には、問い・データ期間・定義・結論・実行コマンドを書く。数字は実行時点のもの
- 生成物（CSV・パネル）は `--out` で `/tmp` などリポジトリ外へ出す。コミットするのは結果の要約とグラフの PNG だけ
- 分析期間と確認期間を分ける。分析期間だけで良く見えた結論は採らない
- 2 つ目の分析で同じ処理（価格の調整、月末判定、Newey-West など）が要ったら `common/` に切り出す。それまでは各スクリプトに置く
- 例外: `agent_forecast/` は開示と本番の月次 API を材料にエージェントを回す。約束は [`agent_forecast/README.md`](agent_forecast/README.md)
- 終わった問いのフォルダは `onedrive:stock-analyzer-notes/analyzer/<テーマ>/` に退避して消し、一覧の行だけ残す

## 一覧

| フォルダ | 問い | 結論 | 日付 |
|---|---|---|---|
| `momentum/`（退避済み） | 過去 3 か月（と 12-1）の対 TOPIX 超過リターンは、次の 3 か月を予測するか | 予測力は確認できない | 2026-10-02 |
| [`agent_forecast/`](agent_forecast/README.md) | 決算予想をエージェントにさせるとき、月次（PDF / 月次 API）と説明資料は精度とトークンにどう効くか | 売上は月次で決まる（Claude / Grok 4.6）。利益は Claude では月次＋説明資料、Grok 4.6 では月次までで頭打ち。月次は API の方が少ないトークン（ＫｅｅＰｅｒ技研、Claude は E・F 3 回、Grok は各 1 回） | 2026-10-07 |
| `deck_reader/`（退避済み） | 決算説明資料を LLM に読ませ、ページ要約と数値ファクトを正確・安価に取れるか（PoC。本番の取込は別 issue） | 抽出役は Haiku。Qwen3.5-9B（自前 GPU）は多系列の積み上げ棒で読み飛ばしと捏造、数字の多いページで出力切れ。Haiku は 9B が失敗した 8 ページで JSON 正常・未照合 0 | 2026-11-02 |
| 半導体の先行指標（リポジトリ外。結果は Claude Doc「半導体売上の先行指標（工程別オルタナティブデータ）の調査と定量検証」 https://claude.ai/artifact/N7JJrtDEoMW8eHViLHZWcj ） | WSTS の月次売上に先行する指標はあるか。SOX より先に動く実データはあるか | 多重検定の補正後に先行が残ったのは 6 本（SOX、東京エレクトロン・ASML・Applied Materials・TSMC の株価で 2〜4 か月、Unimicron の月次売上）。企業の実績の大半は一致か遅行。SOX の 1〜6 か月先を先回りする実データは無く、実データの水準が高いと先の株価が下がる逆張りの関係だけ（米鉱工業生産・半導体と韓国の総輸出） | 2026-12-04 |

## 半導体の先行指標で使ったデータ

- 取れたもの: WSTS Historical Billings の xlsx、FRED の CSV、SEAJ の xls、MOPS の月次営収（`mopsov.twse.com.tw/nas/t21/sii/t21sc03_<民国年>_<月>_0.html`。`mops.twse.com.tw` は弾かれる）、SEC の companyfacts API、UN Comtrade の preview API（1 回 1 か月分。無料枠を使い切ると約 20 分待つ）、Yahoo の chart API、pytrends（429 が出やすい）
- この VM から取れなかったもの: METI（403）、台湾経済部の外銷訂單の CSV（Cloudflare）、e-Stat（キーが要る）
- 再検証や候補の追加は、上のデータ源から始める。結論は「株価以外の実データはほとんど先行しない」を前提に話す
