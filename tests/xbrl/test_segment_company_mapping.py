from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

import pytest

from app.db import SessionLocal
from app.models import Stock, XbrlContext, XbrlElement, XbrlFact, XbrlFiling, XbrlSegment, XbrlStdItem
from app.xbrl.mappings import apply_mappings
from app.xbrl.segments import normalize_segments

NOW = datetime(2026, 1, 1)
M = 1_000_000
FY26 = (date(2025, 4, 1), date(2026, 3, 31))
AXIS = "jpcrp_cor:OperatingSegmentsAxis"
TOYOTA_NS, ELSE_NS = "jpcrp030000-asr_E02144-000", "jpcrp030000-asr_E99999-000"


@pytest.fixture(scope="module", autouse=True)
def seeded(_fresh_db_per_file):
    with SessionLocal() as db:
        apply_mappings(db)
        for code in ("72030", "77770"):
            db.add(Stock(code=code, name=f"株{code}"))
        db.commit()


def _segment_fact(db, fid, ctx_id, element_id, ns, local, member, value):
    db.add(XbrlElement(id=element_id, namespace_uri=f"http://{ns}", namespace_key=ns, local_name=local,
                       label_ja="営業収益", is_custom=True, first_seen_at=NOW))
    db.add(XbrlContext(id=ctx_id, filing_id=fid, context_ref=f"C{ctx_id}", period_type="duration", start_date=FY26[0],
                       end_date=FY26[1], is_consolidated=1, relative_period="current",
                       dimensions_json=json.dumps({AXIS: member}), has_dimensions=True,
                       member_labels_json=json.dumps({member: "自動車"}, ensure_ascii=False)))
    db.add(XbrlFact(filing_id=fid, element_id=element_id, context_id=ctx_id, unit="JPY", value_num=Decimal(value) * M,
                    is_nil=False))


@pytest.mark.parametrize(("code", "fid", "ns", "expected"), [
    ("72030", 10, TOYOTA_NS, {"seg_net_sales": 45000 * M}),
    ("77770", 11, ELSE_NS, {}),
])
def test_company_specific_sales_element_maps_only_for_its_own_filer(code, fid, ns, expected):
    with SessionLocal() as db:
        db.add(XbrlFiling(id=fid, code=code, source="edinet", doc_id=f"D{fid}", doc_type="annual", period_type="FY",
                          submitted_at=datetime(2026, 6, 20, 15), raw_path=f"x/{fid}", parse_status="parsed",
                          created_at=NOW, accounting_standard="IFRS"))
        _segment_fact(db, fid, fid * 10, fid * 10, ns, "SalesRevenuesIFRS", f"{ns}:AutomotiveReportableSegmentMember", 45000)
        db.flush()
        normalize_segments(db, db.get(XbrlFiling, fid), now=NOW)
        db.commit()
        got = {db.get(XbrlStdItem, s.std_item_id).code: s.value for s in db.query(XbrlSegment).filter_by(filing_id=fid)}
    assert got == expected
