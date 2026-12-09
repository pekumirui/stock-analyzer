from __future__ import annotations

import time
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy.engine import Engine

from app import corpus
from app.corpus import JST, Document, Source

EXTRACTOR = "timely-pdf-1"
SECTION = "body"
DISCLOSURE_NO = 14

KINDS: dict[str, tuple[str, ...]] = {
    "m_and_a": (
        "子会社化", "子会社の異動", "株式取得", "株式の取得", "事業の譲受", "事業譲受",
        "株式譲渡", "株式の譲渡", "事業譲渡", "事業の譲渡", "買収",
    ),
    "borrowing": ("借入",),
    "extraordinary": ("特別損失", "特別利益", "減損損失"),
    "asset_sale": ("固定資産の譲渡",),
}
OWN_SHARES = "自己株式"
NOT_M_AND_A = ("株式報酬", "買収への対応", "買収防衛")


class Stop(Exception):
    pass


@dataclass(frozen=True)
class Notice:
    pdf_id: str
    code: str
    title: str
    published_at: datetime
    url: str


def kinds(title: str) -> tuple[str, ...]:
    text = unicodedata.normalize("NFKC", title).replace(OWN_SHARES, "")
    return tuple(
        kind for kind, words in KINDS.items()
        if any(w in text for w in words) and not (kind == "m_and_a" and any(w in text for w in NOT_M_AND_A))
    )


def pdf_text(data: bytes) -> str:
    from app.market.briefing_index import extract_pages

    pages, _ = extract_pages(data)
    return "\n\n".join(p.text for p in pages if p.text)


def document(notice: Notice, data: bytes) -> Document:
    body = pdf_text(data)
    return Document(
        Source.TIMELY, notice.pdf_id, notice.code, "+".join(kinds(notice.title)),
        notice.published_at.astimezone(JST), EXTRACTOR,
        {SECTION: f"{notice.title}\n\n{body}".strip()},
    )


@dataclass
class Counts:
    listed: int = 0
    added: int = 0
    done: int = 0
    failed: int = 0

    def line(self) -> str:
        return f"listed={self.listed} added={self.added} done={self.done} failed={self.failed}"


def disclosure_no(pdf_id: str) -> str:
    return pdf_id[-DISCLOSURE_NO:]


def pdf_path(dest: Path, notice: Notice) -> Path:
    return dest / notice.code[:4] / f"{disclosure_no(notice.pdf_id)}.pdf"


def _saved(path: Path) -> bytes | None:
    if not path.is_file():
        return None
    data = path.read_bytes()
    return data if data.startswith(b"%PDF") else None


def _save(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


def ingest(
    engine: Engine,
    notices: Iterable[Notice],
    fetch: Callable[[str], bytes],
    dest: Path,
    *,
    sleep: float = 0.0,
    log: Callable[[str], None] = print,
) -> Counts:
    counts = Counts()
    done = {disclosure_no(d) for d in corpus.extracted(engine, Source.TIMELY, EXTRACTOR)}
    for notice in notices:
        counts.listed += 1
        if disclosure_no(notice.pdf_id) in done:
            counts.done += 1
            continue
        path = pdf_path(dest, notice)
        try:
            data = _saved(path)
            fetched = data is None
            if fetched:
                data = fetch(notice.url)
                _save(path, data)
            doc = document(notice, data)
        except Stop:
            raise
        except Exception as exc:
            counts.failed += 1
            log(f"fail {notice.code} {notice.pdf_id} {notice.title}: {exc}")
            continue
        corpus.add(engine, doc)
        done.add(disclosure_no(notice.pdf_id))
        counts.added += 1
        log(f"added {notice.code} {notice.published_at:%Y-%m-%d %H:%M} {notice.pdf_id} {notice.title}")
        if sleep and fetched:
            time.sleep(sleep)
    return counts
