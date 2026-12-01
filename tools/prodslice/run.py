from __future__ import annotations

import argparse
import subprocess

from tools.prodslice.load import ssh_command

KEEPALIVE_OPTS = ("-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=6")


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


def resolve_pushed_commit(rev: str, script: str) -> str:
    sha = _git("rev-parse", "--verify", f"{rev}^{{commit}}").stdout.strip()
    if not sha:
        raise SystemExit(f"コミットが見つからない: {rev}")
    if _git("cat-file", "-e", f"{sha}:{script}").returncode != 0:
        raise SystemExit(f"{sha[:8]} に {script} が無い（コミットしたか確かめる）")
    if not _git("branch", "-r", "--contains", sha).stdout.strip():
        raise SystemExit(f"{sha[:8]} が push されていない。本番は GitHub から取るので、先に push する")
    return sha


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="push 済みのコミットのスクリプトを、本番の囲いの中で流して出力を受け取る")
    p.add_argument("script", help="リポジトリ直下からの .py のパス")
    p.add_argument("--rev", default="HEAD", help="流すコミット（既定は HEAD）")
    args = p.parse_args(argv)
    sha = resolve_pushed_commit(args.rev, args.script)
    cmd = ssh_command(["run", sha, args.script])
    return subprocess.run([cmd[0], *KEEPALIVE_OPTS, *cmd[1:]], check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
