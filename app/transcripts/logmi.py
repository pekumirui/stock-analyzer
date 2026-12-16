from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

import httpx
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import transcripts
from app.corpus import JST, Source
from app.transcripts import Status, Transcript, section_name

BASE = "https://finance.logmi.jp"
SIGNIN_PAGE = "/signin"
SIGNIN = "/finance/internal_api/v1/users/signin"
LOCKED = 423
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) stock-analyzer/1.0 (personal research)"
TIMEOUT_SEC = 30.0
INTERVAL_SEC = 2.0
EXTRACTOR = "logmi-html-1"
TAGS = ("決算説明会", "個人投資家向け説明会")
SINCE = date(2020, 1, 1)
LISTED_SLACK = timedelta(days=1)
QA = "質疑応答"
VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"})
_CODE = re.compile(r"[0-9][0-9A-Z]{3}")
_ARTICLE = re.compile(r"/articles/([0-9]+)$")
_QA_HEAD = re.compile(rf"^{QA}[\s：:]*")


class LoginFailed(RuntimeError):
    pass


class Locked(LoginFailed):
    pass


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str]
    children: list[_Node | str] = field(default_factory=list)

    def classes(self) -> list[str]:
        return self.attrs.get("class", "").split()

    def has(self, name: str) -> bool:
        return any(c == name or c.startswith(f"{name}__") for c in self.classes())

    def walk(self) -> Iterator[_Node]:
        yield self
        for c in self.children:
            if isinstance(c, _Node):
                yield from c.walk()

    def find(self, pred: Callable[[_Node], bool]) -> _Node | None:
        return next((n for n in self.walk() if pred(n)), None)

    def text(self) -> str:
        return "".join("\n" if isinstance(c, _Node) and c.tag == "br" else c if isinstance(c, str) else c.text()
                       for c in self.children)


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#root", {})
        self.stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _Node(tag, {k: v or "" for k, v in attrs})
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.stack[-1].children.append(_Node(tag, {k: v or "" for k, v in attrs}))

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)


def _tree(html: str) -> _Node:
    p = _Tree()
    p.feed(html)
    p.close()
    return p.root


def _clean(s: str) -> str:
    return "\n".join(line.strip() for line in s.strip().splitlines() if line.strip())


def _article_ld(root: _Node) -> dict:
    for n in root.walk():
        if n.tag == "script" and n.attrs.get("type") == "application/ld+json":
            data = json.loads(n.text())
            if isinstance(data, dict) and data.get("@type") == "Article":
                return data
    raise ValueError("no JSON-LD Article")


def _time(header: _Node, label: str) -> date | None:
    for n in header.walk():
        if n.tag == "time" and n.text().strip().startswith(label) and n.attrs.get("datetime"):
            return date.fromisoformat(n.attrs["datetime"][:10])
    return None


def _sections(body: _Node | None) -> tuple[tuple[str, str], ...]:
    if body is None:
        return ()
    out: list[tuple[str, str]] = []
    pres = qa = 0
    for sec in (n for n in body.walk() if n.tag == "section"):
        head = sec.find(lambda n: n.tag == "h2")
        heading = " ".join(head.text().split()) if head is not None else ""
        paras = [_clean(n.text()) for n in sec.walk() if n.tag == "p"]
        text = "\n".join(p for p in paras if p)
        if heading.startswith(QA):
            qa += 1
            out.append((section_name("qa", qa, _QA_HEAD.sub("", heading)), text))
        else:
            pres += 1
            out.append((section_name("pres", pres, heading), text))
    return tuple(out)


def parse(html: str) -> Transcript:
    root = _tree(html)
    ld = _article_ld(root)
    url = str(ld.get("mainEntityOfPage") or ld.get("@id", "")).split("#")[0]
    m = _ARTICLE.search(url)
    if m is None:
        raise ValueError(f"no article number in {url!r}")
    header = root.find(lambda n: n.has("articles_article_info_container"))
    if header is None:
        raise ValueError("no article header")
    log_name = header.find(lambda n: n.has("articles_log_name"))
    tags = tuple(dict.fromkeys(n.text().strip() for n in header.walk() if n.has("Tag_name")))
    stock = root.find(lambda n: n.has("CompanyCard_companyCard__companyInfo_stockCode"))
    code = _CODE.search(stock.text()) if stock is not None else None
    card_name = root.find(lambda n: n.has("CompanyCard_companyCard__companyInfo_name"))
    author = ld.get("author") if isinstance(ld.get("author"), dict) else {}
    company = card_name.text().strip() if card_name is not None else author.get("name")
    published = datetime.fromisoformat(str(ld["datePublished"]))
    if published.tzinfo is None:
        raise ValueError(f"datePublished has no time zone: {ld['datePublished']!r}")
    return Transcript(
        source=Source.LOGMI,
        source_id=m.group(1),
        url=url,
        title=str(ld["headline"]).strip(),
        subtitle=(log_name.text().strip() or None) if log_name is not None else None,
        company_name=company or None,
        code=f"{code.group(0)}0" if code else None,
        held_on=_time(header, "開催日"),
        published_at=published.astimezone(JST),
        tags=tags,
        sections=_sections(root.find(lambda n: n.attrs.get("id") == "article_body")),
        truncated=root.find(lambda n: n.has("LockForm_container")) is not None,
        extractor=EXTRACTOR,
    )


