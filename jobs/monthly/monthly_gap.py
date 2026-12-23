from __future__ import annotations

import argparse
import json
import shutil
import sys
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR.parents[1]) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR.parents[1]))

from sqlalchemy import text

from app.db import SessionLocal
from jobs.monthly.publication_claim import month_from_title, report_month
from jobs.monthly.tdnet_monthly_pdf_sidecar import (
    _code_dirs,
    dated_pdfs,
    lines_from_tsv,
    pdftotext_tsv,
)
from jobs.monthly.tdnet_monthly_r2 import DEFAULT_DEST, MONTHLY_SKIP_CODES

IGNORE = Path(__file__).resolve().parents[2] / "config" / "monthly" / "monthly_gap_ignore.json"
CHECKED = Path(__file__).resolve().parents[2] / "config" / "monthly" / "monthly_corrections_checked.json"
CORRECTION_MARK = "訂正"
GRACE_DAYS = 3
LOOKBACK_DAYS = 90
JST = timezone(timedelta(hours=9))


@dataclass(frozen=True)
class Gap:
    code: str
    pdf_month: tuple[int, int]
    db_latest: tuple[int, int]
    pdf: str
    days: int

    def line(self) -> str:
        return (f"gap monthly code={self.code} pdf_month={self.pdf_month[0]}-{self.pdf_month[1]:02d} "
                f"db_latest={self.db_latest[0]}-{self.db_latest[1]:02d} days={self.days} pdf={self.pdf}")


def find_gap(code: str, docs: list[tuple[date, tuple[int, int], str]],
             db_latest: tuple[int, int] | None, today: date) -> Gap | None:
    if db_latest is None or code in MONTHLY_SKIP_CODES:
        return None
    due = [d for d in docs if (today - d[0]).days >= GRACE_DAYS and d[1] > db_latest]
    if not due:
        return None
    disclosed, month, pdf = min(due, key=lambda d: d[0])
    return Gap(code, month, db_latest, pdf, (today - disclosed).days)


@dataclass(frozen=True)
class Correction:
    code: str
    pdf: str
    days: int

    def line(self) -> str:
        return f"gap monthly correction code={self.code} days={self.days} pdf={self.pdf}"


def _same_name(name: str) -> str:
    return unicodedata.normalize("NFC", name)


def open_corrections(code: str, pdfs: list[tuple[date, str]], revised_from: set[str], checked: set[str],
                     today: date) -> list[Correction]:
    settled = {_same_name(name) for name in revised_from | checked}
    return [Correction(code, pdf, (today - disclosed).days) for disclosed, pdf in pdfs
            if CORRECTION_MARK in _same_name(pdf) and _same_name(pdf) not in settled]


def read_month(disclosed: date, pdf: Path) -> tuple[int, int] | None:
    titled = month_from_title(pdf.name, disclosed)
    if titled is not None:
        return titled
    lines = lines_from_tsv(pdftotext_tsv(pdf))
    return report_month("\n".join(" ".join(t.text for t in ln.toks) for ln in lines if ln.page <= 2), disclosed)


def read_docs(code_dir: Path, since: date) -> list[tuple[date, tuple[int, int], str]]:
    ignored = json.loads(IGNORE.read_text(encoding="utf-8"))
    docs = []
    for disclosed, pdf in dated_pdfs(code_dir):
        if disclosed >= since and pdf.name not in ignored and (month := read_month(disclosed, pdf)) is not None:
            docs.append((disclosed, month, pdf.name))
    return docs


def latest_months(db) -> dict[str, tuple[int, int]]:
    rows = db.execute(text("SELECT code, MAX(year * 100 + month) FROM monthly_values GROUP BY code"))
    return {code: (ym // 100, ym % 100) for code, ym in rows}


def revised_sources(db) -> dict[str, set[str]]:
    out: dict[str, set[str]] = defaultdict(set)
    for code, ref in db.execute(text(
            "SELECT DISTINCT code, replaced_by FROM monthly_past_values WHERE replaced_by IS NOT NULL")):
        out[code].add(ref)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="月次 PDF が出ているのに DB の最新の月がそれより古い銘柄と、値に反映していない訂正を 1 行ずつ出す")
    ap.add_argument("--dest", default=DEFAULT_DEST)
    ap.add_argument("--today", type=date.fromisoformat, default=datetime.now(JST).date())
    args = ap.parse_args(argv)
    if shutil.which("pdftotext") is None:
        print("monthly_gap pdftotext not found", flush=True)
        return 2
    db = SessionLocal()
    try:
        latest = latest_months(db)
        revised = revised_sources(db)
    finally:
        db.close()
    since = args.today - timedelta(days=LOOKBACK_DAYS)
    checked = set(json.loads(CHECKED.read_text(encoding="utf-8")))
    gaps = corrections = 0
    for code, code_dir in _code_dirs(Path(args.dest), None):
        code5 = code + "0" if len(code) == 4 else code
        gap = find_gap(code, read_docs(code_dir, since), latest.get(code5), args.today)
        if gap:
            gaps += 1
            print(gap.line(), flush=True)
        if code5 not in latest or code in MONTHLY_SKIP_CODES:
            continue
        pdfs = [(disclosed, pdf.name) for disclosed, pdf in dated_pdfs(code_dir) if since <= disclosed <= args.today]
        for correction in open_corrections(code, pdfs, revised.get(code5, set()), checked, args.today):
            corrections += 1
            print(correction.line(), flush=True)
    print(f"monthly_gap done gaps={gaps} corrections={corrections}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
