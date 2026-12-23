from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

from app.monthly.ingest import (
    apply_issuer_aliases,
    canonicalize_element_label,
    coerce_monthly_storage,
)
from jobs.monthly.html_issuers import parse_issuer
from jobs.monthly.html_monthly import decode_html_bytes, html_document_complete
from jobs.monthly.ir_monthly_html_ingest import run as ingest_run
from jobs.monthly.ir_monthly_html_r2 import (
    HtmlIssuer,
    fetch_issuer,
    ingest_path,
    reparse_issuer,
)

FIXTURE = ROOT / "tests" / "monthly" / "testdata" / "html_3038"
TRUNCATED = FIXTURE / "20261222_truncated.html"
LIVE = FIXTURE / "20261222_live.html"
BODY_END = ROOT / "tests" / "monthly" / "testdata" / "html_7421" / "20261209_body_end.html"
WANT_NOV = {
    ("売上高", "number"): 48506,
    ("売上高(前年比)", "yoy_index"): 102.8,
    ("店舗数", "number"): 1158,
    ("直轄エリア 仕入れ 既存 売上高(前年比)", "yoy_index"): 99.6,
    ("直轄エリア 仕入れ 全店 売上高(前年比)", "yoy_index"): 100.6,
    ("全国 仕入れ 全店 売上高(前年比)", "yoy_index"): 101.8,
}


def _fail(msg: str) -> None:
    raise SystemExit(msg)


def _kobe() -> HtmlIssuer:
    return HtmlIssuer(
        code="3038",
        name="神戸物産",
        index_url="https://example.test/ir/monthly.php",
        title="月次",
        source="html",
        eir_code="3038",
        eir_n=0,
        eir_title_re="月次",
    )


def _stored_november(html: str) -> dict[tuple[str, str], float]:
    got = parse_issuer(html, "3038")
    if got.get("as_of") != "2026-11-30":
        _fail(f"as_of {got.get('as_of')}")
    as_of = date.fromisoformat(str(got["as_of"]))
    out: dict[tuple[str, str], float] = {}
    for row in got.get("rows") or []:
        unit = str(row.get("unit") or "number")
        element = canonicalize_element_label(str(row.get("element") or ""), unit)
        element = apply_issuer_aliases("30380", element, as_of=as_of)
        stored_unit = unit
        raw = (row.get("values") or {}).get("11")
        if raw is None:
            continue
        stored_unit, coerced = coerce_monthly_storage(unit, float(raw))
        if coerced is None:
            continue
        out[(element, stored_unit)] = coerced
    return out


class _FakeClient:
    def __init__(self) -> None:
        self.posts: list[tuple[str, dict[str, Any]]] = []

    def post_json(self, url: str, body: dict[str, Any]) -> tuple[int, Any]:
        self.posts.append((url, body))
        return 200, {
            "code": "30380",
            "fy_end_month": 10,
            "layout": "fiscal",
            "as_of": "2026-11-30",
            "mapping": {"11": 2026},
            "updated": [{"year": 2026, "months": [11]}],
        }

    def get_json(self, url: str) -> tuple[int, Any]:
        return 200, {"code": "30380", "years": [2026]}


def test_truncated_3038_html_is_incomplete() -> None:
    html = decode_html_bytes(TRUNCATED.read_bytes())
    if html_document_complete(html):
        _fail("truncated 3038 html must be incomplete")
    if TRUNCATED.stat().st_size != 40758:
        _fail(f"truncated size {TRUNCATED.stat().st_size}")
    if b"</html>" in TRUNCATED.read_bytes().lower():
        _fail("truncated fixture must lack </html>")


def test_live_3038_html_is_complete() -> None:
    html = decode_html_bytes(LIVE.read_bytes())
    if not html_document_complete(html):
        _fail("live 3038 html must be complete")
    if LIVE.stat().st_size != 55401:
        _fail(f"live size {LIVE.stat().st_size}")


