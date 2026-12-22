from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from app.db import SessionLocal
from app.models import Statement
from jobs.monthly.ir_monthly_html_r2 import ingest_path, run

MONTHS = {
    "上期(3月～8月)": (3, 4, 5, 6, 7, 8),
    "下期(9月～2月)": (9, 10, 11, 12, 1, 2),
}


def _table(head: tuple[str, str], months: tuple[int, ...], label: tuple[str, str], filled: int) -> str:
    cells = "".join(f"<td>{100 + i}.5</td>" if i < filled else "<td></td>" for i in range(len(months)))
    return (f"<table><tr><th>{head[0]}</th><th>{head[1]}</th>{''.join(f'<th>{m}月</th>' for m in months)}</tr>"
            f"<tr><th>{label[0]}</th><th>{label[1]}</th>{cells}</tr></table>")


FILLER = "<p>注記</p>" * 100


def _halves(year: int, first: int, second: int) -> str:
    tables = [f"<p>{half} (単位:%)</p>" + _table(("", ""), months, ("既存店", "売上高前年同月比"), filled)
              for (half, months), filled in zip(MONTHS.items(), (first, second))]
    return f"<h3>{year}年度(前年比)</h3>" + tables[0] + FILLER + tables[1] + FILLER


def _onward(year: int, first: int, second: int) -> str:
    return _halves(year, first, second) + _halves(year - 1, 6, 6) + _halves(year - 2, 6, 6)


def _mcdonald(year: int, filled: int) -> str:
    return FILLER.join(_table((f"{y}年", "（月）"), tuple(range(1, 13)), ("全店", "売上高（％）"), n) for y, n in ((year, filled), (year - 1, 12)))


def _reparse(tmp_path: Path, code: str, body: str, fy_end: date | None) -> tuple[int, dict | None]:
    if fy_end is not None:
        with SessionLocal() as db:
            db.merge(Statement(disclosure_no=f"{code}-1", code=f"{code}0", disclosed_date=date(2026, 4, 10),
                               fiscal_year_end=fy_end))
            db.commit()
    config = tmp_path / "ir.json"
    config.write_text(json.dumps({"html": [{"code": code, "name": code, "index_url": "https://example.test/ir/"}]}), encoding="utf-8")
    page = tmp_path / "monthly" / code / f"20270405_{code}_月次.html"
    page.parent.mkdir(parents=True)
    page.write_text(f"<html><body>{body}</body></html>", encoding="utf-8")
    rc = run(tmp_path / "monthly", config, reparse=True, today=date(2027, 4, 5))
    sidecar = ingest_path(page)
    return rc, json.loads(sidecar.read_text(encoding="utf-8")) if sidecar.is_file() else None


@pytest.mark.parametrize(("code", "body", "fy_end", "as_of", "months"), [
    ("8016", _onward(2027, 1, 0), date(2027, 2, 28), "2027-03-31", [3]),
    ("8016", _onward(2027, 6, 0), date(2027, 2, 28), "2027-08-31", [3, 4, 5, 6, 7, 8]),
    ("2702", _mcdonald(2027, 1), date(2026, 12, 31), "2027-01-31", [1]),
    ("2702", _mcdonald(2027, 2), date(2026, 12, 31), "2027-02-28", [1, 2]),
    ("2702", _mcdonald(2027, 3), date(2026, 12, 31), "2027-03-31", [1, 2, 3]),
], ids=["8016-mar", "8016-aug", "2702-jan", "2702-feb", "2702-mar"])
def test_year_label_ends_in_the_companys_fiscal_month(tmp_path, code, body, fy_end, as_of, months) -> None:
    rc, sidecar = _reparse(tmp_path, code, body, fy_end)
    assert (rc, sidecar["as_of"], sidecar["months"]) == (0, as_of, months)


def test_year_label_without_a_known_fiscal_month_is_not_guessed(tmp_path) -> None:
    assert _reparse(tmp_path, "7512", _onward(2027, 1, 0).replace("既存店", "企業計"), None) == (1, None)
