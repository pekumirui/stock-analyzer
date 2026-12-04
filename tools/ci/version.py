from __future__ import annotations

import re
import sys

MAJOR = re.compile(r"BREAKING CHANGE|^[a-z]+(\(.+\))?!:", re.M)
MINOR = re.compile(r"^(feat|feature)(\(.+\))?:", re.M)
BUMPS = ("major", "minor", "patch")


def bump_for(messages: str, requested: str = "auto") -> str:
    if requested != "auto":
        return requested
    if MAJOR.search(messages):
        return "major"
    if MINOR.search(messages):
        return "minor"
    return "patch"


def next_tag(previous: str, messages: str, requested: str = "auto") -> str:
    if not previous:
        return "v0.1.0"
    bump = bump_for(messages, requested)
    if bump not in BUMPS:
        raise ValueError(f"unknown bump: {bump}")
    parts = [int(p or 0) for p in (previous.removeprefix("v").split(".") + ["0", "0"])[:3]]
    i = BUMPS.index(bump)
    parts = parts[:i] + [parts[i] + 1] + [0] * (2 - i)
    return "v" + ".".join(map(str, parts))


if __name__ == "__main__":
    print(next_tag(sys.argv[1], sys.stdin.read(), sys.argv[2] if len(sys.argv) > 2 else "auto"))
