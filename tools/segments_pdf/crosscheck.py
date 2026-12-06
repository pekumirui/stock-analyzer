from __future__ import annotations

import gzip
import json
import sys
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.xbrl.pdf._tanshin import UnitKind
from app.xbrl.segments import _label_fixes, segment_member_label
from tools.segments_pdf.export import FROM, TO, _h, connect, financials, html_of
from app.xbrl.pdf._segments import read_segments
from app.xbrl.pdf.segment_gate import _sales_rows, check
from tools.segments_pdf.measure import _norm

SAMPLE = 800
EXAMPLES = 15
ITEMS = {"seg_net_sales": "sales", "seg_profit": "profit"}


def _xbrl(con, code: str, end: str) -> dict[tuple[str, str], Decimal]:
    fixes = _label_fixes()[0]
    out: dict[tuple[str, str], Decimal] = {}
    for r in con.execute(
        "SELECT i.code AS item, s.member_label_ja, s.member, s.value FROM xbrl_segments s "
        "JOIN xbrl_std_items i ON i.id = s.std_item_id JOIN xbrl_filings f ON f.id = s.filing_id "
        "WHERE s.code = ? AND s.period_end = ? AND s.period_type = 'Q2' AND s.member_kind = 'segment' "
        "AND s.is_consolidated = 1 AND f.source = 'edinet' AND i.code IN ('seg_net_sales', 'seg_profit')",
        (code, end),
    ):
        shown = segment_member_label(r["member_label_ja"]) or r["member"].split(":")[-1]
        shown = fixes.get((code, shown), shown)
        out[(ITEMS[r["item"]], _norm(code, shown))] = Decimal(str(r["value"]))
    return out


def main() -> int:
    con = connect()
    docs = con.execute(
        "SELECT s.disclosure_no, s.code, s.type_of_document, s.period_end, s.fiscal_year_start, s.net_sales, "
        "s.operating_profit, s.ordinary_profit FROM statements s JOIN tdnet_pdf_documents d ON d.disclosure_no = s.disclosure_no "
        "WHERE s.type_of_period = '2Q' AND s.disclosed_date BETWEEN ? AND ? AND d.status = 'ok' "
        "AND s.type_of_document IN ('2QFinancialStatements_Consolidated_JP', '2QFinancialStatements_Consolidated_IFRS') "
        "AND EXISTS (SELECT 1 FROM xbrl_segments x JOIN xbrl_filings f ON f.id = x.filing_id WHERE x.code = s.code "
        "AND x.period_end = s.period_end AND x.period_type = 'Q2' AND f.source = 'edinet' AND x.member_kind = 'segment')",
        (FROM, TO),
    ).fetchall()
    picked = sorted(docs, key=lambda r: _h(r["disclosure_no"]))[:SAMPLE]
    counts: Counter = Counter()
    examples: list[str] = []
    for r in picked:
        html = gzip.decompress(html_of(con, r["disclosure_no"])).decode("utf-8", "replace")
        reading = read_segments(html, date.fromisoformat(r["fiscal_year_start"]), date.fromisoformat(r["period_end"]))
        counts["docs"] += 1
        if reading.status != "parsed":
            counts[f"doc:{reading.status}"] += 1
            continue
        stmt = {"net_sales": r["net_sales"], "operating_profit": r["operating_profit"], "ordinary_profit": r["ordinary_profit"]}
        verdict = check(reading, financials(con, r["disclosure_no"], r["period_end"]), stmt)
        if not verdict.ok:
            counts["doc:gate-failed"] += 1
            continue
        counts["doc:passed"] += 1
        truth = _xbrl(con, r["code"], r["period_end"])
        unit = Decimal(10) ** UnitKind[reading.unit].value[1]
        rows = [x for x in _sales_rows(reading.rows) if x.kind == "segment"]
        rows += [x for x in reading.rows if x.item == "profit" and x.kind == "segment"]
        doc_bad = False
        for x in rows:
            want = truth.get((x.item, _norm(r["code"], x.label)))
            if want is None:
                counts["row:label-not-in-xbrl"] += 1
                continue
            if abs(want - x.value) <= unit:
                counts["row:value-equal"] += 1
            else:
                counts["row:value-differs"] += 1
                doc_bad = True
                if len(examples) < EXAMPLES:
                    examples.append(f"{r['disclosure_no']} {r['code']} {x.item} {x.label}: pdf {x.value} xbrl {want}")
        counts["doc:passed-with-value-diff" if doc_bad else "doc:passed-all-matched-equal"] += 1
    print(json.dumps({"counts": dict(sorted(counts.items())), "examples": examples}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
