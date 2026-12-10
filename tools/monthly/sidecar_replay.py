from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, TextIO

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy.engine import Connection

from app.db import sqlite_readonly_engine
from app.xbrl.codes import jq_lookup_code
from jobs.monthly import tdnet_monthly_pdf_sidecar as sc
from jobs.monthly.tdnet_monthly_r2 import DEFAULT_DEST

DEFAULT_LAST = 3
DETAIL_MAX = 300
_RECORD_RE = re.compile(
    r"^(?P<status>\w+) (?P<code>\S+) (?P<pdf>.+?) anchor=(?P<anchor>\S+) matched=(?P<matched>\d+)"
    r" mismatched=(?P<mismatched>\d+) extra=(?P<extra>\d+) hash=(?P<hash>\S+)"
)


@dataclass(frozen=True)
class _Listing:
    paths: tuple[Path, ...]

    def iterdir(self) -> Iterator[Path]:
        return iter(self.paths)


@dataclass
class Record:
    code: str
    pdf: str
    anchor: str
    status: str
    detail: str = ""
    matched: int = 0
    mismatched: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)
    hash: str = "-"


def default_paths() -> tuple[Path, Path]:
    prod = os.environ.get("PROD_RO_DB")
    if prod:
        db = Path(prod)
        return db, db.parent / "data" / "monthly"
    return sc.resolve_db_path(None), Path(DEFAULT_DEST)


def before(db: sc.DbIssuer, anchor: tuple[int, int]) -> sc.DbIssuer:
    cut = sc.ym_index(anchor)
    values = {}
    for element, cells in db.values.items():
        kept = {ym: v for ym, v in cells.items() if sc.ym_index(ym) < cut}
        if kept:
            values[element] = kept
    return sc.DbIssuer(values=values, units=db.units)


def replay_points(docs: Sequence[sc.Doc], have: set[tuple[int, int]], last: int) -> list[int]:
    first_day: dict[tuple[int, int], date] = {}
    for doc in docs:
        first_day.setdefault(doc.month, doc.disclosed)
    cuts = []
    for anchor, day in sorted(first_day.items()):
        if anchor not in have:
            continue
        cuts.append(max(i for i, doc in enumerate(docs) if doc.disclosed == day))
    return cuts[-last:] if last > 0 else cuts


def payload_cells(payload: dict[str, Any]) -> Iterator[tuple[str, tuple[int, int], float]]:
    cols = [tuple(int(x) for x in c.split("-")) for c in payload["columns"]]
    by_month = {ym[1]: ym for ym in cols}
    dup = len(set(payload["months"])) != len(payload["months"])
    for row in payload["rows"]:
        shift = 100.0 if row["unit"] == "yoy_pct" else 0.0
        for key, value in row["values"].items():
            ym = cols[int(key)] if dup else by_month[int(key)]
            yield row["element"], ym, float(value) + shift


def payload_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _fmt(ym: tuple[int, int]) -> str:
    return f"{ym[0]}-{ym[1]:02d}"


def compare(rec: Record, payload: dict[str, Any], full: sc.DbIssuer) -> None:
    rec.hash = payload_hash(payload)
    for element, ym, value in payload_cells(payload):
        stored = full.values.get(element, {}).get(ym)
        if stored is None:
            rec.extra.append(f"{element} {_fmt(ym)} pdf={sc._num(value)}")
        elif sc.close(value, stored):
            rec.matched += 1
        else:
            rec.mismatched.append(f"{element} {_fmt(ym)} pdf={sc._num(value)} db={sc._num(stored)}")


def replay_issuer(
    code: str,
    code_dir: Path,
    conn: Connection,
    last: int,
    read_lines: Any,
) -> Iterator[Record]:
    pdfs = sc.dated_pdfs(code_dir)
    full = sc.load_db_issuer(conn, jq_lookup_code(code))
    cache: dict[Path, list[sc.Line]] = {}

    def cached(path: Path) -> list[sc.Line]:
        if path not in cache:
            cache[path] = read_lines(path)
        return cache[path]

    try:
        docs = sc.report_docs(pdfs, cached)
    except (OSError, subprocess.SubprocessError) as e:
        yield Record(code=code, pdf="-", anchor="-", status="fail", detail=str(e)[:DETAIL_MAX])
        return
    for cut in replay_points(docs, full.months(), last):
        pdf, anchor = docs[cut].path, docs[cut].month
        rec = Record(code=code, pdf=pdf.name, anchor=_fmt(anchor), status="fail")
        try:
            listing = _Listing(tuple(p for _d, p in pdfs[: cut + 1]))
            plan = sc.plan_code(code, listing, before(full, anchor), read_lines=cached)
        except (OSError, subprocess.SubprocessError) as e:
            rec.detail = str(e)[:DETAIL_MAX]
            yield rec
            continue
        rec.status = plan.status
        rec.detail = plan.detail[:DETAIL_MAX]
        if plan.payload is not None:
            compare(rec, plan.payload, full)
        yield rec


