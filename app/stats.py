from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from . import jmtba, macro

LIST_WINDOW = timedelta(days=380)
YEAR_AGO_SLACK = timedelta(days=7)
NEWS_LIMIT = 6
NEWS_PERIODS = 2
NEWS_REVISIONS = 3
RECENT_ROWS = 12
REVISION_ROWS = 12
FREQUENCIES = {"Daily": "daily", "Monthly": "monthly", "Quarterly": "quarterly", "Annual": "annual"}


@dataclass(frozen=True)
class Source:
    stages: tuple[str, ...]
    cite: Callable[[macro.Series], str]


SOURCES = {
    "fred": Source((), lambda s: f"FRED {s.id}: {s.title}"),
    "boj": Source((), lambda s: f"日本銀行: {s.title}"),
    "jmtba": Source(tuple(jmtba.STAGES.values()), lambda s: s.title),
}


@dataclass(frozen=True)
class Change:
    value: float
    unit: str
    published: bool


@dataclass(frozen=True)
class Rule:
    unit: Callable[[macro.View], str]
    delta: Callable[[float, float], float | None]
    scaled: bool

    def __call__(self, cur: float, base: float, view: macro.View) -> Change | None:
        d = self.delta(cur, base)
        return None if d is None else Change(round(d * (view.scale if self.scaled else 1), 10), self.unit(view), False)


COMPUTED = {
    "pct": Rule(lambda v: "%", lambda cur, base: (cur / base - 1) * 100 if base else None, False),
    "pt": Rule(lambda v: "pt", lambda cur, base: cur - base, True),
    "diff": Rule(lambda v: v.unit, lambda cur, base: cur - base, True),
}


@dataclass(frozen=True)
class Release:
    label: str
    value: float | None
    published: date


@dataclass(frozen=True)
class Point:
    period: date
    value: float
    badge: str | None
    published: date
    first: Release | None
    change: Change | None
    yoy: Change | None


@dataclass(frozen=True)
class Line:
    series: macro.Series
    freq: str
    periods: list[macro.Period]

    @property
    def stages(self) -> tuple[str, ...]:
        return self.series.view.stages or SOURCES[self.series.source].stages

    def scaled(self, value: float | None) -> float | None:
        return None if value is None else value * self.series.view.scale

    def moved(self, before: macro.Version, after: macro.Version) -> bool:
        shown = [None if v.value is None else round(self.scaled(v.value), self.series.view.digits) for v in (before, after)]
        return shown[0] != shown[1]

    def point(self, i: int, day: date | None = None) -> Point | None:
        period = self.periods[i]
        v = _as_of(period, day)
        if v is None or v.value is None:
            return None
        n = period.versions.index(v)
        first = None
        if n:
            f = period.versions[0]
            first = Release(f.release if self.stages else "初回", self.scaled(f.value), f.published)
        badge = v.release if self.stages else ("改定" if n else None)
        change, yoy = self._changes(i, v, day)
        return Point(period.date, self.scaled(v.value), badge, v.published, first, change, yoy)

    def _changes(self, i: int, cur: macro.Version, day: date | None) -> tuple[Change | None, Change | None]:
        view = self.series.view
        if view.change == "published":
            return _ratio(cur.mom), _ratio(cur.yoy)
        rule = COMPUTED[view.change]

        def against(j: int | None) -> Change | None:
            base = None if j is None else _as_of(self.periods[j], day)
            return None if base is None or base.value is None else rule(cur.value, base.value, view)
        return against(i - 1 if i > 0 else None), against(self._year_ago(i))

    def _year_ago(self, i: int) -> int | None:
        target = _minus_year(self.periods[i].date)
        j = bisect_right(self.periods, target, key=lambda p: p.date) - 1
        if j < 0:
            return None
        found = self.periods[j].date
        ok = found >= target - YEAR_AGO_SLACK if self.freq == "daily" else found == target
        return j if ok else None


def _ratio(ratio: float | None) -> Change | None:
    return None if ratio is None else Change(round(ratio - 100, 10), "%", True)


