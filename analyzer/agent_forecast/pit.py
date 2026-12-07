from __future__ import annotations

import json
import re
import shutil
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
END_OF_DAY = time(23, 59, 59)
REPORT_DOC_TYPES = ("annual", "quarterly", "semiannual")
TANSHIN_SOURCES = ("tdnet", "tdnet_pdf")
PERIOD_TYPES = ("Q1", "Q2", "Q3", "FY")
SPLIT_RATIO = 1.25
TANSHIN_NO = re.compile(r"\d{14}$")
FILE_UNSAFE = re.compile(r"[^\w.\-]+")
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


def parse_as_of(raw: str | datetime) -> datetime:
    dt = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw).strip())
    if dt.tzinfo is not None:
        dt = dt.astimezone(JST).replace(tzinfo=None)
    return dt


def readable_on(day: object, clock: object = None) -> datetime | None:
    if day in (None, ""):
        return None
    text = str(day).strip().replace("T", " ")
    d = date.fromisoformat(text[:10])
    hhmmss = (str(clock).strip() if clock else text[11:19]) or ""
    if not hhmmss or hhmmss == "00:00:00":
        return datetime.combine(d, END_OF_DAY)
    return datetime.combine(d, time.fromisoformat(hhmmss))


@dataclass(frozen=True)
class Clock:
    kind: str
    column: str
    missing: str
    readable_at: Callable[[Mapping], datetime | None]


CLOCKS: dict[str, Clock] = {
    c.kind: c
    for c in (
        Clock(
            "financials", "stock.db xbrl_filings.submitted_at（EDINET は edinet_documents.submit_datetime と同じ値）",
            "NOT NULL。時刻が 00:00:00 ならその日の 23:59:59 とみなす",
            lambda r: readable_on(r["submitted_at"]),
        ),
        Clock(
            "statements", "stock.db statements.disclosed_date + disclosed_time（短信サマリーの実績と会社予想）",
            "時刻が無い・00:00:00 ならその日の 23:59:59 とみなす",
            lambda r: readable_on(r["disclosed_date"], r["disclosed_time"]),
        ),
        Clock(
            "text", "corpus.db documents.available_at（短信は submitted_at、有報は EDINET の提出日時）",
            "NOT NULL。時刻が 00:00:00 ならその日の 23:59:59 とみなす",
            lambda r: readable_on(r["available_at"]),
        ),
        Clock(
            "monthly", "stock.db monthly_publications.published_on + published_time（その月の最初の公表）",
            "時刻が無ければその日の 23:59:59。公表日が無い月（basis=unknown）と公表の行が無い月は入れない",
            lambda r: readable_on(r["published_on"], r["published_time"]),
        ),
        Clock(
            "briefing", "stock.db briefing_documents.pubdate",
            "00:00:00 は日付だけの記録とみなしてその日の 23:59:59",
            lambda r: readable_on(r["pubdate"]),
        ),
    )
}


def visible(kind: str, row: Mapping, as_of: datetime, since: datetime | None = None) -> bool:
    at = CLOCKS[kind].readable_at(row)
    return at is not None and at <= as_of and (since is None or at >= since)


@dataclass(frozen=True)
class Target:
    code: str
    period_type: str
    period_end: date
    as_of: datetime

    @property
    def id(self) -> str:
        return f"{self.code[:4] if self.code.endswith('0') else self.code}_{self.period_type}_{self.period_end:%Y%m%d}"


@dataclass(frozen=True)
class Sources:
    stock_db: Path
    corpus_db: Path | None = None
    briefings_db: Path | None = None
    briefing_dir: Path | None = None
    immutable: bool = False


@dataclass
class Counts:
    included: dict[str, int] = field(default_factory=dict)
    excluded: dict[str, int] = field(default_factory=dict)

    def add(self, kind: str, ok: bool, n: int = 1) -> None:
        bucket = self.included if ok else self.excluded
        bucket[kind] = bucket.get(kind, 0) + n


