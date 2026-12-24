from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_SCRIPT = r"""
const fs = require("fs"), vm = require("vm");
const els = {}, urls = [], marks = [];
const el = sel => els[sel] ||= {
  sel, innerHTML: "", textContent: "", hidden: false, value: "", style: {}, scrollTop: 0, scrollHeight: 0, on: {},
  classList: {add(){}, remove(){}, toggle(){}, contains(){ return false; }}, setAttribute(){}, scrollIntoView(){},
  addEventListener(type, f){ (this.on[type] ||= []).push(f); }, closest(){ return el("#wrap"); },
  querySelector(){ return null; }, querySelectorAll(){ return []; }, contains(){ return false; }};
const buttons = {"#earn-view .ftab": ["cum", "q", "prog"].map(view => ({dataset: {view}, classList: {toggle(){}}}))};
const boards = JSON.parse(process.argv[1]);
const ctx = vm.createContext({console, Intl, URLSearchParams, AbortController,
  window: {}, matchMedia: () => ({matches: true}), ResizeObserver: class { observe(){} },
  document: {querySelector: el, querySelectorAll: s => buttons[s] || [], addEventListener(){}},
  pinCols(){}, escHtml: String, periodMarks: () => "", chartDaily: async () => ({}),
  createStockChart: () => ({setData(ch, o){ marks.push(o.mark); }, latestHas: () => true, showLatest(){}, showAround(){}, destroy(){}}),
  fetch: async u => { urls.push(u); return {ok: true, json: async () => u.startsWith("/api/earnings?")
    ? boards[new URLSearchParams(u.split("?")[1]).get("date")]
    : {disclosed_date: "2026-11-13", notes: {}, cumulative: [], quarterly: [], progress: [], revisions: []}}; }});
el("#news-wrap").hidden = true;
const run = src => vm.runInContext(src, ctx);
for(const f of ["api.js", "earnings.js"]) run(fs.readFileSync(`static/js/${f}`, "utf8"));
const list = () => (el("#earn-list").innerHTML.match(/data-(?:no|code)="[^"]+"/g) || []).map(s => s.split('"')[1]);
const row = no => el("#earn-list").innerHTML.split("<tr").find(h => h.includes(`"${no}"`));
const tick = async () => { for(let i = 0; i < 20; i++) await null; };
const check = (value, checked) => { el("#earn-qf").on.change[0]({target: {value, checked}}); };
const sortBy = key => { for(const f of el("#earn-list").on.click) f({target: {closest: () => ({dataset: {sort: key}})}}); };
(async () => {
  const out = {};
  await run('selectDate("2026-12-23")'); await tick();
  out.count = el("#earn-count").textContent;
  out.byTime = list();
  out.up = row("R-UP"); out.half = row("R-HALF"); out.wd = row("R-WD"); out.range = row("R-MOD"); out.report = row("A-1");
  out.chips = el("#earn-groups").innerHTML;
  urls.length = marks.length = 0;
  run('selectRow("R-UP")'); await tick();
  out.detail = urls.filter(u => u.includes("/detail/")); out.mark = marks.slice(-1);
  out.title = el("#e-chart-title").innerHTML;
  run('selectRow("A-1")'); await tick();
  out.reportDetail = urls.filter(u => u.includes("/detail/")).slice(-1); out.reportMark = marks.slice(-1);
  buttons["#earn-view .ftab"][2].onclick(); out.prog = row("R-UP"); out.progHalf = row("R-HALF");
  buttons["#earn-view .ftab"][0].onclick();
  sortBy("operating_profit"); out.sortDown = list(); sortBy("operating_profit"); out.sortUp = list();
  sortBy("pts"); out.sortPts = list(); sortBy("pts"); sortBy("pts");
  check("rev", false); out.unchecked = list(); check("rev", true);
  for(const q of ["1Q", "2Q", "3Q", "4Q"]) check(q, false);
  out.onlyRev = list();
  for(const q of ["1Q", "2Q", "3Q", "4Q"]) check(q, true);
  run('setSector("小売業")'); out.sector = list();
  await run('selectDate("2026-12-23", {no: "R-WD", code: "40000", name: "x"})'); out.want = run("selKey");
  await run('selectDate("2026-12-20")'); await tick();
  out.solo = {count: el("#earn-count").textContent, rows: list(), title: el("#e-chart-title").innerHTML};
  await run('selectDate("2026-12-19")');
  out.quiet = {count: el("#earn-count").textContent, list: el("#earn-list").innerHTML};
  console.log(JSON.stringify(out));
})();
"""

