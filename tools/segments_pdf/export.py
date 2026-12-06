from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.xbrl.segments import STANDARD_MEMBER_LABEL, _label_fixes, segment_member_label

FROM, TO = "2024-06-01", "2026-07-31"
NEAR_DAYS = 400
SAMPLE = 520
MIN_PER_STRATUM = 6
SECTION = re.compile(r"セグメント情報|報告セグメントごとの")
TAG = re.compile(r"<[^>]+>|\s+")
LARGE = frozenset({"TOPIX Core30", "TOPIX Large70", "TOPIX Mid400"})
SMALL = frozenset({"TOPIX Small 1", "TOPIX Small 2"})


def connect() -> sqlite3.Connection:
    path = os.environ.get("PROD_RO_DB") or str(ROOT / "stock.db")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _std(doc: str) -> str:
    return "IFRS" if doc.endswith("_IFRS") else "JPGAAP"


def _size(scale: str | None) -> str:
    if scale in LARGE:
        return "large"
    if scale in SMALL:
        return "small"
    return "other"


def _h(text: str) -> int:
    return int(hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()[:8], 16)


def _neighbours(con: sqlite3.Connection) -> dict[str, list[dict]]:
    fixes = _label_fixes()[0]
    by_filing: dict[int, dict] = {}
    rows = con.execute(
        "SELECT DISTINCT s.code, s.filing_id, s.period_end, s.period_type, s.is_consolidated, s.member, "
        "s.member_label_ja, s.member_kind, f.source, f.doc_type, f.doc_id FROM xbrl_segments s "
        "JOIN xbrl_filings f ON f.id = s.filing_id WHERE s.period_end >= '2022-06-01'"
    )
    for r in rows:
        f = by_filing.setdefault(r["filing_id"], {
            "code": r["code"], "filing_id": r["filing_id"], "period_end": r["period_end"],
            "period_type": r["period_type"], "source": r["source"], "doc_type": r["doc_type"],
            "doc_id": r["doc_id"], "consolidated": set(), "members": {},
        })
        f["consolidated"].add(bool(r["is_consolidated"]))
        local = r["member"].split(":", 1)[-1]
        shown = segment_member_label(r["member_label_ja"]) or STANDARD_MEMBER_LABEL.get(local) or local.removesuffix("Member")
        shown = fixes.get((r["code"], shown), shown)
        f["members"].setdefault(local, (shown, r["member_kind"]))
    out: dict[str, list[dict]] = defaultdict(list)
    for f in by_filing.values():
        out[f["code"]].append(f)
    return out


def _nearest(filings: list[dict], end: str) -> dict | None:
    want = date.fromisoformat(end)
    best = None
    for f in filings:
        gap = abs((date.fromisoformat(str(f["period_end"])[:10]) - want).days)
        if gap <= NEAR_DAYS and (best is None or gap < best[0]):
            best = (gap, f)
    return best[1] if best else None


def _covered(filings: list[dict], end: str) -> bool:
    want = date.fromisoformat(end)
    return any(
        f["period_type"] in ("Q1", "Q3") and abs((date.fromisoformat(str(f["period_end"])[:10]) - want).days) <= 5
        for f in filings
    )


def financials(con: sqlite3.Connection, disclosure_no: str, end: str) -> dict:
    out: dict[str, float] = {}
    for r in con.execute(
        "SELECT i.code, x.value, x.period_start FROM xbrl_filings f JOIN xbrl_financials x ON x.filing_id = f.id "
        "JOIN xbrl_std_items i ON i.id = x.std_item_id WHERE f.source = 'tdnet_pdf' AND f.doc_id = ? "
        "AND x.period_end = ? AND x.value_kind = 'actual' AND i.statement = 'PL' ORDER BY x.period_start",
        (disclosure_no, end),
    ):
        out.setdefault(r["code"], float(r["value"]))
    return out


