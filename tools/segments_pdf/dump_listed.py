from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.segments_pdf.dump import dump

LISTED = frozenset(json.loads((Path(__file__).parent / "listed.json").read_text(encoding="utf-8")))

if __name__ == "__main__":
    raise SystemExit(dump(lambda d, r: d["disclosure_no"] in LISTED))