def write_record(rec: Record, out: TextIO) -> None:
    out.write(
        f"{rec.status} {rec.code} {rec.pdf} anchor={rec.anchor} matched={rec.matched}"
        f" mismatched={len(rec.mismatched)} extra={len(rec.extra)} hash={rec.hash} | {rec.detail}\n"
    )
    out.writelines(f"  mismatch {m}\n" for m in rec.mismatched)
    out.writelines(f"  extra {e}\n" for e in rec.extra)
    out.flush()


def run(dest: Path, db_path: Path, *, codes: Sequence[str], last: int, json_out: Path | None, out: TextIO) -> int:
    want = frozenset(sc.display_code(c.strip().upper()) for c in codes if c.strip()) or None

    def read_lines(path: Path) -> list[sc.Line]:
        return sc.lines_from_tsv(sc.pdftotext_tsv(path))

    statuses: Counter[str] = Counter()
    ready_codes: set[str] = set()
    issuers = matched = mismatched = extra = 0
    engine = sqlite_readonly_engine(db_path)
    jf = json_out.open("w", encoding="utf-8") if json_out else None
    try:
        with engine.connect() as conn:
            for code, code_dir in sc._code_dirs(dest, want):
                issuers += 1
                for rec in replay_issuer(code, code_dir, conn, last, read_lines):
                    statuses[rec.status] += 1
                    matched += rec.matched
                    mismatched += len(rec.mismatched)
                    extra += len(rec.extra)
                    if rec.status == "ready":
                        ready_codes.add(rec.code)
                    write_record(rec, out)
                    if jf is not None:
                        jf.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")
    finally:
        if jf is not None:
            jf.close()
        engine.dispose()
    summary = " ".join(f"{k}={statuses[k]}" for k in sorted(statuses))
    out.write(
        f"summary issuers={issuers} replays={sum(statuses.values())} {summary}"
        f" ready_issuers={len(ready_codes)} cells_matched={matched} cells_mismatched={mismatched}"
        f" cells_extra={extra}\n"
    )
    return 0


def parse_output(path: Path) -> dict[tuple[str, str], dict[str, str]]:
    out: dict[tuple[str, str], dict[str, str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _RECORD_RE.match(line)
        if m:
            out[(m["code"], m["pdf"])] = m.groupdict()
    return out


def compare_runs(old_path: Path, new_path: Path, out: TextIO) -> int:
    old, new = parse_output(old_path), parse_output(new_path)
    if old.keys() != new.keys():
        out.write(f"replays differ: only_old={sorted(old.keys() - new.keys())} only_new={sorted(new.keys() - old.keys())}\n")
    keys = sorted(old.keys() & new.keys())
    ready_old = {k for k in keys if old[k]["status"] == "ready"}
    ready_new = {k for k in keys if new[k]["status"] == "ready"}
    changed = sorted(k for k in ready_old & ready_new if old[k]["hash"] != new[k]["hash"])
    for label, group in (
        ("newly_ready", sorted(ready_new - ready_old)),
        ("lost_ready", sorted(ready_old - ready_new)),
        ("hash_changed", changed),
    ):
        for k in group:
            o, n = old[k], new[k]
            out.write(
                f"{label} {k[0]} {k[1]} {o['status']}->{n['status']} matched={n['matched']}"
                f" mismatched={n['mismatched']} extra={n['extra']} {o['hash']}->{n['hash']}\n"
            )
    issuers = {
        "old": len({k[0] for k in ready_old}),
        "new": len({k[0] for k in ready_new}),
    }
    out.write(
        f"compare replays={len(keys)} ready_old={len(ready_old)} ready_new={len(ready_new)}"
        f" ready_issuers_old={issuers['old']} ready_issuers_new={issuers['new']}"
        f" newly_ready={len(ready_new - ready_old)} lost_ready={len(ready_old - ready_new)}"
        f" hash_changed={len(changed)}"
        f" newly_ready_mismatched={sum(int(new[k]['mismatched']) for k in ready_new - ready_old)}\n"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="月次 PDF の sidecar を過去の開示で再生し、作る payload を DB の値と突き合わせる（読み取りだけ）",
    )
    ap.add_argument("--dest", default=None, help="monthly の置き場（既定は PROD_RO_DB の隣の data/monthly、無ければ設定）")
    ap.add_argument("--db", default=None, help="stock.db（既定は PROD_RO_DB、無ければ DATABASE_URL）")
    ap.add_argument("--codes", nargs="*", default=[], help="銘柄コード（4 桁か 5 桁）")
    ap.add_argument("--last", type=int, default=DEFAULT_LAST, help="銘柄ごとに再生する直近の月数")
    ap.add_argument("--json-out", type=Path, default=None, help="1 行 1 件の JSONL を書く先")
    ap.add_argument("--compare", nargs=2, type=Path, metavar=("OLD", "NEW"), help="2 回の出力を比べる")
    args = ap.parse_args(argv)
    if args.compare:
        return compare_runs(*args.compare, sys.stdout)
    db_default, dest_default = default_paths()
    db_path = Path(args.db) if args.db else db_default
    dest = Path(args.dest) if args.dest else dest_default
    if not db_path.is_file() or not dest.is_dir():
        print(f"sidecar_replay missing db={db_path} dest={dest}", flush=True)
        return 2
    return run(dest, db_path, codes=args.codes, last=args.last, json_out=args.json_out, out=sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
