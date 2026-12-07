from __future__ import annotations

import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy import select

from app.db import SessionLocal
from app.models import XbrlDocument, XbrlFiling

DOC_IDS = ("081220261113579695", "081220261203591593")


def main() -> int:
    db = SessionLocal()
    for doc_id in DOC_IDS:
        f = db.scalar(select(XbrlFiling).where(XbrlFiling.doc_id == doc_id))
        parts = db.scalars(select(XbrlDocument).where(XbrlDocument.filing_id == f.id, XbrlDocument.part == "qualitative")
                           .order_by(XbrlDocument.seq)).all()
        for d in parts:
            print(doc_id, d.seq, d.file_name, base64.b64encode(d.html_gz).decode())
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
