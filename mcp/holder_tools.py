from __future__ import annotations

from typing import Any
from urllib.parse import quote

from earnings_tools import APP_TIMEOUT, GetJson, _tsv, code4

BELOW_RATIO = 0.05


def _ratio(v: float | None) -> str:
    return "" if v is None else f"{v * 100:.2f}"


def _change(cur: float | None, prev: float | None) -> str:
    return "" if cur is None or prev is None else f"{(cur - prev) * 100:+.2f}"


def _shares(v: int | None) -> str:
    return "" if v is None else f"{v:,}"


def _treasury_lines(t: dict[str, Any] | None) -> list[str]:
    if t is None:
        return ["## 自己株", "自己株券買付状況報告書は無い"]
    ratio = _ratio(t["treasury_ratio"])
    out = [f"## 自己株（{t['report_month'] or '月の記載なし'} の自己株券買付状況報告書）",
           f"発行済 {_shares(t['issued_shares'])} 株 / 自己株 {_shares(t['treasury_shares'])} 株" + (f"（{ratio}%）" if ratio else "")]
    if not t["active"]:
        return [*out, "取得期間中の自社株買いは無い"]
    head = ["決議日", "取得の期限", "取得枠の株数", "累計の取得株数", "進み具合%"]
    rows = [[a["resolution_date"], a["acquire_to"], _shares(a["limit_shares"]), _shares(a["cumulative_shares"]),
             "" if a["progress_shares"] is None else f"{a['progress_shares'] * 100:.1f}"] for a in t["active"]]
    return [*out, "", "## 取得期間中の自社株買い", _tsv([head, *rows])]


def tool_stock_holders(get_json: GetJson, code5: str) -> str:
    d = get_json(f"/api/stock/{quote(code5, safe='')}/holders", None, APP_TIMEOUT)
    holders = d["large_holders"]
    out = [f"{code4(d['code'])} 大量保有報告 {len(holders)} 件（提出者ごとの最新。保有割合の大きい順で、5% を下回った提出者は後ろ）"]
    if holders:
        head = ["提出者", "保有割合%", "前回との差", "義務発生日", "提出日", "5%未満", "保有目的"]
        rows = [[h["filer_name"] or h["filer_edinet_code"], _ratio(h["holding_ratio"]),
                 _change(h["holding_ratio"], h["holding_ratio_prev"]), h["obligation_date"], h["file_date"],
                 "はい" if (h["holding_ratio"] or 0) < BELOW_RATIO else "", h["purpose"]] for h in holders]
        out.append(_tsv([head, *rows]))
    return "\n".join([*out, "", *_treasury_lines(d["treasury"])])
