from __future__ import annotations

import io
import os
import sys
import sysconfig
import warnings
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Executor, ThreadPoolExecutor
from functools import partial
from importlib import import_module
from multiprocessing import get_context
from multiprocessing.connection import Connection

import numpy as np

from app.research.panel import Known
from app.research.scoring import correlation, ranks

Score = Callable[[Known], np.ndarray]

CUTS = 4
SECONDS_PER_CALL = 600.0
LEAP_CYCLE_DAYS = 1461
SAME_ORDER = 1 - 1e-6
KEPT_VALUES = 0.99
SHIFTED_ROWS = (20, 250)
LABELS = ("scale", "sector33")
DATES = ("forecast_year_end",)
PRELOADED = ("pandas",)
LIBRARY = tuple(os.path.realpath(sysconfig.get_path(k)) + os.sep for k in ("stdlib", "platstdlib", "purelib", "platlib"))
READS = {"open", "os.listdir", "os.scandir"}
HARMLESS = {
    "import", "compile", "exec", "marshal.loads", "marshal.load", "builtins.id", "pickle.find_class", "array.__new__",
    "object.__getattr__", "object.__setattr__", "object.__delattr__", "code.__new__", "function.__new__",
    "sys._getframe", "sys._getframemodulename", "sys.excepthook", "sys.unraisablehook", "time.sleep",
}


class Unusable(Exception):
    pass


def _is_membership(name: str) -> bool:
    return name.startswith("in_")


def entered_by(known: Known, row: int) -> np.ndarray:
    return np.any([(known[name][:row + 1] == 1).any(axis=0) for name in known if _is_membership(name)], axis=0)


def ever_entered(known: Known, days: int) -> np.ndarray:
    return np.logical_or.accumulate(
        np.any([known[name][:days] == 1 for name in known if _is_membership(name)], axis=0), axis=0)


def seen_on(known: Known, row: int) -> Known:
    later = ~entered_by(known, row)
    out = {}
    for name, values in known.items():
        copy = np.array(values[:row + 1])
        copy[:, later] = np.nan
        out[name] = copy
    return Known(out)


def _guard(event: str, args: tuple) -> None:
    if event in HARMLESS:
        return
    if event in READS and isinstance(args[0], str) and os.path.realpath(args[0]).startswith(LIBRARY):
        if event != "open" or not (args[2] or 0) & (os.O_WRONLY | os.O_RDWR):
            return
    raise PermissionError(f"点数の関数の中では使えない: {event}")


def _child(work: Callable[[Executor], Iterator[np.ndarray]], out: Connection) -> None:
    import resource

    code = 1
    try:
        sys.stdout = sys.stderr = io.StringIO()
        null = os.open(os.devnull, os.O_WRONLY)
        for fd in (1, 2):
            os.dup2(null, fd)
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
        warnings.simplefilter("ignore")
        own_stack = ThreadPoolExecutor(1)
        own_stack.submit(int).result()
        sys.addaudithook(_guard)
        try:
            for values in work(own_stack):
                out.send_bytes(b"+" + values.tobytes())
            code = 0
        except Exception as error:
            out.send_bytes(b"-" + f"{type(error).__name__}: {error}"[:500].encode("utf-8", "replace"))
    finally:
        os._exit(code)