def connect(path: Path, *, immutable: bool = False) -> sqlite3.Connection:
    flag = "&immutable=1" if immutable else ""
    con = sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro{flag}", uri=True)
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


def _unit_label(unit: str | None) -> str:
    return {"JPY": "百万円", "JPYPerShares": "円"}.get(unit or "", unit or "")


def _doc(row: Mapping) -> dict:
    return {
        "doc_id": row["doc_id"],
        "source": row["source"],
        "submitted_at": _stamp(_jst(row["submitted_at"])),
        "amendment": bool(row["is_amendment"]),
    }


def _report_rows(con: sqlite3.Connection, code: str) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT f.id AS filing_id, f.source, f.doc_id, f.doc_type, f.period_type, f.submitted_at, f.is_amendment, "
        "x.is_consolidated, x.period_start, x.period_end, x.value, x.unit, s.code AS item, s.label_ja, s.statement "
        "FROM xbrl_filings f JOIN xbrl_financials x ON x.filing_id = f.id "
        "JOIN xbrl_std_items s ON s.id = x.std_item_id "
        f"WHERE f.code = ? AND f.doc_type IN {REPORT_DOC_TYPES} AND x.value_kind = 'actual' "
        "AND x.range_side = 'point' AND x.target_period = f.period_type",
        (code,),
    ).fetchall()


def _merge(rows: Iterable[Mapping], key: Callable[[Mapping], tuple]) -> dict[tuple, list[Mapping]]:
    out: dict[tuple, list[Mapping]] = {}
    for r in sorted(rows, key=lambda r: (_jst(r["submitted_at"]), r["filing_id"])):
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


def financials(con: sqlite3.Connection, code: str, as_of: datetime, since: datetime | None, counts: Counts) -> dict:
    rows = []
    for r in _report_rows(con, code):
        ok = visible("financials", r, as_of)
        counts.add("financials", ok)
        if ok:
            rows.append(r)
    items: dict[str, dict] = {}
    cumulative: list[dict] = []
    balance: list[dict] = []
    for (start, end), group in sorted(_merge(rows, lambda r: (r["period_start"] or "", r["period_end"])).items(), key=lambda kv: (kv[0][1], kv[0][0])):
        group = _consolidated_only(group)
        values: dict[str, float] = {}
        for r in group:
            items.setdefault(r["item"], {"label": r["label_ja"], "statement": r["statement"], "unit": _unit_label(r["unit"])})
            v = _scaled(r["value"], r["unit"])
            if v is not None:
                values[r["item"]] = v
        head = {
            "period_type": group[-1]["period_type"],
            "consolidated": bool(group[-1]["is_consolidated"]),
            "docs": _docs(group),
        }
        if start:
            cumulative.append({**head, "period_start": start, "period_end": end, "values": values})
        else:
            balance.append({**head, "as_of": end, "values": values})
    if since is not None:
        floor = since.date().isoformat()
        cumulative = [c for c in cumulative if c["period_end"] >= floor]
        balance = [b for b in balance if b["as_of"] >= floor]
    return {"items": items, "cumulative": cumulative, "balance_sheet": balance}


