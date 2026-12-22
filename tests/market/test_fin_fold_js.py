from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = (ROOT / "static/js/earnings.js").read_text(encoding="utf-8")

_SCRIPT = r"""
const el = n => ({kind: n});
const rows = [...Array(9).fill(0).map(() => el("actual")), el("actual_current"), el("forecast_h"), el("forecast_fy"),
              el("actual_fy_prev")];
const q = n => Array(n).fill(0).map(() => el("single"));
console.log(JSON.stringify({
  cum: oldCount(rows, FIN_SHOWN.years), short: oldCount(rows.slice(5), FIN_SHOWN.years),
  q12: oldCount(q(12), FIN_SHOWN.quarters), q13: oldCount(q(13), FIN_SHOWN.quarters), q40: oldCount(q(40), FIN_SHOWN.quarters),
  none: finMore(0, 8), some: finMore(3, 8)}));
"""


def test_only_actual_periods_beyond_the_shown_count_are_folded() -> None:
    parts = re.findall(r"^const (?:FIN_SHOWN|isPast|oldCount|finMore) = .*$", SRC, re.M)
    r = subprocess.run(["node", "-e", "\n".join(parts) + _SCRIPT], capture_output=True, text=True, check=True)
    o = json.loads(r.stdout)
    assert (o["cum"], o["short"]) == (5, 0)
    assert (o["q12"], o["q13"], o["q40"]) == (0, 1, 28)
    assert o["none"] == ""
    assert "過去分を見る" in o["some"] and 'colspan="8"' in o["some"]