def test_7421_html_ending_with_body_is_saved(tmp: Path) -> None:
    import jobs.monthly.ir_monthly_html_r2 as mod

    body = BODY_END.read_bytes()
    if b"</html" in body.lower() or not body.rstrip().endswith(b"</body>"):
        _fail("7421 fixture must end with </body> and lack </html>")
    registry = mod.load_html_registry(ROOT / "config" / "monthly" / "ir_monthly.json")
    iss = replace(next(i for i in registry if i.code == "7421"), fy_end_month=3)
    dest = tmp / "body-end"
    orig = mod.http_get
    orig_sleep = mod.SLEEP_SEC
    mod.http_get = lambda url, timeout=30.0: body
    mod.SLEEP_SEC = 0
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            got = fetch_issuer(
                iss,
                dest,
                {"74210": ("011", "カッパ・クリエイト")},
                date(2026, 12, 9),
                dry_run=False,
            )
    finally:
        mod.http_get = orig
        mod.SLEEP_SEC = orig_sleep
    if got != (1, 1, 0, 0):
        _fail(f"7421 fetch {got} {buf.getvalue()}")
    jsons = list((dest / "7421").glob("*.ingest.json"))
    if len(jsons) != 1 or not json.loads(jsons[0].read_text(encoding="utf-8")).get("rows"):
        _fail(f"7421 sidecar {jsons}")


def test_7421_html_cut_before_body_end_is_incomplete() -> None:
    html = decode_html_bytes(BODY_END.read_bytes())
    if html_document_complete(html[: html.rindex("</body>")]):
        _fail("7421 html cut before </body> must be incomplete")


def test_parse_truncated_3038_is_rejected() -> None:
    html = decode_html_bytes(TRUNCATED.read_bytes())
    try:
        parse_issuer(html, "3038")
    except ValueError as e:
        if "truncated html" not in str(e):
            _fail(f"expected truncated html, got {e}")
    else:
        _fail("truncated 3038 parse must fail")


def test_parse_live_3038_november_six_cells() -> None:
    html = decode_html_bytes(LIVE.read_bytes())
    got = _stored_november(html)
    missing = [key for key in WANT_NOV if key not in got]
    if missing:
        _fail(f"missing {missing} got={got}")
    for key, want in WANT_NOV.items():
        if got[key] != want:
            _fail(f"{key} {got[key]} != {want}")
    extra = sorted(set(got) - set(WANT_NOV))
    if extra:
        _fail(f"unexpected november cells {extra} got={got}")


def test_fetch_truncated_3038_does_not_save(tmp: Path) -> None:
    import jobs.monthly.ir_monthly_html_r2 as mod

    dest = tmp / "trunc-fetch"
    calls = {"n": 0}
    body = TRUNCATED.read_bytes()

    def fake_get(url: str, timeout: float = 30.0) -> bytes:
        calls["n"] += 1
        return body

    orig = mod.http_get
    orig_sleep = mod.SLEEP_SEC
    mod.http_get = fake_get
    mod.SLEEP_SEC = 0
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            n, s, k, f = fetch_issuer(
                _kobe(),
                dest,
                {"30380": ("011", "神戸物産")},
                date(2026, 12, 22),
                dry_run=False,
            )
    finally:
        mod.http_get = orig
        mod.SLEEP_SEC = orig_sleep
    out = buf.getvalue()
    if (n, s, k, f) != (1, 0, 0, 1):
        _fail(f"truncated fetch {n, s, k, f} {out}")
    if calls["n"] < 2:
        _fail(f"truncated fetch must retry, calls={calls['n']} {out}")
    htmls = list((dest / "3038").glob("*.html")) if (dest / "3038").is_dir() else []
    jsons = list((dest / "3038").glob("*.ingest.json")) if (dest / "3038").is_dir() else []
    if htmls or jsons:
        _fail(f"truncated fetch wrote {htmls} {jsons}")
    if "truncated html" not in out:
        _fail(out)


