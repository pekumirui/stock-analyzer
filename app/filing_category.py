from __future__ import annotations

from typing import Literal, get_args

Category = Literal["earnings", "revision", "briefing", "monthly", "edinet", "timely", "transcript", "other"]
CATEGORIES: tuple[str, ...] = get_args(Category)
