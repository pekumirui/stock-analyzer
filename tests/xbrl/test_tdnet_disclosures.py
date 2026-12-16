from __future__ import annotations

from datetime import date, datetime
from email.message import Message
from urllib.error import HTTPError

import pytest
from sqlalchemy import delete, select

from app.db import SessionLocal
from app.models import Statement, TdnetDisclosure, TdnetPdfDocument, XbrlFiling
from app.xbrl import disclosures
from app.xbrl.disclosures import Disclosure
from jobs.xbrl import tdnet_list

DAY = date(2026, 12, 14)
COLUMNS = ("disclosure_no", "code", "disclosed_at", "title", "pdf_name", "xbrl_name", "origin")


@pytest.fixture(autouse=True)
def _empty_tables():
    with SessionLocal() as db:
        for model in (TdnetDisclosure, Statement, TdnetPdfDocument, XbrlFiling):
            db.execute(delete(model))
        db.commit()


def _table() -> dict[str, tuple]:
    with SessionLocal() as db:
        rows = db.execute(select(*(getattr(TdnetDisclosure, c) for c in COLUMNS))).all()
    return {r[0]: tuple(r[1:]) for r in rows}


def _row(hhmm: str, code: str, title: str, pdf: str, zip_name: str | None = None, tr: str = "<tr>") -> str:
    xbrl = f'<a class="style002" href="{zip_name}">XBRL</a>' if zip_name else " "
    return (f'{tr}\n<td class="oddnew-L kjTime" noWrap>{hhmm}</td>\n'
            f'<td class="oddnew-M kjCode" noWrap>{code}</td>\n'
            f'<td class="oddnew-M kjName" noWrap>名前</td>\n'
            f'<td class="oddnew-M kjTitle" align="left"><a href="{pdf}" target="_blank">{title}</a></td>\n'
            f'<td class="oddnew-M kjXbrl" noWrap align="center">{xbrl}</td>\n</tr>\n')


def _run_job(monkeypatch, capsys, rows: list[str]) -> str:
    page = f'<html><table id="main-list-table">{"".join(rows)}</table></html>'.encode()

    def fake_get(url: str) -> bytes:
        if url != f"https://www.release.tdnet.info/inbs/I_list_001_{DAY:%Y%m%d}.html":
            raise HTTPError(url, 404, "Not Found", Message(), None)
        return page

    monkeypatch.setattr(tdnet_list, "_get", fake_get)
    monkeypatch.setattr(tdnet_list, "SLEEP_SEC", 0)
    monkeypatch.setattr(tdnet_list, "date_window", lambda days: (DAY, DAY))
    capsys.readouterr()
    assert tdnet_list.main(["1"]) == 0
    return capsys.readouterr().out


TANSHIN = _row("15:30", "19440", "2027年３月期 決算短信", "140120261214557709.pdf", "081220261214557709.zip")
BRIEFING = _row("15:30", "19440", "決算補足資料", "140120261214557710.pdf")
ETF = _row("09:00", "13060", "上場ＥＴＦに関する日々の開示事項", "140120261214557711.pdf")
NO_LINK = _row("10:00", "72030", "リンクの無い行", "")


def test_list_job_stores_every_titled_row_and_skips_rows_without_a_number(monkeypatch, capsys) -> None:
    out = _run_job(monkeypatch, capsys, [TANSHIN, BRIEFING, ETF, NO_LINK])
    assert "listed=4 stored=3 changed=3" in out
    assert "skip 72030" in out
    assert _table() == {
        "20261214557709": ("19440", datetime(2026, 12, 14, 15, 30), "2027年３月期 決算短信",
                           "140120261214557709", "081220261214557709", "tdnet_list"),
        "20261214557710": ("19440", datetime(2026, 12, 14, 15, 30), "決算補足資料",
                           "140120261214557710", None, "tdnet_list"),
        "20261214557711": ("13060", datetime(2026, 12, 14, 9, 0), "上場ＥＴＦに関する日々の開示事項",
                           "140120261214557711", None, "tdnet_list"),
    }


def test_list_job_is_idempotent_and_takes_a_changed_title(monkeypatch, capsys) -> None:
    _run_job(monkeypatch, capsys, [TANSHIN, BRIEFING])
    before = _table()
    assert "changed=0" in _run_job(monkeypatch, capsys, [TANSHIN, BRIEFING])
    assert _table() == before
    renamed = _row("15:30", "19440", "新表題</a><BR><s>旧表題</s>", "140120261214557710.pdf", tr='<tr class="hyodaiUpd">')
    assert "changed=1" in _run_job(monkeypatch, capsys, [TANSHIN, renamed])
    assert _table()["20261214557710"][2] == "新表題"


def _store(*rows: Disclosure) -> int:
    with SessionLocal() as db:
        n = disclosures.store(db, rows)
        db.commit()
    return n


def _d(origin: str, title: str | None, at: datetime, **names) -> Disclosure:
    return disclosures.disclosure("20261214557709", "19440", at, title, origin, **names)


def test_list_row_wins_over_seeded_rows_whichever_comes_first() -> None:
    xbrl = _d("xbrl", "ZIP の表題", datetime(2026, 12, 14, 15, 31), xbrl_name="081220261214557709")
    listed = _d("tdnet_list", "一覧の表題", datetime(2026, 12, 14, 15, 30), pdf_name="140120261214557709")
    late = _d("corpus_timely", "コーパスの表題", datetime(2026, 12, 14, 16, 0), pdf_name="140120261214557799")
    want = {"20261214557709": ("19440", datetime(2026, 12, 14, 15, 30), "一覧の表題",
                               "140120261214557709", "081220261214557709", "tdnet_list")}

    assert _store(xbrl) == 1
    assert _store(listed) == 1
    assert _table() == want
    assert _store(late, xbrl) == 0
    assert _table() == want


def test_a_stronger_seed_replaces_a_weaker_one_and_keeps_its_names() -> None:
    _store(_d("statements", None, datetime(2026, 12, 14, 15, 30)))
    assert _table()["20261214557709"][2] is None
    _store(_d("tdnet_pdf", "PDF の表題", datetime(2026, 12, 14, 15, 30)))
    _store(_d("corpus_timely", "コーパスの表題", datetime(2026, 12, 14, 15, 30), pdf_name="140120261214557709"))
    assert _table()["20261214557709"] == ("19440", datetime(2026, 12, 14, 15, 30), "コーパスの表題",
                                          "140120261214557709", None, "corpus_timely")


def test_numbers_that_are_not_14_digits_are_refused() -> None:
    assert disclosures.disclosure("2026121455770", "19440", datetime(2026, 12, 14), "x", "xbrl") is None
    assert disclosures.from_list_row({"company_code": "19440", "title": "x", "pubdate": "2026-12-14 15:30:00",
                                      "document_url": "https://x/inbs/abc.pdf", "url_xbrl": ""}) is None
