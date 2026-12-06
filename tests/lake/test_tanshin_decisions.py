from __future__ import annotations

import gzip
import json
from datetime import datetime
from pathlib import Path

import httpx
import pandas as pd
import pytest

from app import lake
from app.db import SessionLocal
from app.lake import tanshin
from app.models import XbrlDocument, XbrlFiling
from jobs.lake import tanshin_decisions

QUAL = (
    "<html><head><title>t</title><script>var x = 1;</script></head><body>"
    "<p>{body}</p><table><tr><td>売上高</td><td>1,234</td></tr></table>"
    "<p>今後の見通し　強気</p></body></html>"
)
BLOCKED = {"error": {"code": "safety", "message": "Request blocked due to safety violations (harmful content)."}}


def _seed() -> dict[str, int]:
    db = SessionLocal()
    ids = {}
    try:
        for i, (code, body, part) in enumerate([
            ("11110", "値上げが進んだ", "qualitative"),
            ("22220", "危ない話", "qualitative"),
            ("33330", "前期の話", "qualitative"),
            ("44440", "本表だけ", "attachment"),
        ]):
            f = XbrlFiling(
                code=code, source="tdnet", doc_id=f"d{i}", doc_type="quarterly", period_type="Q2",
                submitted_at=datetime(2026, 11, 10 - i, 15, 0), title="短信", raw_path=f"r{i}.zip",
                parse_status="parsed", created_at=datetime(2026, 11, 10),
            )
            db.add(f)
            db.flush()
            raw = QUAL.format(body=body).encode("utf-8")
            db.add(XbrlDocument(
                filing_id=f.id, seq=1, part=part, file_name="qualitative.htm",
                html_gz=gzip.compress(raw), bytes=len(raw), sha256="0" * 64, created_at=datetime(2026, 11, 10),
            ))
            ids[code] = f.id
        db.commit()
    finally:
        db.close()
    return ids


def _api(seen: list[dict]) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"key": request.headers["x-goog-api-key"], **body})
        if "危ない話" in body["input"]:
            return httpx.Response(400, json=BLOCKED)
        answers = {
            k: {"type": "score", "score": 3.25, "legend": {}, "probabilities": {}, "confidence": 0.8}
            for k in body["questions"]
        }
        return httpx.Response(200, json={"answers": answers, "usage": {"total_tokens": 1}})

    return httpx.Client(transport=httpx.MockTransport(handle))


@pytest.fixture(scope="module")
def ids() -> dict[str, int]:
    return _seed()


def test_job_skips_the_blocked_document_and_writes_the_rest(ids, tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    seen: list[dict] = []

    rc = tanshin_decisions.main(["--since", "2026-11-09", "--dest", str(tmp_path)], client=_api(seen))

    assert rc == 0
    assert len(seen) == 2 and {s["key"] for s in seen} == {"k"}
    first = seen[0]
    assert first["model"] == "gemini-decision-1"
    assert "値上げが進んだ" in first["input"] and "今後の見通し 強気" in first["input"]
    assert "売上高" not in first["input"] and "var x" not in first["input"]
    assert set(first["questions"]) == {"outlook", "pass_through", "cost_burden"}
    assert all(q["type"] == "score" and len(q["criteria"]) == 5 for q in first["questions"].values())
    assert f"rejected key={ids['22220']} code=22220 reason=safety" in capsys.readouterr().out

    got = lake.read(tanshin.SOURCE, pd.Timestamp("2027-01-01", tz="UTC"), root=tmp_path)
    assert set(got["code"]) == {"11110"}
    assert sorted(got["question"]) == ["cost_burden", "outlook", "pass_through"]
    assert set(got["key"]) == {str(ids["11110"])}
    assert set(got["value"]) == {3.25} and set(got["confidence"]) == {0.8}
    assert set(got["available_at"]) == {pd.Timestamp("2026-11-10 15:00", tz="Asia/Tokyo")}


def test_rerun_asks_only_for_documents_not_yet_scored(ids, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    tanshin_decisions.main(["--dest", str(tmp_path), "--limit", "0"], client=_api([]))
    seen: list[dict] = []

    tanshin_decisions.main(["--dest", str(tmp_path), "--limit", "0"], client=_api(seen))

    assert [s["input"] for s in seen] == [tanshin.prose(QUAL.format(body="危ない話"))]
    got = lake.read(tanshin.SOURCE, pd.Timestamp("2027-01-01", tz="UTC"), root=tmp_path)
    assert len(got) == 3 * len(set(got["key"]))


def test_without_a_key_the_job_stops_before_calling_the_api(ids, tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    seen: list[dict] = []

    assert tanshin_decisions.main(["--dest", str(tmp_path)], client=_api(seen)) == 1
    assert seen == [] and "GEMINI_API_KEY" in capsys.readouterr().out


def test_dry_run_counts_without_calling_the_api(ids, tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    seen: list[dict] = []

    assert tanshin_decisions.main(["--dry-run", "--since", "2026-11-09", "--dest", str(tmp_path)], client=_api(seen)) == 0
    assert seen == [] and not any(tmp_path.rglob("*.parquet"))
    assert "未採点 2 件" in capsys.readouterr().out