def test_fetch_retries_truncated_then_saves_live(tmp: Path) -> None:
    import jobs.monthly.ir_monthly_html_r2 as mod

    dest = tmp / "trunc-then-live"
    bodies = [TRUNCATED.read_bytes(), LIVE.read_bytes()]
    calls = {"n": 0}

    def fake_get(url: str, timeout: float = 30.0) -> bytes:
        i = min(calls["n"], len(bodies) - 1)
        calls["n"] += 1
        return bodies[i]

    orig = mod.http_get
    orig_sleep = mod.SLEEP_SEC
    mod.http_get = fake_get
    mod.SLEEP_SEC = 0
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            n, s, k, f = fetch_issuer(
                _kobe(),
                dest,
                {"30380": ("011", "神戸物産")},
                date(2026, 12, 22),
                dry_run=False,
            )
    finally:
        mod.http_get = orig
        mod.SLEEP_SEC = orig_sleep
    out = buf.getvalue()
    if (n, s, k, f) != (1, 1, 0, 0):
        _fail(f"retry then save {n, s, k, f} {out}")
    htmls = list((dest / "3038").glob("*.html"))
    jsons = list((dest / "3038").glob("*.ingest.json"))
    if len(htmls) != 1 or htmls[0].read_bytes() != LIVE.read_bytes():
        _fail(f"saved html {htmls}")
    if len(jsons) != 1:
        _fail(f"saved json {jsons}")
    payload = json.loads(jsons[0].read_text(encoding="utf-8"))
    html = decode_html_bytes(LIVE.read_bytes())
    stored = _stored_november(html)
    if stored != WANT_NOV:
        _fail(f"live sidecar source {stored}")
    if payload.get("as_of") != "2026-11-30":
        _fail(payload)
    names = {(r.get("element"), r.get("unit")) for r in payload.get("rows") or []}
    if ("総店舗数", "number") not in names:
        _fail(f"sidecar missing stores {payload}")


def test_reparse_truncated_3038_does_not_write_sidecar(tmp: Path) -> None:
    dest = tmp / "trunc-reparse"
    html_path = dest / "3038" / "20261222_3038_神戸物産_月次.html"
    html_path.parent.mkdir(parents=True)
    html_path.write_bytes(TRUNCATED.read_bytes())
    buf = io.StringIO()
    with redirect_stdout(buf):
        parsed, skipped, failed = reparse_issuer(_kobe(), dest)
    if (parsed, skipped, failed) != (0, 0, 1):
        _fail(f"reparse {parsed, skipped, failed} {buf.getvalue()}")
    if ingest_path(html_path).is_file():
        _fail("reparse wrote sidecar for truncated html")
    if "truncated html" not in buf.getvalue():
        _fail(buf.getvalue())


def test_ingest_truncated_3038_sidecar_does_not_post(tmp: Path) -> None:
    dest = tmp / "trunc-ingest"
    code_dir = dest / "3038"
    code_dir.mkdir(parents=True)
    html_path = code_dir / "20261222_3038_神戸物産_月次.html"
    html_path.write_bytes(TRUNCATED.read_bytes())
    sidecar = code_dir / "20261222_3038_神戸物産_月次.ingest.json"
    sidecar.write_text(
        json.dumps(
            {
                "code": "3038",
                "months": [11],
                "rows": [
                    {"element": "売上高", "unit": "number", "values": {"11": 48506}},
                    {"element": "売上高", "unit": "yoy_index", "values": {"11": 102.8}},
                ],
                "as_of": "2026-11-30",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    client = _FakeClient()
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = ingest_run(
            dest,
            only=["3038"],
            ledger_path=tmp / "trunc-ledger.json",
            client=client,
            today=date(2026, 12, 22),
        )
    out = buf.getvalue()
    if rc != 1:
        _fail(f"ingest rc {rc} {out}")
    if client.posts:
        _fail(f"truncated sidecar posted {client.posts}")
    if "truncated html" not in out:
        _fail(out)


def test_ingest_live_3038_sidecar_posts(tmp: Path) -> None:
    dest = tmp / "live-ingest"
    code_dir = dest / "3038"
    code_dir.mkdir(parents=True)
    html_path = code_dir / "20261222_3038_神戸物産_月次.html"
    html_path.write_bytes(LIVE.read_bytes())
    html = decode_html_bytes(LIVE.read_bytes())
    payload = parse_issuer(html, "3038")
    sidecar = code_dir / "20261222_3038_神戸物産_月次.ingest.json"
    sidecar.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
    client = _FakeClient()
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = ingest_run(
            dest,
            only=["3038"],
            ledger_path=tmp / "live-ledger.json",
            client=client,
            today=date(2026, 12, 22),
        )
    out = buf.getvalue()
    if rc != 0:
        _fail(f"live ingest rc {rc} {out}")
    if len(client.posts) != 1:
        _fail(f"live ingest posts {client.posts} {out}")
    rows = client.posts[0][1].get("rows") or []
    if len(rows) != 6:
        _fail(f"live ingest rows {rows}")
