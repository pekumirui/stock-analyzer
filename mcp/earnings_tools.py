from __future__ import annotations

import json
import re
import sqlite3
import urllib.error
import urllib.request
from bisect import bisect_left, bisect_right
from datetime import date, timedelta
from decimal import Decimal
from statistics import median
from typing import Any, Callable, Mapping, NamedTuple
from urllib.parse import quote, urlencode, urlparse

from app.config import SPAN_52W_DAYS
from app.disclosure_kinds import OTHER
from app.filing_category import CATEGORIES
from app.point_in_time import parse_as_of

DAY_TIMEOUT = 60
APP_TIMEOUT = 20
DEFAULT_DAY_LIMIT = 150
MAX_DAY_LIMIT = 1000
MAX_BAR_DAYS = 250
DAILY_BAR_DAYS = 60
BARS = ("day", "week")
PER_YEARS = (1, 3, 5)
SORTS = ("time", "pts_up", "pts_down", "pts_abs")
QUARTERS = ("1Q", "2Q", "3Q", "4Q")
PERIOD_Q = {"1Q": "1Q", "2Q": "2Q", "3Q": "3Q", "4Q": "4Q", "FY": "4Q", "5Q": "4Q"}
METRICS = (("net_sales", "売上"), ("gross_profit", "粗利"), ("operating_profit", "営利"),
           ("ordinary_profit", "経利"), ("profit", "純利"))
SHORT_REPORT_ROWS = 5
MARGIN_TYPE_NOTES = {"貸借": "貸借（制度信用の買い・空売りとも可）", "信用": "信用（制度信用は買いだけで、空売りは不可）",
                     "その他": "その他（制度信用は使えない）"}


class Restriction(NamedTuple):
    short: str
    long: str


REG_STAGES = {reg: Restriction(f"増担{stage}", f"東証の規制（増担。{stage}）")
              for reg, stage in (("003", "1次"), ("004", "2次"), ("005", "3次"), ("006", "4次"))}
REG_NAMES = {**REG_STAGES, "101": Restriction("規制解除", "東証の規制解除"), "102": Restriction("監理", "監理銘柄")}
UNSTAGED = Restriction("増担", "東証の規制（増担）")
ALERT_FLAGS = {"restricted_by_jsf": Restriction("売り禁", "日証金の貸株申込制限（売り禁。新規の制度信用の空売り不可）"),
               "precaution_by_jsf": Restriction("注意喚起", "日証金の貸株注意喚起"),
               "daily_publication": Restriction("日々公表", "東証の日々公表"),
               "monitoring": Restriction("特別注意", "特別注意銘柄"),
               "unclear_or_sec_on_alert": Restriction("不明確情報", "不明確情報などの注意喚起")}
DETAIL_METRICS = (*METRICS, ("eps", "EPS"))
QUARTER_METRICS = (*DETAIL_METRICS[:2], ("sga", "販管費"), *DETAIL_METRICS[2:])
DAY_PROGRESS = (("net_sales", "売上進捗%", "売上前年同期進捗%"), ("operating_profit", "営利進捗%", "前年同期進捗%"),
                ("ordinary_profit", "経利進捗%", "経利前年同期進捗%"), ("profit", "純利進捗%", "純利前年同期進捗%"))
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DISCLOSURE_RE = re.compile(r"^[0-9A-Za-z]{1,32}$")
PATH_RE = re.compile(r"^/api/[A-Za-z0-9_\-/]+$")
APP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
FS_STATEMENTS = ("BS", "PL", "CF")
FS_DEFAULT_PERIODS = 8
FS_MAX_PERIODS = 20
FS_REST = "残り（区分の合計から同じ区分の上の行を引いた値）"
FS_REST_PL = "差（下の段階の利益 − 上の段階の利益。非支配株主に帰属する行は 当期純利益 − 親会社株主に帰属）"

GetJson = Callable[[str, dict[str, Any] | None, int], Any]


def timeout_text(seconds: float) -> str:
    return f"サーバーが {seconds} 秒以内に返さなかった。書き込みのときは、送り直す前に保存されたかを確かめる"


def unreachable_text(reason: object) -> str:
    return f"サーバーにつながらない（{reason}）。少し待ってからもう一度呼ぶ"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def app_get(base: str, path: str, params: dict[str, Any] | None, timeout: int) -> tuple[int, str]:
    return app_request(base, "GET", path, params, timeout)


def app_request(
    base: str, method: str, path: str, params: dict[str, Any] | None, timeout: int, body: Any = None,
) -> tuple[int, str]:
    if method not in APP_METHODS:
        raise ValueError("invalid app HTTP method")
    if not PATH_RE.fullmatch(path) or ".." in path:
        raise ValueError("invalid app API path")
    url = base + path
    if params:
        url += "?" + urlencode({k: v for k, v in params.items() if v is not None})
    if urlparse(url).path != path:
        raise ValueError("invalid app API path")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read() if exc.fp is not None else b""
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError) or "timed out" in str(exc.reason).lower():
            raise ValueError(timeout_text(timeout)) from None
        raise ValueError(unreachable_text(exc.reason)) from None
    except TimeoutError:
        raise ValueError(timeout_text(timeout)) from None
    except OSError as exc:
        raise ValueError(unreachable_text(exc)) from None
    return status, raw.decode("utf-8", errors="replace") if raw else ""


def make_get_json(base_fn: Callable[[], str]) -> GetJson:
    def get_json(path: str, params: dict[str, Any] | None, timeout: int) -> Any:
        status, text = app_get(base_fn(), path, params, timeout)
        if status >= 400:
            raise ValueError(f"HTTP {status}\n{text[:500]}")
        return json.loads(text)

    return get_json


def as_of_param(args: dict[str, Any]) -> dict[str, str]:
    raw = str(args.get("as_of") or "").strip()
    return {"as_of": raw} if raw else {}


def parse_date(raw: Any, label: str = "date", default: date | None = None) -> date:
    if raw is None or raw == "":
        if default is None:
            raise ValueError(f"{label} is required (YYYY-MM-DD)")
        return default
    s = str(raw).strip()
    if not DATE_RE.fullmatch(s):
        raise ValueError(f"{label} must be YYYY-MM-DD")
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise ValueError(f"{label} must be a valid date") from None


def _clamp(raw: Any, default: int, lo: int, hi: int, label: str) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool):
        raise ValueError(f"{label} must be an integer {lo}-{hi}")
    try:
        n = int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be an integer {lo}-{hi}") from None
    if n < lo:
        raise ValueError(f"{label} must be an integer {lo}-{hi}")
    return min(n, hi)


def _str_list(raw: Any, label: str) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [p for p in raw.split(",")]
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise ValueError(f"{label} must be an array of strings")
    return [x.strip() for x in raw if x.strip()]


def code4(code5: str) -> str:
    return code5[:4] if len(code5) == 5 and code5.endswith("0") else code5


def _mn(v: Any) -> str:
    if v is None:
        return ""
    return f"{v / 1e6:,.0f}"


def _pct(v: Any) -> str:
    return "" if v is None else f"{v:+.1f}"


def _num(v: Any, digits: int = 1) -> str:
    return "" if v is None else f"{v:.{digits}f}"


def _cell(s: Any) -> str:
    return "" if s is None else str(s).replace("\t", " ").replace("\n", " ")


def _tsv(rows: list[list[Any]]) -> str:
    return "\n".join("\t".join(_cell(c) for c in r) for r in rows)


def _growth(g: Any, key: str) -> Any:
    if not isinstance(g, dict):
        return None
    v = g.get(key)
    return v.get("pct") if isinstance(v, dict) else None


def _fye(iso: str | None) -> str:
    if not iso:
        return ""
    y, m, _ = iso.split("-")
    return f"{y[2:]}.{int(m)}"


