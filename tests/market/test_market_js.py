from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_SCRIPT = r"""
const fs = require("fs"), vm = require("vm");
const ctx = vm.createContext({module: {exports: {}}});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
ctx.module = {exports: {}};
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
const k = ctx.module.exports;
const dates = ["2026-08-31", "2026-09-30", "2026-10-30", "2026-11-28", "2026-11-30", "2026-12-01"];
const lines = [
  {key: "a", levels: k.mkLevels([0, 100000, 100000, 0, -500000, 0])},
  {key: "b", levels: k.mkLevels([0, null, -100000, 0, 0, 1000000])},
];
const perf = (i0, i1) => k.mkPerf(lines, i0, i1).map(o => [o.key, +o.p.toFixed(6)]);
console.log(JSON.stringify({
  levels: lines[0].levels.map(v => +v.toFixed(4)),
  back: [k.mkMonthsBack("2026-12-31", 1), k.mkMonthsBack("2026-03-31", 1), k.mkMonthsBack("2026-01-15", 3),
         k.mkMonthsBack("2026-12-17", 60)],
  start: [k.mkStart(dates, 1), k.mkStart(dates, 3), k.mkStart(dates, 60)],
  visible: [k.mkVisible({from: 1.6, to: 4.2}, 6), k.mkVisible({from: -3, to: 9}, 6)],
  perf: [perf(1, 5), perf(4, 5)],
  pick: [k.mkAutoPick([1, 2, 3, 4, 5, 6, 7, 8].map(key => ({key}))), k.mkAutoPick([1, 2, 3, 4].map(key => ({key})))],
  filled: k.mkFilled([null, 10, null, 12, null]),
  sectors: [Object.keys(k.MK_SECTOR_SHORT).sort(), Object.keys(k.MK_SECTOR_COLOR).sort()],
  colors: [Object.values(k.MK_SECTOR_COLOR), k.MK_GROUPS.map(g => g[2])],
}));
"""


def _run() -> dict:
    js = ROOT / "static/js"
    r = subprocess.run(["node", "-e", _SCRIPT, str(js / "chart-core.js"), str(js / "market.js")],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def test_levels_compound_daily_returns_from_millionths() -> None:
    assert _run()["levels"] == [100, 110, 121, 121, 60.5, 60.5]


def test_period_starts_at_the_first_day_on_or_after_the_same_day_months_back() -> None:
    o = _run()
    assert o["back"] == ["2026-11-30", "2026-02-28", "2025-10-15", "2021-12-17"]
    assert o["start"] == [3, 1, 0]


def test_button_change_uses_the_bars_the_chart_draws() -> None:
    o = _run()
    assert o["visible"] == [[1, 5], [0, 5]]
    assert o["perf"][0] == [["b", 0.8], ["a", -0.45]]
    assert o["perf"][1] == [["b", 1.0], ["a", 0.0]]


def test_auto_pick_takes_top_three_and_bottom_three() -> None:
    o = _run()
    assert o["pick"] == [[1, 2, 3, 6, 7, 8], [1, 2, 3, 4]]


def test_missing_topix_closes_carry_the_previous_close() -> None:
    assert _run()["filled"] == [10, 10, 10, 12, 12]


def test_every_line_has_its_own_fixed_color() -> None:
    o = _run()
    assert o["sectors"][0] == o["sectors"][1]
    assert len(o["sectors"][0]) == 33
    for colors in o["colors"]:
        assert len(set(colors)) == len(colors)
