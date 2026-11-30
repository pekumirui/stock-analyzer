from __future__ import annotations

import gzip
import hashlib
import html
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from app.models import Statement, Stock, TdnetPdfDocument, XbrlFiling, XbrlFinancial, XbrlStdItem
from app.xbrl.pdf import PdfDisclosure, label_key, read_tdnet_pdf

MILLION = Decimal(10) ** 6
GOLDEN_HTML = Path(__file__).resolve().parents[1] / "golden" / "tdnet_pdf" / "html"
EXPECTED = Path(__file__).resolve().parents[1] / "golden" / "tdnet_pdf" / "disclosures.json"

KAB240 = "20220428530699"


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
        "disclosure_no": "20230120591941",
        "code": "95010",
        "disclosed_date": date(2023, 1, 23),
        "disclosed_time": "15:00",
        "type_of_period": "FY",
        "type_of_document": "EarnForecastRevision",
        "period_start": date(2022, 4, 1),
        "period_end": date(2023, 3, 31),
        "fiscal_year_start": date(2022, 4, 1),
        "fiscal_year_end": date(2023, 3, 31),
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


def _dt(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=timezone.utc).replace(tzinfo=None)


def _stock(db, code: str) -> None:
    if db.get(Stock, code) is None:
        db.add(Stock(
            code=code, name=code, sector17="x", sector33="x",
            market="プライム", scale_category="", margin_type="", product_category="011",
        ))


def _seed(db, no: str, html_text: str, statement: SimpleNamespace, *, title: str | None = None) -> None:
    _stock(db, statement.code)
    db.merge(Statement(
        disclosure_no=no,
        code=statement.code,
        disclosed_date=statement.disclosed_date,
        disclosed_time=statement.disclosed_time,
        type_of_period=statement.type_of_period,
        type_of_document=statement.type_of_document,
        period_start=statement.period_start,
        period_end=statement.period_end,
        fiscal_year_start=statement.fiscal_year_start,
        fiscal_year_end=statement.fiscal_year_end,
    ))
    raw = html_text.encode("utf-8")
    db.merge(TdnetPdfDocument(
        disclosure_no=no, code=statement.code, disclosed_date=statement.disclosed_date,
        disclosed_time=statement.disclosed_time, title=title or statement.type_of_document,
        status="ok", html_gz=gzip.compress(raw), bytes=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(), created_at=_dt(2024, 8, 1, 15, 0),
    ))
    db.commit()


def _rows(db, no: str) -> dict[tuple, Decimal]:
    filing = db.query(XbrlFiling).filter_by(source="tdnet_pdf", doc_id=no).one_or_none()
    if filing is None:
        return {}
    found = {}
    query = (
        db.query(XbrlFinancial, XbrlStdItem)
        .join(XbrlStdItem, XbrlFinancial.std_item_id == XbrlStdItem.id)
        .filter(XbrlFinancial.filing_id == filing.id)
    )
    for row, item in query:
        found[(item.code, row.value_kind, row.range_side, row.target_period, int(row.is_consolidated))] = (
            Decimal(str(row.value))
        )
    return found


def test_kab240_owners_profit_keeps_attribution_after_or_loss() -> None:
    if label_key("四半期利益又は損失(△)の帰属親会社の所有者") != "親会社の所有者に帰属する当期利益":
        _fail(label_key("四半期利益又は損失(△)の帰属親会社の所有者"))
    if label_key("四半期利益又は損失(△)の帰属 親会社の所有者") != "親会社の所有者に帰属する当期利益":
        _fail(label_key("四半期利益又は損失(△)の帰属 親会社の所有者"))
    if label_key("当期純利益又は当期純損失(△)") != "当期純利益":
        _fail(label_key("当期純利益又は当期純損失(△)"))
    if label_key("営業利益又は営業損失（△）") != "営業利益":
        _fail(label_key("営業利益又は営業損失（△）"))
    if label_key("営業損益") != "営業利益":
        _fail(label_key("営業損益"))
    if label_key("経常損益") != "経常利益":
        _fail(label_key("経常損益"))
    if label_key("親会社株主に帰属する当期純損益") != "親会社株主に帰属する当期純利益":
        _fail(label_key("親会社株主に帰属する当期純損益"))


def test_kab240_nabtesco_pl_owners_profit_from_golden() -> None:
    html_text, d = _golden(KAB240)
    facts = _facts(read_tdnet_pdf(html_text, d))
    name = "親会社の所有者に帰属する当期利益"
    got = facts.get((name, "CurrentAccumulatedQ1Duration"))
    if got != MILLION * Decimal("-4388"):
        _fail(facts)


def test_cash_end_not_glued_to_scope_change_zougengaku() -> None:
    parts = [
        _text(40, 40, "連結キャッシュ・フロー計算書", 180),
        _text(40, 58, "（単位：百万円）", 100),
        _cell(400, 76, "前連結会計年度", 120),
        _cell(560, 76, "当連結会計年度", 120),
        _text(40, 112, "現金及び現金同等物の期首残高", 180),
        _cell(400, 112, "52,743", 50),
        _cell(560, 112, "37,438", 50),
        _text(40, 136, "連結の範囲の変更に伴う現金及び現金同等物の", 240),
        _cell(400, 144, "－", 8),
        _cell(560, 144, "△586", 40),
        _text(40, 152, "増減額（△は減少）", 120),
        _text(40, 176, "現金及び現金同等物の期末残高", 180),
        _cell(400, 176, "37,438", 50),
        _cell(560, 176, "59,945", 50),
    ]
    d = _disclosure(
        disclosure_no="20240209532259", code="25020",
        type_of_period="FY",
        type_of_document="FYFinancialStatements_Consolidated_JP",
        disclosed_date=date(2024, 2, 9),
        period_start=date(2023, 1, 1), period_end=date(2023, 12, 31),
        fiscal_year_start=date(2023, 1, 1), fiscal_year_end=date(2023, 12, 31),
    )
    facts = _facts(read_tdnet_pdf(_pages(parts), d))
    if facts.get(("現金及び現金同等物の期末残高", "CurrentYearInstant")) != MILLION * 59945:
        _fail(facts)
    if any("期末残高" in name and "減少" in name for name, _ref in facts):
        _fail(f"glued {facts}")
    wrap = facts.get(("連結の範囲の変更に伴う現金及び現金同等物の増減額", "CurrentYearDuration"))
    if wrap != MILLION * Decimal(-586):
        _fail(facts)


