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
const row = (date, up) => ({date, up});
const d = {days: [25, 15, 10, 6], markets: {
  "プライム": Array.from({length: 60}, (_, i) => row(`2026-12-${String(60 - i).padStart(2, "0")}`, i)),
  "グロース": [row("2026-12-16", 7)], "スタンダード": []}};
console.log(JSON.stringify({
  shade: [k.mkbShade(119.99), k.mkbShade(120), k.mkbShade(150), k.mkbShade(180), k.mkbShade(250),
          k.mkbShade(80.01), k.mkbShade(80), k.mkbShade(40), k.mkbShade(null)],
  days: [k.mkbDay("2026-12-16"), k.mkbDay("2027-01-04")],
  shut: k.mkbRows(d, "プライム", false).map(r => r.up),
  open: k.mkbRows(d, "プライム", true).length,
  growth: k.mkbRows(d, "グロース", false).map(r => r.up),
  top: [k.mkbTop({date: "2026-12-16", topix: 3748.34, topix_chg: -37.5, topix_tr: null, topix_tr_chg: null}),
        k.mkbTop({date: "2026-12-16", topix: null}),
        k.mkbTop({date: "2026-12-16", topix: 3748.34, topix_chg: -37.5, topix_tr: 7024.22, topix_tr_chg: 24.22}),
        k.mkbTop({date: "2026-12-16", topix: 3748.34, topix_chg: -37.5, topix_tr: 7024.2, topix_tr_chg: null})],
}));
"""


def _run() -> dict:
    js = ROOT / "static/js"
    files = [str(js / f) for f in ("api.js", "market-breadth.js")]
    r = subprocess.run(["node", "-e", _SCRIPT, *files], capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def test_ratio_is_red_from_120_blue_to_80_and_darker_further_out() -> None:
    below_hot, hot, mid_hot, full_hot, past_hot, above_cold, cold, full_cold, missing = _run()["shade"]
    assert below_hot == above_cold == missing == ""
    assert hot == "background:color-mix(in srgb, var(--up) 10%, var(--panel))"
    assert mid_hot == "background:color-mix(in srgb, var(--up) 28%, var(--panel))"
    assert full_hot == past_hot == "background:color-mix(in srgb, var(--up) 45%, var(--panel))"
    assert cold == "background:color-mix(in srgb, var(--accent) 10%, var(--panel))"
    assert full_cold == "background:color-mix(in srgb, var(--accent) 45%, var(--panel))"


def test_date_shows_month_day_and_weekday() -> None:
    assert _run()["days"] == ["12/16（水）", "01/04（月）"]


def test_ten_rows_until_opened_and_each_market_shows_its_own_rows() -> None:
    o = _run()
    assert o["shut"] == list(range(10))
    assert o["open"] == 60
    assert o["growth"] == [7]


def test_top_line_shows_close_and_percent_change() -> None:
    top, missing, both, first_day = _run()["top"]
    assert top == ('<span>12/16（水）終値</span><span>TOPIX <b>3748.34</b> <span class="neg">-0.99%</span></span>')
    assert missing == ""
    assert both == top + '<span>配当込 <b>7024.22</b> <span class="pos">+0.35%</span></span>'
    assert first_day == top + '<span>配当込 <b>7024.20</b> <span class="">–</span></span>'


def test_summary_sparkline_runs_left_to_right_and_skips_missing_data() -> None:
    script = """
    const {mkbSpark} = require(process.argv[1]);
    console.log(JSON.stringify([[5], [2, null, 1], [3, 3], [5, 2]].map(mkbSpark)));
    """
    js = ROOT / "static/js/market-breadth.js"
    result = subprocess.run(["node", "-e", script, str(js)], capture_output=True, text=True, check=True)
    single, missing, flat, rising = json.loads(result.stdout)
    assert single == missing == ""
    assert 'points="100,18 0,18"' in flat
    assert 'points="100,2 0,34"' in rising
