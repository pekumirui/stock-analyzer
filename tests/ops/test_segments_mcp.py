from __future__ import annotations

import os
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import log_mcp as m
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import Stock, XbrlElement, XbrlFiling, XbrlSegment, XbrlStdItem

NOW = datetime(2026, 1, 1)
FY24 = (date(2023, 4, 1), date(2024, 3, 31))
FY25 = (date(2024, 4, 1), date(2025, 3, 31))
H1 = (date(2025, 4, 1), date(2025, 9, 30))
EDINET = "jpcrp030000-asr_E99999-000"
TDNET = "tse-acediffr-12340"


def _filing(db, fid, source, doc_type, period_type, submitted):
    db.add(XbrlFiling(id=fid, code="12340", source=source, doc_id=f"D{fid}", doc_type=doc_type,
                      period_type=period_type, submitted_at=submitted, raw_path=f"x/{fid}",
                      parse_status="parsed", created_at=NOW))


def _seg(db, fid, period, item, member, label, kind, value, element, fact):
    db.add(XbrlSegment(
        code="12340", filing_id=fid, std_item_id=item, axis="jpcrp_cor:OperatingSegmentsAxis", member=member,
        member_label_ja=label, member_kind=kind, is_consolidated=True, period_type="FY",
        period_start=period[0], period_end=period[1], value=Decimal(value) * 1_000_000, unit="JPY",
        source_fact_id=fact, source_element_id=element, generated_at=NOW))


def _year(db, fid, prefix, period, labels, retail, wholesale, fact0):
    lab = (lambda s: s) if labels else (lambda s: None)
    rows = [
        ("jpcrp_cor:ReconcilingItemsMember", lab("調整額"), "reconciling", 29, -50),
        (f"{prefix}:RetailReportableSegmentMember", lab("小売事業、報告セグメント [メンバー]"), "segment", 27, retail[0]),
        (f"{prefix}:RetailReportableSegmentMember", lab("小売事業、報告セグメント [メンバー]"), "segment", 29, retail[1]),
        (f"{prefix}:WholesaleReportableSegmentMember", lab("卸売事業"), "segment", 27, wholesale[0]),
        (f"{prefix}:WholesaleReportableSegmentMember", lab("卸売事業"), "segment", 29, wholesale[1]),
    ]
    for n, (member, label, kind, item, value) in enumerate(rows):
        _seg(db, fid, period, item, member, label, kind, value, 1 if item == 27 else 2, fact0 + n)


@pytest.fixture(scope="module", autouse=True)
def seeded():
    db = SessionLocal()
    db.add(Stock(code="12340", name="テスト"))
    db.add(Stock(code="55550", name="空"))
    for sid, key, label, order in ((27, "seg_net_sales", "セグメント売上高", 300), (29, "seg_profit", "セグメント利益", 310)):
        db.add(XbrlStdItem(id=sid, code=key, statement="SEG", section="segment", label_ja=label,
                           display_order=order, sign="natural", is_required=False))
    for eid, local, label in ((1, "RevenueIFRS", "売上収益"), (2, "ProfitLossBeforeTaxIFRS", "税引前利益（△損失）")):
        db.add(XbrlElement(id=eid, namespace_uri="ns", namespace_key="jpigp_cor", local_name=local,
                           label_ja=label, is_custom=False, first_seen_at=NOW))
    _filing(db, 1, "edinet", "annual", "FY", datetime(2024, 6, 20, 15))
    _filing(db, 2, "tdnet", "annual", "FY", datetime(2025, 5, 10, 15))
    _filing(db, 3, "edinet", "annual", "FY", datetime(2025, 6, 20, 15))
    _filing(db, 4, "edinet", "semiannual", "Q2", datetime(2025, 11, 10, 15))
    _year(db, 1, EDINET, FY24, True, (1000, 100), (3000, 5), 100)
    _year(db, 2, TDNET, FY25, False, (999, 99), (9999, 99), 200)
    _year(db, 3, EDINET, FY25, True, (1100, 120), (3300, -7), 300)
    _year(db, 4, EDINET, H1, True, (600, 60), (1700, 3), 400)
    db.commit()
    db.close()


@pytest.fixture(autouse=True)
def via_app(monkeypatch):
    client = TestClient(app)

    def get_json(path, params, timeout):
        r = client.get(path, params=params)
        if r.status_code >= 400:
            raise ValueError(f"HTTP {r.status_code} {path}\n{r.text[:500]}")
        return r.json()

    monkeypatch.setattr(m, "_earnings_get", lambda: (get_json, None))


def _call(args):
    text, err = m.call_tool("segments", args)
    assert not err, text
    return text


def _rows(text):
    lines = text.splitlines()
    head = lines[2].split("\t")
    return head, [dict(zip(head, ln.split("\t"))) for ln in lines[3:]]


def test_listed():
    assert "segments" in {t["name"] for t in m.tools_list()}
    assert len(m.TOOLS["segments"][0]) <= 250


def test_latest_period_by_default():
    text = _call({"code": "1234"})
    assert text.splitlines()[0] == "1234 テスト セグメント 百万円"
    assert text.splitlines()[1] == "列: 25.09=2025-04-01〜2025-09-30 edinet D4 半期報"
    head, rows = _rows(text)
    assert head == ["セグメント", "項目", "25.09"]
    assert rows[0] == {"セグメント": "小売事業", "項目": "売上収益", "25.09": "600"}


def test_columns_order_labels_yoy_and_latest_filing():
    text = _call({"code": "12340", "period_end": "2025-03-31", "years": 3})
    assert text.splitlines()[1] == ("列: 25.03=2024-04-01〜2025-03-31 edinet D3 有報 / "
                                    "24.03=2023-04-01〜2024-03-31 edinet D1 有報")
    head, rows = _rows(text)
    assert head == ["セグメント", "項目", "25.03", "24.03", "増減%"]
    assert [(r["セグメント"], r["項目"]) for r in rows] == [
        ("小売事業", "売上収益"), ("小売事業", "税引前利益"),
        ("卸売事業", "売上収益"), ("卸売事業", "税引前利益"),
        ("調整額", "税引前利益"),
    ]
    assert [(r["25.03"], r["24.03"], r["増減%"]) for r in rows] == [
        ("1,100", "1,000", "+10.0"), ("120", "100", "+20.0"),
        ("3,300", "3,000", "+10.0"), ("-7", "5", ""),
        ("-50", "-50", ""),
    ]


def test_short_filing_without_labels_still_matches_prior_year():
    text = _call({"code": "12340", "period_end": "2025-03-31"})
    assert "D3 有報" in text and "D2" not in text
    with SessionLocal() as db:
        db.query(XbrlSegment).filter_by(filing_id=3).delete()
        db.commit()
    text = _call({"code": "12340", "period_end": "2025-03-31"})
    assert "edinet D3" not in text and "tdnet D2 短信" in text
    _, rows = _rows(text)
    assert rows[0] == {"セグメント": "小売事業", "項目": "売上収益", "25.03": "999", "24.03": "1,000", "増減%": "-0.1"}


def test_messages():
    text, err = m.call_tool("segments", {"code": "5555"})
    assert not err and "セグメントの値が無い" in text
    text, err = m.call_tool("segments", {"code": "9999"})
    assert err and "銘柄がありません" in text
    text, err = m.call_tool("segments", {"code": "1234", "period_end": "2020-03-31"})
    assert not err and "period_end=2020-03-31 のセグメントが無い" in text
    text, err = m.call_tool("segments", {"code": "1234", "period_end": "2025/03/31"})
    assert err
