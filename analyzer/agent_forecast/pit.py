from __future__ import annotations

import json
import sqlite3
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import point_in_time  # noqa: E402
from app.point_in_time import parse_as_of, readable_on  # noqa: E402

REPORT_DOC_TYPES = ("annual", "quarterly", "semiannual")
TANSHIN_SOURCES = ("tdnet", "tdnet_pdf")
PERIOD_TYPES = ("Q1", "Q2", "Q3", "FY")
SPLIT_RATIO = 1.25
SCALE_PAIRS = 8
SCALE_MIN_PAIRS = 4
GROSS_GAP_RATIO = 0.005
GROSS_GAP_FLOOR = 2.0
GROSS_ITEMS = ("net_sales", "gross_profit")
SCORED = {
    "net_sales": "net_sales",
    "gross_profit": "gross_profit",
    "sga": "sga",
    "operating_income": "operating_income",
    "ordinary_income": "ordinary_income",
    "net_income": "net_income",
    "eps": "eps_basic",
}
FORECAST_KEYS = {
    "current": {"net_sales": "FSales", "operating_profit": "FOP", "ordinary_profit": "FOdP", "profit": "FNP", "eps": "FEPS"},
    "next": {"net_sales": "NxFSales", "operating_profit": "NxFOP", "ordinary_profit": "NxFOdP", "profit": "NxFNp", "eps": "NxFEPS"},
}


@dataclass(frozen=True)
class Target:
    code: str
    period_type: str
    period_end: date
    as_of: datetime

    @property
    def id(self) -> str:
        return f"{self.code[:4] if self.code.endswith('0') else self.code}_{self.period_type}_{self.period_end:%Y%m%d}"


def connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _jst(value: object) -> datetime:
    return datetime.fromisoformat(str(value).replace("T", " ")[:19])


def _stamp(at: datetime) -> str:
    return at.strftime("%Y-%m-%d %H:%M")


def _num(value: object) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _scaled(value: object, unit: str | None) -> float | None:
    v = _num(value)
    if v is None:
        return None
    if unit == "JPY":
        return round(v / 1_000_000, 1)
    return round(v, 4)


def _doc(row: Mapping) -> dict:
    return {
        "doc_id": row["doc_id"],
        "source": row["source"],
        "submitted_at": _stamp(_jst(row["submitted_at"])),
        "amendment": bool(row["is_amendment"]),
    }


def _report_rows(con: sqlite3.Connection, code: str) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT f.id AS filing_id, f.source, f.doc_id, f.submitted_at, f.is_amendment, "
        "x.is_consolidated, x.period_start, x.period_end, x.value, x.unit, s.code AS item "
        "FROM xbrl_filings f JOIN xbrl_financials x ON x.filing_id = f.id "
        "JOIN xbrl_std_items s ON s.id = x.std_item_id "
        f"WHERE f.code = ? AND f.doc_type IN {REPORT_DOC_TYPES} AND x.value_kind = 'actual' "
        "AND x.range_side = 'point' AND x.target_period = f.period_type",
        (code,),
    ).fetchall()


def _version(row: Mapping) -> tuple:
    return readable_on(row["submitted_at"]), row["source"] in TANSHIN_SOURCES, bool(row["is_amendment"]), row["doc_id"]


def _merge(rows: Iterable[Mapping], key: Callable[[Mapping], tuple]) -> dict[tuple, list[Mapping]]:
    out: dict[tuple, list[Mapping]] = {}
    for r in sorted(rows, key=_version):
        out.setdefault(key(r), []).append(r)
    return out


def _consolidated_only(rows: list[Mapping]) -> list[Mapping]:
    flag = 1 if any(r["is_consolidated"] for r in rows) else 0
    return [r for r in rows if r["is_consolidated"] == flag]


def _docs(rows: Iterable[Mapping]) -> list[dict]:
    seen: dict[int, dict] = {}
    for r in rows:
        seen.setdefault(r["filing_id"], _doc(r))
    return list(seen.values())


