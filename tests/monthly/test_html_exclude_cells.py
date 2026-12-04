from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import app
from jobs.monthly.ir_monthly_html_ingest import Sidecar, ingest_body, run

_WORKMAN_SIDECAR = {
    "code": "7564",
    "months": [4, 5, 6, 7, 8, 9, 10, 11],
    "rows": [
        {
            "element": "全店 売上（％）",
            "unit": "yoy_index",
            "values": {"4": 132.8, "5": 132.9, "6": 95.4, "7": 120.6, "8": 121.6, "9": 126, "10": 105.5, "11": 128.6},
        },
        {
            "element": "全店 客数（％）",
            "unit": "yoy_index",
            "values": {"4": 112, "5": 126.3, "6": 94.1, "7": 108.9, "8": 112.5, "9": 110.7, "10": 99, "11": 114.1},
        },
        {
            "element": "全店 客単価（％）",
            "unit": "yoy_index",
            "values": {"4": 108.9, "5": 105.3, "6": 101.4, "7": 110.8, "8": 108.2, "9": 113.8, "10": 106.6, "11": 112.7},
        },
        {
            "element": "既存店 売上（％）",
            "unit": "yoy_index",
            "values": {"4": 126.4, "5": 126.9, "6": 91.2, "7": 116.3, "8": 117, "9": 120.7, "10": 101.1, "11": 121.9},
        },
        {
            "element": "既存店 客数（％）",
            "unit": "yoy_index",
            "values": {"4": 116.4, "5": 120.3, "6": 89.7, "7": 104.5, "8": 107.8, "9": 106.4, "10": 95, "11": 108.2},
        },
        {
            "element": "既存店 客単価（％）",
            "unit": "yoy_index",
            "values": {"4": 108.6, "5": 105.4, "6": 101.7, "7": 111.4, "8": 108.5, "9": 113.5, "10": 106.4, "11": 112.7},
        },
        {
            "element": "店舗数 開店",
            "unit": "number",
            "values": {"4": 7, "5": 3, "6": 3, "9": 7, "10": 9, "11": 7},
        },
        {
            "element": "店舗数",
            "unit": "number",
            "values": {"4": 1101, "5": 1104, "6": 1107, "7": 1105, "8": 1104, "9": 1111, "10": 1120, "11": 1127},
        },
        {
            "element": "店舗数 閉店",
            "unit": "number",
            "values": {"7": 2, "8": 1},
        },
    ],
    "as_of": "2026-12-01",
}


def _fail(msg: str) -> None:
    raise SystemExit(msg)


def _near(got: Any, want: float, label: str) -> None:
    if isinstance(got, bool) or not isinstance(got, (int, float)) or abs(float(got) - want) > 1e-6:
        _fail(f"{label}: {got!r}")


class _AppClient:
    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.posts: list[tuple[str, dict[str, Any]]] = []

    def post_json(self, url: str, body: dict[str, Any]) -> tuple[int, Any]:
        self.posts.append((url, body))
        response = self.client.post(url[url.find("/api/"):], json=body)
        try:
            payload = response.json()
        except json.JSONDecodeError:
            payload = response.text
        return response.status_code, payload

    def get_json(self, url: str) -> tuple[int, Any]:
        response = self.client.get(url[url.find("/api/"):])
        return response.status_code, response.json()


def _capture(fn: Any) -> tuple[Any, str]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = fn()
    return rc, buf.getvalue()


def _fy(code: str) -> None:
    from app.db import SessionLocal
    from app.models import Statement, Stock

    db = SessionLocal()
    try:
        if db.get(Stock, code) is None:
            db.add(Stock(code=code, name=code))
        disclosure_no = f"{code}-fy-exclude"
        if db.get(Statement, disclosure_no) is None:
            db.add(Statement(
                disclosure_no=disclosure_no,
                code=code,
                disclosed_date=date(2020, 5, 8),
                fiscal_year_end=date(2020, 3, 31),
            ))
        db.commit()
    finally:
        db.close()


def _cell(client: TestClient, code: str, year: int, element: str, month: int) -> Any:
    response = client.get(f"/api/v1/tables/{code}/{year}")
    if response.status_code != 200:
        _fail(f"GET {code} {year}: {response.status_code} {response.text}")
    for row in response.json()["elements"]:
        if row["element"] == element:
            return row["values"][str(month)]
    _fail(f"missing {code} {year} {element}")


def _post(client: TestClient, code: str, body: dict[str, Any], label: str) -> dict[str, Any]:
    response = client.post(f"/api/v1/tables/{code}/ingest", json=body)
    if response.status_code != 200:
        _fail(f"{label}: {response.status_code} {response.text}")
    payload = response.json()
    if not isinstance(payload, dict):
        _fail(f"{label}: {payload!r}")
    return payload


