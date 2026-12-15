from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import and_, func, select, update
from sqlalchemy.orm import Session

from app.corpus import timely
from app.db import SessionLocal, run_sqlite_write
from app.models import Statement, TdnetDisclosure, TdnetPdfDocument, XbrlFiling
from app.xbrl import disclosures
from app.xbrl.disclosures import Disclosure, disclosure, file_stem

EXAMPLES = 5


def default_corpus() -> Path:
    if "PROD_RO_DB" in os.environ:
        return Path(os.environ["PROD_RO_DB"]).parent / "data" / "corpus" / "corpus.db"
    from app.corpus import default_path

    return default_path()


def _at(day: date | str, clock: str | None) -> datetime | None:
    return datetime.fromisoformat(f"{day}T{clock}") if day and clock else None


def _found(no: str, code: str, at: datetime | None, title: str | None, origin: str, **names) -> Disclosure | None:
    return disclosure(no, code, at, title, origin, **names) if at else None


def from_statements(db: Session) -> Iterator[Disclosure | None]:
    q = select(Statement.disclosure_no, Statement.code, Statement.disclosed_date, Statement.disclosed_time)
    for no, code, day, clock in db.execute(q):
        yield _found(no, code, _at(day, clock), None, "statements")


def from_xbrl(db: Session) -> Iterator[Disclosure | None]:
    F = XbrlFiling
    q = (select(F.doc_id, F.source, F.code, F.submitted_at, F.title, Statement.type_of_document)
         .outerjoin(Statement, Statement.disclosure_no == F.disclosure_no)
         .where(F.source.in_(("tdnet", "tdnet_pdf"))))
    for doc_id, source, code, at, title, doc_type in db.execute(q):
        zip_name = file_stem(doc_id) if source == "tdnet" else None
        yield _found(doc_id[-disclosures.NO_LEN:], code, at, None if title == doc_type else title, "xbrl",
                     xbrl_name=zip_name)


def _type_titles():
    T, S = TdnetDisclosure, Statement
    return and_(T.origin == "xbrl", T.title == select(S.type_of_document).where(S.disclosure_no == T.disclosure_no)
                .scalar_subquery())


def clear_type_titles(db: Session) -> int:
    return db.execute(update(TdnetDisclosure).where(_type_titles()).values(title=None)).rowcount


def from_tdnet_pdf(db: Session) -> Iterator[Disclosure | None]:
    P = TdnetPdfDocument
    q = (select(P.disclosure_no, P.code, P.disclosed_date, P.disclosed_time, P.title, Statement.type_of_document)
         .outerjoin(Statement, Statement.disclosure_no == P.disclosure_no))
    for no, code, day, clock, title, doc_type in db.execute(q):
        yield _found(no, code, _at(day, clock), None if title == doc_type else title, "tdnet_pdf")


def from_corpus(path: Path) -> Iterator[Disclosure | None]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT doc_id, code, available_at, extractor,"
            " CASE WHEN instr(text, char(10)) > 0 THEN substr(text, 1, instr(text, char(10)) - 1) ELSE text END"
            " FROM sections WHERE source = 'timely' AND section = ?",
            (timely.SECTION,),
        )
        for doc_id, code, at, extractor, title in rows:
            name = file_stem(doc_id)
            names = {timely.EXTRACTOR: {"pdf_name": name}, timely.ZIP_EXTRACTOR: {"xbrl_name": name}}.get(extractor, {})
            yield _found(doc_id[-disclosures.NO_LEN:], code, datetime.fromisoformat(at), title, "corpus_timely", **names)
    finally:
        con.close()


@dataclass
class Report:
    merged: dict[str, Disclosure] = field(default_factory=dict)
    rows: Counter = field(default_factory=Counter)
    skipped: Counter = field(default_factory=Counter)
    seen: dict[str, frozenset[str]] = field(default_factory=dict)
    differs: Counter = field(default_factory=Counter)
    examples: dict[str, list[str]] = field(default_factory=dict)

    def add(self, origin: str, found: Disclosure | None) -> None:
        if found is None:
            self.skipped[origin] += 1
            return
        self.rows[origin] += 1
        no = found.disclosure_no
        self.seen[no] = self.seen.get(no, frozenset()) | {origin}
        old = self.merged.get(no)
        if old is not None:
            for name in ("code", "disclosed_at"):
                a, b = getattr(old, name), getattr(found, name)
                if a != b:
                    key = f"{name} {old.origin}/{origin}"
                    self.differs[key] += 1
                    if len(self.examples.setdefault(key, [])) < EXAMPLES:
                        self.examples[key].append(f"{no} {a} / {b}")
        self.merged[no] = disclosures.merge(old, found)

    def lines(self) -> list[str]:
        out = ["origin 別（行・読めず捨てた行）"]
        out += [f"  {o} rows={self.rows[o]} skipped={self.skipped[o]}" for o in disclosures.ORIGINS if self.rows[o] or self.skipped[o]]
        out.append(f"開示番号 {len(self.merged)} 件。元の組み合わせ別")
        combos = Counter("+".join(sorted(s, key=disclosures.RANK.get)) for s in self.seen.values())
        out += [f"  {k} {n}" for k, n in combos.most_common()]
        won = Counter(d.origin for d in self.merged.values())
        out.append("残る行の origin 別: " + " ".join(f"{o}={won[o]}" for o in disclosures.ORIGINS if won[o]))
        out.append(f"表題なし {sum(d.title is None for d in self.merged.values())}"
                   f" / PDF 名あり {sum(d.pdf_name is not None for d in self.merged.values())}"
                   f" / ZIP 名あり {sum(d.xbrl_name is not None for d in self.merged.values())}")
        out.append("元どうしの食い違い（先に読んだ元/後の元）")
        for key, n in sorted(self.differs.items()):
            out.append(f"  {key} {n}: " + "; ".join(self.examples[key]))
        return out


def collect(db: Session, corpus: Path | None) -> Report:
    report = Report()
    for origin, rows in (("xbrl", from_xbrl(db)),
                         ("corpus_timely", from_corpus(corpus) if corpus else iter(())),
                         ("tdnet_pdf", from_tdnet_pdf(db)),
                         ("statements", from_statements(db))):
        for found in rows:
            report.add(origin, found)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="stock.db と corpus.db にある開示から tdnet_disclosures の過去分を埋める（KAB-840）。ネットワークは使わない")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db（prod-run では本番のもの）")
    ap.add_argument("--no-corpus", action="store_true", help="corpus.db を読まない")
    ap.add_argument("--dry-run", action="store_true", help="件数だけ出し、書かない")
    args = ap.parse_args(argv)
    corpus = None if args.no_corpus else (args.corpus or default_corpus())
    if corpus is not None and not corpus.is_file():
        ap.error(f"corpus.db が無い: {corpus}")
    db = SessionLocal()
    try:
        report = collect(db, corpus)
        print("\n".join(report.lines()), flush=True)
        typed = db.scalar(select(func.count()).select_from(TdnetDisclosure).where(_type_titles()))
        print(f"表題が statements の種類名の xbrl の行 {typed} 件（表題を消して、弱い元の表題で埋め直す）", flush=True)
        if args.dry_run:
            return 0
        changed = run_sqlite_write(db, lambda: (clear_type_titles(db), disclosures.store(db, report.merged.values()))[1])
    finally:
        db.close()
    print(f"seed done changed={changed} cleared={typed}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