def next_year_eps(conn: sqlite3.Connection, disclosure_nos: list[str]) -> dict[str, float]:
    from app.market.forecast_range import NEXT_KEYS, raw_with_ranges

    out: dict[str, float] = {}
    for i in range(0, len(disclosure_nos), 500):
        chunk = disclosure_nos[i:i + 500]
        marks = ",".join("?" * len(chunk))
        for no, raw_json, ranges in conn.execute(
            f"SELECT disclosure_no, raw_json, forecast_ranges FROM statements WHERE disclosure_no IN ({marks})",
            tuple(chunk),
        ):
            raw = raw_with_ranges(raw_json, json.loads(ranges) if ranges else None)
            try:
                out[no] = float(raw.get(NEXT_KEYS["eps"]))
            except (TypeError, ValueError):
                continue
    return out


def market_rows(conn: sqlite3.Connection, codes: list[str], day: date) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {c: {} for c in codes}
    if not codes:
        return out
    iso = day.isoformat()
    for i in range(0, len(codes), 500):
        chunk = codes[i:i + 500]
        marks = ",".join("?" * len(chunk))
        for r in conn.execute(
            f"SELECT d.code, d.date, d.close, d.market_cap FROM daily_prices d "
            f"WHERE d.code IN ({marks}) AND d.date = (SELECT MAX(date) FROM daily_prices "
            f"WHERE code = d.code AND date <= ? AND close IS NOT NULL)",
            (*chunk, iso),
        ):
            out[r[0]].update(close_date=r[1], close=r[2], market_cap=r[3])
        for r in conn.execute(
            f"SELECT code, return_1d, alpha_1d, return_5d, alpha_5d FROM earnings_events "
            f"WHERE code IN ({marks}) AND disclosed_date = ?",
            (*chunk, iso),
        ):
            out[r[0]].update(r1d=r[1], a1d=r[2], r5d=r[3], a5d=r[4])
    return out


def _quarter(period: str | None) -> str:
    return PERIOD_Q.get(period or "", period or "")


def _pts_chg(row: dict[str, Any]) -> float | None:
    p = row.get("pts")
    return p.get("chg_pct") if isinstance(p, dict) else None


def _per(close: Any, eps: Any) -> float | None:
    if close is None or not eps or eps <= 0:
        return None
    return close / eps


def _fc_eps(r: dict[str, Any], nx_eps: dict[str, float]) -> Any:
    if _quarter(r.get("period")) == "4Q":
        return nx_eps.get(r.get("disclosure_no") or "")
    fc = r.get("forecast_fy")
    return fc.get("eps") if isinstance(fc, dict) else None


def _actual_line(r: dict[str, Any], mk: dict[str, Any], eps: Any) -> list[Any]:
    rev = r.get("forecast_revision")
    rev_s = ""
    if isinstance(rev, dict) and rev.get("direction"):
        rev_s = ("上方" if rev["direction"] == "up" else "下方") + (_pct(rev.get("pct")) if rev.get("pct") is not None else "")
    cum, single = r.get("cumulative") or {}, r.get("single") or {}
    yoy, qoq = r.get("yoy") or {}, r.get("qoq") or {}
    prog = r.get("progress") or {}
    cur, prev = prog.get("cur") or {}, prog.get("prev") or {}
    mc = mk.get("market_cap")
    line = [
        code4(r["code"]), r.get("name"), r.get("sector33"), (r.get("disclosed_time") or "")[:5],
        _fye(r.get("fiscal_year_end")), _quarter(r.get("period")),
        rev_s, "訂正" if r.get("restated") else "",
        _pct(_pts_chg(r)), _num(mk.get("close"), 0), "" if mc is None else f"{mc / 100:,.0f}",
        _num(_per(mk.get("close"), eps)),
    ]
    for key, _ in METRICS:
        line += [_mn(cum.get(key)), _pct(_growth(yoy, key)), _mn(single.get(key)), _pct(_growth(qoq, key))]
    for key, _, _ in DAY_PROGRESS:
        line += [_num(cur.get(key)), _num(prev.get(key))]
    line += [_pct(mk.get("r1d")), _pct(mk.get("a1d")), r.get("disclosure_no")]
    return line


ACTUAL_HEAD = ["code", "name", "sector", "time", "fye", "Q", "通期営利予想修正", "訂正",
               "PTS%", "終値", "時価総額億", "予想PER"]
for _key, _label in METRICS:
    ACTUAL_HEAD += [f"{_label}累計", f"{_label}YoY%", f"{_label}3か月", f"{_label}QoQ%"]
for _, _cur_head, _prev_head in DAY_PROGRESS:
    ACTUAL_HEAD += [_cur_head, _prev_head]
ACTUAL_HEAD += ["翌日騰落%", "翌日対TOPIX%", "disclosure_no"]
REVISION_METRICS = tuple(m for m in DETAIL_METRICS if m[0] != "gross_profit")
REVISION_SCOPES = {"fy": "通予", "h": "中予"}
REVISION_MARKS = {"up": "上方", "down": "下方", "revised": "修正", "withdrawn": "取下"}
TURNS = {"turn_profit": "黒転", "turn_loss": "赤転", "loss": "赤継"}
REVISION_HEAD = ["code", "name", "sector", "time", "fye", "種類", "印", "PTS%", "終値", "時価総額億", "予想PER"]
for _key, _label in REVISION_METRICS:
    REVISION_HEAD += [f"{_label}新予想", f"{_label}前回予想比%"]
for _key, _label in METRICS:
    if _key != "gross_profit":
        REVISION_HEAD += [f"{_label}進捗%新", f"{_label}進捗%旧"]
REVISION_HEAD += ["翌日騰落%", "翌日対TOPIX%", "disclosure_no"]


def _revision_line(r: dict[str, Any], mk: dict[str, Any]) -> list[Any]:
    growth, prog, mc = r.get("growth") or {}, r.get("progress") or {}, mk.get("market_cap")
    cur, prev = prog.get("cur") or {}, prog.get("prev") or {}
    eps = (r.get("values") or {}).get("eps") if r["scope"] == "fy" else None
    line = [
        code4(r["code"]), r.get("name"), r.get("sector33"), (r.get("disclosed_time") or "")[:5],
        _fye(r.get("fiscal_year_end")), REVISION_SCOPES[r["scope"]], REVISION_MARKS[r["mark"]] + _pct(r.get("op_pct")),
        _pct(_pts_chg(r)), _num(mk.get("close"), 0), "" if mc is None else f"{mc / 100:,.0f}",
        _num(_per(mk.get("close"), eps)),
    ]
    for key, _ in REVISION_METRICS:
        turn = TURNS.get((growth.get(key) or {}).get("state"))
        line += [_value_cell(r, key, (lambda x: _num(x, 2)) if key == "eps" else _mn), turn or _pct(_growth(growth, key))]
    for key, _ in METRICS:
        if key != "gross_profit":
            line += [_num(cur.get(key)), _num(prev.get(key))]
    return line + [_pct(mk.get("r1d")), _pct(mk.get("a1d")), r.get("disclosure_no")]


SCHED_HEAD = ["code", "name", "sector", "予定の期", "PTS%", "終値", "時価総額億", "直近実績", "直近営利YoY%", "直近営利QoQ%"]


