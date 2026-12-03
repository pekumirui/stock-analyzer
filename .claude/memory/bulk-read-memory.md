---
name: bulk-read-memory
description: 全銘柄の株価など大量行を読むバッチは ORM でなく生カーソル。glibc の mmap しきい値も効く（KAB-694）
metadata:
  type: project
---

大量の行（daily_prices 535 万行など）を読むバッチでは、`Session.execute` / `db.query().all()` を使わず `db.connection().exec_driver_sql` で流して読み、日付は `CAST(julianday(date) - 1721424.5 AS INTEGER)` の整数で受けて `date` オブジェクトは使い回す。run_batch の起動時に `mallopt(M_MMAP_THRESHOLD, 128KiB)` を固定している。

**Why:** KAB-694 で本番の run_batch のピーク RSS 3,114MB → 212MB。効いたのは計算の分割より、(1) ORM が結果の全行を Row と行ごとの date にしてから返すこと（500 銘柄で +225MB）、(2) glibc が大きな配列の解放後に mmap しきい値を上げ、ヒープの穴が OS に返らないこと（malloc_trim で 367→165MB）、(3) 小さな配列が長く残ってヒープの穴を固定すること、の 3 つだった。架空データには決算が無く、決算後パフォーマンスの山は本番の DB（prod-run）でしか見えなかった。

**How to apply:** バッチのメモリを詰めるときは、段階ごとの RSS と「段階を抜けた後の常駐」を並べて測る（残りが malloc_trim で消えるならヒープの穴）。結果が同じことは新旧を本番の DB で全行突き合わせて確かめる（[[formal-check-real-code]]）。pandas の移動平均は起点で最後の 1 ビットが変わるので、読む期間を切ると保存値が毎日動く。
