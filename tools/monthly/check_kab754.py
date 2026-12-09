from __future__ import annotations

import calendar
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.db import SessionLocal
from app.monthly.publications import assumed_months
from app.point_in_time import readable_on


def month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def main() -> None:
    db = SessionLocal()
    for at in (datetime(2026, 10, 29, 15, 29), datetime(2026, 12, 9, 23, 59, 59)):
        got = assumed_months(db, at)
        print(f"assumed as_of={at} months={len(got)} codes={len({c for c, _, _ in got})}")
    con = db.connection().connection
    fy = defaultdict(set)
    for code, d in con.execute("SELECT DISTINCT code, fiscal_year_end FROM xbrl_filings WHERE fiscal_year_end IS NOT NULL AND period_type = 'FY'"):
        fy[code].add(int(str(d)[5:7]))
    rows = defaultdict(list)
    for code, y, m, on, t in con.execute(
            "SELECT code, year, month, published_on, published_time FROM monthly_publications "
            "WHERE confidence='exact' AND published_on IS NOT NULL"):
        rows[code].append((readable_on(on, t), y, m, date.fromisoformat(str(on)[:10])))
    judged = leaks = 0
    early = Counter()
    for code, items in rows.items():
        items.sort()
        for i, (real, y, m, _) in enumerate(items):
            is_fy = m in fy[code]
            lag = None
            first = None
            for at, y2, m2, on2 in items:
                if (y2, m2) == (y, m) or (m2 in fy[code]) != is_fy:
                    continue
                if at >= real:
                    break
                d = (on2 - month_end(y2, m2)).days
                lag = d if lag is None else max(lag, d)
                shown = max(at, datetime.combine(month_end(y, m) + timedelta(days=lag + 1), time()))
                first = shown if first is None else min(first, shown)
            if first is None:
                continue
            judged += 1
            if first < real:
                leaks += 1
                early[min((real - first).days, 31)] += 1
    print(f"exact_months_judged={judged} leaks={leaks} ({leaks / max(judged, 1):.1%})")
    print("days_early", sorted(early.items()))
    for margin in (0, 3, 7):
        judged = leaks = 0
        early = Counter()
        for code, items in rows.items():
            for real, y, m, on in items:
                is_fy = m in fy[code]
                lags = [(on2 - month_end(y2, m2)).days for _, y2, m2, on2 in items
                        if (y2, m2) != (y, m) and (m2 in fy[code]) == is_fy]
                if not lags:
                    continue
                judged += 1
                shown = datetime.combine(month_end(y, m) + timedelta(days=max(lags) + margin + 1), time())
                if shown < real:
                    leaks += 1
                    early[min((real - shown).days, 31)] += 1
        print(f"all_history margin={margin} judged={judged} leaks={leaks} ({leaks / max(judged, 1):.1%})", sorted(early.items())[:12])


if __name__ == "__main__":
    main()
