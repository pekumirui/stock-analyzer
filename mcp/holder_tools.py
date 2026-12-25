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


_FORMS = {"annual": "有価証券報告書", "semiannual": "半期報告書", "quarterly": "四半期報告書"}
_SAME_NAME = "同じ名前が複数あり比べない"
_NOT_IN_PREVIOUS = "前回の上位に無い"


def _filing(f: dict[str, Any]) -> str:
    form = ("訂正" if f["is_amendment"] else "") + _FORMS[f["doc_type"]]
    point = f"{f['as_of']} 時点の" if f["as_of"] else ""
    return f"{point}{form} {f['doc_id']}（{f['submitted_date']} 提出）"


def _split(s: dict[str, Any]) -> str:
    factor = s["adj_factor"]
    change = f"1 株→{1 / factor:.4g} 株" if factor < 1 else f"{factor:.4g} 株→1 株"
    return f"{s['ex_date']} 権利落ち {change}"


def _major_table(m: dict[str, Any], compare: bool) -> str:
    head = ["順位", "名前", "株数", "割合%"]
    rows = [[h["rank"], h["name"], _shares(h["shares_held"]), _ratio(h["ratio"])] for h in m["holders"]]
    if compare:
        head += ["割合の差", "前回の順位", "前回の株数"]
        for row, h in zip(rows, m["holders"], strict=True):
            p = h["previous"]
            row += (["", _SAME_NAME if h["name_repeated"] else _NOT_IN_PREVIOUS, ""] if p is None
                    else [_change(h["ratio"], p["ratio"]), p["rank"], _shares(p["shares_held"])])
    return _tsv([head, *rows])


def _major_lines(m: dict[str, Any] | None) -> list[str]:
    if m is None:
        return ["## 大株主", "有価証券報告書・半期報告書は無い"]
    latest, newer, previous = m["latest"], m["newer_unrecorded"], m["previous"]
    missing = (_filing(newer[0]) + (f" など {len(newer)} 件" if len(newer) > 1 else "")) if newer else ""
    if latest is None:
        return ["## 大株主", f"大株主は未収録: {missing}"]
    out = [f"## 大株主上位 {len(m['holders'])} 名（{latest['as_of']} 時点）", f"出どころ: {_filing(latest)}"]
    if newer:
        out.append(f"最新ではない。より新しい書類の大株主が未収録: {missing}")
    compare = previous is not None and previous["recorded"]
    if compare:
        out.append(f"前回: {_filing(previous)}。割合の差はポイント。名前は全角・半角と空白の違いだけをそろえて照らし、ほかの表記が変わった株主は「{_NOT_IN_PREVIOUS}」になる")
    elif previous is not None:
        out.append(f"増減は出せない。1 つ前の書類の大株主が未収録: {_filing(previous)}")
    else:
        out.append("増減は出せない。1 つ前の書類が無い")
    if m["splits"]:
        out.append(f"株式分割・併合があり、前回と今回の株数はそのまま比べられない（株数は書類のまま）: {'、'.join(map(_split, m['splits']))}")
    out.append(_major_table(m, compare))
    if m["dropped"]:
        gone = "、".join(f"{h['name']}（前回 {h['rank']} 位 {_ratio(h['ratio'])}%）" for h in m["dropped"])
        out.append(f"前回の上位にいて今回いない: {gone}")
    return out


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
    return "\n".join([*out, "", *_major_lines(d["major_shareholders"]), "", *_treasury_lines(d["treasury"])])
