from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.db import SessionLocal
from app.market.pts import client, snapshot_all


def main() -> int:
    db = SessionLocal()
    try:
        with client() as http:
            stats = snapshot_all(db, http)
    finally:
        db.close()
    return 1 if stats and all(n < 0 for n in stats.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