def test_workman_20261201_keeps_april_customers(tmp: Path) -> None:
    client = TestClient(app)
    _fy("75640")
    _fy("26640")
    _post(client, "75640", {
        "months": _WORKMAN_SIDECAR["months"],
        "as_of": "2026-12-01",
        "via": "api",
        "rows": [
            {"element": "全店 客数（％）", "unit": "yoy_index", "values": {"4": 122.0, "5": 1.0}},
            {"element": "全店 売上（％）", "unit": "yoy_index", "values": {"4": 1.0}},
            {"element": "既存店 客数（％）", "unit": "yoy_index", "values": {"4": 1.0}},
        ],
    }, "seed 75640")
    _post(client, "26640", {
        "months": [8],
        "as_of": "2026-12-01",
        "via": "api",
        "rows": [{"element": "全店 売上高", "unit": "number", "values": {"8": 40}}],
    }, "seed 26640")
    dest = tmp / "monthly"
    workman = dest / "7564"
    workman.mkdir(parents=True)
    (workman / "20261201_7564_ワークマン_月次.ingest.json").write_text(
        json.dumps(_WORKMAN_SIDECAR, ensure_ascii=False),
        encoding="utf-8",
    )
    other = dest / "2664"
    other.mkdir()
    (other / "20261201_2664_カワチ薬品_月次.ingest.json").write_text(json.dumps({
        "code": "2664",
        "months": [8],
        "as_of": "2026-12-01",
        "rows": [{"element": "全店 売上高", "unit": "number", "values": {"8": 50}}],
    }, ensure_ascii=False), encoding="utf-8")
    http = _AppClient(client)
    rc, out = _capture(lambda: run(
        dest,
        only=["7564", "2664"],
        ledger_path=tmp / "ledger.json",
        client=http,
        today=date(2026, 12, 2),
    ))
    if rc != 0:
        _fail(out or str(rc))
    by_code = {url.rsplit("/", 2)[-2]: body for url, body in http.posts}
    if set(by_code) != {"7564", "2664"}:
        _fail(f"posts {list(by_code)}")
    customers = next(row for row in by_code["7564"]["rows"] if row["element"] == "全店 客数（％）")
    if customers["values"]["4"] != 112:
        _fail(customers["values"])
    _near(_cell(client, "75640", 2026, "全店 客数(前年比)", 4), 122.0, "held april")
    _near(_cell(client, "75640", 2026, "全店 客数(前年比)", 5), 126.3, "customers may")
    _near(_cell(client, "75640", 2026, "全店 客数(前年比)", 11), 114.1, "customers november")
    _near(_cell(client, "75640", 2026, "全店 売上高(前年比)", 4), 132.8, "sales april")
    _near(_cell(client, "75640", 2026, "全店 売上高(前年比)", 11), 128.6, "sales november")
    _near(_cell(client, "75640", 2026, "既存 客数(前年比)", 4), 116.4, "existing customers")
    _near(_cell(client, "75640", 2026, "店舗数", 11), 1127.0, "stores")
    _near(_cell(client, "26640", 2026, "全店 売上高", 8), 50.0, "other issuer")


def test_api_without_exclude_overwrites_april_customers() -> None:
    client = TestClient(app)
    _fy("75640")
    _post(client, "75640", {
        "months": [4, 5],
        "as_of": "2026-12-01",
        "rows": [{"element": "全店 客数（％）", "unit": "yoy_index", "values": {"4": 122.0, "5": 1.0}}],
    }, "seed overwrite")
    _post(client, "75640", {
        "months": [4, 5],
        "as_of": "2026-12-01",
        "via": "ir_html",
        "rows": [{"element": "全店 客数（％）", "unit": "yoy_index", "values": {"4": 112, "5": 126.3}}],
    }, "html values without exclude")
    _near(_cell(client, "75640", 2026, "全店 客数(前年比)", 4), 112.0, "unheld april")
    _near(_cell(client, "75640", 2026, "全店 客数(前年比)", 5), 126.3, "unheld may")


