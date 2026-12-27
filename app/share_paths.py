from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SHARE_ROOT_ENV = "SHARE_ROOT"
PREFIXES = {
    "monthly": "monthly",
    "xbrl": "xbrl",
    "inventory": "inventory",
    "stats": "stats",
    "intraday": "intraday",
    "edinet": "edinet",
    "briefing": "briefing",
    "lake": "lake",
    "corpus": "corpus",
    "timely": "timely",
    "logmi": "logmi",
    "company_excel": "company_excel",
    "lending_fees": "lending_fees",
    "lending_stops": "lending_stops",
    "bulk": "bulk",
    "literature": "literature",
    "research": "research",
}


def share_root(
    *,
    root: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
    repo_root: Path | None = None,
) -> Path:
    if root is not None:
        return Path(root)
    env = os.environ if environ is None else environ
    raw = (env.get(SHARE_ROOT_ENV) or "").strip()
    if raw:
        return Path(raw)
    base = REPO_ROOT if repo_root is None else Path(repo_root)
    return base / "data"


def share_path(
    kind: str,
    *,
    root: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
    repo_root: Path | None = None,
) -> Path:
    try:
        prefix = PREFIXES[kind]
    except KeyError:
        raise ValueError(f"unknown share kind: {kind}") from None
    return share_root(root=root, environ=environ, repo_root=repo_root) / prefix
