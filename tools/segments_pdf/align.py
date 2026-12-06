from __future__ import annotations

import gzip
import json
import re
import sqlite3
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.xbrl.pdf.segment_reader import read_segments
from app.xbrl.pdf.segments import FROM_READINGS, FROM_RULES, evaluate, stored_readings
from app.xbrl.segments import STANDARD_MEMBER_LABEL, _label_fixes, member_kind, segment_member_label
from tools.segments_pdf.export import connect, financials, html_of, scope_of

NEAR_DAYS = 10
FIRST_QUARTER = (Decimal("0.15"), Decimal("0.75"))
SLACK = Decimal("1.05")
SIMILAR = 0.75
NOISE = re.compile(r"事業|セグメント|部門|ビジネス|関連|カンパニー|グループ|本部|[・&＆()（）\s/／-]")


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    filing: tuple
    names: tuple[str, ...]
    sales: dict[str, Decimal]


def _key(text: str) -> str:
    return NOISE.sub("", unicodedata.normalize("NFKC", text)).lower()


def similar(a: str, b: str) -> bool:
    x, y = _key(a), _key(b)
    if not x or not y:
        return False
    if x == y or (min(len(x), len(y)) >= 2 and (x in y or y in x)):
        return True
    return SequenceMatcher(None, x, y).ratio() >= SIMILAR


def _xbrl(con: sqlite3.Connection, code: str) -> tuple[list[Period], set[str]]:
    fixes = _label_fixes()[0]
    rows = con.execute(
        "SELECT s.filing_id, s.period_start, s.period_end, s.member, s.member_label_ja, s.value, s.source_fact_id, "
        "i.code AS item, f.submitted_at FROM xbrl_segments s JOIN xbrl_filings f ON f.id = s.filing_id "
        "JOIN xbrl_std_items i ON i.id = s.std_item_id WHERE s.code = ? AND f.source != 'tdnet_pdf' "
        "AND s.is_consolidated = (SELECT MAX(is_consolidated) FROM xbrl_segments WHERE code = ?) "
        "AND i.code IN ('seg_net_sales', 'seg_profit') AND s.period_start IS NOT NULL",
        (code, code),
    ).fetchall()
    best: dict[str, tuple] = {}
    for r in rows:
        local = r["member"].split(":", 1)[-1]
        stamp = (r["submitted_at"], r["filing_id"])
        if r["member_label_ja"] and stamp > best.get(local, (("", 0), ""))[0]:
            best[local] = (stamp, segment_member_label(r["member_label_ja"]))
    every = set()
    for r in rows:
        if r["member_label_ja"]:
            every.add(fixes.get((code, segment_member_label(r["member_label_ja"])), segment_member_label(r["member_label_ja"])))

    def name(member: str) -> str:
        local = member.split(":", 1)[-1]
        shown = best.get(local, (None, ""))[1] or STANDARD_MEMBER_LABEL.get(local) or local.removesuffix("Member")
        return fixes.get((code, shown), shown)

    newest: dict[tuple[str, str], tuple] = {}
    for r in rows:
        p = (r["period_start"], r["period_end"])
        stamp = (r["submitted_at"], r["filing_id"])
        if stamp > newest.get(p, ("", 0)):
            newest[p] = stamp
    periods: dict[tuple[str, str], dict] = {}
    for r in sorted(rows, key=lambda r: r["source_fact_id"] or 0):
        p = (r["period_start"], r["period_end"])
        if (r["submitted_at"], r["filing_id"]) != newest[p] or member_kind(r["member"]) != "segment":
            continue
        got = periods.setdefault(p, {"names": [], "sales": {}})
        shown = name(r["member"])
        if shown not in got["names"]:
            got["names"].append(shown)
        if r["item"] == "seg_net_sales":
            got["sales"][shown] = Decimal(str(r["value"]))
    out = [Period(date.fromisoformat(p[0][:10]), date.fromisoformat(p[1][:10]), newest[p], tuple(v["names"]),
                  v["sales"]) for p, v in periods.items()]
    return out, every


def _same_fy(periods: list[Period], start: date, months: int) -> Period | None:
    for p in periods:
        if abs((p.start - start).days) <= NEAR_DAYS and abs((p.end - start).days - months * 30.5) <= 20:
            return p
    return None


def _continuous(value: Decimal, quarter: str, h1: Decimal | None, fy: Decimal | None) -> bool:
    if value <= 0:
        return False
    if quarter == "1Q":
        return h1 is not None and h1 > 0 and FIRST_QUARTER[0] * h1 <= value <= FIRST_QUARTER[1] * h1
    ok = [h1 is None or value >= h1 / SLACK, fy is None or value <= fy * SLACK]
    return (h1 is not None or fy is not None) and all(ok)


