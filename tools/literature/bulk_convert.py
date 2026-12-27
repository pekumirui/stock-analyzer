from __future__ import annotations

import argparse
import fcntl
import json
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Iterator, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.literature import convert
from app.literature.convert import Answer, ConversionFailed, Part, Result
from app.literature.db import JST
from app.literature.pdf_file import CJK
from tools.literature.claude_cli import Claude, Limited, NotOnPlan, Spent, Trouble, Window

GATE = ("ssh -o BatchMode=yes -o ConnectTimeout=20 -o ServerAliveInterval=30 stock-vps-new "
        "cd /home/stock/stock-analyzer '&&' .venv/bin/python -m tools.literature.gate")
WORK = Path.home() / ".cache" / "stock-analyzer" / "literature-convert"
GATE_WAITS = (5, 20, 60)
GATE_TIMEOUT_SEC = 600
RESET_SLACK_SEC = 60
MAX_TROUBLES = 3
LOOK_AGAIN_SEC = 300
TOKENS_IN_PER_PAGE = 4000
TOKENS_OUT_PER_PAGE = 1100
ORIGINAL = "original.pdf"
POPPLER_JAPANESE = Path("/usr/share/poppler/cMap/Adobe-Japan1")
TROUBLE = "trouble"
WINDOW_NAMES = {"five_hour": "5 時間枠", "seven_day": "週の枠"}


class Stopped(Exception):
    pass


@dataclass(frozen=True)
class Work:
    work_id: int
    sha256: str
    pages: int
    published: str
    title: str


@dataclass(frozen=True)
class Done:
    work: Work
    result: str
    reason: str
    parts: int
    spent: Spent
    seconds: float


@dataclass
class Totals:
    results: Counter[str] = field(default_factory=Counter)
    failures: list[str] = field(default_factory=list)
    spent: Spent = field(default_factory=Spent)
    pages: int = 0
    started: int = 0


def _clock(at: float) -> str:
    return datetime.fromtimestamp(at, JST).strftime("%m/%d %H:%M")


