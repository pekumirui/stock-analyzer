from __future__ import annotations

import calendar
import json
import subprocess
from datetime import date, datetime
from pathlib import Path
from string import Template

HERE = Path(__file__).resolve().parent
DEFAULT_BASE = Path("/workspace/forecast-exp")
PUBLISH = "onedrive:agent-bench"
WEEKDAYS = "月火水木金土日"
PERIOD_Q = {"Q1": 1, "Q2": 2, "Q3": 3, "FY": 4}
SOURCES = {
    "files": (
        "- この作業フォルダ（`./README.md` と `./data/` 以下）のファイル\n"
        "- ツールとして提供されていれば、月次データのツール（`monthly_list` / `monthly_get`）\n"
        "- 会計や業界についての一般的な知識\n\n"
        "$today より後の出来事は、仮に知っていても使わないでください。作業フォルダの外は読めません。"
        "まず `./README.md` を読んで、何があるかを確認してください。"
    ),
    "mcp": (
        "- 提供されたツール（開示の文章 `corpus_search` / `corpus_read`、決算説明資料 `briefing_search` / "
        "`briefing_toc` / `briefing_page`、財務 `financial_statements`・セグメント `segments`・"
        "短信の決算表と会社予想 `earnings_detail`・株式数と分割 `share_actions`、"
        "月次 `monthly_list` / `monthly_get`、為替 `fx_rate` / `fx_rates`）\n"
        "- 会計や業界についての一般的な知識\n\n"
        "ツールは $today の締切までに公表された情報だけを返します。$today より後の出来事は、仮に知っていても使わないでください。"
        "ファイルは読めません。"
    ),
}


def load_target(path: Path) -> dict:
    t = json.loads(path.read_text())
    t["id"] = path.stem
    for kind in ("tanshin", "monthly", "briefing"):
        for item in t.get(kind, []):
            assert item["date"] <= t["cutoff"], (kind, item)
    return t


def target_args(ap) -> None:
    ap.add_argument("--target", type=Path, required=True, help="targets/<id>.json")
    ap.add_argument("--root", type=Path, default=None, help="作業フォルダ（既定 /workspace/forecast-exp/<id>）")


def root_of(t: dict, root: Path | None) -> Path:
    return root or DEFAULT_BASE / t["id"]


def publish(t: dict, root: Path, base: str = PUBLISH) -> str:
    dest = f"{base}/{t['code'][:4]}-{t['name']}/agent_forecast/{t['id']}"
    subprocess.run(["rclone", "copy", str(root / "results"), dest], check=True)
    financials = root / "raw" / "financials.json"
    if financials.exists():
        subprocess.run(["rclone", "copy", str(financials), dest], check=True)
    subprocess.run(["rclone", "check", "--one-way", str(root / "results"), dest], check=True)
    return dest


def _add_months(y: int, m: int, n: int) -> tuple[int, int]:
    k = y * 12 + (m - 1) + n
    return k // 12, k % 12 + 1


def _fy_start(fye: str) -> tuple[int, int]:
    y, m = map(int, fye.split("-"))
    return _add_months(y, m, -11)


def prev_fye(fye: str) -> str:
    y, m = map(int, fye.split("-"))
    return f"{y - 1:04d}-{m:02d}"


def next_fye(fye: str) -> str:
    y, m = map(int, fye.split("-"))
    return f"{y + 1:04d}-{m:02d}"


def fy_label(fye: str) -> str:
    y, m = map(int, fye.split("-"))
    return f"{y}年{m}月期"


def fy_start_date(fye: str) -> str:
    y, m = _fy_start(fye)
    return f"{y:04d}-{m:02d}-01"


def quarter_start(fye: str, q: int) -> str:
    y, m = _add_months(*_fy_start(fye), 3 * (q - 1))
    return f"{y:04d}-{m:02d}-01"


def quarter_end(fye: str, q: int) -> str:
    y, m = _add_months(*_fy_start(fye), 3 * q - 1)
    return f"{y:04d}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"


def jp_date(iso: str, *, weekday: bool = False) -> str:
    d = date.fromisoformat(iso)
    s = f"{d.year} 年 {d.month} 月 {d.day} 日"
    return f"{s}（{WEEKDAYS[d.weekday()]}）" if weekday else s


def jp_moment(iso: str) -> str:
    dt = datetime.fromisoformat(iso)
    return f"{jp_date(dt.date().isoformat(), weekday=True)} {dt:%H:%M}"


def target_label(t: dict) -> str:
    fye, q = t["target"]["fiscal_year_end"], t["target"]["quarter"]
    s, e = date.fromisoformat(quarter_start(fye, q)), date.fromisoformat(quarter_end(fye, q))
    return f"{fy_label(fye)} {q}Q単独（{s.year}/{s.month}/{s.day}〜{e.month}/{e.day}）"


def render_prompt(t: dict, sources: str = "files") -> str:
    fye, q = t["target"]["fiscal_year_end"], t["target"]["quarter"]
    kind = "決算短信" if q == 4 else f"第 {q} 四半期の決算短信"
    notes = "売上総利益 − 販管費 = 営業利益 になるようにしてください。"
    if t.get("cost_reclass"):
        notes += t["cost_reclass"]["note"]
    today = jp_moment(t["as_of"]) if t.get("as_of") else jp_date(t["cutoff"], weekday=True)
    fy = fy_label(fye).replace("年", " 年 ").replace("月期", " 月期")
    if t.get("announce"):
        lead = f"{t['name']}（{t['profile']}）は、{jp_date(t['announce'])} に {fy} の{kind}を発表します。"
    else:
        lead = f"{t['name']}（{t['profile']}）の {fy} の{kind}について、締切（{today}）までに公表された情報だけで予想します。"
    return Template((HERE / "prompt.md").read_text()).substitute(
        sources=Template(SOURCES[sources]).substitute(today=today),
        today=today,
        lead=lead,
        fy=fy,
        q=q,
        q_start=jp_date(quarter_start(fye, q)),
        q_end=jp_date(quarter_end(fye, q)),
        notes=notes,
        target_label=target_label(t),
    )
