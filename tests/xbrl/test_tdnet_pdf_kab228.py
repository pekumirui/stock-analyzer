from __future__ import annotations

import html
from datetime import date
from decimal import Decimal
from types import SimpleNamespace


from app.xbrl.pdf import PdfDisclosure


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
        "disclosure_no": "20220406518123", "code": "75130", "disclosed_date": date(2022, 4, 6),
        "disclosed_time": "15:00", "type_of_period": "2Q", "type_of_document": "EarnForecastRevision",
        "period_start": date(2021, 9, 1), "period_end": date(2022, 2, 28),
        "fiscal_year_start": date(2021, 9, 1), "fiscal_year_end": date(2022, 8, 31),
    }
    base.update(kwargs)
    parsed = PdfDisclosure.parse(SimpleNamespace(**base))
    assert isinstance(parsed, PdfDisclosure), parsed
    return parsed


def _facts(pkg) -> dict[tuple[str, str], Decimal]:
    return {(fact.local_name, fact.context_ref): fact.value_num for fact in pkg.facts}


