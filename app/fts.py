from __future__ import annotations

TRIGRAM = 3


def split_query(query: str) -> tuple[str | None, list[str]]:
    terms = query.split()
    indexed = ['"' + t.replace('"', '""') + '"' for t in terms if len(t) >= TRIGRAM]
    return " ".join(indexed) or None, [t for t in terms if len(t) < TRIGRAM]
