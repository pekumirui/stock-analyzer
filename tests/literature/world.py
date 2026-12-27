from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import escape

import httpx

from app.literature import db, store
from app.literature.embed import DIMENSIONS, Embedder
from app.literature.judge import Judge
from jobs.literature import literature

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
FILLER = "<p>" + "Returns move when investors read the filing. " * 60 + "</p>"
ARTICLE = f"""<html><body><article><h1 class="ltx_title ltx_title_document">T</h1>
<section><h2>1 Introduction</h2>{FILLER}<p>Momentum pays.</p></section>
<section class="ltx_bibliography"><h2>References</h2><ul><li>Zebrafish and Quagga (1999)</li></ul></section>
</article></body></html>"""


@dataclass
class Paper:
    number: str
    title: str
    abstract: str = "We forecast stock returns."
    version: int = 1
    comment: str = ""
    doi: str = ""
    authors: tuple[str, ...] = ("Hanako Yamada",)
    submitted: datetime = field(default_factory=lambda: datetime.now(timezone.utc) - timedelta(days=2))
    updated: datetime | None = None
    html: str | None = ARTICLE
    pdf: bytes | None = b"%PDF-1.7 body"

    def entry(self) -> str:
        updated = self.updated or self.submitted
        extra = (f"<arxiv:comment>{escape(self.comment)}</arxiv:comment>" if self.comment else "") + (
            f"<arxiv:doi>{self.doi}</arxiv:doi>" if self.doi else "")
        people = "".join(f"<author><name>{escape(a)}</name></author>" for a in self.authors)
        return (f"<entry><id>http://arxiv.org/abs/{self.number}v{self.version}</id><title>{escape(self.title)}</title>"
                f"<updated>{updated:%Y-%m-%dT%H:%M:%SZ}</updated><summary>{escape(self.abstract)}</summary>"
                f"<published>{self.submitted:%Y-%m-%dT%H:%M:%SZ}</published>{extra}{people}</entry>")


@dataclass
class Work:
    number: str
    title: str
    source: str = "S5353659"
    abstract: str = "We forecast stock returns with a model of the filings. " * 4
    published: str = field(default_factory=lambda: f"{datetime.now(timezone.utc):%Y-%m-%d}")
    precision: str = "day"
    kind: str = "article"
    doi: str | None = None
    arxiv: str | None = None
    authors: tuple[str, ...] = ("Hanako Yamada",)
    pdf: bytes | None = None
    cites: tuple[str, ...] = ()

    def json(self) -> dict:
        places = [{"doi": self.doi, "landing_page_url": self.doi, "pdf_url": None, "source": {"id": f"https://openalex.org/{self.source}"}}]
        if self.arxiv:
            places.append({"doi": None, "landing_page_url": f"http://arxiv.org/abs/{self.arxiv}v2", "pdf_url": None, "source": None})
        index: dict[str, list[int]] = {}
        for at, word in enumerate(self.abstract.split()):
            index.setdefault(word, []).append(at)
        return {
            "id": f"https://openalex.org/{self.number}", "doi": self.doi, "title": self.title,
            "authorships": [{"author": {"display_name": a}, "raw_author_name": a} for a in self.authors],
            "abstract_inverted_index": index or None, "publication_date": self.published, "publication_date_precision": self.precision,
            "primary_location": places[0], "best_oa_location": None, "locations": places,
            "has_content": {"pdf": self.pdf is not None},
            "referenced_works": [f"https://openalex.org/{c}" for c in self.cites],
        }

    def fits(self, name: str, value: str) -> bool:
        wanted = value.lower().split("|")
        arxiv = {f"10.48550/arxiv.{self.arxiv}"} if self.arxiv else set()
        return {
            "primary_location.source.id": lambda: self.source.lower() in wanted,
            "from_publication_date": lambda: self.published >= value,
            "to_publication_date": lambda: self.published <= value,
            "type": lambda: self.kind in wanted,
            "authors_count": lambda: bool(self.authors),
            "openalex": lambda: self.number.lower() in wanted,
            "doi": lambda: bool({(self.doi or "").removeprefix("https://doi.org/").lower(), *arxiv} & set(wanted)),
            "has_content.pdf": lambda: self.pdf is not None,
            "title_and_abstract.search": lambda: "stock" in f"{self.title} {self.abstract}".lower(),
        }[name]()


@dataclass
class Article:
    doi: str
    pdf: bytes | None = None
    journal: str = "jsaisigtwo"
    volume: str = "2026"

    @property
    def folder(self) -> str:
        return f"/article/{self.journal}/{self.volume}/FIN-037/{self.doi.rsplit('/', 1)[-1]}"

    def entry(self) -> str:
        return (f'<entry><prism:doi>{self.doi}</prism:doi><link href="https://www.jstage.jst.go.jp{self.folder}/_article/-char/ja/"/>'
                "</entry>")


