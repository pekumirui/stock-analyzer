from __future__ import annotations

from datetime import date, datetime, timedelta
from itertools import product

import pandas as pd
import pytest

from app.db import SessionLocal, init_db, upsert
from app.market.analytics import compute_earnings_events
from app.market.intraday import day_path
from app.models import DailyPrice, EarningsEvent, Statement, Topix

D = date.fromisoformat
D0, D1, D2, D3 = D("2026-11-04"), D("2026-11-05"), D("2026-11-06"), D("2026-11-09")
TOPEN = {D0: 1990, D1: 2000, D2: 2020, D3: 2040}
TCLOSE = {D0: 1990, D1: 2010, D2: 2030, D3: 2050}
PREV_CLOSE, LIMIT_UP, DAY_OPEN, DAY_CLOSE = 1000, 1300, 1001, 1050
NEXT = {D2: (1100, 1130, 1090, 1120), D3: (1130, 1150, 1120, 1140)}
D1_BARS = {"normal": (DAY_OPEN, 1100, 990, DAY_CLOSE, "0"), "capped": (DAY_OPEN, 1300, 990, 1300, "1"),
           "stuck": (1300, 1300, 1300, 1300, "1")}

DTIMES = [None, "08:30:00", "09:00:00", "09:01:00", "10:30:00", "11:29:00", "11:30:00", "12:00:00",
          "12:29:00", "12:30:00", "12:31:00", "13:59:00", "14:00:00", "14:30:00", "15:24:00", "15:25:00",
          "15:29:00", "15:30:00"]
LAYOUTS = ["none", "full", "morning"]
STATES = list(D1_BARS)
RATIOS = [1.0, 0.5]
CASES = list(product(DTIMES, LAYOUTS, STATES, RATIOS))


def _hm(t: datetime) -> str:
    return f"{t:%H:%M}"


def _minutes(start: str, end: str) -> list[str]:
    t, stop, out = datetime.strptime(start, "%H:%M"), datetime.strptime(end, "%H:%M"), []
    while t <= stop:
        out.append(_hm(t))
        t += timedelta(minutes=1)
    return out


def _bars(layout: str, state: str) -> list[tuple[str, float, int]]:
    minutes = {"none": [], "full": _minutes("09:05", "11:30") + _minutes("12:30", "15:24"),
               "morning": _minutes("09:05", "10:00")}[layout]
    out = []
    for hm in minutes:
        if hm == "14:31":
            continue
        k = (int(hm[:2]) - 9) * 60 + int(hm[3:])
        price = PREV_CLOSE + k / 10
        if state == "stuck" or (state == "capped" and hm >= "14:00"):
            price = LIMIT_UP
        out.append((hm, price, 0 if hm in ("09:05", "10:31") else 100))
    return out


def _plus_one(hm: str) -> str:
    return _hm(datetime.strptime(hm, "%H:%M") + timedelta(minutes=1))


def _expected(dtime, layout, state, ratio):
    hm = (dtime or "16:00")[:5]
    has_bars = layout != "none"
    next_open = (D2, NEXT[D2][0] * ratio, TOPEN[D2], NEXT[D2][3] * ratio, TCLOSE[D2])
    if hm >= "15:30" or (has_bars and hm >= "15:25"):
        return next_open
    if has_bars and hm <= "09:00":
        if state == "stuck":
            return next_open
        return D1, D1_BARS[state][0] * ratio, TOPEN[D1], D1_BARS[state][3] * ratio, TCLOSE[D1]
    if has_bars:
        target = "12:30" if "11:30" <= hm <= "12:30" else _plus_one(hm)
        bar = next(((b, p) for b, p, v in _bars(layout, state) if v > 0 and b >= target), None)
        if bar and abs(bar[1] - PREV_CLOSE) < 300 * 0.99:
            tbase = TOPEN[D1] if bar[0] < "12:30" else TCLOSE[D1]
            return D1, bar[1] * ratio, tbase, D1_BARS[state][3] * ratio, TCLOSE[D1]
    if state == "normal":
        return D1, DAY_CLOSE * ratio, TCLOSE[D1], NEXT[D2][3] * ratio, TCLOSE[D2]
    return next_open


def _code(i: int) -> str:
    return f"{1000 + i:04d}0"


def _daily(code: str, d: date, o, h, lo, c, ul: str, ratio: float) -> dict:
    return {"code": code, "date": d, "open": o, "high": h, "low": lo, "close": c, "volume": 1,
            "adj_factor": 1.0, "adj_open": o * ratio, "adj_high": h * ratio, "adj_low": lo * ratio,
            "adj_close": c * ratio, "adj_volume": 1, "upper_limit": int(ul), "lower_limit": 0}


@pytest.fixture
def share_root(tmp_path, monkeypatch):
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path))
    return tmp_path


def _seed(db, root) -> None:
    px, stmts, frames = [], [], []
    for i, (dtime, layout, state, ratio) in enumerate(CASES):
        code = _code(i)
        px.append(_daily(code, D0, 1000, 1000, 1000, PREV_CLOSE, "0", ratio))
        px.append(_daily(code, D1, *D1_BARS[state], ratio))
        px += [_daily(code, d, *v, "0", ratio) for d, v in NEXT.items()]
        stmts.append({"disclosure_no": f"{code}-1", "code": code, "disclosed_date": D1,
                      "disclosed_time": dtime})
        bars = _bars(layout, state)
        if bars:
            ts = pd.to_datetime([f"{D1} {hm}" for hm, _, _ in bars]).tz_localize("Asia/Tokyo")
            p = [b[1] for b in bars]
            frames.append(pd.DataFrame({"code": code, "ts": ts, "open": p, "high": p, "low": p, "close": p,
                                        "volume": [b[2] for b in bars]}))
    path = day_path(root / "intraday" / "1m", D1)
    path.parent.mkdir(parents=True)
    pd.concat(frames, ignore_index=True).to_parquet(path, index=False)
    upsert(db, DailyPrice, px)
    upsert(db, Statement, stmts)
    upsert(db, Topix, [{"date": d, "open": TOPEN[d], "high": TCLOSE[d], "low": TOPEN[d], "close": TCLOSE[d]}
                       for d in TOPEN])
    db.commit()


def test_every_release_time_gets_the_first_price_after_the_release(share_root) -> None:
    init_db()
    db = SessionLocal()
    try:
        _seed(db, share_root)
        compute_earnings_events(db)
        bad = []
        for i, case in enumerate(CASES):
            e = db.get(EarningsEvent, (_code(i), D1))
            base_date, base, tbase, close_1d, tclose_1d = _expected(*case)
            r = close_1d / base - 1
            want = (base_date, base, round(r * 100, 2), round((r - (tclose_1d / tbase - 1)) * 100, 2))
            got = (e.base_date, e.base_price, e.return_1d, e.alpha_1d) if e else None
            if got is None or got[0] != want[0] or got[1] != pytest.approx(want[1]) \
                    or got[2] != pytest.approx(want[2], abs=0.011) or got[3] != pytest.approx(want[3], abs=0.011):
                bad.append((case, got, want))
        assert bad == []
    finally:
        db.close()
