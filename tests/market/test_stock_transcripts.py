from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from app import corpus, transcripts
from app.db import SessionLocal
from app.models import Stock
from app.transcripts import logmi

DATA = Path(__file__).resolve().parents[1] / "corpus" / "testdata" / "logmi"


@pytest.fixture
def share(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path))
    with SessionLocal() as db:
        for code, name in (("49720", "綜研化学"), ("59020", "ホッカン")):
            if db.get(Stock, code) is None:
                db.add(Stock(code=code, name=name))
        db.commit()
        engine = corpus.open_engine(tmp_path / "corpus" / "corpus.db")
        for sid, name in (("386313", "386313"), ("386277", "386277_truncated")):
            transcripts.ingest(db, engine, tmp_path / "logmi", sid, (DATA / f"{name}.html").read_bytes(), logmi.parse)
    return tmp_path


def _filings(c, code: str, **params) -> dict[str, dict]:
    r = c.get(f"/api/stock/{code}/filings", params=params)
    assert r.status_code == 200
    return {f["key"]: f for f in r.json()["filings"]}


def test_a_full_transcript_is_a_news_row_at_its_publish_time(c, share) -> None:
    row = _filings(c, "49720")["logmi-386313"]
    assert row == {
        "key": "logmi-386313", "source": "logmi", "disclosure_no": None, "doc_id": "logmi-386313",
        "submitted_at": "2026-12-11 19:00",
        "title": "綜研化学、上期は価格改定やコスト削減で前期比増収増益、通期は過去最高益の見通し、配当予想は135円へ大幅増配"
                 "（2027年3月期第2四半期決算説明）",
        "category": "transcript", "label": "決算説明会", "is_amendment": False, "attribution": "ログミーファイナンス",
        "documents": [], "link": "https://finance.logmi.jp/articles/386313",
    }
    assert "logmi-386313" not in _filings(c, "49720", as_of="2026-12-11T18:59")
    assert "logmi-386313" in _filings(c, "49720", as_of="2026-12-11T19:01")


def test_a_truncated_transcript_is_not_listed(c, share) -> None:
    assert not [k for k in _filings(c, "59020") if k.startswith("logmi-")]
    assert c.get("/api/stock/transcripts/logmi-386277").status_code == 404


def test_the_body_comes_back_section_by_section(c, share) -> None:
    r = c.get("/api/stock/transcripts/logmi-386313")
    assert r.status_code == 200
    body = r.json()
    assert {k: body[k] for k in ("doc_id", "code", "label", "published_at", "held_on", "url", "tags", "subtitle")} == {
        "doc_id": "logmi-386313", "code": "49720", "label": "決算説明会", "published_at": "2026-12-11 19:00:01",
        "held_on": "2026-11-27", "url": "https://finance.logmi.jp/articles/386313", "tags": ["決算説明会"],
        "subtitle": "2027年3月期第2四半期決算説明",
    }
    assert [s["name"] for s in body["sections"]] == [
        "pres-01 2027年3月期 上期実績及び通期見通し", "pres-02 2027年3月期 配当予想", "pres-03 投資・減価償却",
    ]
    assert body["sections"][1]["text"].startswith("次に、2027年3月期の配当予想についてです。")
    assert c.get("/api/stock/transcripts/logmi-386313", params={"as_of": "2026-12-10"}).status_code == 404
    assert c.get("/api/stock/transcripts/logmi-1").status_code == 404
    assert c.get("/api/stock/transcripts/edinet-S100AAAA").status_code == 404


_NODE = r"""
const [path, payload] = [process.argv[1], JSON.parse(process.argv[2])];
function makeEl(){
  return {hidden: true, innerHTML: "", textContent: "", style: {}, dataset: {}, clientWidth: 800,
    classList: {toggle(){}, add(){}, remove(){}, contains(){ return false; }},
    addEventListener(){}, setAttribute(){}, append(){}, appendChild(){},
    querySelector(){ return null; }, querySelectorAll(){ return []; }};
}
const cache = new Map();
global.$ = sel => { if(!cache.has(sel)) cache.set(sel, makeEl()); return cache.get(sel); };
global.document = {querySelector: global.$, querySelectorAll(){ return []; }, addEventListener(){},
  getElementById(id){ return global.$("#" + id); }, createElement(){ return makeEl(); }};
global.window = {addEventListener(){}, innerWidth: 1200, requestAnimationFrame(fn){ fn(); }};
global.location = {hash: ""};
global.localStorage = {getItem(){ return null; }, setItem(){}};
global.__urls = [];
global.api = url => { global.__urls.push(String(url)); return Promise.resolve(payload.body); };
const stock = require(path);
(async () => {
  const rows = stock.stockNewsRows([payload.row], []);
  const host = makeEl(), src = makeEl();
  await stock.mountFilingFrames(host, src, payload.row);
  console.log(JSON.stringify({rows, table: stock.stockNewsTableHtml(rows), urls: global.__urls,
    html: host.innerHTML, src: src.innerHTML, srcHidden: src.hidden}));
})();
"""


def test_the_news_tab_opens_the_transcript_in_app(c, share) -> None:
    row = _filings(c, "49720")["logmi-386313"]
    body = c.get("/api/stock/transcripts/logmi-386313").json()
    body["sections"].append({"name": "qa-01 配当方針について", "text": "質問者：一問目\n回答者：答え"})
    js = Path(__file__).resolve().parents[2] / "static" / "js" / "stock.js"
    out = subprocess.run(["node", "-e", _NODE, str(js), json.dumps({"row": row, "body": body})],
                         capture_output=True, text=True, check=True, timeout=60)
    got = json.loads(out.stdout)
    assert [(r["cat"], r["kind"], r["open"]) for r in got["rows"]] == [("transcript", "決算説明会", "news")]
    assert 'data-id="logmi-386313"' in got["table"] and "data-open" not in got["table"]
    assert got["urls"] == ["/api/stock/transcripts/logmi-386313"]
    assert "<h3>2027年3月期 配当予想</h3><p>次に、2027年3月期の配当予想についてです。</p>" in got["html"]
    assert "<h3>質疑応答：配当方針について</h3><p>質問者：一問目</p><p>回答者：答え</p>" in got["html"]
    assert 'href="https://finance.logmi.jp/articles/386313"' in got["src"] and got["srcHidden"] is False


def test_a_transcript_key_survives_the_news_route() -> None:
    tabs = Path(__file__).resolve().parents[2] / "static" / "js" / "tabs.js"
    src = tabs.read_text(encoding="utf-8")
    head = src[:src.index("function routeArg")]
    script = head + "console.log(JSON.stringify(['49720/news/logmi-386313', '49720/news/t20261211595498']" \
                    ".map(stockRouteArg)));"
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=60)
    assert json.loads(out.stdout) == ["49720/news/logmi-386313", "49720/news/t20261211595498"]
