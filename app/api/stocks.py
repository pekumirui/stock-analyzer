import re
import unicodedata

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..config import STOCK_PRODUCT_CATEGORIES
from ..db import get_session
from ..models import EdinetFiler, Stock
from .shape import Shape


router = APIRouter()


class StockHit(Shape):
    code: str
    name: str | None
    market: str | None

SUGGEST_LIMIT = 20
SMALL_KANA = str.maketrans("ァィゥェォッャュョヮヵヶ", "アイウエオツヤユヨワカケ")
KANA_CORPORATE_FORM = re.compile("カブシキ[ガカ]イシヤ")


def fold(text: str | None) -> str:
    folded = unicodedata.normalize("NFKC", text or "").casefold()
    kata = "".join(chr(ord(ch) + 0x60) if "ぁ" <= ch <= "ゖ" else ch for ch in folded if not ch.isspace())
    return kata.translate(SMALL_KANA)


@router.get("/stocks/search", response_model=list[StockHit], response_model_exclude_unset=True)
def search(q: str, db: Session = Depends(get_session)):
    key = fold(q)
    if not key:
        return []
    query = db.query(Stock.code, Stock.name, Stock.market, EdinetFiler.filer_name_kana, EdinetFiler.filer_name_en) \
        .outerjoin(EdinetFiler, EdinetFiler.edinet_code == Stock.edinet_code)
    if db.query(Stock.code).filter(Stock.product_category.in_(STOCK_PRODUCT_CATEGORIES)).first():
        query = query.filter(Stock.product_category.in_(STOCK_PRODUCT_CATEGORIES))
    hits = []
    for code, name, market, kana, name_en in query:
        names = [fold(name), KANA_CORPORATE_FORM.sub("", fold(kana)), fold(name_en)]
        if fold(code).startswith(key) or any(n.startswith(key) for n in names):
            hits.append((0, code, name, market))
        elif any(key in n for n in names):
            hits.append((1, code, name, market))
    hits.sort()
    return [{"code": code, "name": name, "market": market} for _, code, name, market in hits[:SUGGEST_LIMIT]]
