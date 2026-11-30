from __future__ import annotations

import gzip
import html
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from app.xbrl.pdf import (
    PdfDisclosure,
    is_amendment_notice,
    read_pages,
)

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
        "disclosure_no": "20260605563772",
        "code": "45020",
        "disclosed_date": date(2026, 6, 5),
        "disclosed_time": "15:30",
        "type_of_period": "FY",
        "type_of_document": "FYFinancialStatements_Consolidated_JP",
        "period_start": date(2025, 4, 1),
        "period_end": date(2026, 3, 31),
        "fiscal_year_start": date(2025, 4, 1),
        "fiscal_year_end": date(2026, 3, 31),
    }
    base.update(kwargs)
    parsed = PdfDisclosure.parse(SimpleNamespace(**base))
    assert isinstance(parsed, PdfDisclosure), parsed
    return parsed


def _empty_pages():
    return read_pages(_pages([_text(40, 40, "各位", 40)]))


def _golden(no: str) -> tuple[str, PdfDisclosure, str]:
    html_text = gzip.decompress((GOLDEN_HTML / f"{no}.html.gz").read_bytes()).decode("utf-8")
    doc = json.loads(EXPECTED.read_text(encoding="utf-8"))["disclosures"][no]
    st = doc["statement"]
    parsed = PdfDisclosure.parse(SimpleNamespace(
        disclosure_no=no,
        **{k: (date.fromisoformat(v) if k.endswith(("_date", "_start", "_end")) else v) for k, v in st.items()},
    ))
    assert isinstance(parsed, PdfDisclosure), parsed
    return html_text, parsed, doc["title"]


def _facts(pkg) -> dict[tuple[str, str], object]:
    return {(fact.local_name, fact.context_ref): fact for fact in pkg.facts}


def test_kab226_tanshin_revision_title_is_amendment() -> None:
    pages = _empty_pages()
    if not is_amendment_notice("「2026年３月期決算短信〔IFRS〕（連結）」の修正について", pages):
        _fail("4502 title")
    if not is_amendment_notice("2026年3月期決算短信の一部修正", pages):
        _fail("一部修正")
    if is_amendment_notice("2026年３月期決算短信〔IFRS〕（連結）", pages):
        _fail("通常の短信")
    if is_amendment_notice("2025年12月期通期連結業績予想の修正に関するお知らせ", pages):
        _fail("業績予想の修正")
    if is_amendment_notice("業績予想の修正について", pages):
        _fail("業績予想の修正について")
    if is_amendment_notice("配当予想の修正について", pages):
        _fail("配当予想の修正について")


def test_kab235_change_and_teiseiban_markers_are_amendment() -> None:
    henkou = read_pages(_pages(
        [_text(40, 40, "2026年３月期第３四半期決算短信〔日本基準〕（連結）", 280), _text(40, 80, "＜変更前＞", 60)],
        [_text(40, 40, "＜変更後＞", 60)],
    ))
    if not is_amendment_notice("2026年３月期第３四半期決算短信〔日本基準〕（連結）", henkou):
        _fail("変更前/後")
    teiseiban = read_pages(_pages([_text(40, 40, "（訂正版）", 60), _text(40, 60, "2026年12月期第２四半期決算短信〔ＩＦＲＳ〕（連結）", 280)]))
    if not is_amendment_notice("2026年12月期第２四半期決算短信〔ＩＦＲＳ〕（連結）", teiseiban):
        _fail("訂正版")


def test_kab212_correction_markers_still_amendment() -> None:
    pages = read_pages(_pages([
        _text(40, 40, "（訂正前）", 60),
        _text(40, 80, "（訂正後）", 60),
    ]))
    if not is_amendment_notice("2024年8月期決算短信の一部訂正について", _empty_pages()):
        _fail("訂正 in title")
    if not is_amendment_notice("お知らせ", pages):
        _fail("訂正前/後")
