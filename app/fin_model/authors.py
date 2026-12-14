"""財務モデルの作成 AI。ブランドとモデル名を組にして選び、番号だけ個別に指定する。"""

import re
from typing import NamedTuple

UNVERSIONED_AUTHORS = ("Gemini Neon", "Gemini Carbon")
AUTHOR_AI_CHOICES = (
    "GPT Astra",
    "Claude Fable",
    "Claude Opus",
    "Claude Sonnet",
    *UNVERSIONED_AUTHORS,
    "Grok",
)
VERSION_PATTERN = r"^(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*))*$"
MAX_VERSION_LENGTH = 120 - 1 - max(map(len, AUTHOR_AI_CHOICES))


class ModelAuthor(NamedTuple):
    vendor: str
    model: str | None
    version: str | None

    @property
    def label(self) -> str:
        return " ".join(part for part in self if part)


def parse_author(args: dict) -> ModelAuthor:
    name = args.get("author_ai")
    if name not in AUTHOR_AI_CHOICES:
        raise ValueError(f"author_ai は次から選ぶ。{', '.join(AUTHOR_AI_CHOICES)}")
    vendor, _, model = name.partition(" ")
    if name in UNVERSIONED_AUTHORS:
        if "author_version" in args:
            raise ValueError(f"{name} は番号なしで保存する。author_version を省く。")
        return ModelAuthor(vendor, model, None)
    version = args.get("author_version")
    if not isinstance(version, str) or len(version) > MAX_VERSION_LENGTH or not re.fullmatch(VERSION_PATTERN, version):
        raise ValueError('author_version は番号を半角の数字とピリオドで指定する（例 "5", "5.10"）。')
    return ModelAuthor(vendor, model or None, version)
