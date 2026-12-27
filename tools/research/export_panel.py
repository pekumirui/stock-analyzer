from __future__ import annotations

import argparse
import os
import resource
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy.orm import Session

from app.db import sqlite_readonly_engine
from app.research.panel import Panel, build, load, save

SCRIPT = "tools/research/export_panel.py"


def export(db_path: Path) -> None:
    with Session(sqlite_readonly_engine(db_path)) as db:
        panel = build(db)
    print(f"{len(panel.sessions)} 日 × {len(panel.codes)} 銘柄 {panel.digest}、"
          f"メモリの最大 {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:,.0f} MB", file=sys.stderr)
    with tempfile.TemporaryDirectory() as tmp:
        save(panel, Path(tmp))
        with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz", compresslevel=3) as tar:
            tar.add(tmp, arcname=".")


def receive(rev: str, folder: Path) -> Panel:
    partial = folder.with_name(f"{folder.name}.partial")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    command = [sys.executable, "-m", "tools.prodslice.run", SCRIPT, "--rev", rev]
    with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE) as run:
        with tarfile.open(fileobj=run.stdout, mode="r|gz") as tar:
            tar.extractall(partial, filter="data")
    if run.returncode:
        raise SystemExit(f"本番での書き出しが {run.returncode} で終わった")
    load(partial)
    shutil.rmtree(folder, ignore_errors=True)
    partial.rename(folder)
    return load(folder)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="本番の stock.db から研究の行列を作る。引数なしは標準出力へ書き出す側、--into は受け取る側")
    ap.add_argument("--into", type=Path, help="本番で書き出させて、このフォルダに展開する")
    ap.add_argument("--rev", default="HEAD", help="--into のとき、本番で流す push 済みのコミット")
    args = ap.parse_args(argv)
    if args.into is None:
        export(Path(os.environ["PROD_RO_DB"]))
        return 0
    panel = receive(args.rev, args.into)
    print(f"{args.into}: {panel.sessions[0]}〜{panel.sessions[-1]} {len(panel.codes)} 銘柄 {panel.digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
