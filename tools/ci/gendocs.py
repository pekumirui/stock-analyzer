from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def rebuild(dumps: list[Path]) -> None:
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(tempfile.mkdtemp()) / 'stock.db'}")
    from tools.dataflow import plugin
    from tools.jobs.render import write as write_jobs
    from tools.mcp.render import write as write_mcp
    from tools.overview.render import write as write_overview
    from tools.schema.render import write as write_schema
    from tools.screen.render import write as write_screens
    from tools.settings.render import write as write_settings

    for path in dumps:
        plugin.merge_seen(json.loads(path.read_text(encoding="utf-8")))
    plugin.write_docs()
    for write in (write_mcp, write_jobs, write_screens, write_schema, write_settings, write_overview):
        write()


def docs_diff(root: Path) -> tuple[list[str], bytes]:
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}

        def git(*args: str) -> bytes:
            return subprocess.run(["git", *args], cwd=root, env=env, check=True, stdout=subprocess.PIPE).stdout

        git("read-tree", "HEAD")
        git("add", "-A", "--", "docs")
        names = git("diff", "--cached", "--no-renames", "--name-status", "HEAD", "--", "docs").decode().splitlines()
        return names, git("diff", "--cached", "--no-renames", "--binary", "--full-index", "HEAD", "--", "docs")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.ci.gendocs")
    parser.add_argument("patch", type=Path)
    parser.add_argument("dumps", nargs="+", type=Path)
    args = parser.parse_args(argv)
    rebuild(args.dumps)
    names, patch = docs_diff(ROOT)
    if not names:
        print("生成文書は最新")
        return 0
    args.patch.write_bytes(patch)
    run_id = os.environ.get("GITHUB_RUN_ID", "<run-id>")
    sha = os.environ.get("GITHUB_SHA", "<sha>")
    dest = f"/tmp/docs-patch-{run_id}"
    print("生成文書が古い:")
    for name in names:
        print(f"  {name}")
    print("作り直した差分を当ててコミットする:")
    print(f"  gh run download {run_id} -n docs-patch -D {dest}")
    print(f"  git fetch origin {sha}")
    print(f"  git apply --3way {dest}/{args.patch.name}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