def scope_of(con: sqlite3.Connection) -> tuple[Counter, list[dict]]:
    neighbours = _neighbours(con)
    scale = {r["code"]: r["scale_category"] for r in con.execute("SELECT code, scale_category FROM stocks")}
    docs = con.execute(
        "SELECT s.disclosure_no, s.code, s.type_of_period, s.type_of_document, s.period_start, s.period_end, "
        "s.fiscal_year_start, s.fiscal_year_end, s.disclosed_date, s.net_sales, s.operating_profit, s.ordinary_profit, "
        "d.disclosure_no AS has_doc, d.status, d.pages FROM statements s "
        "LEFT JOIN tdnet_pdf_documents d ON d.disclosure_no = s.disclosure_no "
        "WHERE s.type_of_period IN ('1Q', '3Q') AND s.disclosed_date BETWEEN ? AND ? "
        "AND s.type_of_document GLOB '[13]QFinancialStatements_*' "
        "AND s.type_of_document NOT LIKE '%_US' AND s.type_of_document NOT LIKE '%REIT%' "
        "AND s.type_of_document NOT LIKE '%Foreign%'",
        (FROM, TO),
    ).fetchall()
    counts: Counter = Counter()
    scope: list[dict] = []
    companies: set[str] = set()
    for r in docs:
        counts["statements_1q3q"] += 1
        filings = neighbours.get(r["code"], [])
        if _covered(filings, r["period_end"]):
            counts["covered_by_xbrl"] += 1
            continue
        near = _nearest(filings, r["period_end"])
        segs = [m for m, (_, kind) in (near or {}).get("members", {}).items() if kind == "segment"]
        if near is None:
            counts["no_neighbour_xbrl"] += 1
            continue
        if len(segs) < 2:
            counts["single_segment"] += 1
            continue
        counts["multi_segment"] += 1
        if r["has_doc"] is None or r["status"] != "ok":
            counts["multi_segment_no_html"] += 1
            continue
        counts["target"] += 1
        companies.add(r["code"])
        std = _std(r["type_of_document"])
        stratum = (r["disclosed_date"][:4], r["type_of_period"], std, _size(scale.get(r["code"])))
        counts["target_" + "/".join(stratum)] += 1
        scope.append({
            "disclosure_no": r["disclosure_no"], "code": r["code"], "period": r["type_of_period"],
            "doc": r["type_of_document"], "std": std, "stratum": "/".join(stratum),
            "period_start": r["period_start"], "period_end": r["period_end"],
            "fiscal_year_start": r["fiscal_year_start"], "fiscal_year_end": r["fiscal_year_end"],
            "disclosed_date": r["disclosed_date"], "pages": r["pages"],
            "stmt": {"net_sales": r["net_sales"], "operating_profit": r["operating_profit"],
                     "ordinary_profit": r["ordinary_profit"]},
            "neighbour": {
                "doc_id": near["doc_id"], "source": near["source"], "doc_type": near["doc_type"],
                "period_end": str(near["period_end"])[:10],
                "members": [[label, kind] for label, kind in near["members"].values()],
            },
        })
    counts["target_companies"] = len(companies)
    return counts, scope


def html_of(con: sqlite3.Connection, disclosure_no: str) -> bytes:
    return con.execute("SELECT html_gz FROM tdnet_pdf_documents WHERE disclosure_no = ?", (disclosure_no,)).fetchone()[0]


def main() -> int:
    con = connect()
    counts, scope = scope_of(con)
    section_hits = 0
    for item in scope:
        raw = html_of(con, item["disclosure_no"])
        html = gzip.decompress(raw).decode("utf-8", "replace")
        item["has_section"] = bool(SECTION.search(TAG.sub("", html)))
        section_hits += item["has_section"]
    counts["target_with_section_text"] = section_hits
    by_stratum: dict[str, list[dict]] = defaultdict(list)
    for item in scope:
        by_stratum[item["stratum"]].append(item)
    picked: list[dict] = []
    for name, items in sorted(by_stratum.items()):
        quota = max(MIN_PER_STRATUM, round(SAMPLE * len(items) / len(scope)))
        picked += sorted(items, key=lambda x: _h(x["disclosure_no"]))[:quota]
    print(json.dumps({"kind": "scope", "counts": dict(sorted(counts.items())), "sampled": len(picked)}, ensure_ascii=False))
    for item in picked:
        raw = html_of(con, item["disclosure_no"])
        item["split"] = "dev" if _h(item["code"]) % 2 == 0 else "holdout"
        item["fin"] = financials(con, item["disclosure_no"], item["period_end"])
        item["html_gz"] = base64.b64encode(raw).decode()
        print(json.dumps({"kind": "doc", **item}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