def test_exclude_keeps_column_year_when_it_is_the_rightmost_value() -> None:
    client = TestClient(app)
    code = "90010"
    _fy(code)
    _post(client, code, {
        "months": [3, 1],
        "as_of": "2026-03-15",
        "rows": [
            {"element": "売上高", "unit": "number", "values": {"3": 10, "1": 1}},
            {"element": "全店 客数(前年比)", "unit": "yoy_index", "values": {"1": 122}},
        ],
    }, "seed wrapped year")
    body = _post(client, code, {
        "months": [3, 1],
        "as_of": "2026-03-15",
        "exclude_cells": [{"year": 2026, "month": 1, "element": "全店 客数(前年比)"}],
        "rows": [
            {"element": "売上高", "unit": "number", "values": {"3": 99}},
            {"element": "全店 客数(前年比)", "unit": "yoy_index", "values": {"3": 50, "1": 112}},
        ],
    }, "exclude rightmost")
    if body.get("mapping") != {"3": 2025, "1": 2026}:
        _fail(body.get("mapping"))
    _near(_cell(client, code, 2025, "売上高", 3), 99.0, "march sales stays 2025")
    _near(_cell(client, code, 2026, "売上高", 1), 1.0, "january sales untouched")
    _near(_cell(client, code, 2026, "全店 客数(前年比)", 1), 122.0, "excluded january")
    _near(_cell(client, code, 2025, "全店 客数(前年比)", 3), 50.0, "march customers stays 2025")
    if _cell(client, code, 2026, "売上高", 3) is not None:
        _fail("march sales must not move to 2026")
    if _cell(client, code, 2026, "全店 客数(前年比)", 3) is not None:
        _fail("march customers must not move to 2026")


def test_exclude_does_not_delete_a_null_cell() -> None:
    client = TestClient(app)
    code = "90020"
    _fy(code)
    _post(client, code, {
        "months": [4, 5],
        "as_of": "2026-05-20",
        "rows": [{"element": "全店 客数(前年比)", "unit": "yoy_index", "values": {"4": 122, "5": 1}}],
    }, "seed null")
    _post(client, code, {
        "months": [4, 5],
        "as_of": "2026-05-20",
        "exclude_cells": [{"year": 2026, "month": 4, "element": "全店 客数(前年比)"}],
        "rows": [{"element": "全店 客数(前年比)", "unit": "yoy_index", "values": {"4": None, "5": 7}}],
    }, "null excluded")
    _near(_cell(client, code, 2026, "全店 客数(前年比)", 4), 122.0, "null must not delete")
    _near(_cell(client, code, 2026, "全店 客数(前年比)", 5), 7.0, "may still writes")


def test_bad_exclude_cells_does_not_post(tmp: Path) -> None:
    cfg = tmp / "ir_monthly.json"
    cfg.write_text(json.dumps({"html": [{
        "code": "7564",
        "exclude_cells": [{"year": 2026, "month": 13, "element": "全店 客数(前年比)"}],
    }]}), encoding="utf-8")
    dest = tmp / "bad"
    folder = dest / "7564"
    folder.mkdir(parents=True)
    (folder / "20261201_7564_ワークマン_月次.ingest.json").write_text(
        json.dumps(_WORKMAN_SIDECAR, ensure_ascii=False),
        encoding="utf-8",
    )

    class _NoPost:
        def __init__(self) -> None:
            self.posts = 0

        def post_json(self, url: str, body: dict[str, Any]) -> tuple[int, Any]:
            self.posts += 1
            return 500, {}

        def get_json(self, url: str) -> tuple[int, Any]:
            return 500, {}

    http = _NoPost()
    rc, out = _capture(lambda: run(
        dest,
        only=["7564"],
        ledger_path=tmp / "bad.json",
        client=http,
        today=date(2026, 12, 2),
        config_path=cfg,
    ))
    if rc != 1 or http.posts:
        _fail(f"rc={rc} posts={http.posts} {out}")
    if "exclude_cells" not in out or "1..12" not in out:
        _fail(out)


def test_pdf_ingest_body_ignores_html_excludes() -> None:
    sidecar = Sidecar(
        code="7564",
        path=Path("20261201_7564_ワークマン_月次.ingest.json"),
        filename_date=date(2026, 12, 1),
        as_of=date(2026, 12, 1),
        months=(4, 5),
        rows=({"element": "全店 客数（％）", "unit": "yoy_index", "values": {"4": 112, "5": 126.3}},),
        sha256="x",
    )
    holds = ((2026, 4, "全店 客数(前年比)"),)
    html = ingest_body(sidecar, exclude_cells=holds)
    if html["exclude_cells"] != [{"year": 2026, "month": 4, "element": "全店 客数(前年比)"}]:
        _fail(html.get("exclude_cells"))
    if html["rows"][0]["values"]["4"] != 112:
        _fail(html["rows"])
    pdf = ingest_body(sidecar, source="tdnet", exclude_cells=holds)
    if "exclude_cells" in pdf or pdf["rows"][0]["values"]["4"] != 112:
        _fail(pdf)
