from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404
import time
from pathlib import Path

from build_conditions import CONDITIONS
from common import load_target, render_prompt, root_of, target_args


VENDOR = "claude"


def claude(folder: Path, prompt: str, out: Path, *, mcp_config: Path, extra_tools: list[str], model: str | None, timeout: int) -> dict:
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "claude",
        "-p",
        prompt,
        "--tools",
        "Read,Glob,Grep",
        "--allowedTools",
        f"Read(/{folder}/**)",
        *extra_tools,
        "--mcp-config",
        str(mcp_config),
        "--strict-mcp-config",
        "--setting-sources",
        "",
        "--no-session-persistence",
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    if model:
        cmd += ["--model", model]
    with out.open("w") as f:
        subprocess.run(cmd, cwd=folder, stdout=f, stderr=subprocess.STDOUT, timeout=timeout, check=False)  # nosec B603
    return next(
        (e for e in map(json.loads, filter(str.strip, out.read_text().splitlines())) if e.get("type") == "result"),
        {},
    )


def run(root: Path, name: str, prompt: str, model: str | None, timeout: int, tag: str) -> Path:
    cond = root / f"cond_{name}"
    if not cond.exists():
        raise SystemExit(f"{cond} が無い。build_conditions.py を先に")
    out = root / "results" / VENDOR / f"{name}{tag}.jsonl"
    extra = ["mcp__monthly__monthly_list", "mcp__monthly__monthly_get"] if CONDITIONS[name]["monthly_api"] else []
    t0 = time.time()
    result = claude(cond, prompt, out, mcp_config=root / f"mcp_{name}.json", extra_tools=extra, model=model, timeout=timeout)
    used = ",".join(result.get("modelUsage") or {}) or "?"
    print(
        f"{VENDOR}/cond_{name}{tag} ({used}): {time.time() - t0:.0f}s turns={result.get('num_turns')} "
        f"cost=${result.get('total_cost_usd')} denials={len(result.get('permission_denials') or [])}"
    )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    target_args(ap)
    ap.add_argument("--model", default=None, help="省略時は claude の既定")
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--tag", default="", help="同じ条件を複数回回すときの接尾辞（例 _2）")
    ap.add_argument("conds", nargs="+", choices=sorted(CONDITIONS))
    args = ap.parse_args()
    t = load_target(args.target)
    root = root_of(t, args.root)
    prompt = render_prompt(t)
    (root / "results").mkdir(parents=True, exist_ok=True)
    (root / "results" / "prompt.md").write_text(prompt)
    for name in args.conds:
        run(root, name, prompt, args.model, args.timeout, args.tag)


if __name__ == "__main__":
    main()