def cumulative(con: sqlite3.Connection, code: str, as_of: datetime) -> list[dict]:
    rows = [r for r in _report_rows(con, code) if r["period_start"] and point_in_time.visible(as_of, r["submitted_at"])]
    out = []
    for (start, end), group in sorted(_merge(rows, lambda r: (r["period_start"], r["period_end"])).items(), key=lambda kv: (kv[0][1], kv[0][0])):
        group = _consolidated_only(group)
        values = {r["item"]: v for r in group if (v := _scaled(r["value"], r["unit"])) is not None}
        out.append({"consolidated": bool(group[-1]["is_consolidated"]), "docs": _docs(group),
                    "period_start": start, "period_end": end, "values": values})
    return out


def _millions(values: Mapping[str, float | None]) -> dict[str, float]:
    return {k: (round(v / 1_000_000, 1) if k != "eps" else v) for k, v in values.items() if v is not None}


def summaries(con: sqlite3.Connection, code: str, as_of: datetime) -> list[dict]:
    rows = con.execute(
        "SELECT disclosure_no, disclosed_date, disclosed_time, period_end, fiscal_year_end, net_sales, operating_profit, "
        "ordinary_profit, profit, eps, fy_net_sales, fy_operating_profit, fy_ordinary_profit, fy_profit, fy_eps, "
        "f2_net_sales, f2_operating_profit, f2_ordinary_profit, f2_profit, f2_eps, raw_json "
        "FROM statements WHERE code = ? ORDER BY disclosed_date, disclosed_time, disclosure_no",
        (code,),
    ).fetchall()
    out = []
    for r in rows:
        at = readable_on(r["disclosed_date"], r["disclosed_time"])
        if at is None or at > as_of:
            continue
        raw = json.loads(r["raw_json"]) if r["raw_json"] else {}
        candidates = (
            (r["fiscal_year_end"], "FY", {k: _num(r[f"fy_{k}"]) for k in FORECAST_KEYS["current"]}),
            (r["fiscal_year_end"], "H1", {k: _num(r[f"f2_{k}"]) for k in FORECAST_KEYS["current"]}),
            (raw.get("NxtFYEn"), "FY", {k: _num(raw.get(v)) for k, v in FORECAST_KEYS["next"].items()}),
            (raw.get("NxtFYEn"), "H1", {k: _num(raw.get(f"{v}2Q")) for k, v in FORECAST_KEYS["next"].items()}),
        )
        spans = [
            {"fiscal_year_end": str(fye)[:10], "span": kind, **vals}
            for fye, kind, values in candidates
            if fye and (vals := _millions(values))
        ]
        actual = _millions({k: _num(r[k]) for k in FORECAST_KEYS["current"]})
        if spans or actual:
            out.append({"disclosed_at": _stamp(at), "disclosure_no": r["disclosure_no"], "period_end": r["period_end"],
                        "actual": actual, "forecasts": spans})
    return out


def announcement(con: sqlite3.Connection, code: str, period_type: str, period_end: date) -> sqlite3.Row | None:
    return con.execute(
        "SELECT id AS filing_id, source, doc_id, disclosure_no, submitted_at, is_amendment, title FROM xbrl_filings "
        f"WHERE code = ? AND period_type = ? AND fiscal_year_end = ? AND doc_type IN {REPORT_DOC_TYPES} "
        f"AND source IN {TANSHIN_SOURCES} AND is_amendment = 0 ORDER BY submitted_at, id LIMIT 1",
        (code, period_type, period_end.isoformat()),
    ).fetchone()


def _filing_cumulative(con: sqlite3.Connection, filing_id: int, period_end: date) -> tuple[str | None, bool, dict[str, float]]:
    rows = [
        r for r in con.execute(
            "SELECT x.is_consolidated, x.period_start, x.value, x.unit, s.code AS item FROM xbrl_financials x "
            "JOIN xbrl_std_items s ON s.id = x.std_item_id JOIN xbrl_filings f ON f.id = x.filing_id "
            "WHERE x.filing_id = ? AND x.value_kind = 'actual' AND x.range_side = 'point' "
            "AND x.target_period = f.period_type AND x.period_end = ? AND x.period_start IS NOT NULL",
            (filing_id, period_end.isoformat()),
        )
    ]
    rows = _consolidated_only(rows)
    start = rows[0]["period_start"] if rows else None
    consolidated = bool(rows[0]["is_consolidated"]) if rows else False
    return start, consolidated, {r["item"]: v for r in rows if (v := _scaled(r["value"], r["unit"])) is not None}