def _run(work: Callable[[Executor], Iterator[np.ndarray]], results: int) -> Iterator[np.ndarray]:
    for name in PRELOADED:
        import_module(name)
    fork = get_context("fork")
    incoming, outgoing = fork.Pipe(duplex=False)
    child = fork.Process(target=_child, args=(work, outgoing), daemon=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        child.start()
    outgoing.close()
    try:
        for _ in range(results):
            if not incoming.poll(SECONDS_PER_CALL):
                raise Unusable(f"{SECONDS_PER_CALL:.0f} 秒たっても返らない")
            try:
                got = incoming.recv_bytes()
            except EOFError:
                raise Unusable("途中で止まった") from None
            if got[:1] == b"-":
                raise Unusable(got[1:].decode("utf-8", "replace"))
            yield np.frombuffer(got, dtype=float, offset=1)
    finally:
        incoming.close()
        child.kill()
        child.join()


def _called(own_stack: Executor, score: Score, known: Known, shape: tuple[int, int]) -> np.ndarray:
    values = np.asarray(own_stack.submit(score, known).result(), dtype=float)
    if values.shape != shape:
        raise ValueError(f"形が {shape} でなく {values.shape}")
    return np.ascontiguousarray(values)


def seen_on_each(known: Known, rows: Sequence[int]) -> Iterator[Known]:
    grown = {name: np.full((rows[-1] + 1, values.shape[1]), np.nan, values.dtype) for name, values in known.items()}
    entered = ever_entered(known, rows[-1] + 1)
    before, shown = np.zeros(entered.shape[1], dtype=bool), 0
    for row in rows:
        arrived = entered[row] & ~before
        for name, values in known.items():
            grown[name][shown:row + 1] = np.where(entered[row], values[shown:row + 1], np.nan)
            grown[name][:shown, arrived] = values[:shown, arrived]
        before, shown = entered[row], row + 1
        yield Known({name: values[:shown] for name, values in grown.items()})


def _scores_seen_on(score: Score, known: Known, rows: Sequence[int], own_stack: Executor) -> Iterator[np.ndarray]:
    codes = next(iter(known.values())).shape[1]
    for row in rows:
        yield _called(own_stack, score, seen_on(known, row), (row + 1, codes))


def _last_scores(score: Score, known: Known, rows: Sequence[int], own_stack: Executor) -> Iterator[np.ndarray]:
    codes = next(iter(known.values())).shape[1]
    for row, seen in zip(rows, seen_on_each(known, rows)):
        yield _called(own_stack, score, seen, (row + 1, codes))[-1].copy()


def cut_rows(rows: Sequence[int], rng: np.random.Generator) -> list[int]:
    return sorted(int(r) for r in rng.choice(np.arange(rows[0], rows[-1]), size=CUTS, replace=False))


def scores_without_future(score: Score, known: Known, rows: Sequence[int], rng: np.random.Generator) -> np.ndarray:
    cuts = [*cut_rows(rows, rng), rows[-1]]
    codes = next(iter(known.values())).shape[1]
    *parts, whole = (values.reshape(-1, codes) for values in
                     _run(partial(_scores_seen_on, score, known, cuts), len(cuts)))
    for row, part in zip(cuts, parts):
        entered = entered_by(known, row)
        got, expected = whole[:row + 1, entered], part[:, entered]
        if changed := int((~((got == expected) | (np.isnan(got) & np.isnan(expected)))).sum()):
            raise Unusable(f"後の日を足すと、前の日までの値が {changed} マス変わる（後で銘柄群に入る銘柄を使っても変わる）")
    return whole


def _renumbered(known: Known, ahead: int, order: np.ndarray, days: int) -> Known:
    out = {}
    for name, values in known.items():
        first = values[:1] if name in LABELS or _is_membership(name) else np.full_like(values[:1], np.nan)
        moved = np.concatenate([np.repeat(first, ahead, axis=0), values])[:, order]
        out[name] = moved + np.float32(days) if name in DATES else moved
    return Known(out)


def _scores_renumbered(score: Score, known: Known, last: int, ahead: int, order: np.ndarray, days: int,
                       own_stack: Executor) -> Iterator[np.ndarray]:
    moved = _renumbered(seen_on(known, last), ahead, order, days)
    yield _called(own_stack, score, moved, (ahead + last + 1, len(order)))


def refuse_fixed_positions(score: Score, known: Known, scores: np.ndarray, rows: Sequence[int],
                           rng: np.random.Generator) -> None:
    ahead, codes = int(rng.integers(*SHIFTED_ROWS)), scores.shape[1]
    order, days = rng.permutation(codes), LEAP_CYCLE_DAYS * int(rng.integers(1, 6))
    moved, = _run(partial(_scores_renumbered, score, known, rows[-1], ahead, order, days), 1)
    back = np.empty((ahead + rows[-1] + 1, codes))
    back[:, order] = moved.reshape(back.shape)
    had = kept = 0
    for row in rows:
        entered = entered_by(known, row)
        a, b = scores[row, entered], back[ahead + row, entered]
        both = np.isfinite(a) & np.isfinite(b)
        had, kept = had + int(np.isfinite(a).sum()), kept + int(both.sum())
        first, second = ranks(a[both][:, None]), ranks(b[both][:, None])
        if first.any() or second.any():
            with np.errstate(invalid="ignore", divide="ignore"):
                same = correlation(first, second)[0]
            if not same >= SAME_ORDER:
                raise Unusable("行・列の番号、年度の日付、known の外の値のどれかで点数が決まっている（銘柄の並べ替えと日のずらしで順位が変わる）")
    if kept < KEPT_VALUES * had:
        raise Unusable("銘柄を並べ替えて日をずらすと、値が消える")


def scores_day_by_day(score: Score, known: Known, rows: Sequence[int]) -> np.ndarray:
    return np.stack(list(_run(partial(_last_scores, score, known, rows), len(rows))))


def refuse_future_on_any_day(score: Score, known: Known, scores: np.ndarray, rows: Sequence[int]) -> None:
    for row, alone in zip(rows, scores_day_by_day(score, known, rows)):
        entered = entered_by(known, row)
        a, b = scores[row, entered], alone[entered]
        if not ((a == b) | (np.isnan(a) & np.isnan(b))).all():
            raise Unusable("採点する日のうち、その日までの値だけでは同じ点数にならない日がある")