class Run:
    def __init__(self, args: argparse.Namespace) -> None:
        self.gate = shlex.split(args.gate)
        self.folder: Path = args.work
        self.max_wait = args.max_wait_hours * 3600
        self.max_usage = args.max_usage / 100
        self.claude = Claude(shlex.split(args.claude), self.note_windows)
        self.writers = ThreadPoolExecutor(args.jobs)
        self.stopping = threading.Event()
        self.why = ""
        self.lock = threading.RLock()
        self.resume_at = 0.0
        self.windows: dict[str, Window] = {}
        self.first_windows: dict[str, Window] = {}
        self.troubles = 0

    def stop(self, why: str) -> None:
        with self.lock:
            self.why = self.why or why
        self.stopping.set()
        self.claude.close()

    def check(self) -> None:
        if self.stopping.is_set():
            raise Stopped

    def ask_gate(self, *command: str, stdin: bytes = b"") -> bytes:
        reason = ""
        for pause in (0, *GATE_WAITS):
            if pause:
                print(f"入口の {command[0]} を {pause} 秒後にやり直す: {reason}", flush=True)
                self.stopping.wait(pause)
            self.check()
            try:
                done = subprocess.run([*self.gate, *command], input=stdin, capture_output=True, timeout=GATE_TIMEOUT_SEC,
                                      check=False, start_new_session=True)
            except subprocess.TimeoutExpired:
                reason = f"{GATE_TIMEOUT_SEC} 秒で返らない"
                continue
            if done.returncode == 0:
                return done.stdout
            reason = f"exit={done.returncode} {done.stderr.decode('utf-8', 'replace').strip()[-300:]}"
        self.stop(f"入口の {command[0]} が続けて失敗した: {reason}")
        raise Stopped

    def waiting(self) -> list[Work]:
        works = [Work(**json.loads(line)) for line in self.ask_gate("list").splitlines() if line.strip()]
        if POPPLER_JAPANESE.exists():
            return works
        legible = [w for w in works if not CJK.search(w.title)]
        if len(legible) < len(works):
            print(f"日本語の論文 {len(works) - len(legible)} 本を飛ばす。poppler-data が無く、claude に渡る画像から日本語が抜ける"
                  "（sudo apt install poppler-data）", flush=True)
        return legible

    def pause(self, resets_at: float, why: str) -> None:
        resume_at = resets_at + RESET_SLACK_SEC
        with self.lock:
            told, self.resume_at = resume_at <= self.resume_at, max(self.resume_at, resume_at)
        if resume_at - time.time() > self.max_wait:
            self.stop(f"契約枠の上限（{why}）。{_clock(resume_at)} を過ぎたら、同じコマンドで続きから流せる")
        elif not told:
            print(f"契約枠の上限（{why}）。{_clock(resume_at)} まで待つ", flush=True)

    def note_windows(self, windows: dict[str, Window]) -> None:
        with self.lock:
            self.windows |= windows
            self.first_windows = windows | self.first_windows
        for name, window in windows.items():
            if window.used >= self.max_usage and window.resets_at > time.time():
                self.pause(window.resets_at, f"{WINDOW_NAMES.get(name, name)}を {window.used:.0%} 使った")

    def wait_for_room(self) -> None:
        while (left := self.resume_at - time.time()) > 0 and not self.stopping.is_set():
            self.stopping.wait(min(left, 30))
        self.check()

    def transcribe(self, source: convert.Source, part: Part) -> tuple[Answer, Spent]:
        while True:
            self.wait_for_room()
            try:
                return self.claude.transcribe(source, part)
            except Limited as e:
                self.pause(e.resets_at, str(e))
                continue
            except NotOnPlan as e:
                self.stop(str(e))
                raise Stopped from e
            except Trouble:
                self.check()
                raise

    def original(self, work: Work, folder: Path) -> bytes | None:
        path = folder / ORIGINAL
        if path.is_file() and convert.digest(data := path.read_bytes()) == work.sha256:
            return data
        data = self.ask_gate("pdf", str(work.work_id))
        if convert.digest(data) != work.sha256:
            return None
        folder.mkdir(parents=True, exist_ok=True)
        _write(path, data)
        return data

    def part(self, source: convert.Source, part: Part, folder: Path, given_up: threading.Event) -> tuple[Answer, Spent] | None:
        kept = folder / f"{part.first}-{part.last}.json"
        if kept.is_file():
            body = json.loads(kept.read_bytes())
            return Answer(part, body["text"], body["stop"]), Spent()
        if given_up.is_set():
            return None
        try:
            answer, spent = self.transcribe(source, part)
        except BaseException:
            given_up.set()
            raise
        if convert.defect(source, answer):
            given_up.set()
        else:
            _write(kept, json.dumps({"text": answer.text, "stop": answer.stop}, ensure_ascii=False).encode())
        return answer, spent

    def answers(self, data: bytes, folder: Path, spent: Spent) -> tuple[list[Answer], bool]:
        try:
            source = convert.read_pdf(data)
        except ConversionFailed:
            return [], False
        given_up = threading.Event()
        futures = [self.writers.submit(self.part, source, part, folder, given_up) for part in convert.plan(source)]
        wait(futures)
        written = [found for future in futures if not future.exception() and (found := future.result())]
        for _, more in written:
            spent.add(more)
        if trouble := next(filter(None, (future.exception() for future in futures)), None):
            raise trouble
        return [answer for answer, _ in written], given_up.is_set()

    def convert(self, work: Work) -> Done:
        self.check()
        started, spent = time.monotonic(), Spent()
        folder = self.folder / f"{work.work_id}-{work.sha256[:16]}-{convert.fingerprint()}"
        answers: list[Answer] = []
        try:
            data = self.original(work, folder)
            if data is None:
                result, reason = Result.STALE.value, "PDF か状態が変わった"
            else:
                answers, broken = self.answers(data, folder, spent)
                body = {"work_id": work.work_id, "sha256": work.sha256, "answers": [
                    {"first": a.part.first, "last": a.part.last, "text": a.text, "stop": a.stop} for a in answers]}
                told = json.loads(self.ask_gate("settle", stdin=json.dumps(body, ensure_ascii=False).encode()))
                result, reason = told["result"], told["reason"]
                if not broken:
                    shutil.rmtree(folder, ignore_errors=True)
        except Trouble as e:
            result, reason = TROUBLE, str(e)
        with self.lock:
            self.troubles = self.troubles + 1 if result == TROUBLE else 0
            if self.troubles >= MAX_TROUBLES:
                self.stop(f"claude が続けて {MAX_TROUBLES} 回失敗した: {reason}")
        return Done(work, result, reason, len(answers), spent, time.monotonic() - started)


def _write(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def _usage(run: Run) -> str:
    return " ".join(f"{WINDOW_NAMES.get(n, n)}={w.used:.0%}" for n, w in run.windows.items())


def _estimate(works: Sequence[Work]) -> str:
    pages = sum(w.pages for w in works)
    return (f"{len(works)} 本 {pages} ページ 見込み 入力 {pages * TOKENS_IN_PER_PAGE / 1e6:.1f}M 出力 {pages * TOKENS_OUT_PER_PAGE / 1e6:.2f}M トークン"
            f"（開けない PDF {sum(w.pages == 0 for w in works)} 本、{convert.MAX_PAGES} ページ超 {sum(w.pages > convert.MAX_PAGES for w in works)} 本）")


@contextmanager
def _only_one(folder: Path) -> Iterator[bool]:
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="変換待ちの論文の PDF を、契約枠の claude -p で書き起こして本番に戻す（KAB-961）。止めても、同じコマンドで続きから流せる")
    ap.add_argument("--jobs", type=int, default=2, help="claude を同時に動かす数。長い論文は分けた回を並べて書かせる")
    ap.add_argument("--follow", action="store_true", help="待ちが無くなっても数分おきに見に行き、PDF が届きしだい変換する。Ctrl-C で止める")
    ap.add_argument("--limit", type=int, default=0, help="始める論文の数。0 で全部")
    ap.add_argument("--dry-run", action="store_true", help="本数・ページ数・見込みトークンだけを出す")
    ap.add_argument("--max-usage", type=float, default=90, help="契約枠をこの割合（%%）まで使ったら、上限に当たったのと同じに扱う")
    ap.add_argument("--max-wait-hours", type=float, default=6, help="枠の解除がこの時間より先なら、待たずに止める。0 で待たない")
    ap.add_argument("--gate", default=GATE, help="本番の入口（tools/literature/gate.py）を呼ぶコマンド")
    ap.add_argument("--claude", default="claude", help="claude のコマンド")
    ap.add_argument("--work", type=Path, default=WORK, help="書き起こした分を、本番に入れるまで置く場所")
    args = ap.parse_args(argv)
    if args.jobs < 1 or args.limit < 0:
        ap.error("--jobs は 1 以上、--limit は 0 以上")
    return args