PL = ("net_sales", "operating_profit", "ordinary_profit", "profit", "eps")


def _cells(pct: float | None, state: str) -> dict:
    return {k: {"pct": pct, "state": state} for k in PL}


def _report(no: str, code: str, clock: str, yoy: float, sector: str, pts: float | None = None) -> dict:
    return {"disclosure_no": no, "code": code, "name": "短信" + no, "disclosed_time": clock, "period": "3Q",
            "fiscal_year_end": "2027-03-31", "fy_label": "FY27.3", "restated": False, "forecast_revision": None,
            "cumulative": dict.fromkeys(PL, 1e9), "single": None, "yoy": _cells(yoy, "up"), "qoq": None,
            "progress": None, "sector33": sector, "pts": pts and {"price": 1, "chg_pct": pts, "base_close": 1, "as_of": "23:30"}}


def _revision(no: str, code: str, clock: str, mark: str, sector: str, *, scope: str = "fy", pts: float | None = None,
              **kw) -> dict:
    return {"scope": scope, "mark": mark, "disclosure_no": no, "code": code, "name": "修正" + no, "disclosed_time": clock,
            "fiscal_year_end": "2026-12-31", "fy_label": "FY26.12", "values": dict.fromkeys(PL), "growth": None,
            "op_pct": None, "progress": None, "sector33": sector,
            "pts": pts and {"price": 1, "chg_pct": pts, "base_close": 1, "as_of": "23:30"}, **kw}


UP = _revision("R-UP", "658A0", "15:30:00", "up", "情報･通信業", pts=6.8, op_pct=30.0,
               values={"net_sales": 3880e6, "operating_profit": 325e6, "ordinary_profit": 313e6, "profit": 350e6, "eps": 35.2},
               growth={"net_sales": {"pct": 0.0, "state": "flat"}, "operating_profit": {"pct": 30.0, "state": "up"},
                       "ordinary_profit": {"pct": 29.9, "state": "up"}, "profit": {"pct": None, "state": "turn_profit"},
                       "eps": {"pct": None, "state": "turn_profit"}},
               progress={"cur": {**dict.fromkeys(PL), "operating_profit": 56.3},
                         "prev": {**dict.fromkeys(PL), "operating_profit": 73.2}})
BOARDS = {
    "2026-12-23": {"kind": "actual", "scheduled": [],
                   "actuals": [_report("A-1", "10000", "15:00:00", 5.0, "小売業", 1.0),
                               _report("A-2", "20000", "16:00:00", 50.0, "化学", 9.0)],
                   "revisions": [
                       _revision("R-HALF", "30000", "11:00:00", "down", "小売業", scope="h", op_pct=-5.0,
                                 values={**dict.fromkeys(PL), "operating_profit": 95e6},
                                 growth={**_cells(None, "na"), "operating_profit": {"pct": -5.0, "state": "down"}}),
                       UP,
                       _revision("R-MOD", "50000", "15:30:00", "revised", "化学",
                                 values={**dict.fromkeys(PL), "profit": 20e9}, bounds={"profit": [19e9, 21e9]},
                                 growth={**_cells(None, "na"), "profit": {"pct": 25.0, "state": "up"}}),
                       _revision("R-WD", "40000", "17:00:00", "withdrawn", "化学")]},
    "2026-12-20": {"kind": "actual", "actuals": [], "scheduled": [], "revisions": [UP]},
    "2026-12-19": {"kind": "actual", "actuals": [], "scheduled": [], "revisions": []},
}