def _as_of(period: macro.Period, day: date | None) -> macro.Version | None:
    if day is None:
        return period.latest
    seen = [v for v in period.versions if v.published <= day]
    return seen[-1] if seen else None


def _minus_year(d: date) -> date:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:
        return d.replace(year=d.year - 1, day=28)


def _freq(series: macro.Series) -> str:
    return FREQUENCIES.get((series.frequency or "Monthly").split(",")[0], "monthly")


def line(db: Any, series: macro.Series, window: timedelta | None = None) -> Line:
    start = None
    if window is not None:
        last = macro.last_date(db, series)
        start = None if last is None else last - window
    periods = [p for p in macro.history(db, series, start=start) if p.latest.value is not None]
    return Line(series, _freq(series), periods)


@dataclass(frozen=True)
class Row:
    id: str
    label: str
    name: str
    group: str
    depth: int
    unit: str
    digits: int
    freq: str
    point: Point | None


@dataclass(frozen=True)
class Revision:
    label: str | None
    period: date
    before: float | None
    after: float | None
    since: str | None


@dataclass(frozen=True)
class News:
    kind: str
    date: date
    series_id: str
    label: str
    freq: str
    unit: str
    digits: int
    period: date
    release: str | None
    at: datetime | None = None
    point: Point | None = None
    revisions: tuple[Revision, ...] = ()


@dataclass(frozen=True)
class StatsList:
    rows: list[Row]
    news: list[News]


def _row(ln: Line, depth: int) -> Row:
    s = ln.series
    point = ln.point(len(ln.periods) - 1) if ln.periods else None
    return Row(s.id, s.view.short, s.label, s.group, depth, s.view.unit, s.view.digits, ln.freq, point)


def _revisions(ln: Line, day: date, label: str | None) -> list[Revision]:
    out = []
    for period in reversed(ln.periods):
        for n, v in enumerate(period.versions):
            if n and v.published == day and ln.moved(period.versions[n - 1], v):
                before = period.versions[n - 1]
                out.append(Revision(label, period.date, ln.scaled(before.value), ln.scaled(v.value),
                                    before.release if ln.stages else None))
    return out


def releases(ln: Line, parts: list[Line]) -> list[News]:
    if ln.freq == "daily" or not ln.periods:
        return []
    s = ln.series
    newest = range(max(0, len(ln.periods) - NEWS_PERIODS), len(ln.periods))
    days = sorted({v.published for i in newest for v in ln.periods[i].versions}, reverse=True)
    out = []
    for day in days:
        i = max(i for i in newest if any(v.published == day for v in ln.periods[i].versions))
        point = ln.point(i, day)
        if point is None:
            continue
        labelled = bool(parts)
        revs = [r for member in (ln, *parts) for r in _revisions(member, day, member.series.label if labelled else None)]
        out.append(News("release", day, s.id, s.view.short, ln.freq, s.view.unit, s.view.digits, ln.periods[i].date,
                        point.badge, point=point, revisions=tuple(revs[:NEWS_REVISIONS])))
    return out


def scheduled(ups: list[macro.Upcoming], tops: list[macro.Series]) -> list[News]:
    out = []
    for up in sorted(ups, key=lambda u: u.at):
        s = next((t for t in tops if t.id in up.series), None)
        if s is not None:
            out.append(News("scheduled", up.at.date(), s.id, s.view.short, _freq(s), s.view.unit, s.view.digits,
                            up.period, up.release, at=up.at))
    return out


def news(lines: dict[str, Line], tops: list[macro.Series], ups: list[macro.Upcoming]) -> list[News]:
    order = {s.id: n for n, s in enumerate(tops)}
    found = [item for s in tops
             for item in releases(lines[s.id], [lines[p] for p in s.view.parts if p in lines])]
    found.sort(key=lambda item: (-item.date.toordinal(), order[item.series_id]))
    return scheduled(ups, tops) + found[:NEWS_LIMIT]