def segments(con: sqlite3.Connection, code: str, as_of: datetime, since: datetime | None, counts: Counts) -> list[dict]:
    rows = con.execute(
        "SELECT f.id AS filing_id, f.source, f.doc_id, f.submitted_at, f.is_amendment, f.period_type, "
        "g.is_consolidated, g.period_start, g.period_end, g.member, g.member_label_ja, g.member_kind, g.value, g.unit, "
        "s.code AS item FROM xbrl_filings f JOIN xbrl_segments g ON g.filing_id = f.id "
        "JOIN xbrl_std_items s ON s.id = g.std_item_id WHERE f.code = ?",
        (code,),
    ).fetchall()
    kept = []
    for r in rows:
        ok = visible("financials", r, as_of)
        counts.add("segments", ok)
        if ok:
            kept.append(r)
    out = []
    floor = since.date().isoformat() if since is not None else ""
    for (start, end), group in sorted(_merge(kept, lambda r: (r["period_start"] or "", r["period_end"])).items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if end < floor:
            continue
        group = _consolidated_only(group)
        members: dict[str, dict] = {}
        for r in group:
            label = r["member_label_ja"] or r["member"]
            entry = members.setdefault(r["member"], {"label": label, "kind": r["member_kind"], "values": {}})
            entry["label"] = label
            v = _scaled(r["value"], r["unit"])
            if v is not None:
                entry["values"][r["item"]] = v
        out.append({
            "period_type": group[-1]["period_type"],
            "period_start": start or None,
            "period_end": end,
            "docs": _docs(group),
            "members": list(members.values()),
        })
    return out


def _millions(values: Mapping[str, float | None]) -> dict[str, float]:
    return {k: (round(v / 1_000_000, 1) if k != "eps" else v) for k, v in values.items() if v is not None}


def summaries(con: sqlite3.Connection, code: str, as_of: datetime, since: datetime | None, counts: Counts) -> list[dict]:
    rows = con.execute(
        "SELECT disclosure_no, disclosed_date, disclosed_time, type_of_period, type_of_document, period_start, period_end, "
        "fiscal_year_end, is_revision, net_sales, operating_profit, ordinary_profit, profit, eps, "
        "fy_net_sales, fy_operating_profit, fy_ordinary_profit, fy_profit, fy_eps, "
        "f2_net_sales, f2_operating_profit, f2_ordinary_profit, f2_profit, f2_eps, raw_json "
        "FROM statements WHERE code = ? ORDER BY disclosed_date, disclosed_time, disclosure_no",
        (code,),
    ).fetchall()
    out = []
    for r in rows:
        ok = visible("statements", r, as_of, since)
        counts.add("statements", ok)
        if not ok:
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
        if not (spans or actual):
            continue
        out.append({
            "disclosed_at": _stamp(CLOCKS["statements"].readable_at(r)),
            "disclosure_no": r["disclosure_no"],
            "document": r["type_of_document"],
            "revision": bool(r["is_revision"]),
            "period_type": r["type_of_period"],
            "period_start": r["period_start"],
            "period_end": r["period_end"],
            "actual": actual,
            "forecasts": spans,
        })
    return out


def _corpus_docs(con: sqlite3.Connection, code: str, as_of: datetime, since: datetime | None, counts: Counts) -> list[sqlite3.Row]:
    rows = con.execute(
        "SELECT source, doc_id, period_type, period_end, is_amendment, available_at FROM documents WHERE code = ? "
        "ORDER BY available_at, doc_id",
        (code,),
    ).fetchall()
    zips = {r["doc_id"][-14:] for r in rows if r["source"] == "tdnet" and len(r["doc_id"]) > 14}
    kept = []
    for r in rows:
        ok = visible("text", r, as_of, since)
        counts.add("text", ok)
        if ok and not (r["source"] == "tdnet" and TANSHIN_NO.fullmatch(r["doc_id"]) and r["doc_id"] in zips):
            kept.append(r)
    return kept


def _safe(name: str) -> str:
    return FILE_UNSAFE.sub("_", name).strip("_") or "x"


def texts(con: sqlite3.Connection, code: str, as_of: datetime, since: datetime | None, counts: Counts, out: Path) -> dict:
    docs = _corpus_docs(con, code, as_of, since, counts)
    index: list[dict] = []
    files: dict[tuple[str, str, str], str] = {}
    for d in docs:
        at = CLOCKS["text"].readable_at(d)
        kind = "tanshin" if d["source"] == "tdnet" else "yuho"
        folder = f"{at:%Y%m%d-%H%M}_{kind}_{d['period_type'] or 'NA'}_{d['period_end'] or 'NA'}_{_safe(d['doc_id'])}"
        sections = con.execute(
            "SELECT section, doc_type, chars, text FROM latest_sections WHERE source = ? AND doc_id = ? ORDER BY id",
            (d["source"], d["doc_id"]),
        ).fetchall()
        if not sections:
            continue
        (out / folder).mkdir(parents=True, exist_ok=True)
        entries = []
        for n, s in enumerate(sections, 1):
            name = f"{n:02d}_{_safe(s['section'])}.txt"
            (out / folder / name).write_text(s["text"], encoding="utf-8")
            files[(d["source"], d["doc_id"], s["section"])] = f"{folder}/{name}"
            entries.append({"section": s["section"], "chars": s["chars"], "file": f"{folder}/{name}"})
        index.append({
            "folder": folder,
            "kind": "決算短信" if kind == "tanshin" else "有価証券報告書",
            "doc_type": sections[0]["doc_type"],
            "doc_id": d["doc_id"],
            "period_type": d["period_type"],
            "period_end": d["period_end"],
            "amendment": bool(d["is_amendment"]),
            "available_at": _stamp(at),
            "sections": entries,
        })
    pairs = []
    for r in con.execute(
        "SELECT source, series, period_type, period_end, doc_id, sections, available_at, prev_period_end, prev_doc_id, "
        "prev_sections, prev_available_at FROM section_yoy WHERE code = ? ORDER BY period_end, series",
        (code,),
    ):
        cur = [files.get((r["source"], r["doc_id"], s)) for s in r["sections"].split(",")]
        prev = [files.get((r["source"], r["prev_doc_id"], s)) for s in r["prev_sections"].split(",")]
        if all(cur) and all(prev):
            pairs.append({
                "series": r["series"], "period_type": r["period_type"], "period_end": r["period_end"],
                "files": cur, "prev_period_end": r["prev_period_end"], "prev_files": prev,
            })
    return {"documents": index, "yoy": pairs}


def monthly(con: sqlite3.Connection, code: str, as_of: datetime, since: datetime | None, counts: Counts) -> dict | None:
    pubs = {
        (r["year"], r["month"]): r
        for r in con.execute(
            "SELECT year, month, published_on, published_time, basis FROM monthly_publications WHERE code = ?", (code,),
        )
    }
    cells = con.execute(
        "SELECT e.year, e.element, e.unit, e.sort_order, v.month, v.value FROM monthly_elements e "
        "JOIN monthly_values v ON v.code = e.code AND v.year = e.year AND v.element = e.element "
        "WHERE e.code = ? ORDER BY e.year, e.sort_order, v.month",
        (code,),
    ).fetchall()
    if not cells:
        return None
    months = {}
    for ym, p in pubs.items():
        if visible("monthly", p, as_of, since):
            months[ym] = p
    series: dict[str, dict] = {}
    for c in cells:
        ym = (c["year"], c["month"])
        ok = ym in months
        counts.add("monthly", ok)
        if not ok:
            continue
        s = series.setdefault(c["element"], {"element": c["element"], "unit": c["unit"], "values": {}})
        s["values"][f"{ym[0]:04d}-{ym[1]:02d}"] = c["value"]
    published = {
        f"{y:04d}-{m:02d}": {"published_at": _stamp(CLOCKS["monthly"].readable_at(p)), "basis": p["basis"]}
        for (y, m), p in sorted(months.items())
    }
    return {"code": code, "months": published, "series": list(series.values())}


def briefings(
    con: sqlite3.Connection, code: str, as_of: datetime, since: datetime | None, counts: Counts, out: Path, src: Sources,
) -> list[dict]:
    rows = con.execute(
        "SELECT source, document_id, pubdate, title, rel_path, storage, sha256 FROM briefing_documents "
        "WHERE code = ? ORDER BY pubdate, document_id",
        (code,),
    ).fetchall()
    pages_con = connect(src.briefings_db, immutable=src.immutable) if src.briefings_db and src.briefings_db.is_file() else None
    seen: set[str] = set()
    index = []
    for r in rows:
        ok = visible("briefing", r, as_of, since)
        counts.add("briefing", ok)
        if not ok or (r["sha256"] and r["sha256"] in seen):
            continue
        seen.add(r["sha256"] or r["document_id"])
        at = CLOCKS["briefing"].readable_at(r)
        stem = f"{at:%Y%m%d-%H%M}_{_safe(r['document_id'])}"
        entry: dict = {"title": r["title"], "published_at": _stamp(at)}
        if src.briefing_dir is not None and r["storage"] == "local":
            pdf = src.briefing_dir / r["rel_path"]
            if pdf.is_file():
                out.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(pdf, out / f"{stem}.pdf")
                entry["pdf"] = f"{stem}.pdf"
        if pages_con is not None:
            pages = pages_con.execute(
                "SELECT page, heading, text FROM pages WHERE document_id = ? ORDER BY page", (r["document_id"],),
            ).fetchall()
            if pages:
                out.mkdir(parents=True, exist_ok=True)
                body = "\n\n".join(f"## p.{p['page']} {p['heading']}\n\n{p['text']}" for p in pages)
                (out / f"{stem}.txt").write_text(body, encoding="utf-8")
                entry["text"] = f"{stem}.txt"
                entry["pages"] = len(pages)
                entry["toc"] = [{"page": p["page"], "heading": p["heading"]} for p in pages]
        if "pdf" in entry or "text" in entry:
            index.append(entry)
    if pages_con is not None:
        pages_con.close()
    return index


def announcement(con: sqlite3.Connection, code: str, period_type: str, period_end: date) -> sqlite3.Row | None:
    return con.execute(
        "SELECT id AS filing_id, source, doc_id, submitted_at, is_amendment, title FROM xbrl_filings "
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


def _previous(cumulative: list[dict], start: str, end: str, sums: list[dict]) -> dict | None:
    earlier = [c for c in cumulative if c["period_start"] == start and c["period_end"] < end]
    return _with_eps(max(earlier, key=lambda c: c["period_end"]), sums) if earlier else None


def broken_difference(
    prev: dict, prev_at: datetime, cur_at: datetime, cur_consolidated: bool, split_days: Iterable[date],
    prev_shares: float | None, cur_shares: float | None,
) -> dict[str, str]:
    reasons = {}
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
        reason = breaks.get("all") or (breaks.get("eps") if key == "eps" else None)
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
        reason = breaks.get("all") or (breaks.get("eps") if key == "eps" else None)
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
        "SELECT date FROM daily_prices WHERE code = ? AND ex_rt IN ('1', '2')", (code,),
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


def _breaks(con: sqlite3.Connection, code: str, prev: dict | None, cur_end: str, cur_at: datetime, consolidated: bool) -> dict[str, str]:
    if prev is None:
        return {}
    return broken_difference(prev, _first_at(prev), cur_at, consolidated, _split_days(con, code),
                             _shares(con, code, prev["period_end"]), _shares(con, code, cur_end))


def prior_year_baseline(con: sqlite3.Connection, target: Target, start: str, fin: dict, sums: list[dict]) -> dict:
    p_start, p_end = _year_before(start), _year_before(target.period_end.isoformat())
    cur = next((c for c in fin["cumulative"] if c["period_start"] == p_start and c["period_end"] == p_end), None)
    if cur is None:
        return {"values": None, "reason": "前年同期の累計が as_of までの書類に無い"}
    cur = _with_eps(cur, sums)
    first = target.period_type == "Q1"
    prev = None if first else _previous(fin["cumulative"], p_start, p_end, sums)
    breaks = _breaks(con, target.code, prev, p_end, _first_at(cur), cur["consolidated"])
    later = sorted(d for d in _split_days(con, target.code) if _first_at(cur).date() < d <= target.as_of.date())
    if later and "eps" not in breaks:
        breaks = {**breaks, "eps": f"前年同期の開示のあと {later[0]} に株式分割・併合の権利落ちがあり、今期の EPS と株数がそろわない"}
    return {"period_start": p_start, "period_end": p_end, **_standalone(cur["values"], prev, first, breaks)}


def _announced_eps(con: sqlite3.Connection, doc_id: str) -> float | None:
    row = con.execute("SELECT eps FROM statements WHERE disclosure_no = ?", (doc_id[-14:],)).fetchone()
    return _num(row["eps"]) if row else None


def answer(con: sqlite3.Connection, target: Target, fin: dict, sums: list[dict]) -> dict | None:
    ann = announcement(con, target.code, target.period_type, target.period_end)
    if ann is None:
        return None
    start, consolidated, cum = _filing_cumulative(con, ann["filing_id"], target.period_end)
    if "eps_basic" not in cum and (eps := _announced_eps(con, ann["doc_id"])) is not None:
        cum["eps_basic"] = eps
    first = target.period_type == "Q1"
    prev = None if first or not start else _previous(fin["cumulative"], start, target.period_end.isoformat(), sums)
    announced_at = CLOCKS["financials"].readable_at(ann)
    breaks = _breaks(con, target.code, prev, target.period_end.isoformat(), announced_at, consolidated)
    no_start = {"values": None, "reason": "今回の書類に累計が無い"}
    return {
        "announced_at": _stamp(announced_at),
        "doc": _doc(ann),
        "title": ann["title"],
        "period_start": start,
        "consolidated": consolidated,
        "cumulative": cum,
        "previous_cumulative": {"period_end": prev["period_end"], "values": prev["values"]} if prev else None,
        "standalone": _standalone(cum, prev, first, breaks),
        "baselines": {
            "company_forecast": forecast_baseline(target, start, prev, sums, breaks) if start else no_start,
            "prior_year": prior_year_baseline(con, target, start, fin, sums) if start else no_start,
        },
    }


def forecast_revision(con: sqlite3.Connection, target: Target) -> dict:
    row = con.execute(
        "SELECT MAX(first_at) FROM (SELECT MIN(submitted_at) AS first_at FROM xbrl_filings "
        f"WHERE code = ? AND doc_type IN {REPORT_DOC_TYPES} AND source IN {TANSHIN_SOURCES} AND is_amendment = 0 "
        "AND fiscal_year_end < ? GROUP BY period_type, fiscal_year_end)",
        (target.code, target.period_end.isoformat()),
    ).fetchone()
    previous = readable_on(row[0]) if row and row[0] else None
    revisions = []
    for r in con.execute(
        "SELECT disclosure_no, disclosed_date, disclosed_time FROM statements "
        "WHERE code = ? AND type_of_document LIKE '%EarnForecastRevision%' ORDER BY disclosed_date, disclosed_time",
        (target.code,),
    ):
        at = CLOCKS["statements"].readable_at(r)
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


def _readme(target: Target, name: str, data: dict) -> str:
    code4 = target.code[:4] if target.code.endswith("0") else target.code
    lines = [
        "# 作業フォルダの中身",
        "",
        f"{name}（証券コード {code4}）について、{_stamp(target.as_of)}（日本時間）までに公表された情報だけを入れています。",
        "",
        "## data/financials.json",
        "",
        "決算短信・有価証券報告書・半期報告書・四半期報告書の XBRL（過去の短信は PDF から読んだ本表）の実績。単位は `items` の `unit`（百万円・円など）。",
        "",
        "- `items`: 項目のコード → 日本語名・区分（PL / BS / CF / OTHER）・単位",
        "- `cumulative`: 期首からの累計（`period_start`〜`period_end`）。四半期単独の値は入れていない（累計の差で求める）",
        "- `balance_sheet`: 各期末の BS",
        "- `docs`: その期の値を載せた書類（古い順）。同じ項目が複数の書類にあるときは後ろの書類の値",
        "- `segments`: セグメント情報（`members` の `kind` は segment / subtotal / other / total / reconciling）",
        "- `summaries`: 決算短信・業績予想の修正のサマリー（開示ごと）。`actual` は累計の実績（売上・営業利益・経常利益・純利益・EPS）",
        "- `summaries` の `forecasts`: 会社の業績予想。`span` は FY が通期、H1 が第 2 四半期累計",
    ]
    if data.get("text"):
        lines += [
            "",
            "## data/text/",
            "",
            "決算短信の添付資料と有価証券報告書の文章を、書類ごとのフォルダに章ごとのファイルで置いています。表は落としてあります。",
            "",
            "- `index.json` の `documents`: 書類ごとの公表時刻・期・章の一覧（字数・ファイル）",
            "- `index.json` の `yoy`: 同じ章の前年同期の書類との対応（`files` と `prev_files`）",
        ]
    if data.get("monthly"):
        lines += [
            "",
            "## data/monthly.json",
            "",
            "会社が公表した月次（暦月）。`months` は各月の公表時刻、`series` は行ごとの値（キーは YYYY-MM）。単位の `yoy_index` は前年同月比（%）。",
        ]
    if data.get("briefing"):
        lines += [
            "",
            "## data/briefing/",
            "",
            "決算説明資料などの PDF と、ページごとの文字（`.txt`、見出しは `## p.<ページ> <見出し>`）。`index.json` に題名・公表時刻・ページの見出し。",
            "図やグラフの数字は文字に無いことがあるので、そのときは PDF のページを読んでください。",
        ]
    return "\n".join(lines) + "\n"


def build(target: Target, src: Sources, root: Path, *, years: int = 3) -> dict:
    since = target.as_of - timedelta(days=365 * years) if years else None
    base = root / target.id
    if base.exists():
        shutil.rmtree(base)
    data_dir = base / "inputs" / "data"
    data_dir.mkdir(parents=True)
    counts = Counts()
    con = connect(src.stock_db)
    fin = financials(con, target.code, target.as_of, since, counts)
    seg = segments(con, target.code, target.as_of, since, counts)
    sums = summaries(con, target.code, target.as_of, since, counts)
    (data_dir / "financials.json").write_text(
        json.dumps({**fin, "segments": seg, "summaries": sums}, ensure_ascii=False, indent=1), encoding="utf-8",
    )
    made: dict[str, bool] = {}
    if src.corpus_db is not None and src.corpus_db.is_file():
        cc = connect(src.corpus_db, immutable=src.immutable)
        idx = texts(cc, target.code, target.as_of, since, counts, data_dir / "text")
        cc.close()
        if idx["documents"]:
            (data_dir / "text" / "index.json").write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")
            made["text"] = True
    mon = monthly(con, target.code, target.as_of, since, counts)
    if mon and mon["series"]:
        (data_dir / "monthly.json").write_text(json.dumps(mon, ensure_ascii=False, indent=1), encoding="utf-8")
        made["monthly"] = True
    br = briefings(con, target.code, target.as_of, since, counts, data_dir / "briefing", src)
    if br:
        (data_dir / "briefing" / "index.json").write_text(json.dumps(br, ensure_ascii=False, indent=1), encoding="utf-8")
        made["briefing"] = True
    name = company(con, target.code)
    (base / "inputs" / "README.md").write_text(_readme(target, name, made), encoding="utf-8")
    ans = answer(con, target, fin, sums)
    revision = forecast_revision(con, target)
    con.close()
    (base / "answer").mkdir()
    (base / "answer" / "actual.json").write_text(json.dumps(ans, ensure_ascii=False, indent=1), encoding="utf-8")
    consolidated = any(c["consolidated"] for c in fin["cumulative"][-1:])
    manifest = {
        "id": target.id,
        "code": target.code,
        "name": name,
        "period_type": target.period_type,
        "period_end": target.period_end.isoformat(),
        "fiscal_year_end": fiscal_year_end(target),
        "as_of": target.as_of.isoformat(),
        "announced_at": ans["announced_at"] if ans else None,
        "consolidated": consolidated,
        "forecast_revision": revision,
        "years": years,
        "clocks": {k: {"column": c.column, "missing": c.missing} for k, c in CLOCKS.items()},
        "included": counts.included,
        "excluded": counts.excluded,
    }
    (base / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def fiscal_year_end(target: Target) -> str:
    end = target.period_end
    k = end.year * 12 + end.month - 1 + 3 * (4 - PERIOD_TYPES.index(target.period_type) - 1)
    return f"{k // 12:04d}-{k % 12 + 1:02d}"
