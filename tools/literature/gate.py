from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pypdfium2 as pdfium

from app.literature import convert, store
from app.literature.convert import Answer, Part
from app.literature.db import db_path, open_engine, read_engine


def _pages(data: bytes) -> int:
    try:
        doc = pdfium.PdfDocument(data)
    except pdfium.PdfiumError:
        return 0
    with doc:
        return len(doc)


def waiting() -> bytes:
    if not db_path().is_file():
        return b""
    engine = read_engine()
    lines = []
    for work in store.awaiting_conversion(engine):
        pdf = store.waiting_pdf(engine, work.work_id)
        if pdf is None:
            print(f"original.pdf が無い work_id={work.work_id}", file=sys.stderr)
            continue
        lines.append(json.dumps({
            "work_id": work.work_id, "sha256": convert.digest(pdf.data), "pages": _pages(pdf.data),
            "published": work.published, "title": work.title}, ensure_ascii=False))
    return "\n".join(lines).encode()


def original(work_id: int) -> bytes:
    found = store.waiting_pdf(read_engine(), work_id)
    return found.data if found else b""


def settle(received: bytes) -> bytes:
    body = json.loads(received)
    answers = [Answer(Part(a["first"], a["last"]), a["text"], a["stop"]) for a in body["answers"]]
    engine = open_engine()
    outcome = convert.settle(engine, body["work_id"], body["sha256"], answers)
    engine.dispose()
    return json.dumps({"result": outcome.result.value, "reason": outcome.reason}, ensure_ascii=False).encode()


def answer(argv: Sequence[str] | None, read: Callable[[], bytes]) -> bytes:
    ap = argparse.ArgumentParser(description="bulk_convert.py が本番で呼ぶ入口。変換待ちの一覧と PDF を標準出力に出し、書き起こしを標準入力で受けて literature.db に入れる（KAB-961）")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="変換待ちの論文を新しい順に 1 行 1 本の JSON で出す")
    sub.add_parser("pdf", help="原本の PDF を出す").add_argument("work_id", type=int)
    sub.add_parser("settle", help="標準入力の書き起こしを検査し、本文を入れるか、失敗の理由を残す")
    args = ap.parse_args(argv)
    if args.command == "list":
        return waiting()
    return original(args.work_id) if args.command == "pdf" else settle(read())


def main(argv: Sequence[str] | None = None) -> int:
    sys.stdout.buffer.write(answer(argv, sys.stdin.buffer.read))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