def _run() -> dict:
    r = subprocess.run(["node", "-e", _SCRIPT, json.dumps(BOARDS)], cwd=ROOT, capture_output=True, text=True,
                       check=False)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _cell_texts(row: str) -> list[list[str]]:
    return [[t for t in re.split(r"<[^>]*>", cell.split(">", 1)[1]) if t.strip()] for cell in row.split("<td")[1:]]


def test_revisions_share_the_list_with_the_reports() -> None:
    o = _run()
    assert o["byTime"] == ["R-HALF", "A-1", "R-MOD", "R-UP", "A-2", "R-WD"]
    assert o["count"] == "2件・修正 4"
    assert 'class="fcrev"' in o["up"] and "fcrev" not in o["report"]
    assert '<span class="n">2</span>' in o["chips"] and '<span class="n">3</span>' in o["chips"]

    up = _cell_texts(o["up"])
    assert up[:2] == [["15:30", "上方"], ["26.12", "通予"]]
    assert up[3:8] == [["3,880", "0.0%"], ["–", "–"], ["325", "+30.0%"], ["313", "+29.9%"], ["350", "黒転"]]
    assert "前回予想比" in o["up"] and "qb-fy" in o["up"] and "通期営業利益予想 +30%" in o["up"]
    half = _cell_texts(o["half"])
    assert half[0] == ["11:00", "下方"] and half[1] == ["26.12", "中予"] and "qb-h" in o["half"]
    assert _cell_texts(o["range"])[7] == ["19,000〜21,000", "+25.0%"] and "qb-mod" in o["range"]
    wd = _cell_texts(o["wd"])
    assert wd[0] == ["17:00", "取下"] and wd[5] == ["–", "–"]

    assert _cell_texts(o["prog"])[5] == ["56.3%", "73.2%"] and "修正前の予想での進捗率" in o["prog"]
    assert _cell_texts(o["progHalf"])[5] == ["–"]


def test_revisions_stay_at_the_bottom_except_when_sorted_by_pts() -> None:
    o = _run()
    assert o["sortDown"][:2] == ["A-2", "A-1"] and o["sortUp"][:2] == ["A-1", "A-2"]
    assert o["sortDown"][2:] == o["sortUp"][2:] and set(o["sortUp"][2:]) == {"R-HALF", "R-UP", "R-MOD", "R-WD"}
    assert o["sortPts"][:3] == ["A-2", "R-UP", "A-1"]


def test_only_the_revision_checkbox_decides_the_revisions() -> None:
    o = _run()
    assert o["unchecked"] == ["A-1", "A-2"]
    assert set(o["onlyRev"]) == {"R-HALF", "R-UP", "R-MOD", "R-WD"}
    assert o["sector"] == ["R-HALF", "A-1"]


def test_opening_a_revision_asks_for_the_day_and_marks_it() -> None:
    o = _run()
    assert o["detail"] == ["/api/earnings/detail/658A0?date=2026-12-23&history=all"]
    assert o["mark"] == ["2026-12-23"] and "通期予想の修正" in o["title"]
    assert o["reportDetail"] == ["/api/earnings/detail/10000?disclosure_no=A-1&history=all"]
    assert o["reportMark"] == ["2026-11-13"]
    assert o["want"] == "a:R-WD"


def test_a_day_with_only_revisions_is_not_empty() -> None:
    o = _run()
    assert o["solo"]["count"] == "修正 1" and o["solo"]["rows"] == ["R-UP"] and "修正R-UP" in o["solo"]["title"]
    assert o["quiet"]["count"] == "" and "開示なし" in o["quiet"]["list"]