def propose(con: sqlite3.Connection, docs: list[tuple[dict, tuple]]) -> tuple[list[dict], Counter, list[str]]:
    by_code: dict[str, list[tuple[dict, tuple]]] = defaultdict(list)
    for d, values in docs:
        by_code[d["code"]].append((d, values))
    fixes = _label_fixes()[0]
    pairs: dict[tuple[str, str], dict] = {}
    counts: Counter = Counter()
    notes: list[str] = []
    for code, items in sorted(by_code.items()):
        periods, every = _xbrl(con, code)
        for d, values in items:
            start = date.fromisoformat(d["fiscal_year_start"])
            labels = [fixes.get((code, segment_member_label(v.label)), segment_member_label(v.label))
                      for v in values if v.kind == "segment" and v.std_item == "seg_net_sales"]
            sales = {fixes.get((code, segment_member_label(v.label)), segment_member_label(v.label)): v.value
                     for v in values if v.kind == "segment" and v.std_item == "seg_net_sales"}
            h1, fy = _same_fy(periods, start, 6), _same_fy(periods, start, 12)
            near = h1 or fy
            if near is None:
                counts["doc:no-same-year-xbrl"] += 1
                continue
            missing = [x for x in near.names if x not in labels]
            extra = [p for p in labels if p not in near.names]
            if not extra:
                counts["doc:labels-match" if not missing else "doc:xbrl-only"] += 1
                continue
            if len(labels) != len(near.names):
                counts["doc:segment-count-differs"] += 1
                continue
            for p in extra:
                x = near.names[labels.index(p)]
                if x in labels:
                    counts["pair:order-taken"] += 1
                    continue
                cont = _continuous(sales[p], d["period"], h1.sales.get(x) if h1 else None,
                                   fy.sales.get(x) if fy else None)
                kind = "old-xbrl-label" if p in every else "spelling" if similar(p, x) else "renamed"
                key = (code, p)
                got = pairs.setdefault(key, {"code": code, "shown": p, "as": x, "kind": kind, "docs": [], "bad": []})
                if got["as"] != x:
                    got["bad"].append(f"{d['disclosure_no']}:{x}")
                    continue
                (got["docs"] if cont else got["bad"]).append(d["disclosure_no"])
    accepted = []
    for pair in pairs.values():
        if pair["bad"]:
            counts[f"pair:{pair['kind']}:inconsistent"] += 1
            notes.append(f"{pair['code']} {pair['shown']} -> {pair['as']} bad={pair['bad'][:3]}")
            continue
        counts[f"pair:{pair['kind']}"] += 1
        if pair["kind"] == "spelling":
            accepted.append(pair)
        else:
            notes.append(f"{pair['kind']} {pair['code']} {pair['shown']} -> {pair['as']} docs={len(pair['docs'])}")
    return accepted, counts, notes


WHY = "短信 PDF の行名を会社の XBRL の名前に揃える（KAB-688。並び・同じ年度の XBRL の値との連続・表記の近さで確かめた）"


def write_fixes(accepted: list[dict], path: Path) -> int:
    lines = path.read_text(encoding="utf-8").split("\n")
    start = lines.index('  "rows": [') + 1
    end = lines.index("  ],", start)
    rows = [line.rstrip(",") for line in lines[start:end]]
    have = {(json.loads(r)["code"], json.loads(r)["shown"]) for r in rows}
    added = [json.dumps({"code": a["code"], "shown": a["shown"], "as": a["as"], "why": WHY}, ensure_ascii=False)
             for a in accepted if (a["code"], a["shown"]) not in have]
    merged = sorted(rows + added, key=lambda r: json.loads(r)["code"])
    lines[start:end] = [f"    {r}," for r in merged[:-1]] + [f"    {merged[-1]}"]
    path.write_text("\n".join(lines), encoding="utf-8")
    return len(added)


def main() -> int:
    if sys.argv[1:2] == ["--write"]:
        from app.config import XBRL_SEGMENT_LABEL_FIXES_PATH

        accepted = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))["accepted"]
        print(f"added={write_fixes(accepted, XBRL_SEGMENT_LABEL_FIXES_PATH)}")
        return 0
    con = connect()
    _, scope = scope_of(con)
    readings = stored_readings()
    docs = []
    for d in scope:
        fin = financials(con, d["disclosure_no"], d["period_end"])
        html = gzip.decompress(html_of(con, d["disclosure_no"])).decode("utf-8", "replace")
        found = evaluate(read_segments(html, date.fromisoformat(d["fiscal_year_start"]),
                                       date.fromisoformat(d["period_end"])), fin, d["stmt"])
        if not found.ok and d["disclosure_no"] in readings:
            found = evaluate(readings[d["disclosure_no"]], fin, d["stmt"], FROM_READINGS)
        if found.cause in (FROM_RULES, FROM_READINGS):
            docs.append((d, found.values))
    accepted, counts, notes = propose(con, docs)
    print(json.dumps({"counts": dict(sorted(counts.items())), "accepted": [
        {k: p[k] for k in ("code", "shown", "as")} | {"docs": len(p["docs"])} for p in accepted],
        "notes": notes}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
