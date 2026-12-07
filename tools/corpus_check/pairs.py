from __future__ import annotations

import collections
import gzip
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy import select

from app.corpus import tanshin, tanshin_pdf
from app.corpus.plain import prose
from app.corpus.tanshin_sections import SECTIONS, lines
from app.db import SessionLocal
from app.models import TdnetPdfDocument, XbrlDocument, XbrlFiling
from app.xbrl.documents import load_html


def _key(line: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", line))


def _labelled(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for ln in lines(text):
        if ln.section is not None:
            out.setdefault(_key(ln.text), ln.section)
    return out


def main() -> int:
    db = SessionLocal()
    zips = {f.doc_id[-tanshin_pdf.DISCLOSURE_NO:]: f for f in db.scalars(
        select(XbrlFiling).where(
            XbrlFiling.source == "tdnet",
            XbrlFiling.id.in_(select(XbrlDocument.filing_id).where(XbrlDocument.part == tanshin.PART)),
        ))}
    pdfs = db.scalars(select(TdnetPdfDocument.disclosure_no).where(
        TdnetPdfDocument.status == "ok", TdnetPdfDocument.disclosure_no.in_(list(zips)))).all()
    pdf_filings = {f.doc_id for f in db.scalars(select(XbrlFiling).where(
        XbrlFiling.source == "tdnet_pdf", XbrlFiling.doc_id.in_(pdfs), XbrlFiling.doc_type.in_(tanshin_pdf.DOC_TYPES)))}
    print(f"ZIP {len(zips)} 通、同じ開示の PDF(ok) {len(pdfs)} 通、うち本決算・四半期 {len(pdf_filings)} 通")
    presence = {name: collections.Counter() for name in SECTIONS}
    matched = collections.Counter()
    same = collections.Counter()
    moved = collections.Counter()
    chars = {name: [0, 0] for name in SECTIONS}
    for no in sorted(pdf_filings):
        f = zips[no]
        parts = db.scalars(select(XbrlDocument).where(XbrlDocument.filing_id == f.id, XbrlDocument.part == tanshin.PART)
                           .order_by(XbrlDocument.seq))
        zip_text = "\n".join(prose(load_html(d)) for d in parts)
        blob = db.scalar(select(TdnetPdfDocument.html_gz).where(TdnetPdfDocument.disclosure_no == no))
        pdf_text = tanshin_pdf.text(gzip.decompress(blob).decode("utf-8", "replace"))
        z, p = _labelled(zip_text), _labelled(pdf_text)
        zs, ps = set(z.values()), set(p.values())
        for name in SECTIONS:
            presence[name][(name in zs, name in ps)] += 1
        for k, section in z.items():
            if k in p:
                matched[section] += 1
                if p[k] == section:
                    same[section] += 1
                else:
                    moved[(section, p[k])] += 1
        for k, section in z.items():
            chars[section][0] += len(k)
        for k, section in p.items():
            chars[section][1] += len(k)
        print(f"  {no} ZIP {sorted(zs)} PDF {sorted(ps)}")
    print("章ごと: 両方にある / ZIP だけ / PDF だけ / どちらにも無い、同じ行が同じ章に入った割合、字数（ZIP / PDF）")
    for name in SECTIONS:
        c = presence[name]
        rate = same[name] / matched[name] if matched[name] else float("nan")
        print(f"  {name:20s} {c[(True, True)]:3d} / {c[(True, False)]:3d} / {c[(False, True)]:3d} / {c[(False, False)]:3d}"
              f"  一致 {same[name]}/{matched[name]} = {rate:.1%}  字数 {chars[name][0]} / {chars[name][1]}")
    print("別の章に入った行（ZIP の章 → PDF の章）:", moved.most_common())
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
