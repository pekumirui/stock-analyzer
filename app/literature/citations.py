from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.engine import Engine

from app.literature import store
from app.literature.db import IdKind
from app.literature.openalex import FIELDS, OpenAlex, record, short_id, venue_of

CLASSIC = "classic"
CITING_FROM = "2024"
LAST_CLASSIC_DAY = "2023-12-31"
CITED_BY_SHARE = 0.02
CITED_BY_AT_LEAST = 5
CLASSIC_TYPES = "type:article|preprint|report|conference-paper|review|book-chapter,authors_count:>0"


@dataclass
class Tally:
    cited: int = 0
    unknown: int = 0
    classics: int = 0


def _dois(ids: dict[IdKind, tuple[str, ...]]) -> list[str]:
    dois = [*ids.get(IdKind.DOI, ()), *(store.ARXIV_DOI + n for n in ids.get(IdKind.ARXIV, ()))]
    return [d for d in dois if "," not in d and "|" not in d]


def link(engine: Engine, api: OpenAlex) -> Tally:
    tally = Tally()
    unnumbered = [d for ids in store.relevant_numbers(engine).values() if IdKind.OPENALEX not in ids for d in _dois(ids)]
    asked = {(kind, value) for d in unnumbered for kind, value in store.normal_ids({IdKind.DOI: d}).items()}
    for work in api.works_by("doi", unnumbered):
        found = record(work, CLASSIC)
        if found is not None and asked & set(store.normal_ids(found.ids).items()):
            store.put_record(engine, found)

    numbers = store.relevant_numbers(engine)
    owner = {number: work_id for work_id, ids in numbers.items() for number in ids.get(IdKind.OPENALEX, ())}
    cited: dict[int, set[str]] = {}
    for work in api.works_by("openalex", owner, fields="id,referenced_works"):
        if work_id := owner.get(short_id(work["id"])):
            cited.setdefault(work_id, set()).update(map(short_id, work["referenced_works"]))
    for work_id, references in cited.items():
        store.save_citations(engine, work_id, references)
    tally.cited, tally.unknown = len(cited), len(numbers) - len(cited)

    wanted = store.often_cited(engine, CITING_FROM, share=CITED_BY_SHARE, at_least=CITED_BY_AT_LEAST)
    for work in api.works_by("openalex", wanted, also=f",to_publication_date:{LAST_CLASSIC_DAY},{CLASSIC_TYPES}", fields=FIELDS):
        found = record(work, venue_of(work, CLASSIC))
        if found is not None:
            tally.classics += store.put_record(engine, found).created
    return tally
