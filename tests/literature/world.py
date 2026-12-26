from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import escape

import httpx

from app.literature.judge import Judge
from app.literature.web import Site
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
class World:
    papers: list[Paper] = field(default_factory=list)
    images: dict[str, bytes] = field(default_factory=dict)
    unreadable: set[str] = field(default_factory=set)
    relevance: dict[str, float] = field(default_factory=dict)
    refuse: dict[str, int] = field(default_factory=dict)
    gemini: list[httpx.Response] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)
    got: list[str] = field(default_factory=list)
    slept: list[float] = field(default_factory=list)
    now: float = 0.0

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds

    def clock(self) -> float:
        return self.now

    def feed(self, request: httpx.Request) -> httpx.Response:
        q = request.url.params
        year = re.search(r"submittedDate:\[(\d{4})", q["search_query"])[1]
        hits = [p for p in self.papers if str(p.submitted.year) == year and "q-fin" in q["search_query"]]
        hits.sort(key=lambda p: p.updated or p.submitted, reverse=True)
        start, size = int(q["start"]), int(q["max_results"])
        body = "".join(p.entry() for p in hits[start:start + size])
        return httpx.Response(200, text=(
            '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom" '
            f'xmlns:o="http://a9.com/-/spec/opensearch/1.1/"><o:totalResults>{len(hits)}</o:totalResults>'
            f"<o:startIndex>{start}</o:startIndex>{body}</feed>"))

    def arxiv(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.got.append(path)
        for part, status in self.refuse.items():
            if part in path:
                return httpx.Response(status)
        if path == "/api/query":
            return self.feed(request)
        if path.rsplit("/", 1)[-1] in self.images:
            return httpx.Response(200, content=self.images[path.rsplit("/", 1)[-1]])
        for p in self.papers:
            if path == f"/html/{p.number}v{p.version}" and p.html is not None:
                return httpx.Response(200, text=p.html)
            if path == f"/pdf/{p.number}v{p.version}" and p.pdf is not None:
                return httpx.Response(200, content=p.pdf)
        return httpx.Response(404)

    def decide(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["model"] == "gemini-decision-2" and request.headers["x-goog-api-key"] == "k"
        self.asked.append(body["input"])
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

    def site(self) -> Site:
        return Site(httpx.Client(transport=httpx.MockTransport(self.arxiv)), sleep=self.sleep, clock=self.clock)

    def judge(self) -> Judge:
        client = httpx.Client(transport=httpx.MockTransport(self.decide))
        return Judge(client, "k", sleep=self.sleep, clock=self.clock)

    def run(self, *args: str) -> int:
        return literature.main(list(args), site=self.site(), judge=self.judge())