def _sort_rows(rows: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
    if sort == "time":
        return rows
    def key(r: dict[str, Any]) -> tuple[int, float]:
        v = _pts_chg(r)
        if v is None:
            return (1, 0.0)
        return (0, -v if sort == "pts_up" else v if sort == "pts_down" else -abs(v))
    return sorted(rows, key=key)


def tool_earnings_day(args: dict[str, Any], get_json: GetJson, open_db: Callable[[], sqlite3.Connection]) -> str:
    day = parse_date(args.get("date"), default=date.today())
    today = parse_date(args.get("today"), "today", default=date.today())
    sort = str(args.get("sort") or "time")
    if sort not in SORTS:
        raise ValueError(f"sort must be one of {', '.join(SORTS)}")
    sectors = set(_str_list(args.get("sectors"), "sectors"))
    quarters = set(_str_list(args.get("quarters"), "quarters"))
    if quarters - set(QUARTERS):
        raise ValueError("quarters must be from 1Q, 2Q, 3Q, 4Q (FY and 5Q count as 4Q)")
    codes_only = {c.upper() for c in _str_list(args.get("codes"), "codes")}
    offset = _clamp(args.get("offset"), 0, 0, 100000, "offset")
    limit = _clamp(args.get("limit"), DEFAULT_DAY_LIMIT, 1, MAX_DAY_LIMIT, "limit")

    payload = get_json("/api/earnings", {"date": day.isoformat(), "today": today.isoformat()}, DAY_TIMEOUT)
    actuals = payload.get("actuals") or []
    revisions = payload.get("revisions") or []
    scheduled = payload.get("scheduled") or []

    def in_quarters(qs: list[str]) -> bool:
        return not quarters or any(_quarter(q) in quarters for q in qs)

    def keep(r: dict[str, Any]) -> bool:
        if sectors and (r.get("sector33") or "未分類") not in sectors:
            return False
        if codes_only and code4(r["code"]) not in codes_only and r["code"] not in codes_only:
            return False
        return True

    acts = _sort_rows([r for r in actuals if keep(r) and in_quarters([r.get("period")])], sort)
    revs = _sort_rows([r for r in revisions if keep(r)], sort)
    scheds = _sort_rows([r for r in scheduled if keep(r) and in_quarters([p.get("fq") for p in r.get("periods") or []])], sort)
    first_s = len(acts) + len(revs)
    page_a = acts[offset:offset + limit]
    page_r = revs[max(0, offset - len(acts)):max(0, offset + limit - len(acts))]
    page_s = scheds[max(0, offset - first_s):max(0, offset + limit - first_s)]

    conn = open_db()
    try:
        mk = market_rows(conn, sorted({r["code"] for r in page_a + page_r + page_s}), day)
        nx_eps = next_year_eps(conn, [r["disclosure_no"] for r in page_a
                                      if _quarter(r.get("period")) == "4Q" and r.get("disclosure_no")])
    finally:
        conn.close()

    every = actuals + revisions + scheduled
    with_pts = sum(1 for r in every if _pts_chg(r) is not None)
    as_of = next((r["pts"].get("as_of") for r in every if isinstance(r.get("pts"), dict)), None)
    shown = len(page_a) + len(page_r) + len(page_s)
    total = first_s + len(scheds)
    lines = [
        (f"date={day.isoformat()} kind={payload.get('kind')} 開示={len(actuals)}件 未発表={len(scheduled)}社 "
        f"PTSあり={with_pts}（株探 PTS ランキング各75位以内だけ。PTS% が空は載らなかった銘柄） PTS時刻={as_of or '-'} 修正={len(revisions)}件"),
        f"絞り込み後 {total} 行（開示 {len(acts)} / 修正 {len(revs)} / 未発表 {len(scheds)}）。この応答は {offset + 1}〜{offset + shown} 行目。sort={sort}",
        ("金額は百万円。YoY は累計の前年同期比、QoQ は 3か月（Q単独）の前四半期比。進捗% は 1Q〜3Q の累計 ÷ 通期予想（前年同期は前期実績が分母）。項目名の無い 前年同期進捗% は営利。"
        "予想PER は終値 ÷ 通期予想EPS（本決算と 5Q は来期予想）。終値・時価総額はその日以前の直近。翌日騰落は決算後に買えた値から（場中は翌営業日始値）。"),
    ]
    if page_r:
        lines.append(
            "修正の表は短信と別の日に単独で出た業績予想の修正。通予=通期予想、中予=中間予想。印の % は営利の前回予想比（赤字は絶対値が分母）。"
            "進捗% は直近の 1Q〜3Q 短信の累計 ÷ 通期予想で、新は修正後、旧は修正前の予想が分母。「下限〜上限」はレンジの予想で、% は中央値で計算。")
    if offset + shown < total:
        lines.append(f"続きは offset={offset + shown}")
    if page_a:
        lines += ["", "## 開示", _tsv([ACTUAL_HEAD] + [_actual_line(r, mk.get(r["code"], {}), _fc_eps(r, nx_eps)) for r in page_a])]
    if page_r:
        lines += ["", "## 修正", _tsv([REVISION_HEAD] + [_revision_line(r, mk.get(r["code"], {})) for r in page_r])]
    if page_s:
        body = [SCHED_HEAD]
        for r in page_s:
            m = mk.get(r["code"], {})
            lt = r.get("latest") or {}
            mc = m.get("market_cap")
            body.append([
                code4(r["code"]), r.get("name"), r.get("sector33"),
                " ".join(f"{str(p.get('label') or '').removeprefix('FY')}{p.get('fq') or ''}" for p in r.get("periods") or []),
                _pct(_pts_chg(r)), _num(m.get("close"), 0), "" if mc is None else f"{mc / 100:,.0f}",
                f"{_fye(lt.get('fiscal_year_end'))} {_quarter(lt.get('period'))}".strip() if lt else "",
                _pct(_growth(lt.get("yoy"), "operating_profit")), _pct(_growth(lt.get("qoq"), "operating_profit")),
            ])
        lines += ["", "## 未発表", _tsv(body)]
    if not shown:
        lines += ["", "行がありません。" if total == 0 else "この offset より後に行はありません。"]
    return "\n".join(lines)


def _value_cell(r: dict[str, Any], key: str, fmt: Callable[[Any], str]) -> str:
    bounds = (r.get("bounds") or {}).get(key)
    if bounds:
        return f"{fmt(bounds[0])}〜{fmt(bounds[1])}"
    return fmt((r.get("values") or {}).get(key))


def _detail_rows(rows: list[dict[str, Any]], metrics: tuple[tuple[str, str], ...], progress: bool = False) -> str:
    cols: list[tuple[list[str], list[list[str]]]] = []
    for key, label in metrics:
        fmt = (lambda x: _num(x, 2)) if key == "eps" else _mn
        if progress:
            head, cells = [f"{label}進捗%"], [[_num((r.get("progress") or {}).get(key))] for r in rows]
        else:
            head = [label, f"{label}増減%"]
            cells = [[_value_cell(r, key, fmt), _pct(_growth(r.get("growth"), key))] for r in rows]
        if any(any(c) for c in cells):
            cols.append((head, cells))
    if metrics == QUARTER_METRICS and not progress:
        ratios = []
        for row in rows:
            values = row.get("values") or {}
            sales, gross = values.get("net_sales"), values.get("gross_profit")
            ratios.append([_num(100 * (1 - gross / sales)) if sales and gross is not None else ""])
        if any(cell[0] for cell in ratios):
            cols.append((["原価率%"], ratios))
    out = [["期", "Q", "種類", "発表日", *(h for head, _ in cols for h in head)]]
    for i, r in enumerate(rows):
        out.append([r.get("range"), r.get("period") or "", r.get("kind"), r.get("disclosed_date"),
                    *(c for _, cells in cols for c in cells[i])])
    return _tsv(out)


QUARTER_NO = {"1Q": 1, "2Q": 2, "3Q": 3, "4Q": 4, "FY": 4}
CONSOLIDATION = {True: "consolidated", False: "non_consolidated"}
SEGMENT_TITLE = ("## 事業別の3か月（百万円。売上は外部売上。事業名は開示のまま。2027-2Q は 2027 年に終わる期の 2Q。"
                 "空欄は開示が無いか、3か月に分けられない期）")


def _quarter_id(r: dict[str, Any]) -> str:
    return f"{r['fiscal_year_end'][:4]}-{QUARTER_NO[r['period']]}Q"


def _model_actuals(d: dict[str, Any], args: dict[str, Any], get_json: GetJson, code5: str) -> dict[str, Any] | None:
    quarterly = d.get("quarterly") or []
    if not quarterly:
        return {}
    cut = as_of_param(args)
    if args.get("disclosure_no") not in (None, ""):
        cut = {"as_of": f"{d['disclosed_date']}T{(d.get('disclosed_time') or '23:59:59')[:8]}"}
    params = {"consolidation": CONSOLIDATION[quarterly[-1].get("consolidated") is not False], **cut}
    try:
        found = get_json(f"/api/stock/{quote(code5, safe='')}/model/context", params, APP_TIMEOUT)
    except ValueError:
        return None
    return found.get("actuals") or {}


def _with_sga(rows: list[dict[str, Any]], quarters: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        qid = _quarter_id(r)
        now = (quarters.get(qid) or {}).get("sga")
        before = (quarters.get(f"{int(qid[:4]) - 1}{qid[4:]}") or {}).get("sga")
        growth = {"pct": round((now / before - 1) * 100, 1)} if now is not None and before and before > 0 else None
        out.append({**r, "values": {**r["values"], "sga": None if now is None else now * 1e6},
                    "growth": {**(r.get("growth") or {}), "sga": growth}})
    return out


def _segment_rows(periods: dict[str, Any], shown: list[str]) -> list[list[Any]]:
    wanted = {q: periods[q]["items"] for q in shown if q in periods}
    names = list(dict.fromkeys(name for q in reversed(wanted) for name in wanted[q]))
    cols = [(name, key, label) for name in names for key, label in (("salesQ", "売上"), ("profitQ", "利益"))
            if any((items.get(name) or {}).get(key) is not None for items in wanted.values())]
    if len(names) < 2 or not cols:
        return []
    return [["四半期", *(f"{name} {label}" for name, _, label in cols)],
            *([q, *(_mn_cell((items.get(name) or {}).get(key)) for name, key, _ in cols)] for q, items in wanted.items())]


def _mn_cell(value: float | None) -> str:
    return "" if value is None else f"{value:,.0f}"


PLAN_KINDS = {"initial": "期初の計画", "latest": "発表直前の計画"}


def _half_plan(rows: list[dict[str, Any]], metrics: tuple[tuple[str, str], ...]) -> str:
    shown = [(key, label) for key, label in metrics if any((r.get("values") or {}).get(key) is not None for r in rows)]
    out = [["計画", "発表日", *(h for _, label in shown for h in (label, f"{label}達成%"))]]
    for r in rows:
        out.append([PLAN_KINDS[r["kind"]], r["disclosed_date"],
                    *(x for key, _ in shown for x in (
                        _value_cell(r, key, (lambda v: _num(v, 2)) if key == "eps" else _mn), _num(r["achieved"].get(key))))])
    return _tsv(out)


ACTUAL_KINDS = frozenset({"actual", "actual_current"})
MAX_DETAIL_YEARS = 5
DEFAULT_DETAIL_YEARS = 2


def _latest_years(rows: list[dict[str, Any]], years: int, kinds: frozenset[str] | None = None) -> list[dict[str, Any]]:
    def scoped(r: dict[str, Any]) -> bool:
        return kinds is None or r.get("kind") in kinds
    keep = set(list(dict.fromkeys(r.get("range") for r in rows if scoped(r)))[-years:])
    return [r for r in rows if not scoped(r) or r.get("range") in keep]


HALF_FORECAST_NOTE = {
    "fy_only": "中間予想は会社が出していない（通期予想だけ）",
    "none": "中間予想は会社が出していない（通期予想も無い）",
    "unknown": "中間予想は元データに項目が無く、出しているかは不明",
}


def tool_earnings_detail(args: dict[str, Any], get_json: GetJson, code5: str) -> str:
    params: dict[str, Any] = {}
    no = args.get("disclosure_no")
    if no not in (None, ""):
        if not DISCLOSURE_RE.fullmatch(str(no)):
            raise ValueError("disclosure_no must be alphanumeric")
        params["disclosure_no"] = str(no)
    params.update(as_of_param(args))
    years = _clamp(args.get("years"), DEFAULT_DETAIL_YEARS, 1, MAX_DETAIL_YEARS, "years")
    d = get_json(f"/api/earnings/detail/{quote(code5, safe='')}", params or None, APP_TIMEOUT)
    notes = d.get("notes") or {}
    note = []
    if notes.get("no_ordinary"):
        note.append("経常利益なし（IFRS / 米国基準）")
    if notes.get("single_unavailable"):
        note.append("3か月は算出不能（決算期変更など）")
    if any(r.get("bounds") for r in d.get("cumulative") or []):
        note.append("「下限〜上限」はレンジで出た会社予想。増減%と進捗率は中央値で計算")
    half = HALF_FORECAST_NOTE.get(notes.get("half_forecast") or "")
    if half:
        whose = "" if "_" in str(d.get("label") or "_") else "来期の"
        note.append(whose + half)
    prog_metrics = tuple(m for m in DETAIL_METRICS if m[0] != "gross_profit")
    parts = [
        (f"{code4(d.get('code') or code5)} {d.get('name')} {d.get('label')} 発表 {d.get('disclosed_date')} "
        f"{(d.get('disclosed_time') or '')[:5]} disclosure_no={d.get('disclosure_no')} 予想の出所={d.get('revision_source')}"),
        ("百万円、EPS は円。増減%: 累計・3か月は前年同期比、修正履歴は前行比。"
        "種類: actual=過去同Q, actual_current=今回, forecast_h=中間予想, forecast_fy=通期予想, actual_fy_prev=前期通期, "
        "single=Q単独, forecast_initial=期初予想, forecast=期初不明の初回予想, forecast_revised=修正, "
        "forecast_withdrawn=取下げ（空欄）, actual_fy=通期実績"),
    ]
    if note:
        parts.append("注: " + " / ".join(note))
    parts += ["", "## 累計", _detail_rows(_latest_years(d.get("cumulative") or [], years, ACTUAL_KINDS), DETAIL_METRICS)]
    if d.get("half_plan"):
        parts += ["", "## 中間期の会社計画（達成% = 今回の累計の実績 ÷ 計画。100 未満は未達）", _half_plan(d["half_plan"], prog_metrics)]
    actuals = _model_actuals(d, args, get_json, code5)
    quarterly = (d.get("quarterly") or [])[-years * 4:]
    reported = (actuals or {}).get("quarters") or [_quarter_id(r) for r in quarterly]
    if reported:
        from app.fin_model.forecast import next_quarter

        parts.insert(1, "次Q: " + next_quarter(max(reported)))
    parts += ["", "## 3か月", _detail_rows(_with_sga(quarterly, (actuals or {}).get("quarters") or {}), QUARTER_METRICS)]
    segments = _segment_rows((actuals or {}).get("segments") or {}, [_quarter_id(r) for r in quarterly])
    if segments:
        parts += ["", SEGMENT_TITLE, _tsv(segments)]
    elif actuals is None:
        parts += ["", "## 事業別の3か月", "読めませんでした。segments で読む。"]
    if d.get("progress"):
        parts += ["", "## 進捗率（分母: 過去は通期実績、actual_current は当期の通期予想）",
                  _detail_rows(_latest_years(d.get("progress") or [], years), prog_metrics, progress=True)]
    parts += ["", "## 通期予想の修正履歴", _detail_rows(_latest_years(d.get("revisions") or [], years), prog_metrics)]
    return "\n".join(parts)


CorpusSections = Callable[[str], Mapping[str, tuple[str, ...]] | None]
NO_LEN = 14
DOCS_YEARS = 1
DECK_CATEGORY = "briefing"
OTHER_CATEGORY = OTHER[0]
FILINGS_ALL = 10000


def _corpus_id(x: dict[str, Any], ids: Mapping[str, tuple[str, ...]] | None, tails: dict[str, str]) -> str:
    own = x.get("doc_id") if x.get("source") == "edinet" else x.get("doc_id") or x.get("disclosure_no")
    if ids is None or not own:
        return own or ""
    if own in ids:
        return own
    return tails.get(x.get("disclosure_no") or "", "")


def _original(x: dict[str, Any]) -> str:
    docs = x.get("documents") or []
    if docs and docs[0].get("part") == "pdf":
        return f"PDF {docs[0].get('pages') or ''}ページ"
    link = x.get("link") or ""
    if x.get("source") == "edinet":
        return ""
    return "月次の表（monthly_get）" if link.startswith("#monthly/") else link


def _docs_since(args: dict[str, Any]) -> date:
    today = date.today()
    as_of = as_of_param(args).get("as_of")
    until = min(parse_as_of(as_of).date(), today) if as_of else today
    return parse_date(args.get("since"), "since", default=_years_back(until, DOCS_YEARS))


def _split_since(rows: list[dict[str, Any]], key: str, since: date) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    first = since.isoformat()
    return [x for x in rows if x[key] >= first], [x for x in rows if x[key] < first]


def _docs_range(since: date, categories: list[str], old_filings: list[dict[str, Any]], old_decks: list[dict[str, Any]]) -> str:
    head = f"{since} 以降の書類" + (f"（種類は {'・'.join(categories)} だけ）" if categories else "")
    if not old_filings and not old_decks:
        return f"{head}。これより前の書類は無い。"
    first = min([x["submitted_at"][:10] for x in old_filings] + [x["pubdate"][:10] for x in old_decks])
    return (f"{head}。これより前に開示 {len(old_filings)} 件・説明資料 {len(old_decks)} 件がある（一番古いのは {first}）。"
            "since に古い日付を渡すと出る。")


def _others_line(shown: int, older: int) -> str:
    before = f"（これより前に {older} 件）" if older else ""
    return (f"その他（自己株式の取得状況・人事・株主総会・製品の発表など）は {shown} 件{before}で、下の表に出していない。"
            f"categories に {OTHER_CATEGORY} を渡すと出る。")


def tool_earnings_docs(args: dict[str, Any], get_json: GetJson, code5: str,
                       corpus_sections: CorpusSections | None = None) -> str:
    categories = _str_list(args.get("categories"), "categories")
    if set(categories) - set(CATEGORIES):
        raise ValueError(f"categories must be from {', '.join(CATEGORIES)}")
    c = quote(code5, safe="")
    f = get_json(f"/api/stock/{c}/filings", {"limit": FILINGS_ALL, **as_of_param(args)}, APP_TIMEOUT)
    k = get_json(f"/api/stock/{c}/decks", as_of_param(args), APP_TIMEOUT)
    sections = corpus_sections(code5) if corpus_sections else None
    tails = {i[-NO_LEN:]: i for i in sorted(sections or ()) if i.isdigit() and len(i) >= NO_LEN}
    since = _docs_since(args)
    all_decks = k.get("decks") or []
    deck_nos = {str(x.get("document_id") or "")[-NO_LEN:] for x in all_decks}
    wanted = categories or [c for c in CATEGORIES if c != OTHER_CATEGORY]
    listed = [x for x in f.get("filings") or [] if x.get("disclosure_no") not in deck_nos]
    filings, old_filings = _split_since([x for x in listed if x["category"] in wanted], "submitted_at", since)
    others, old_others = _split_since([x for x in listed if x["category"] == OTHER_CATEGORY], "submitted_at", since)
    deck_rows, old_decks = _split_since(all_decks if DECK_CATEGORY in wanted else [], "pubdate", since)
    rows = [["日時", "種類", "訂正", "題名", "番号", "doc_id", "章", "原文"]]
    for x in filings:
        doc_id = _corpus_id(x, sections, tails)
        rows.append([x.get("submitted_at"), x.get("label"), "訂正" if x.get("is_amendment") else "", x.get("title"),
                     x.get("disclosure_no") or (x.get("doc_id") if x.get("source") == "edinet" else ""),
                     doc_id, " ".join((sections or {}).get(doc_id, ())), _original(x)])
    decks = [["公開日", "題名", "document_id", "索引", "ページ数", "文字"]]
    for x in deck_rows:
        decks.append([x.get("pubdate"), x.get("title"), x.get("document_id"),
                      "済" if x.get("indexed") else "未", x.get("pages") or "", _deck_text_label(x)])
    out = [f"{code4(code5)} {f.get('name')} {f.get('sector33') or ''} {f.get('market') or ''}",
           _docs_range(since, categories, old_filings, old_decks),
           *([_others_line(len(others), len(old_others))] if not categories and (others or old_others) else []),
           "番号は TDnet の 14 桁の開示番号か EDINET の docID。説明会の書き起こしの日時は、開催日ではなく記事の公開日時。",
           ("本文は corpus_read に doc_id を渡す（doc_id が空の書類は読めない）。短信は、章の列の名前を 1 つ section に渡す。"
            "数字は earnings_detail。" if sections is not None else
            "本文は corpus_read に doc_id を渡す（読めない書類も混ざっている）。数字は earnings_detail。"),
           f"決算説明資料は、{DECK_HOW_TO_READ}。"]
    out += ["", "## 開示", _tsv(rows) if len(rows) > 1 else "なし"]
    out += ["", "## 決算説明資料", _tsv(decks) if len(decks) > 1 else "なし"]
    return "\n".join(out)


DECK_HOW_TO_READ = (
    "索引が済なら読める。目次は briefing_toc に document_id、"
    "ページの本文と画像は briefing_page に document_id と page、語で探すなら briefing_search"
)
DECK_TEXT_LABELS = {
    "mostly_native_text": "あり",
    "text_ok_with_image_charts": "あり（図表は画像）",
    "partial_no_text": "一部のページに無い",
    "all_no_text_scan_or_image": "無い（画像で読む）",
    "all_no_text_outlined": "無い（画像で読む）",
}


def _deck_text_label(head: dict[str, Any]) -> str:
    label = DECK_TEXT_LABELS.get(str(head.get("text_status") or ""), "")
    if label and head.get("no_text_pages"):
        return f"{label}・文字なし {head['no_text_pages']} ページ"
    return label


def _ret(c: list[Any], i: int, back: int) -> float | None:
    j = i - back
    if j < 0 or not c[j] or c[i] is None:
        return None
    return (c[i] / c[j] - 1) * 100


def _daily_bars(ch: dict[str, Any], days: int) -> str:
    t, o, h, lo, c, v = (ch[k] for k in ("t", "o", "h", "l", "c", "v"))
    rows = [[t[i], o[i], h[i], lo[i], c[i], v[i], _pct(_ret(c, i, 1))] for i in range(max(0, len(t) - days), len(t))]
    return _tsv([["日付", "始値", "高値", "安値", "終値", "出来高", "前日比%"], *rows])


def _weekly_bars(ch: dict[str, Any], days: int) -> str:
    t, o, h, lo, c, v = (ch[k] for k in ("t", "o", "h", "l", "c", "v"))
    first = date.fromisoformat(t[max(0, len(t) - days)]).isocalendar()[:2]
    weeks: dict[tuple[int, int], list[int]] = {}
    for i, day in enumerate(t):
        weeks.setdefault(date.fromisoformat(day).isocalendar()[:2], []).append(i)
    rows, before = [], None
    for week, at in weeks.items():
        close = c[at[-1]]
        if week >= first:
            change = _pct((close / before - 1) * 100) if before else ""
            rows.append([t[at[-1]], o[at[0]], max(h[i] for i in at), min(lo[i] for i in at), close,
                         sum(v[i] or 0 for i in at), change])
        before = close
    return _tsv([["週の最終日", "始値", "高値", "安値", "終値", "出来高", "前週比%"], *rows])


def _reaction(ch: dict[str, Any] | None, event: dict[str, Any]) -> str:
    if not ch or not ch.get("t"):
        return ""
    after = event.get("reacts_next_day")
    i = (bisect_right if after else bisect_left)(ch["t"], event["disclosed_date"])
    return _pct(_ret(ch["c"], i, 1)) if 0 < i < len(ch["t"]) else ""


def _realized_per_lines(ch: dict[str, Any]) -> list[str]:
    t, closes = ch["t"], ch["c"]
    raw_fys = sorted(
        (f for f in ch.get("actual_fy") or [] if f.get("disclosed") and f["disclosed"] <= t[-1]),
        key=lambda f: f["end"],
    )
    if not raw_fys:
        return []
    starts = [f["start"] for f in raw_fys]
    cur_per: list[float | None] = []
    next_per: list[float | None] = []
    for d, close in zip(t, closes):
        idx = bisect_right(starts, d) - 1
        cur = next_val = None
        if 0 <= idx < len(raw_fys) and d <= raw_fys[idx]["end"]:
            cur = _per(close, raw_fys[idx].get("eps"))
            if idx + 1 < len(raw_fys):
                gap = (date.fromisoformat(raw_fys[idx + 1]["start"]) - date.fromisoformat(raw_fys[idx]["end"])).days
                if 0 <= gap <= 15:
                    next_val = _per(close, raw_fys[idx + 1].get("eps"))
        cur_per.append(cur)
        next_per.append(next_val)
    rows = []
    for label, series in (("当期実績", cur_per), ("来期実績", next_per)):
        for years in PER_YEARS:
            lo = bisect_left(t, _years_back(date.fromisoformat(t[-1]), years).isoformat())
            pairs = [(d, p) for d, p in zip(t[lo:], series[lo:]) if p is not None]
            if not pairs:
                continue
            vals = [p for _, p in pairs]
            stats = [min(vals), median(vals), max(vals)]
            rows.append([label, f"{years}年", pairs[0][0], pairs[-1][0], f"{len(vals)}/{len(t) - lo}", *(_num(x, 2) for x in stats)])
    if not rows:
        return []
    return [
        "",
        "## 実績EPSで割った過去PER（本決算が確定済みの期だけ。各日の終値 ÷ その期／翌期の確定実績EPS。株式分割は調整後）",
        _tsv([["区分", "過去", "始まり", "終わり", "確定日/株価のある日", "最小", "中央値", "最大"], *rows]),
    ]


def _per_range_lines(ch: dict[str, Any]) -> list[str]:
    t, steps = ch["t"], ch["fund"]
    eps = [None, *steps["eps"]]
    per = [_per(close, eps[bisect_right(steps["t"], d)]) for d, close in zip(t, ch["c"])]
    now = per[-1]
    rows = []
    for years in PER_YEARS:
        lo = bisect_left(t, _years_back(date.fromisoformat(t[-1]), years).isoformat())
        known = [p for p in per[lo:] if p is not None]
        stats = [min(known), median(known), max(known)] if known else [None] * 3
        below = None if now is None else sum(p <= now for p in known) / len(known) * 100
        rows.append([f"{years}年", t[lo], f"{len(known)}/{len(t) - lo}", *(_num(x, 2) for x in stats), _num(below)])
    if not known:
        return []
    return ["", "## 予想PERの過去の水準（各日の終値 ÷ その日の会社予想EPS。引け後の開示は翌営業日から効く。株式分割は調整後）",
            f"今 {now:.2f}（{t[-1]}）" if now is not None else
            f"今（{t[-1]}）の予想PERは無い（会社予想が無いか、予想EPSが 0 以下）。表は予想PERのあった日だけの値",
            _tsv([["過去", "始まり", "予想PERのある日/株価のある日", "最小", "中央値", "最大", "今以下だった日%"], *rows])]


def _shares(v: Any) -> str:
    return "" if v is None else f"{v:,.0f}株"


def _restrictions(alert: Mapping[str, Any]) -> list[Restriction]:
    reg = alert["reg_class"]
    names = [REG_NAMES[reg]] if reg in REG_NAMES else []
    if alert["restricted"] and reg not in REG_STAGES:
        names.append(UNSTAGED)
    return names + [name for flag, name in ALERT_FLAGS.items() if alert[flag]]


def _alert_label(alert: Mapping[str, Any]) -> str:
    return "・".join(r.long for r in _restrictions(alert)) or f"規制区分 {alert['reg_class']}"


def alert_tags(alert: Mapping[str, Any]) -> str:
    return "・".join(r.short for r in _restrictions(alert)) or f"規制区分 {alert['reg_class']}"


def fee_per_close(per_day: float, close: float | None) -> str:
    return f" {Decimal(f'{per_day / close * 100:.2g}'):f}%" if per_day and close else ""


def _lending_line(mg: dict[str, Any], close: float | None) -> str:
    fee, day = mg["lending_fee"], mg["lending_fees_date"]
    if fee is None:
        return f"逆日歩なし（申込日 {day} の一覧に無い）" if day else "逆日歩の記録なし"
    share = fee_per_close(fee["per_day"], close)
    return (f"逆日歩（申込日 {day}） 1 株 1 日あたり {fee['per_day']:g}円{share}{'（% は終値に対する）' if share else ''} / "
            f"最高料率 {fee['max_per_day']:g}円")


def _margin_lines(mg: dict[str, Any], close: float | None) -> list[str]:
    kind, alert, b, reports = mg["margin_type"], mg["alert"], mg["balance"], mg["short_reports"]
    if alert:
        rule = f"規制 {_alert_label(alert)}（申込日 {alert['app_date']}、公表日 {alert['pub_date']}）"
    else:
        rule = "規制なし" if mg["alerts_date"] else "規制の記録なし"
    out = [f"貸借区分 {MARGIN_TYPE_NOTES.get(kind, kind or '記録なし')} / {rule}"]
    if b:
        out.append(f"信用残高（申込日 {b['app_date']}、公表日 {b['pub_date'] or '記録なし'}） "
                   f"買残 {_shares(b['long_vol'])}（制度 {_shares(b['long_std_vol'])}・一般 {_shares(b['long_neg_vol'])}） / "
                   f"売残 {_shares(b['short_vol'])}（制度 {_shares(b['short_std_vol'])}・一般 {_shares(b['short_neg_vol'])}） / "
                   f"信用倍率 {_num(b['ratio'], 2) or '出せない'}{'倍' if b['ratio'] is not None else ''}")
    else:
        out.append("信用残高なし")
    if kind == "貸借":
        out.append(_lending_line(mg, close))
    if not reports:
        return [*out, "空売り報告 0.5% 以上なし（計算日が 1 年以内）"]
    shown = reports[:SHORT_REPORT_ROWS]
    out.append(f"空売り報告 0.5% 以上（計算日が 1 年以内。売り手ごとの最新。{len(reports)} 件中 {len(shown)} 件）")
    rows = [[r["calc_date"], r["disc_date"], " / ".join(dict.fromkeys(r[k] for k in ("seller", "client", "fund") if r[k])),
             _num(r["ratio"] * 100, 2), "" if r["shares"] is None else f"{r['shares']:,.0f}"] for r in shown]
    return [*out, _tsv([["計算日", "公表日", "売り手", "割合%", "株数"], *rows])]


def tool_stock_overview(args: dict[str, Any], get_json: GetJson, code5: str) -> str:
    days = _clamp(args.get("days"), 0, 1, MAX_BAR_DAYS, "days")
    bars = args.get("bars") or ("week" if days > DAILY_BAR_DAYS else "day")
    if bars not in BARS:
        raise ValueError(f"bars must be one of {', '.join(BARS)}")
    c = quote(code5, safe="")
    ov = get_json(f"/api/stock/{c}/overview", None, APP_TIMEOUT)
    m = ov.get("metrics") or {}
    q = ov.get("quote") or {}
    mc = q.get("market_cap")
    out = [
        f"{code4(ov.get('code') or code5)} {ov.get('name')} {ov.get('market') or ''} {ov.get('sector33') or ''}",
        (f"終値 {q.get('close')}（{q.get('date')}、前日比 {_pct((q.get('change_pct') or 0) * 100) if q.get('change_pct') is not None else ''}%） "
        f"時価総額 {'' if mc is None else f'{mc / 100:,.0f}億円'}"),
        (f"予想PER {_num(m.get('per'))} / PBR {_num(m.get('pbr'), 2)} / 予想配当利回り {_num((m.get('dividend_yield') or 0) * 100, 2) if m.get('dividend_yield') is not None else ''}% / "
        f"ROE {_num((m.get('roe') or 0) * 100) if m.get('roe') is not None else ''}% / 自己資本比率 {_num((m.get('equity_ratio') or 0) * 100) if m.get('equity_ratio') is not None else ''}%"),
    ]
    ne = ov.get("next_earnings")
    if ne:
        out.append(f"次の決算予定 {ne.get('date') or '未定'} {ne.get('fq') or ''}".rstrip())
    if ov.get("margin"):
        out += ["", "## 信用・空売り", *_margin_lines(ov["margin"], q.get("close"))]
    try:
        ch = get_json(f"/api/chart/{c}", None, APP_TIMEOUT)
    except ValueError:
        ch = None
    if ch and ch.get("t"):
        t, cl, v = ch["t"], ch["c"], ch.get("v") or []
        i = len(t) - 1
        lo = bisect_left(t, (date.fromisoformat(t[i]) - timedelta(days=SPAN_52W_DAYS)).isoformat())
        hi_v, lo_v = max(ch["h"][lo:]), min(ch["l"][lo:])
        v20, v60 = v[-20:], v[-60:]
        out += ["", f"## 株価（調整後。{t[i]} 時点）",
                (f"騰落% 5日 {_pct(_ret(cl, i, 5))} / 20日 {_pct(_ret(cl, i, 20))} / 60日 {_pct(_ret(cl, i, 60))} / "
                f"120日 {_pct(_ret(cl, i, 120))} / 240日 {_pct(_ret(cl, i, 240))}"),
                f"52週高値 {hi_v}（現値は {_pct((cl[i] / hi_v - 1) * 100)}%） / 52週安値 {lo_v}（{_pct((cl[i] / lo_v - 1) * 100)}%）",
                f"出来高 20日平均 {sum(v20) / len(v20):,.0f} / 60日平均 {sum(v60) / len(v60):,.0f}",
                *_per_range_lines(ch),
                *_realized_per_lines(ch)]
    perf = get_json(f"/api/earnings-performance/{c}", None, APP_TIMEOUT)
    if isinstance(perf, list) and perf:
        rows = [["決算日", "反応日の前日比%", "翌日%", "翌日対TOPIX%", "5日%", "5日対TOPIX%", "20日%", "20日対TOPIX%", "60日%", "60日対TOPIX%"]]
        for p in perf[:12]:
            rows.append([p.get("disclosed_date"), _reaction(ch, p)] + [_pct(p.get(k)) for k in (
                "return_1d", "alpha_1d", "return_5d", "alpha_5d", "return_20d", "alpha_20d", "return_60d", "alpha_60d")])
        out += ["", ("## 過去の決算後の株価（反応日の前日比は、発表のあと最初に取引のあった日の終値 ÷ その前日の終値。"
                     "翌日%〜60日% は前日比ではなく、決算後に買えた値からの騰落。場中は翌営業日始値）"), _tsv(rows)]
    if days:
        head, table = (("## 日足（調整後。古い順）", _daily_bars) if bars == "day" else
                       ("## 週足（調整後。古い順。日足は bars=day）", _weekly_bars))
        out += ["", head, table(ch, days) if ch and ch.get("t") else "日足を読めませんでした。"]
    return "\n".join(out)


def _fs_cell(cell: Any, per_share: bool, full: bool) -> str:
    if not cell or cell.get("value") is None:
        return ""
    value = float(cell["value"])
    if full:
        if per_share:
            return str(value)
        return f"{value / 1000:.3f}".rstrip("0").rstrip(".")
    if per_share:
        return f"{value:,.2f}"
    return f"{value / 1e6:,.0f}"


def _fs_element(row: dict[str, Any], statement: str) -> Any:
    kind = row.get("kind")
    if kind == "rest":
        return FS_REST_PL if statement == "PL" else FS_REST
    if kind == "pick":
        return "+".join(row.get("elements") or []) or "-"
    return row.get("key")


def _fs_lines(d: dict[str, Any], statement: str) -> list[str]:
    full = d.get("summary") == "full"
    cols = d.get("periods") or []
    lines = [_tsv([["科目", "要素", *(c.get("label") for c in cols)]])]
    items = d.get("rows") or []
    sectioned = any(r.get("heads") for r in items)
    at: list[tuple[Any, Any]] | None = None
    for r in items:
        path = [(h.get("key"), h.get("name")) for h in r.get("heads") or []]
        if sectioned and path != at:
            lines.append("# " + (" > ".join(str(name) for _, name in path) or "-"))
            at = path
        per_share = r.get("unit") == "per_share"
        key = r["key"] if full else _fs_element(r, statement)
        lines.append(_tsv([[str(r.get("label") or ""), key, *(_fs_cell(c, per_share, full) for c in r.get("cells") or [])]]))
    standards = [c.get("accounting_standard") for c in cols]
    if len({s for s in standards if s}) > 1:
        lines.append(_tsv([["会計基準", "", *standards]]))
    if full:
        lines.append(_tsv([["主書類ID", "", *(c.get("doc_id") for c in cols)]]))
    lines.append(_tsv([["出どころ", "", *(c.get("source_label") for c in cols)]]))
    return lines


def tool_financial_statements(args: dict[str, Any], get_json: GetJson, code5: str) -> str:
    detail = args.get("detail", "summary")
    if detail not in ("summary", "full"):
        raise ValueError("detail must be summary or full")
    statement = str(args.get("statement") or "BS").strip().upper()
    if statement not in FS_STATEMENTS:
        raise ValueError(f"statement must be one of {', '.join(FS_STATEMENTS)}")
    periods = _clamp(args.get("periods"), FS_DEFAULT_PERIODS, 1, FS_MAX_PERIODS, "periods")
    consolidated = args.get("consolidated", True)
    if not isinstance(consolidated, bool):
        raise ValueError("consolidated must be a boolean")
    d = get_json(f"/api/stock/{quote(code5, safe='')}/financials", {
        "statement": statement, "periods": periods, "consolidated": "true" if consolidated else "false",
        **({"detail": detail} if detail == "full" else {}),
        **as_of_param(args),
    }, APP_TIMEOUT)
    code = d.get("code") or code5
    basis = d.get("basis") or ("連結" if consolidated else "個別")
    empty = d.get("empty")
    if empty:
        hint = "。個別は consolidated=false" if d.get("consolidated") and empty.get("other_basis_available") else ""
        return f"{code}: {statement}（{basis}）の材料がない（{empty.get('message')}）{hint}"
    if detail == "full" and d.get("summary") != "full":
        raise ValueError("今は detail=full を返せない。detail=summary で読む")
    unit = "全科目 単位:千円" if detail == "full" else "単位:百万円"
    head = (
        f"{code} {d.get('name') or ''} {statement} {basis} {unit}（1株当たりは円） "
        f"会計基準:{'/'.join(d.get('accounting_standards') or []) or '-'}"
    ).replace("  ", " ")
    if d.get("cumulative"):
        head += " 期首からの累計"
    lines = _fs_lines(d, statement)
    for t in d.get("earlier") or []:
        cols = t.get("periods") or []
        span = f"{cols[0].get('label')}〜{cols[-1].get('label')}" if cols else ""
        lines.append("")
        lines.append(
            f"## 前の会計基準の期 {span} {t.get('basis') or ''} 会計基準:{'/'.join(t.get('accounting_standards') or []) or '-'}"
        )
        lines.extend(_fs_lines(t, statement))
    return head + "\n" + "\n".join(lines)


SEG_DEFAULT_YEARS = 2
SEG_MAX_YEARS = 5
SEG_PERIODS = 20
SEG_MATCH_DAYS = 20


def _years_back(d: date, k: int) -> date:
    try:
        return d.replace(year=d.year - k)
    except ValueError:
        return d.replace(year=d.year - k, day=28)


def _seg_span(p: dict[str, Any]) -> int:
    return (date.fromisoformat(p["period_end"]) - date.fromisoformat(p["period_start"])).days


def _seg_columns(periods: list[dict[str, Any]], end: date, years: int) -> list[tuple[int, int]]:
    base = max((i for i, p in enumerate(periods) if p["period_end"] == end.isoformat()), key=lambda i: _seg_span(periods[i]))
    cols = [(0, base)]
    for k in range(1, years):
        gaps = {i: _seg_gap(p, _years_back(end, k), _seg_span(periods[base])) for i, p in enumerate(periods)}
        near = [i for i, g in gaps.items() if max(g) <= SEG_MATCH_DAYS]
        if near:
            cols.append((k, min(near, key=gaps.get)))
    return cols


def _seg_gap(p: dict[str, Any], want: date, span: int) -> tuple[int, int]:
    return abs((date.fromisoformat(p["period_end"]) - want).days), abs(_seg_span(p) - span)


def _seg_yoy(cur: float | None, prev: float | None) -> float | None:
    if cur is None or prev is None or cur <= 0 or prev <= 0:
        return None
    return (cur / prev - 1) * 100


def tool_segments(args: dict[str, Any], get_json: GetJson, code5: str) -> str:
    want_end = parse_date(args["period_end"], "period_end") if args.get("period_end") not in (None, "") else None
    years = _clamp(args.get("years"), SEG_DEFAULT_YEARS, 1, SEG_MAX_YEARS, "years")
    d = get_json(f"/api/stock/{quote(code5, safe='')}/segments", {"view": "quarterly", "periods": SEG_PERIODS, **as_of_param(args)}, APP_TIMEOUT)
    periods = d.get("periods") or []
    if not periods:
        return f"{code4(code5)}: セグメントの値が無い（有報・半期報・短信にセグメント注記が無い）"
    ends = sorted({p["period_end"] for p in periods})
    end = want_end or date.fromisoformat(ends[-1])
    if end.isoformat() not in ends:
        return f"{code4(code5)}: period_end={end} のセグメントが無い（ある期末: {', '.join(ends[-8:])}）"
    cols = _seg_columns(periods, end, years)
    yoy = len(cols) > 1 and cols[1][0] == 1
    labels = [periods[i]["label"] for _, i in cols]
    src = [f"{periods[i]['period_start']}〜{periods[i]['period_end']} {periods[i]['source']} {periods[i]['doc_id']} {periods[i]['source_label']}"
           + (f"（{periods[i]['restated_by']} が組み直した前年の値）" if periods[i]["restated_by"] else "") for _, i in cols]
    head = f"{code4(code5)} {d.get('name') or ''} セグメント 百万円{'' if d.get('consolidated') else ' 個別'}".replace("  ", " ")
    out = [head, "列: " + " / ".join(f"{lab}={s}" for lab, s in zip(labels, src))]
    table = [["セグメント", "項目", *labels, *(["増減%"] if yoy else [])]]
    for seg in d.get("segments") or []:
        for item, values in seg["values"].items():
            v = [values[i] for _, i in cols]
            if all(x is None for x in v):
                continue
            line = [seg["label"], d["item_labels"].get(item, item), *("" if x is None else _mn(x) for x in v)]
            if yoy:
                line.append(_pct(seg["yoy"][item][cols[0][1]] if item in seg["yoy"] else _seg_yoy(v[0], v[1])))
            table.append(line)
    out.append(_tsv(table))
    return "\n".join(out)


def _grid(rows: list[list[dict[str, Any]]]) -> list[list[str]]:
    taken: dict[tuple[int, int], str] = {}
    for r, row in enumerate(rows):
        col = 0
        for cell in row:
            while (r, col) in taken:
                col += 1
            for dr in range(cell["rowspan"]):
                for dc in range(cell["colspan"]):
                    taken[(r + dr, col + dc)] = cell["text"] if dr == dc == 0 else ""
            col += cell["colspan"]
    width = max((c for _, c in taken), default=-1) + 1
    return [[taken.get((r, c), "") for c in range(width)] for r in range(len(rows))]


def tool_facilities(args: dict[str, Any], get_json: GetJson, code5: str) -> str:
    d = get_json(f"/api/stock/{quote(code5, safe='')}/facilities", None, APP_TIMEOUT)
    if d["status"] == "no_annual_report":
        return f"{code4(code5)}: 有報（XBRL つき）が無い"
    head = f"{code4(code5)} 有報 {d['doc_id']} 期末 {d['period_end'] or '?'} 提出 {d['submitted_at'] or '?'}"
    if d["status"] == "zip_missing":
        return f"{head}: この有報の本文は読めない"
    out = [head, "表はタブ区切り。結合セルは左上のマスにだけ文字を置く"]
    for s in d["sections"]:
        out.append(f"## {s['title']}")
        if s["blocks"] is None:
            out.append("（この有報からは読み取れない）")
            continue
        for b in s["blocks"]:
            out.append(b["text"] if b["kind"] == "text" else _tsv(_grid(b["rows"])))
    return "\n".join(out)


CUSTOMER_DEFAULT_YEARS = 5
CUSTOMER_MAX_YEARS = 20
CUSTOMER_STATUS = {
    "none": "10% 以上の顧客なし（または記載の省略）",
    "no_table": "主要な顧客の記載が見つからない",
    "failed": "表を読めず",
    "mismatch": "顧客の売上高が書類の売上を超え、単位の誤りとみて出さない",
}


def tool_major_customers(args: dict[str, Any], get_json: GetJson, code5: str) -> str:
    years = _clamp(args.get("years"), CUSTOMER_DEFAULT_YEARS, 1, CUSTOMER_MAX_YEARS, "years")
    d = get_json(f"/api/stock/{quote(code5, safe='')}/customers", {"periods": years}, APP_TIMEOUT)
    periods = d.get("periods") or []
    if not periods:
        return f"{code4(code5)}: 有報の主要な顧客を読んだ年が無い"
    head = f"{code4(code5)} {d.get('name') or ''} 主要な顧客（有報） 百万円・売上比%{'' if d.get('consolidated') else ' 個別'}"
    out = [head.replace("  ", " "), "列: " + " / ".join(f"{p['label']}={p['doc_id']}" for p in periods),
           "顧客名は書類のまま（書き方が変わると別の行になる）"]
    notes: dict[str, list[str]] = {}
    for p in periods:
        if p["status"] != "parsed":
            note = CUSTOMER_STATUS[p["status"]] + (f"（{p['reason']}）" if p.get("reason") else "")
        elif p.get("unit_guessed"):
            note = "表に単位が無く、売上との比で単位を当てた"
        else:
            continue
        notes.setdefault(note, []).append(p["label"])
    out += [f"{'・'.join(labels)}: {note}" for note, labels in notes.items()]
    if d.get("customers"):
        table = [["顧客", "セグメント", *(x for p in periods for x in (p["label"], "%"))]]
        for c in d["customers"]:
            cells = [x for v, s in zip(c["values"], c["share"]) for x in (_mn(v), _num(s))]
            table.append([c["name"], c.get("segment") or "", *cells])
        out.append(_tsv(table))
    return "\n".join(out)