@dataclass
class World:
    papers: list[Paper] = field(default_factory=list)
    works: list[Work] = field(default_factory=list)
    japanese: list[dict] = field(default_factory=list)
    articles: list[Article] = field(default_factory=list)
    search_says: str = ""
    visits: list[tuple[float, str]] = field(default_factory=list)
    left: float = 1.0
    images: dict[str, bytes] = field(default_factory=dict)
    busy: list[httpx.Response] = field(default_factory=list)
    unreadable: set[str] = field(default_factory=set)
    relevance: dict[str, float] = field(default_factory=dict)
    refuse: dict[str, int] = field(default_factory=dict)
    gemini: list[httpx.Response] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)
    topics: dict[str, dict[int, float]] = field(default_factory=dict)
    embed_replies: list[httpx.Response] = field(default_factory=list)
    embedded: list[str] = field(default_factory=list)
    got: list[str] = field(default_factory=list)
    slept: list[float] = field(default_factory=list)
    now: float = 0.0
    meanwhile: dict[str, Callable[[], object]] = field(default_factory=dict)

    def sleep(self, seconds: float) -> None:
        self.interrupt("sleep")
        self.slept.append(seconds)
        self.now += seconds

    def clock(self) -> float:
        return self.now

    def interrupt(self, where: str) -> None:
        for part in [p for p in self.meanwhile if p in where]:
            self.meanwhile.pop(part)()

    def feed(self, request: httpx.Request) -> httpx.Response:
        q = request.url.params
        if "id_list" in q:
            hits = [p for p in self.papers if p.number in q["id_list"].split(",")]
            return self.page(hits, len(hits), 0)
        year = re.search(r"submittedDate:\[(\d{4})", q["search_query"])[1]
        hits = [p for p in self.papers if str(p.submitted.year) == year and "q-fin" in q["search_query"]]
        hits.sort(key=lambda p: p.updated or p.submitted, reverse=True)
        start, size = int(q["start"]), int(q["max_results"])
        return self.page(hits[start:start + size], len(hits), start)

    def page(self, shown: list[Paper], total: int, start: int) -> httpx.Response:
        return httpx.Response(200, text=(
            '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom" '
            f'xmlns:o="http://a9.com/-/spec/opensearch/1.1/"><o:totalResults>{total}</o:totalResults>'
            f"<o:startIndex>{start}</o:startIndex>{''.join(p.entry() for p in shown)}</feed>"))

    def arxiv(self, request: httpx.Request) -> httpx.Response:
        self.got.append(request.url.path)
        response = self.arxiv_page(request)
        self.interrupt(request.url.path)
        return response

    def arxiv_page(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if self.busy:
            return self.busy.pop(0)
        for part, status in self.refuse.items():
            if part in path:
                return httpx.Response(status)
        if path == "/api/query":
            return self.feed(request)
        if path.rsplit("/", 1)[-1] in self.images:
            return httpx.Response(200, content=self.images[path.rsplit("/", 1)[-1]])
        for p in self.papers:
            if path in (f"/html/{p.number}v{p.version}", f"/html/{p.number}") and p.html is not None:
                return httpx.Response(200, text=p.html)
            if path == f"/pdf/{p.number}v{p.version}" and p.pdf is not None:
                return httpx.Response(200, content=p.pdf)
        return httpx.Response(404)

    def openalex(self, request: httpx.Request) -> httpx.Response:
        path, q = request.url.path, request.url.params
        self.got.append(path)
        assert q["api_key"] == "oa-secret"
        for part, status in self.refuse.items():
            if part in path:
                return httpx.Response(status)
        if path == "/rate-limit":
            return httpx.Response(200, json={"rate_limit": {"daily_remaining_usd": self.left}})
        self.left = round(self.left - (0.01 if path.endswith(".pdf") else 0.0001), 6)
        spent = {"x-ratelimit-remaining-usd": str(self.left)}
        if path.endswith(".pdf"):
            number = path.rsplit("/", 1)[-1].removesuffix(".pdf")
            return httpx.Response(200, content=next(w.pdf for w in self.works if w.number == number), headers=spent)
        conditions = [c.split(":", 1) for c in q["filter"].split(",")]
        hits = [w.json() for w in self.works if all(w.fits(*c) for c in conditions)]
        start = 0 if q["cursor"] == "*" else int(q["cursor"])
        page = [{k: h[k] for k in q["select"].split(",")} for h in hits[start:start + int(q["per-page"])]]
        after = start + len(page)
        return httpx.Response(200, headers=spent, json={"meta": {"count": len(hits), "next_cursor": str(after)}, "results": page})

    def jalc(self, request: httpx.Request) -> httpx.Response:
        self.got.append(request.url.path)
        q = request.url.params
        journal = re.search(r"journal_id\.journal_id:(\S+?)[ )]", q["free"])[1]
        since = re.search(r"updated_date:\[(\S+) TO", q["free"])[1]
        hits = [i for i in self.japanese if i["journal"] == journal and i["updated_date"] >= since]
        if not hits:
            return httpx.Response(200, json={"message": {"errors": {"statusCode": "200", "message": ["There were 0 search results."]}}})
        size, page = int(q["rows"]), int(q["page"])
        return httpx.Response(200, json={"message": {"total": len(hits), "totalPages": -(-len(hits) // size)},
                                         "data": hits[(page - 1) * size:page * size]})

    def jstage(self, request: httpx.Request) -> httpx.Response:
        path, q = request.url.path, request.url.params
        self.visits.append((self.now, path if path.startswith("/article/") else f"{q['cdjournal']} {q['vol']} {q['start']}"))
        self.now += 5
        self.interrupt(path)
        for part, status in self.refuse.items():
            if part in path:
                return httpx.Response(status)
        if path == "/searchapi/do":
            return self.search(q)
        pdf = next((a.pdf for a in self.articles if path == f"{a.folder}/_pdf"), None)
        return httpx.Response(404) if pdf is None else httpx.Response(200, content=pdf)

    def search(self, q: httpx.QueryParams) -> httpx.Response:
        assert q["service"] == "3"
        hits = [a for a in self.articles if (a.journal, a.volume) == (q["cdjournal"], q["vol"])]
        start, size = int(q["start"]), int(q["count"])
        status = self.search_says or ("ERR_001" if not hits else "WARN_002" if len(hits) > size else "0")
        shown = [] if status.startswith("ERR") else hits[start - 1:start - 1 + size]
        return httpx.Response(200, text=(
            '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/" '
            f'xmlns:o="http://a9.com/-/spec/opensearch/1.1/"><result><status>{status}</status></result>'
            f"<o:totalResults>{len(hits)}</o:totalResults>{''.join(a.entry() for a in shown)}</feed>"))

    def web(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if "jstage" in host:
            return self.jstage(request)
        return self.openalex(request) if "openalex" in host else self.jalc(request) if "japanlinkcenter" in host else self.arxiv(request)

    def decide(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["model"] == "gemini-decision-2" and request.headers["x-goog-api-key"] == "k"
        self.asked.append(body["input"])
        self.interrupt(body["input"])
        if self.gemini:
            return self.gemini.pop(0)
        title = body["input"].split("\n")[0]
        if title in self.unreadable:
            return httpx.Response(400, json={"error": {"code": "invalid_request", "message": "bad input"}})
        answers = {}
        for key, q in body["questions"].items():
            if q["type"] == "noul":
                answers[key] = {"type": "noul", "noul": self.relevance.get(title, 0.9), "confidence": 0.9}
            else:
                first = next(iter(q["criteria"]))
                answers[key] = {"type": "choice", "choice": first, "confidence": 0.3 if key == "country" else 0.8,
                                "probabilities": {first: 0.8}}
        return httpx.Response(200, json={"answers": answers, "usage": {"total_tokens": 800}})

    def embed(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "k"
        if self.embed_replies:
            return self.embed_replies.pop(0)
        texts = [r["content"]["parts"][0]["text"].removeprefix("task: sentence similarity | query: ") for r in json.loads(request.content)["requests"]]
        rows = []
        self.interrupt(texts[0])
        for text in texts:
            title = text.split("\n")[0]
            self.embedded.append(title)
            place = self.topics.get(title, {len(self.embedded): 1.0})
            rows.append({"values": [place.get(axis, 0.0) for axis in range(DIMENSIONS)]})
        return httpx.Response(200, json={"embeddings": rows, "usageMetadata": {"promptTokenCount": 200 * len(texts)}})

    def embedder(self) -> Embedder:
        client = httpx.Client(transport=httpx.MockTransport(self.embed))
        return Embedder(client, "k", sleep=self.sleep, clock=self.clock)

    def sites(self) -> literature.Sites:
        return literature.Sites.over(httpx.Client(transport=httpx.MockTransport(self.web)), sleep=self.sleep, clock=self.clock)

    def judge(self) -> Judge:
        client = httpx.Client(transport=httpx.MockTransport(self.decide))
        return Judge(client, "k", sleep=self.sleep, clock=self.clock)

    def run(self, *args: str) -> int:
        daily = [] if "--venues" in args else ["--venues", "arxiv"]
        daily += [] if "--steps" in args else ["--steps", "collect,judge,fetch,pdf,figures,relate"]
        return literature.main([*args, *daily], sites=self.sites(), judge=self.judge(), embedder=self.embedder())


def put_figures(engine, work_id: int, files: dict[str, bytes]) -> None:
    folder = db.work_dir(engine, work_id) / store.FIGURES
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)