def stats_list(db: Any, now: datetime) -> StatsList:
    listed = [s for s in macro.catalog(db) if s.view.listed]
    ids = {s.id for s in listed}
    lines = {s.id: line(db, s, LIST_WINDOW) for s in listed}
    rows = [_row(lines[s.id], 1 if s.parent in ids else 0) for s in listed]
    tops = [s for s in listed if s.parent not in ids]
    return StatsList(rows, news(lines, tops, macro.upcoming(db, now)))


@dataclass(frozen=True)
class Part:
    id: str
    label: str
    point: Point | None


@dataclass(frozen=True)
class ChartLine:
    id: str
    label: str
    points: list[tuple[date, float]]
    provisional: list[date]


@dataclass(frozen=True)
class BreakdownTable:
    title: str
    period: date
    badge: str | None
    rows: list[Part]


@dataclass(frozen=True)
class RevisionRow:
    period: date
    first: Release
    latest: Release
    diff: float | None
    count: int


@dataclass(frozen=True)
class Next:
    at: datetime
    release: str
    period: date


@dataclass(frozen=True)
class Page:
    id: str
    label: str
    name: str
    group: str
    source: str
    unit: str
    digits: int
    freq: str
    next: Next | None
    latest: Point | None
    parts: list[Part]
    chart: list[ChartLine]
    breakdowns: list[BreakdownTable]
    revisions: list[RevisionRow]
    recent: list[Point]


def _chart(ln: Line) -> ChartLine:
    scale = ln.series.view.scale
    final = ln.stages[-1] if ln.stages else None
    return ChartLine(ln.series.id, ln.series.view.short,
                     [(p.date, p.latest.value * scale) for p in ln.periods],
                     [p.date for p in ln.periods if final and p.latest.release != final])


def _latest(ln: Line) -> Part:
    return Part(ln.series.id, ln.series.view.short, ln.point(len(ln.periods) - 1) if ln.periods else None)


def _breakdown(db: Any, children: list[macro.Series], title: str) -> BreakdownTable | None:
    lines = [ln for ln in (line(db, c, LIST_WINDOW) for c in children) if ln.periods]
    if not lines:
        return None
    period = max(ln.periods[-1].date for ln in lines)
    rows = sorted((_latest(ln) for ln in lines if ln.periods[-1].date == period),
                  key=lambda r: -r.point.value)
    return BreakdownTable(title, period, rows[0].point.badge, rows)


def _revision_row(ln: Line, period: macro.Period) -> RevisionRow:
    f, v = period.first, period.latest
    first = Release(f.release if ln.stages else "初回", ln.scaled(f.value), f.published)
    latest = Release(v.release if ln.stages else "いま", ln.scaled(v.value), v.published)
    diff = None if first.value is None or latest.value is None else round(latest.value - first.value, 10)
    return RevisionRow(period.date, first, latest, diff, len(period.versions) - 1)


def page(db: Any, series_id: str, now: datetime) -> Page:
    s = macro.find(db, series_id)
    cat = {c.id: c for c in macro.catalog(db)}
    ln = line(db, s)
    parts = [line(db, cat[p]) for p in s.view.parts]
    tables = [_breakdown(db, [cat[c] for c in b.series], b.title) for b in s.view.breakdowns]
    ups = sorted((u for u in macro.upcoming(db, now) if s.id in u.series), key=lambda u: u.at)
    revised = [p for p in ln.periods if ln.moved(p.first, p.latest)][-REVISION_ROWS:]
    n = len(ln.periods)
    return Page(
        s.id, s.view.short, s.label, s.group, SOURCES[s.source].cite(s), s.view.unit, s.view.digits, ln.freq,
        Next(ups[0].at, ups[0].release, ups[0].period) if ups else None,
        ln.point(n - 1) if n else None,
        [_latest(p) for p in parts],
        [_chart(ln), *(_chart(p) for p in parts)],
        [t for t in tables if t is not None],
        [_revision_row(ln, p) for p in reversed(revised)],
        [pt for i in range(n - 1, max(-1, n - 1 - RECENT_ROWS), -1) if (pt := ln.point(i)) is not None],
    )
