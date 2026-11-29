from __future__ import annotations

import gzip
import html
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from app.xbrl.pdf import PdfDisclosure, read_tdnet_pdf

MILLION = Decimal(10) ** 6
OKU = Decimal(10) ** 8
GOLDEN_HTML = Path(__file__).resolve().parents[1] / "golden" / "tdnet_pdf" / "html"
EXPECTED = Path(__file__).resolve().parents[1] / "golden" / "tdnet_pdf" / "disclosures.json"


def _fail(msg: object) -> None:
    raise AssertionError(msg)


def _text(x: float, y: float, text: str, width: float) -> str:
    body = html.escape(text, quote=False)
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="10.0" '
        f'textLength="{width:.1f}" lengthAdjust="spacingAndGlyphs">{body}</text>'
    )


def _cell(x1: float, y: float, text: str, width: float = 50) -> str:
    return _text(x1 - width, y, text, width)


def _pages(*pages: list[str]) -> str:
    svgs = "".join(f'<svg xmlns="http://www.w3.org/2000/svg">{"".join(parts)}</svg>' for parts in pages)
    return f"<html><body>{svgs}</body></html>"


def _disclosure(**kwargs) -> PdfDisclosure:
    base = {
        "disclosure_no": "20240508584856",
        "code": "45020",
        "disclosed_date": date(2024, 5, 9),
        "disclosed_time": "15:00",
        "type_of_period": "FY",
        "type_of_document": "FYFinancialStatements_Consolidated_IFRS",
        "period_start": date(2023, 4, 1),
        "period_end": date(2024, 3, 31),
        "fiscal_year_start": date(2023, 4, 1),
        "fiscal_year_end": date(2024, 3, 31),
    }
    base.update(kwargs)
    parsed = PdfDisclosure.parse(SimpleNamespace(**base))
    assert isinstance(parsed, PdfDisclosure), parsed
    return parsed


def _facts(pkg) -> dict[tuple[str, str], Decimal]:
    return {(fact.local_name, fact.context_ref): fact.value_num for fact in pkg.facts}


def _golden(no: str) -> tuple[str, PdfDisclosure]:
    html_text = gzip.decompress((GOLDEN_HTML / f"{no}.html.gz").read_bytes()).decode("utf-8")
    doc = json.loads(EXPECTED.read_text(encoding="utf-8"))["disclosures"][no]
    st = doc["statement"]
    parsed = PdfDisclosure.parse(SimpleNamespace(
        disclosure_no=no,
        **{k: (date.fromisoformat(v) if k.endswith(("_date", "_start", "_end")) else v) for k, v in st.items()},
    ))
    assert isinstance(parsed, PdfDisclosure), parsed
    return html_text, parsed


def test_kab234_circled_bs_pl_headings() -> None:
    parts = [
        _text(40, 16, "1.経営成績等の概況", 120),
        _text(40, 40, "①四半期貸借対照表", 120),
        _text(40, 58, "(単位：百万円)", 80),
        _text(200, 76, "前事業年度", 60),
        _text(320, 76, "当第1四半期会計期間", 110),
        _text(200, 94, "(2024年3月31日)", 90),
        _text(320, 94, "(2024年6月30日)", 90),
        _text(40, 120, "資産合計", 50),
        _cell(260, 120, "1,172,667", 50),
        _cell(400, 120, "1,179,182", 50),
        _text(40, 140, "純資産合計", 60),
        _cell(260, 140, "76,326", 40),
        _cell(400, 140, "74,181", 40),
        _text(40, 200, "②四半期損益計算書", 120),
        _text(40, 218, "(単位：百万円)", 80),
        _text(200, 236, "前第1四半期累計期間", 110),
        _text(350, 236, "当第1四半期累計期間", 110),
        _text(40, 260, "営業利益", 50),
        _cell(260, 260, "3,596", 40),
        _cell(420, 260, "4,235", 40),
        _text(40, 280, "経常利益", 50),
        _cell(260, 280, "3,594", 40),
        _cell(420, 280, "4,225", 40),
        _text(40, 300, "四半期純利益", 70),
        _cell(260, 300, "2,360", 40),
        _cell(420, 300, "2,894", 40),
    ]
    d = _disclosure(
        disclosure_no="20240722552090", code="86280",
        type_of_period="1Q",
        type_of_document="1QFinancialStatements_NonConsolidated_JP",
        disclosed_date=date(2024, 7, 29),
        period_start=date(2024, 4, 1), period_end=date(2024, 6, 30),
        fiscal_year_start=date(2024, 4, 1), fiscal_year_end=date(2025, 3, 31),
    )
    facts = _facts(read_tdnet_pdf(_pages(parts), d))
    if facts.get(("資産合計", "CurrentYearInstant_NonConsolidated")) != MILLION * 1179182:
        _fail(facts)
    if facts.get(("純資産合計", "CurrentYearInstant_NonConsolidated")) != MILLION * 74181:
        _fail(facts)
    if facts.get(("営業利益", "CurrentAccumulatedQ1Duration_NonConsolidated")) != MILLION * 4235:
        _fail(facts)
    if facts.get(("経常利益", "CurrentAccumulatedQ1Duration_NonConsolidated")) != MILLION * 4225:
        _fail(facts)
    if facts.get(("当期純利益", "CurrentAccumulatedQ1Duration_NonConsolidated")) != MILLION * 2894:
        _fail(facts)


def test_kab234_matsui_bs_pl_from_golden() -> None:
    html_text, d = _golden("20240722552090")
    facts = _facts(read_tdnet_pdf(html_text, d))
    if facts.get(("資産合計", "CurrentYearInstant_NonConsolidated")) != MILLION * 1179182:
        _fail(facts)
    if facts.get(("純資産合計", "CurrentYearInstant_NonConsolidated")) != MILLION * 74181:
        _fail(facts)
    if facts.get(("営業利益", "CurrentAccumulatedQ1Duration_NonConsolidated")) != MILLION * 4235:
        _fail(facts)
    if facts.get(("経常利益", "CurrentAccumulatedQ1Duration_NonConsolidated")) != MILLION * 4225:
        _fail(facts)
    if facts.get(("当期純利益", "CurrentAccumulatedQ1Duration_NonConsolidated")) != MILLION * 2894:
        _fail(facts)