def _tell(run: Run, totals: Totals, done: Done, started: int) -> None:
    totals.results[done.result] += 1
    totals.spent.add(done.spent)
    totals.pages += done.work.pages
    if done.result not in (Result.SAVED, Result.REVIEW):
        totals.failures.append(f"work_id={done.work.work_id} {done.result} {done.reason}")
    print(f"[{sum(totals.results.values())}/{started}] {done.result} work_id={done.work.work_id} pages={done.work.pages} "
          f"parts={done.parts} in={done.spent.tokens_in} out={done.spent.tokens_out} {done.seconds:.0f}s {_usage(run)} "
          f"| {done.work.title[:60]}{f' | {done.reason}' if done.reason else ''}", flush=True)


def _all(run: Run, works: Sequence[Work], args: argparse.Namespace) -> Totals:
    totals = Totals()
    working: dict[Future[Done], int] = {}
    looked = time.monotonic()
    with run.writers, ThreadPoolExecutor(args.jobs) as pool:
        def start(waiting: Sequence[Work]) -> None:
            fresh = [w for w in waiting if w.work_id not in working.values()]
            for work in fresh[:args.limit - totals.started] if args.limit else fresh:
                working[pool.submit(run.convert, work)] = work.work_id
                totals.started += 1

        start(works)
        while working or args.follow and not run.stopping.is_set() and not 0 < args.limit <= totals.started:
            until_look = max(0.0, looked + LOOK_AGAIN_SEC - time.monotonic()) if args.follow else None
            if working:
                finished, _ = wait(working, timeout=until_look if len(working) < args.jobs else None, return_when=FIRST_COMPLETED)
            else:
                finished = set()
                run.stopping.wait(until_look)
            for future in finished:
                del working[future]
                try:
                    _tell(run, totals, future.result(), totals.started)
                except Stopped:
                    continue
                except Exception as e:
                    run.stop(f"思わぬ失敗: {type(e).__name__}")
                    raise
            if args.follow and len(working) < args.jobs and time.monotonic() >= looked + LOOK_AGAIN_SEC and not run.stopping.is_set():
                try:
                    start(run.waiting())
                except Stopped:
                    continue
                looked = time.monotonic()
    return totals


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    with _only_one(args.work) as alone:
        if not alone:
            print("ほかの bulk_convert が動いている", flush=True)
            return 1
        run = Run(args)
        for name in (signal.SIGINT, signal.SIGTERM):
            signal.signal(name, lambda *_: run.stop("止める合図を受けた"))
        try:
            works = run.waiting()
        except Stopped:
            print(run.why, flush=True)
            return 1
        print(f"変換待ち {_estimate(works[:args.limit] if args.limit else works)}", flush=True)
        if args.dry_run or not works and not args.follow:
            return 0
        started = time.monotonic()
        totals = _all(run, works, args)
        for line in totals.failures:
            print(line, flush=True)
        results, spent = totals.results, totals.spent
        print(f"成功={results[Result.SAVED]} 要確認={results[Result.REVIEW]} 失敗={results[Result.FAILED]} 変わった={results[Result.STALE]} "
              f"中断={results[TROUBLE]} 残り={totals.started - results[Result.SAVED] - results[Result.REVIEW]} ページ={totals.pages} 回数={spent.parts} "
              f"入力={spent.tokens_in} 出力={spent.tokens_out} API 換算=${spent.usd:.2f} {time.monotonic() - started:.0f}s", flush=True)
        print("契約枠 " + " ".join(f"{WINDOW_NAMES.get(n, n)} {w.used:.0%}→{run.windows[n].used:.0%}"
                                  for n, w in run.first_windows.items()), flush=True)
        if run.why:
            print(f"途中で止めた: {run.why}", flush=True)
        return 1 if run.why else 0


if __name__ == "__main__":
    raise SystemExit(main())
