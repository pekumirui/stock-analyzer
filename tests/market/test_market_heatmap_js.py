from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_SCRIPT = r"""
const fs = require("fs"), vm = require("vm");
const ctx = vm.createContext({module: {exports: {}}});
for(const f of process.argv.slice(1)){
  ctx.module = {exports: {}};
  vm.runInContext(fs.readFileSync(f, "utf8"), ctx);
}
const k = ctx.module.exports;
const boxes = k.mkhSquarify([{id: "a", v: 6}, {id: "b", v: 3}, {id: "c", v: 1}, {id: "z", v: 0}], 0, 0, 200, 100);
const d = {date: "2026-12-17", sectors: {"銀行業": 24000, "空運業": -21000},
           stocks: [["83060", "三菱UFJ", "銀行業", "プライム", 25000, 1500, 300000],
                    ["83160", "三井住友", "銀行業", "プライム", null, 900, 200000],
                    ["92020", "ANA", "空運業", "プライム", -30000, 100, 15000]]};
const stocks = [{code: "big", cap: 9000}, {code: "mid", cap: 900}, {code: "small", cap: 90}, {code: "none", cap: null}];
console.log(JSON.stringify({
  boxes: boxes.map(b => [b.id, +(b.w * b.h).toFixed(6), b.x >= 0 && b.y >= 0 && b.x + b.w <= 200.000001 && b.y + b.h <= 100.000001]),
  rows: k.mkhRows(d),
  sectors: k.mkhSectors(d, k.mkhRows(d)),
  tiles: k.mkhTiles(stocks, 9990 * 5).map(t => [t.r && t.r.code, t.v]),
  many: k.mkhTiles(Array.from({length: 50}, (_, i) => ({code: String(i), cap: 1})), 50 * 10000).length,
  heat: [k.mkhHeat(0.03), k.mkhHeat(0.004), k.mkhHeat(-0.02), k.mkhHeat(0), k.mkhHeat(null)],
}));
"""


def _run() -> dict:
    js = ROOT / "static/js"
    files = [str(js / f) for f in ("chart-core.js", "market.js", "market-heatmap.js")]
    r = subprocess.run(["node", "-e", _SCRIPT, *files], capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def test_treemap_areas_follow_values_and_fill_the_box() -> None:
    boxes = _run()["boxes"]
    assert [(b[0], round(b[1])) for b in boxes] == [("a", 12000), ("b", 6000), ("c", 2000)]
    assert all(b[2] for b in boxes)


def test_rows_scale_returns_and_sectors_sort_by_return_with_summed_caps() -> None:
    o = _run()
    assert o["rows"][0] == {"code": "83060", "name": "三菱UFJ", "sec": "銀行業", "market": "プライム",
                            "ret": 0.025, "turnover": 1500, "cap": 300000}
    assert o["rows"][1]["ret"] is None
    assert o["sectors"] == [{"name": "銀行業", "ret": 0.024, "cap": 500000},
                            {"name": "空運業", "ret": -0.021, "cap": 15000}]


def test_unreadably_small_stocks_go_into_one_other_tile() -> None:
    o = _run()
    assert o["tiles"] == [["big", 9000], ["mid", 900], [None, 90]]
    assert o["many"] == 41


def test_heat_is_red_up_green_down_and_saturates_at_two_percent() -> None:
    full_up, part_up, full_down, flat, missing = _run()["heat"]
    assert full_up == {"bg": "color-mix(in srgb, var(--up) 100%, var(--row))", "fg": "#fff"}
    assert part_up == {"bg": "color-mix(in srgb, var(--up) 32%, var(--row))", "fg": "var(--text)"}
    assert full_down["bg"] == "color-mix(in srgb, var(--down) 100%, var(--row))"
    assert flat == missing == {"bg": "var(--row)", "fg": "var(--text)"}