@dataclass(frozen=True)
class Card:
    source_id: str
    listed_on: date | None


def listing(html: str) -> list[Card]:
    root = _tree(html)
    out: list[Card] = []
    for group in (n for n in root.walk() if n.has("DateGroup_container")):
        year = group.find(lambda n: n.has("DateGroup_year"))
        month_day = group.find(lambda n: n.has("DateGroup_monthDay"))
        listed_on = None
        if year is not None and month_day is not None:
            y = int(re.sub(r"\D", "", year.text()))
            mo, d = (int(x) for x in month_day.text().strip().split("/"))
            listed_on = date(y, mo, d)
        for a in group.walk():
            if a.tag == "a" and (m := _ARTICLE.search(a.attrs.get("href", ""))):
                out.append(Card(m.group(1), listed_on))
    return list({c.source_id: c for c in out}.values())


def search_path(tag: str, page: int) -> str:
    return f"/search?tags={quote(tag)}&page={page}"


def article_path(source_id: str) -> str:
    return f"/articles/{source_id}"


class Site:
    def __init__(self, client: httpx.Client, interval: float = INTERVAL_SEC,
                 sleep: Callable[[float], None] | None = None, clock: Callable[[], float] | None = None) -> None:
        self.client = client
        self.interval = interval
        self.sleep = sleep or time.sleep
        self.clock = clock or time.monotonic
        self.last: float | None = None

    def _pace(self) -> None:
        if self.last is not None:
            wait = self.interval - (self.clock() - self.last)
            if wait > 0:
                self.sleep(wait)
        self.last = self.clock()

    def login(self, email: str, password: str) -> None:
        self._pace()
        self.client.get(SIGNIN_PAGE)
        self._pace()
        r = self.client.post(SIGNIN, json={"email": email, "password": password},
                             headers={"Accept": "application/json"})
        if r.status_code == LOCKED:
            raise Locked("logmi がログインを 10 分止めている（423）。続けて試さない")
        if r.status_code != httpx.codes.OK:
            raise LoginFailed(f"logmi にログインできない（{r.status_code}）。LOGMI_EMAIL / LOGMI_PASSWORD を確かめる")

    def get(self, path: str) -> bytes:
        self._pace()
        r = self.client.get(path)
        r.raise_for_status()
        return r.content


def client() -> httpx.Client:
    return httpx.Client(base_url=BASE, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SEC,
                        follow_redirects=True)


@dataclass
class Counts:
    pages: int = 0
    listed: int = 0
    ok: int = 0
    truncated: int = 0
    no_code: int = 0
    failed: int = 0

    def add(self, status: Status) -> None:
        setattr(self, status.value, getattr(self, status.value) + 1)

    def line(self) -> str:
        return " ".join(f"{k}={v}" for k, v in vars(self).items())


Log = Callable[[str], None]


@dataclass
class Run:
    site: Site
    db: Session
    engine: Engine
    raw_dir: Path
    log: Log
    counts: Counts = field(default_factory=Counts)

    def __post_init__(self) -> None:
        self.known = transcripts.known(self.db, Source.LOGMI)
        self.tried: set[str] = set()

    def fetch(self, source_id: str) -> None:
        self.tried.add(source_id)
        try:
            html = self.site.get(article_path(source_id))
            status = transcripts.ingest(self.db, self.engine, self.raw_dir, source_id, html, parse)
        except (httpx.HTTPError, ValueError, KeyError, UnicodeDecodeError) as exc:
            self.counts.failed += 1
            self.log(f"logmi failed id={source_id} err={type(exc).__name__}: {exc}")
            return
        self.known[source_id] = status
        self.counts.add(status)
        if status is Status.TRUNCATED:
            self.log(f"logmi truncated id={source_id}")

    def walk(self, tag: str, *, start: int = 1, stop_when_known: bool, since: date = SINCE,
             max_pages: int | None = None) -> None:
        page = start
        while max_pages is None or page < start + max_pages:
            cards = listing(self.site.get(search_path(tag, page)).decode("utf-8"))
            self.counts.pages += 1
            in_range = [c for c in cards if c.listed_on is None or c.listed_on >= since - LISTED_SLACK]
            todo = [c for c in in_range if c.source_id not in self.known]
            self.counts.listed += len(todo)
            for c in todo:
                self.fetch(c.source_id)
            if not in_range or (stop_when_known and not todo):
                return
            page += 1

    def retry_truncated(self) -> None:
        for source_id, status in list(self.known.items()):
            if status is Status.TRUNCATED and source_id not in self.tried:
                self.fetch(source_id)