def _year_before(iso: str) -> str:
    d = date.fromisoformat(iso)
    if (d + timedelta(days=1)).day == 1:
        return (date(d.year - 1 + d.month // 12, d.month % 12 + 1, 1) - timedelta(days=1)).isoformat()
    return d.replace(year=d.year - 1).isoformat()


def _fy_end(period_start: str) -> str:
    s = date.fromisoformat(period_start)
    return (date(s.year + 1, s.month, 1) - timedelta(days=1)).isoformat()


def _with_eps(entry: dict | None, sums: list[dict]) -> dict | None:
    if entry is None or "eps_basic" in entry["values"]:
        return entry
    eps = [x["actual"]["eps"] for x in sums if x["period_end"] == entry["period_end"] and "eps" in x["actual"]]
    return {**entry, "values": {**entry["values"], "eps_basic": eps[-1]}} if eps else entry


def _months(start: str, end: str) -> int:
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    return (e.year - s.year) * 12 + e.month - s.month + 1


def _previous(cumulative: list[dict], start: str, end: str, sums: list[dict]) -> dict | None:
    span = _months(start, end) - 3
    earlier = next((c for c in cumulative if c["period_start"] == start and _months(start, c["period_end"]) == span), None)
    return _with_eps(earlier, sums)


def gross_gap(values: Mapping[str, float]) -> float | None:
    sales, cost, gross = (values.get(k) for k in ("net_sales", "cost_of_sales", "gross_profit"))
    if sales is None or cost is None or gross is None:
        return None
    gap = sales - cost - gross
    return gap if abs(gap) > max(GROSS_GAP_FLOOR, abs(sales) * GROSS_GAP_RATIO) else None


def broken_difference(
    prev: dict, prev_at: datetime, cur_at: datetime, cur_consolidated: bool, split_days: Iterable[date],
    prev_shares: float | None, cur_shares: float | None, cur_values: Mapping[str, float],
) -> dict[str, str]:
    reasons = {}
    for side, values in (("前の累計", prev["values"]), ("今回の累計", cur_values)):
        if (gap := gross_gap(values)) is not None:
            reason = (f"{side}で売上高 − 売上原価 − 売上総利益が {gap:,.1f} 百万円合わず、"
                      "売上高と売上総利益の定義が前後の累計でそろっていると言えない")
            reasons.update({item: reason for item in GROSS_ITEMS if item not in reasons})
    if prev["consolidated"] != cur_consolidated:
        reasons["all"] = "前の累計と連結・非連結が違うので、累計の差が同じ範囲の単独にならない"
    hit = sorted(d for d in split_days if prev_at.date() < d <= cur_at.date())
    if hit:
        reasons["eps"] = f"株式分割・併合の権利落ち日 {hit[0]} が前の累計の開示と今回の開示の間にあり、EPS の株数がそろわない"
    elif prev_shares and cur_shares and not 1 / SPLIT_RATIO < cur_shares / prev_shares < SPLIT_RATIO:
        reasons["eps"] = f"期末の発行済株式数が {prev_shares:,.0f} → {cur_shares:,.0f} と {SPLIT_RATIO} 倍以上違い、EPS の株数がそろわない"
    return reasons


def _standalone(cum: Mapping[str, float], prev: dict | None, first: bool, breaks: Mapping[str, str]) -> dict:
    values: dict[str, float] = {}
    excluded: dict[str, str] = {}
    for key, item in SCORED.items():
        if item not in cum:
            continue
        reason = breaks.get("all") or breaks.get(key)
        if reason:
            excluded[key] = reason
        elif first:
            values[key] = cum[item]
        elif prev is not None and item in prev["values"]:
            values[key] = round(cum[item] - prev["values"][item], 2 if key == "eps" else 1)
    return {"values": values, "excluded": excluded}


def _latest_forecast(forecasts: list[dict], fiscal_year_end: str, span: str) -> dict | None:
    found = [
        (f["disclosed_at"], f["disclosure_no"], s) for f in forecasts for s in f["forecasts"]
        if s["fiscal_year_end"] == fiscal_year_end and s["span"] == span
    ]
    if not found:
        return None
    at, no, values = max(found, key=lambda x: (x[0], x[1]))
    return {"disclosed_at": at, "disclosure_no": no, "values": values}


def forecast_baseline(target: Target, start: str, prev: dict | None, forecasts: list[dict], breaks: Mapping[str, str]) -> dict:
    span = {"FY": "FY", "Q2": "H1"}.get(target.period_type)
    if span is None:
        return {"values": None, "reason": "会社予想は通期と第 2 四半期累計だけで、この四半期の単独は引き算で決まらない"}
    if prev is None:
        return {"values": None, "reason": "前の累計が as_of までの書類に無い"}
    fc = _latest_forecast(forecasts, _fy_end(start), span)
    if fc is None:
        return {"values": None, "reason": f"as_of までに {'通期' if span == 'FY' else '第 2 四半期累計'}の会社予想が無い"}
    values, excluded = {}, {}
    for key, fkey in (("net_sales", "net_sales"), ("operating_income", "operating_profit"),
                      ("ordinary_income", "ordinary_profit"), ("net_income", "profit"), ("eps", "eps")):
        item = SCORED[key]
        reason = breaks.get("all") or breaks.get(key)
        if fkey not in fc["values"] or item not in prev["values"]:
            continue
        if reason:
            excluded[key] = reason
        else:
            values[key] = round(fc["values"][fkey] - prev["values"][item], 2 if key == "eps" else 1)
    return {"source": {k: fc[k] for k in ("disclosed_at", "disclosure_no")}, "span": span,
            "minus_cumulative_to": prev["period_end"], "values": values, "excluded": excluded}


def _split_days(con: sqlite3.Connection, code: str) -> list[date]:
    return [date.fromisoformat(r[0][:10]) for r in con.execute(
        "SELECT date FROM daily_prices WHERE code = ? "
        "AND (ex_rt IN ('1', '2') OR (adj_factor IS NOT NULL AND adj_factor != 1.0 AND COALESCE(ex_rt, '') != '3'))",
        (code,),
    )]


def _shares(con: sqlite3.Connection, code: str, period_end: str) -> float | None:
    for r in con.execute(
        "SELECT raw_json FROM statements WHERE code = ? AND period_end = ? AND type_of_document NOT LIKE '%Revision%' "
        "ORDER BY disclosed_date, disclosed_time, disclosure_no",
        (code, period_end),
    ):
        shares = _num(json.loads(r["raw_json"] or "{}").get("ShOutFY"))
        if shares:
            return shares
    return None


def _first_at(entry: dict) -> datetime:
    return datetime.fromisoformat(entry["docs"][0]["submitted_at"])


def _breaks(con: sqlite3.Connection, code: str, prev: dict | None, cur_end: str, cur_at: datetime, consolidated: bool,
            cur_values: Mapping[str, float]) -> dict[str, str]:
    if prev is None:
        return {}
    return broken_difference(prev, _first_at(prev), cur_at, consolidated, _split_days(con, code),
                             _shares(con, code, prev["period_end"]), _shares(con, code, cur_end), cur_values)


def quarter(con: sqlite3.Connection, code: str, start: str, end: str, as_of: datetime, cum: list[dict],
            sums: list[dict]) -> dict | None:
    cur = next((c for c in cum if c["period_start"] == start and c["period_end"] == end), None)
    if cur is None:
        return None
    cur = _with_eps(cur, sums)
    first = _months(start, end) == 3
    prev = None if first else _previous(cum, start, end, sums)
    breaks = _breaks(con, code, prev, end, _first_at(cur), cur["consolidated"], cur["values"])
    later = sorted(d for d in _split_days(con, code) if _first_at(cur).date() < d <= as_of.date())
    if later and "eps" not in breaks:
        breaks = {**breaks, "eps": f"{end} の期の開示のあと {later[0]} に株式分割・併合の権利落ちがあり、締切時点の EPS と株数がそろわない"}
    return _standalone(cur["values"], prev, first, breaks)


def prior_year_baseline(con: sqlite3.Connection, target: Target, start: str, cum: list[dict], sums: list[dict]) -> dict:
    p_start, p_end = _year_before(start), _year_before(target.period_end.isoformat())
    got = quarter(con, target.code, p_start, p_end, target.as_of, cum, sums)
    if got is None:
        return {"values": None, "reason": "前年同期の累計が as_of までの書類に無い"}
    return {"period_start": p_start, "period_end": p_end, **got}


def seasonal_scale(con: sqlite3.Connection, target: Target, cum: list[dict], sums: list[dict]) -> dict:
    quarters = {
        (c["period_start"], c["period_end"]): got for c in cum
        if c["period_end"] < target.period_end.isoformat() and _months(c["period_start"], c["period_end"]) in (3, 6, 9, 12)
        and (got := quarter(con, target.code, c["period_start"], c["period_end"], target.as_of, cum, sums)) is not None
    }
    diffs: dict[str, list[float]] = {key: [] for key in SCORED
                                     if any(key in q["values"] or key in q["excluded"] for q in quarters.values())}
    for start, end in sorted(quarters, key=lambda k: k[1], reverse=True):
        now, before = quarters[start, end]["values"], quarters.get((_year_before(start), _year_before(end)), {}).get("values", {})
        for key, found in diffs.items():
            if key in now and key in before and len(found) < SCALE_PAIRS:
                found.append(abs(now[key] - before[key]))
    values, excluded = {}, {}
    for key, found in diffs.items():
        if len(found) < SCALE_MIN_PAIRS:
            excluded[key] = f"as_of までの書類で前年同期との差が {len(found)} 組しか取れない（{SCALE_MIN_PAIRS} 組から出す）"
        elif not any(found):
            excluded[key] = "前年同期との差がすべて 0"
        else:
            values[key] = round(sum(found) / len(found), 2 if key == "eps" else 1)
    return {"values": values, "pairs": {key: len(found) for key, found in diffs.items()}, "excluded": excluded}


def _announced_eps(con: sqlite3.Connection, disclosure_no: str) -> float | None:
    row = con.execute("SELECT eps FROM statements WHERE disclosure_no = ?", (disclosure_no,)).fetchone()
    return _num(row["eps"]) if row else None


def answer(con: sqlite3.Connection, target: Target, cum: list[dict], sums: list[dict]) -> dict | None:
    ann = announcement(con, target.code, target.period_type, target.period_end)
    if ann is None:
        return None
    start, consolidated, values = _filing_cumulative(con, ann["filing_id"], target.period_end)
    if "eps_basic" not in values and (eps := _announced_eps(con, ann["disclosure_no"])) is not None:
        values["eps_basic"] = eps
    first = target.period_type == "Q1"
    prev = None if first or not start else _previous(cum, start, target.period_end.isoformat(), sums)
    announced_at = readable_on(ann["submitted_at"])
    breaks = dict(_breaks(con, target.code, prev, target.period_end.isoformat(), announced_at, consolidated, values))
    unseen = sorted(
        d for d in _split_days(con, target.code)
        if not point_in_time.visible(target.as_of, d.isoformat()) and d <= announced_at.date()
    )
    if unseen and "eps" not in breaks:
        breaks["eps"] = f"締切のあと発表までの {unseen[0]} に株式分割・併合の権利落ちがあり、EPS の株数がそろわない"
    no_start = {"values": None, "reason": "今回の書類に累計が無い"}
    return {
        "announced_at": _stamp(announced_at),
        "doc": _doc(ann),
        "title": ann["title"],
        "period_start": start,
        "consolidated": consolidated,
        "cumulative": values,
        "previous_cumulative": {"period_end": prev["period_end"], "values": prev["values"]} if prev else None,
        "standalone": _standalone(values, prev, first, breaks),
        "baselines": {
            "company_forecast": forecast_baseline(target, start, prev, sums, breaks) if start else no_start,
            "prior_year": prior_year_baseline(con, target, start, cum, sums) if start else no_start,
            "seasonal_scale": seasonal_scale(con, target, cum, sums),
        },
    }


def forecast_revision(con: sqlite3.Connection, target: Target) -> dict:
    firsts: dict[tuple, datetime] = {}
    for r in con.execute(
        "SELECT period_type, fiscal_year_end, submitted_at FROM xbrl_filings "
        f"WHERE code = ? AND doc_type IN {REPORT_DOC_TYPES} AND source IN {TANSHIN_SOURCES} AND is_amendment = 0 "
        "AND fiscal_year_end < ?",
        (target.code, target.period_end.isoformat()),
    ):
        at = readable_on(r["submitted_at"])
        if at <= target.as_of:
            key = (r["period_type"], r["fiscal_year_end"])
            firsts[key] = min(at, firsts.get(key, at))
    previous = max(firsts.values(), default=None)
    revisions = []
    for r in con.execute(
        "SELECT disclosure_no, disclosed_date, disclosed_time FROM statements "
        "WHERE code = ? AND type_of_document LIKE '%EarnForecastRevision%' ORDER BY disclosed_date, disclosed_time",
        (target.code,),
    ):
        at = readable_on(r["disclosed_date"], r["disclosed_time"])
        if (previous is None or at > previous) and at <= target.as_of:
            revisions.append({"disclosed_at": _stamp(at), "disclosure_no": r["disclosure_no"]})
    return {"previous_announcement": _stamp(previous) if previous else None, "revisions": revisions, "revised": bool(revisions)}


def find_targets(
    con: sqlite3.Connection,
    cutoff_after: datetime,
    *,
    until: datetime | None = None,
    codes: Iterable[str] | None = None,
    lead: timedelta = timedelta(minutes=1),
) -> list[Target]:
    rows = con.execute(
        "SELECT code, period_type, fiscal_year_end, MIN(submitted_at) AS first_at FROM xbrl_filings "
        f"WHERE doc_type IN {REPORT_DOC_TYPES} AND source IN {TANSHIN_SOURCES} AND is_amendment = 0 "
        "AND period_type IS NOT NULL AND fiscal_year_end IS NOT NULL "
        "GROUP BY code, period_type, fiscal_year_end ORDER BY first_at, code",
    ).fetchall()
    wanted = {c if len(c) == 5 else f"{c}0" for c in codes} if codes else None
    out = []
    for r in rows:
        at = readable_on(r["first_at"])
        if at < cutoff_after or (until is not None and at > until) or (wanted and r["code"] not in wanted):
            continue
        out.append(Target(r["code"], r["period_type"], date.fromisoformat(r["fiscal_year_end"][:10]), at - lead))
    return out


def company(con: sqlite3.Connection, code: str) -> str:
    row = con.execute("SELECT name FROM stocks WHERE code = ?", (code,)).fetchone()
    return row["name"] if row and row["name"] else code


def build(target: Target, stock_db: Path, root: Path) -> dict:
    base = root / target.id
    (base / "answer").mkdir(parents=True, exist_ok=True)
    con = connect(stock_db)
    cum = cumulative(con, target.code, target.as_of)
    ans = answer(con, target, cum, summaries(con, target.code, target.as_of))
    manifest = {
        "id": target.id,
        "code": target.code,
        "name": company(con, target.code),
        "period_type": target.period_type,
        "period_end": target.period_end.isoformat(),
        "fiscal_year_end": fiscal_year_end(target),
        "as_of": target.as_of.isoformat(),
        "announced_at": ans["announced_at"] if ans else None,
        "consolidated": any(c["consolidated"] for c in cum[-1:]),
        "forecast_revision": forecast_revision(con, target),
    }
    con.close()
    (base / "answer" / "actual.json").write_text(json.dumps(ans, ensure_ascii=False, indent=1), encoding="utf-8")
    (base / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def fiscal_year_end(target: Target) -> str:
    end = target.period_end
    k = end.year * 12 + end.month - 1 + 3 * (4 - PERIOD_TYPES.index(target.period_type) - 1)
    return f"{k // 12:04d}-{k % 12 + 1:02d}"
