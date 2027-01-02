---
name: earnings-model
description: stock-analyzer で銘柄の業績予想モデルを新規作成するときに使う。
---

1. `read(tool="model_snapshot", args={"code":"銘柄コード"})` で過去の実績を一括取得する。
2. `nextQuarter` からの四半期単独予想を `model_put` の `forecast` にまとめて保存する。
