from __future__ import annotations

import io
import json
import re
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select

from app.db import SessionLocal
from app.market import company_excel as m
from app.models import CompanyExcelUrl, CompanyExcelVersion, TanshinCover
from jobs.market import company_excel as job

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

import log_mcp

INDEX = "https://example.co.jp/ir/"
URL_Q1 = "https://example.co.jp/uploads/2026/09/Dataset-for-FY2027-Q1.xlsx"
URL_Q2 = "https://example.co.jp/uploads/2026/12/Dataset-for-FY2027-Q2.xlsx"


def book(q2_sales: float = 11543.0) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Cover"
    ws["A1"] = "Dataset"
    pl = wb.create_sheet("PL・KPI")
    pl["D2"], pl["F2"] = "FY2026/4", "FY2027/4"
    pl.merge_cells("D2:E2")
    pl.merge_cells("F2:G2")
    for col, q in zip("DEFG", ("Q1", "Q2", "Q1", "Q2")):
        pl[f"{col}3"] = q
    pl["B4"] = "売上高 （百万円）"
    for col, v in zip("DEFG", (10856, 10150, 10443, q2_sales)):
        pl[f"{col}4"] = v
    pl["B5"] = "物流"
    for col, v in zip("DEFG", (17091, 15226, 15127, 16716)):
        pl[f"{col}5"] = v
    pl["B6"] = "テイクレート 物流"
    for col, v in zip("DEFG", (0.284, 0.284, 0.281, 0.28)):
        pl[f"{col}6"] = v
        pl[f"{col}6"].number_format = "0.0%"
    pl["B7"] = "(1) 数値表記は小数点切り捨て"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def issuer(**kw) -> m.Issuer:
    base = {"code": "215A0", "name": "タイミー", "index_url": INDEX,
            "link_re": re.compile(r"/Dataset-for-FY\d{4}-Q[1-4]\.xlsx$"), "published": {}}
    base.update(kw)
    return m.Issuer(**base)


class Site:
    def __init__(self, files: dict[str, bytes], index: str | None = None):
        self.files = files
        self.index = index if index is not None else "".join(f'<a href="{u}">x</a>' for u in files) + '<a href="/a.pdf">'
        self.hits: Counter = Counter()

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.hits[url] += 1
        if url == INDEX:
            return httpx.Response(200, text=self.index)
        if url in self.files:
            return httpx.Response(200, content=self.files[url], headers={"Last-Modified": "Thu, 10 Dec 2026 06:00:00 GMT"})
        return httpx.Response(404)


@pytest.fixture
def share(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path))
    return tmp_path / "company_excel"


def run(site: Site, share: Path, now: datetime, pending_days: int | None = None, **kw) -> list[str]:
    db = SessionLocal()
    try:
        with m.CompanyExcelClient(transport=httpx.MockTransport(site), sleep=lambda s: None) as client:
            return m.ingest(db, client, [issuer(**kw)], share, now=now, pending_days=pending_days)
    finally:
        db.close()


@pytest.fixture(autouse=True)
def _empty():
    db = SessionLocal()
    db.query(CompanyExcelVersion).delete()
    db.query(CompanyExcelUrl).delete()
    db.query(TanshinCover).delete()
    db.commit()
    db.close()
    yield


def call(args: dict) -> str:
    out, err = log_mcp.call_tool("company_excel", args)
    assert not err, out
    return out


def test_sheet_infos_count_the_used_range():
    assert m.sheet_infos(book()) == [m.SheetInfo("Cover", 1, 1), m.SheetInfo("PL・KPI", 7, 7)]


def test_a_sheet_that_declares_the_whole_grid_is_read_quickly(tmp_path):
    wb = load_workbook(io.BytesIO(book()))
    wb["PL・KPI"].cell(row=1048576, column=16384).number_format = "0.0"
    path = tmp_path / "whole.xlsx"
    wb.save(path)
    started = time.monotonic()
    assert m.sheet_infos(path)[1] == m.SheetInfo("PL・KPI", 7, 7)
    assert m.render(path, "PL・KPI", words=["物流"]).splitlines()[-2] == "5\t物流\t17091\t15226\t15127\t16716"
    assert time.monotonic() - started < 5


def test_a_sheet_name_with_trailing_spaces_opens_by_its_trimmed_name(tmp_path):
    wb = Workbook()
    wb.active.title = "連結貸借対照表 "
    wb.active["A1"], wb.active["B1"] = "現金", 100
    path = tmp_path / "space.xlsx"
    wb.save(path)
    assert m.render(path, "連結貸借対照表").splitlines() == ["row\tA\tB", "1\t現金\t100"]


@pytest.mark.parametrize(("data", "message"), [(b"not a workbook", "xlsx として読めない"), (None, "値の入ったシートが無い")])
def test_sheet_infos_refuse_what_cannot_be_read(data, message):
    if data is None:
        out = io.BytesIO()
        Workbook().save(out)
        data = out.getvalue()
    with pytest.raises(m.CompanyExcelError, match=message):
        m.sheet_infos(data)


def test_render_shows_cells_with_their_addresses(tmp_path):
    path = tmp_path / "b.xlsx"
    path.write_bytes(book())
    assert m.render(path, "PL・KPI").splitlines() == [
        "row\tB\tD\tE\tF\tG",
        "2\t\tFY2026/4\t\tFY2027/4\t",
        "3\t\tQ1\tQ2\tQ1\tQ2",
        "4\t売上高 （百万円）\t10856\t10150\t10443\t11543",
        "5\t物流\t17091\t15226\t15127\t16716",
        "6\tテイクレート 物流\t28.4%\t28.4%\t28.1%\t28%",
        "7\t(1) 数値表記は小数点切り捨て\t\t\t\t",
    ]


def test_render_query_keeps_the_header_rows_and_narrows_columns(tmp_path):
    path = tmp_path / "b.xlsx"
    path.write_bytes(book())
    assert m.render(path, "PL・KPI", words=["物流"], cols=(6, 7)).splitlines() == [
        "row\tB\tF\tG",
        "2\t\tFY2027/4\t",
        "3\t\tQ1\tQ2",
        "5\t物流\t15127\t16716",
        "6\tテイクレート 物流\t28.1%\t28%",
    ]
    assert m.render(path, "PL・KPI", rows=(4, 4)).splitlines()[1] == "4\t売上高 （百万円）\t10856\t10150\t10443\t11543"


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"sheet": "BS"}, "sheet 'BS' が無い"),
        ({"sheet": "PL・KPI", "words": ["人件費"]}, "を含む行が無い"),
    ],
)
def test_render_explains_what_it_cannot_show(tmp_path, kw, message):
    path = tmp_path / "b.xlsx"
    path.write_bytes(book())
    sheet = kw.pop("sheet")
    with pytest.raises(ValueError, match=message):
        m.render(path, sheet, **kw)


@pytest.mark.parametrize(
    ("raw", "letters", "want"),
    [("1-60", False, (1, 60)), ("5", False, (5, 5)), ("a-z", True, (1, 26)), ("AA:AL", True, (27, 38)), ("", False, None)],
)
def test_parse_span(raw, letters, want):
    assert m.parse_span(raw, letters=letters) == want


@pytest.mark.parametrize(("raw", "letters"), [("A-B", False), ("1-5", True), ("9-3", False), ("0-3", False)])
def test_parse_span_rejects_bad_ranges(raw, letters):
    with pytest.raises(ValueError):
        m.parse_span(raw, letters=letters)


SEEN = datetime(2026, 12, 12, 16, 40)
PLAIN = "https://example.co.jp/ir/files/factbook.xlsx"


@pytest.mark.parametrize(
    ("published", "url", "text", "want", "rule"),
    [
        (None, PLAIN, "ファクトブック", SEEN, "seen"),
        (None, PLAIN, "2026.10.30 ファクトブック", datetime(2026, 10, 30, 23, 59, 59), "text"),
        (None, PLAIN, "2026年07月15日 財務データ編", datetime(2026, 7, 15, 23, 59, 59), "text"),
        (None, PLAIN, "2026/7/1 更新", datetime(2026, 7, 1, 23, 59, 59), "text"),
        (None, "https://example.co.jp/uploads/2026/09/book.xlsx", "", datetime(2026, 9, 30, 23, 59, 59), "url"),
        (None, "https://example.co.jp/files/2026-02/book.xlsx", "", datetime(2026, 2, 28, 23, 59, 59), "url"),
        (None, "https://example.co.jp/uploads/2026/11/book.xlsx", "2026.11.12 Data", datetime(2026, 11, 12, 23, 59, 59), "text"),
        (None, "https://example.co.jp/uploads/2026/12/book.xlsx", "", SEEN, "seen"),
        (None, PLAIN, "2026年9月30日現在", SEEN, "seen"),
        (None, PLAIN, "2026.13.40", SEEN, "seen"),
        (None, PLAIN, "2027.01.05 次の版", SEEN, "seen"),
        (None, "https://example.co.jp/ir/230511_dg_datasheet.xlsx", "2023.02.10 データシート", SEEN, "seen"),
        (None, "https://example.co.jp/ir/20230511_datasheet.xlsx", "2023.05.11 データシート", datetime(2023, 5, 11, 23, 59, 59), "text"),
        (None, "https://example.co.jp/uploads/2026/09/book.xlsx", "2026.08.20 Data", datetime(2026, 9, 30, 23, 59, 59), "url"),
        ("2026-12-10", PLAIN, "2026.10.30", datetime(2026, 12, 10, 23, 59, 59), "file"),
        ("2026-12-10 15:30", PLAIN, "", datetime(2026, 12, 10, 15, 30), "file"),
    ],
    ids=["no_date", "text_dot", "text_kanji", "text_slash", "url_month", "url_dash", "text_beats_url",
         "url_after_seen", "as_of_is_not_posting", "bad_date", "text_after_seen", "text_before_name_date",
         "text_on_name_date", "text_before_upload_month", "published_day", "published_time"],
)
def test_visible_uses_only_posting_dates_and_never_passes_the_ingest_time(published, url, text, want, rule):
    assert m.visible(published, SEEN, url, text) == (want, rule)


def test_ingest_saves_a_version_per_content_and_keeps_the_file(share):
    site = Site({URL_Q2: book()})
    assert run(site, share, datetime(2026, 12, 10, 16, 40)) == []
    site.files[URL_Q2] = book(q2_sales=11600.0)
    assert run(site, share, datetime(2026, 12, 17, 16, 40)) == []
    assert run(site, share, datetime(2026, 12, 24, 16, 40)) == []
    db = SessionLocal()
    rows = db.execute(select(CompanyExcelVersion).order_by(CompanyExcelVersion.id)).scalars().all()
    db.close()
    assert [(r.file_name, r.visible_at, r.visible_rule, r.uploaded_at) for r in rows] == [
        ("20261210_Dataset-for-FY2027-Q2.xlsx", datetime(2026, 12, 10, 16, 40), "seen", datetime(2026, 12, 10, 15, 0)),
        ("20261217_Dataset-for-FY2027-Q2.xlsx", datetime(2026, 12, 17, 16, 40), "seen", datetime(2026, 12, 10, 15, 0)),
    ]
    assert site.hits[URL_Q2] == 3
    assert sorted(p.name for p in (share / "215A0").iterdir()) == [r.file_name for r in rows]


def test_ingest_dates_a_version_from_the_link_text_and_keeps_it(share):
    site = Site({URL_Q2: book()}, index=f'<a href="{URL_Q2}">2026.12.10 <b>Data set</b></a>')
    assert run(site, share, datetime(2026, 12, 12, 16, 40)) == []
    db = SessionLocal()
    row = db.execute(select(CompanyExcelVersion)).scalar_one()
    url = db.execute(select(CompanyExcelUrl)).scalar_one()
    db.close()
    assert (row.visible_at, row.visible_rule) == (datetime(2026, 12, 10, 23, 59, 59), "text")
    assert url.link_text == "2026.12.10 Data set"


def test_ingest_converts_an_old_xls_and_keeps_both_files(share):
    old = (ROOT / "tests" / "monthly" / "testdata" / "1878_history_1.xls").read_bytes()
    url = "https://example.co.jp/ir/data/history.xls"
    site = Site({url: old})
    assert run(site, share, datetime(2026, 12, 12, 16, 40), link_re=re.compile(r"\.xls$")) == []
    db = SessionLocal()
    row = db.execute(select(CompanyExcelVersion)).scalar_one()
    db.close()
    assert row.file_name == "20261212_history.xls.xlsx"
    assert sorted(p.name for p in (share / "215A0").iterdir()) == ["20261212_history.xls", "20261212_history.xls.xlsx"]
    out = call({"code": "215A", "sheet": "Sheet1", "rows": "3"}).splitlines()[-1]
    assert out.startswith("3\t月\t新規受注高\tキャンセル額")


def test_revisit_moves_only_seen_versions_to_their_posting_date(share):
    site = Site({URL_Q2: book()}, index=f'<a href="{URL_Q2}">Data set</a>')
    run(site, share, datetime(2026, 12, 12, 16, 40))
    site.index = f'<a href="{URL_Q2}">2026.12.10 Data set</a>'

    def revisit(apply: bool) -> list[str]:
        db = SessionLocal()
        try:
            with m.CompanyExcelClient(transport=httpx.MockTransport(site), sleep=lambda s: None) as client:
                return m.revisit_visible(db, client, [issuer()], apply=apply)
        finally:
            db.close()

    def state() -> tuple:
        db = SessionLocal()
        try:
            v = db.execute(select(CompanyExcelVersion)).scalar_one()
            u = db.execute(select(CompanyExcelUrl)).scalar_one()
            return v.visible_at, v.visible_rule, u.link_text
        finally:
            db.close()

    assert revisit(False) == []
    assert state() == (datetime(2026, 12, 12, 16, 40), "seen", "Data set")
    assert revisit(True) == []
    assert state() == (datetime(2026, 12, 10, 23, 59, 59), "text", "2026.12.10 Data set")
    site.index = f'<a href="{URL_Q2}">2026.12.01 Data set</a>'
    assert revisit(True) == []
    assert state()[:2] == (datetime(2026, 12, 10, 23, 59, 59), "text")


@pytest.mark.parametrize(
    ("site", "failed"),
    [
        (Site({URL_Q2: book()}, index='<a href="/a.pdf">'), [INDEX]),
        (Site({URL_Q2: b"old .xls bytes"}), [URL_Q2]),
        (Site({URL_Q2: b"\xd0\xcf\x11\xe0broken"}), [URL_Q2]),
        (Site({}, index=f'<a href="{URL_Q2}">'), [URL_Q2]),
    ],
    ids=["no_link", "not_xlsx", "broken_xls", "http_404"],
)
def test_ingest_fails_without_writing(site, failed, share, capsys):
    assert run(site, share, datetime(2026, 12, 10, 16, 40)) == failed
    assert f"failed={len(failed)}" in capsys.readouterr().out
    db = SessionLocal()
    assert db.scalar(select(func.count()).select_from(CompanyExcelVersion)) == 0
    db.close()


def test_mcp_reads_the_version_seen_at_as_of(share):
    site = Site({URL_Q2: book()})
    run(site, share, datetime(2026, 12, 10, 16, 40))
    site.files[URL_Q2] = book(q2_sales=11600.0)
    run(site, share, datetime(2026, 12, 17, 16, 40))

    listing = call({"code": "215A"}).splitlines()
    assert listing[0].startswith("215A0 20261217_Dataset-for-FY2027-Q2.xlsx")
    assert listing[1] == f"原本 {URL_Q2}"
    assert "PL・KPI\t7\t7" in listing

    now = call({"code": "215A", "sheet": "PL・KPI", "query": "売上高", "cols": "G"}).splitlines()
    assert now[-3:] == ["row\tB\tG", "3\t\tQ2", "4\t売上高 （百万円）\t11600"]
    before = call({"code": "215A", "sheet": "PL・KPI", "query": "売上高", "cols": "G", "as_of": "2026-12-17T16:39"})
    assert before.splitlines()[-1] == "4\t売上高 （百万円）\t11543"

    out, err = log_mcp.call_tool("company_excel", {"code": "215A", "as_of": "2026-12-10T16:39"})
    assert err and "Excel が無い" in out


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"code": "215A", "sheet": "PL"}, "sheet 'PL' が無い"),
        ({"code": "215A", "rows": "a-b"}, "rows は 1-60 の形"),
        ({"code": "7203"}, "72030 の Excel が無い"),
    ],
)
def test_mcp_explains_bad_arguments(args, message, share):
    run(Site({URL_Q2: book()}), share, datetime(2026, 12, 10, 16, 40))
    out, err = log_mcp.call_tool("company_excel", args)
    assert err and message in out


def test_mcp_says_when_the_file_is_missing(share):
    run(Site({URL_Q2: book()}), share, datetime(2026, 12, 10, 16, 40))
    for p in (share / "215A0").iterdir():
        p.unlink()
    out, err = log_mcp.call_tool("company_excel", {"code": "215A"})
    assert err and "読めない（ファイルが無い）" in out


def test_config_loads_and_rejects_bad_entries(tmp_path):
    issuers = m.load_issuers()
    assert issuers and all(len(i.code) == 5 for i in issuers)
    bad = tmp_path / "bad.json"
    for entry, message in [
        ({"code": "215A", "index_url": "http://x", "link_re": "x"}, "index_url"),
        ({"code": "215A", "index_url": INDEX, "link_re": ""}, "link_re or text_re"),
        ({"code": "215A", "index_url": INDEX, "link_re": "x", "published": {URL_Q2: "2026/12/10"}}, "published"),
        ({"code": "215A", "index_url": INDEX, "link_re": "x", "recent_only": "yes"}, "recent_only"),
    ]:
        bad.write_text(json.dumps({"issuers": [entry]}), encoding="utf-8")
        with pytest.raises(ValueError, match=message):
            m.load_issuers(bad)


def test_mercari_picks_the_excel_data_sheet_whatever_its_size_says():
    mercari = next(i for i in m.load_issuers() if i.code == "43850")
    xlsx = "https://pdf.irpocket.com/C4385/xoA3/Laiu/tCmb/WiOK.xlsx"
    csv = "https://pdf.irpocket.com/C4385/xoA3/Laiu/tCmb/vlQ9.csv"
    pdf = "https://pdf.irpocket.com/C4385/xoA3/Laiu/tCmb/jnUI.pdf"
    index = (f'<a href="{pdf}">決算説明資料 <span>（PDF、4,369 KB）</span></a>'
             f'<a href="{xlsx}">Data Sheet (Excel) <span>（XLSX、73 KB）</span><span>（新しいタブで開きます）</span></a>'
             f'<a href="{csv}">Data Sheet (csv) <span>（CSV、22 KB）</span></a>')
    assert list(m.links(index, mercari.index_url, mercari)) == [xlsx]
    assert list(m.links(f'<a href="{xlsx}">Data Sheet (Excel)</a>', mercari.index_url, mercari)) == [xlsx]


def test_job_exit_code_follows_failures(share, monkeypatch):
    site = Site({URL_Q2: book()})
    monkeypatch.setattr(job, "load_issuers", lambda: [issuer()])
    monkeypatch.setattr(job, "CompanyExcelClient",
                        lambda: m.CompanyExcelClient(transport=httpx.MockTransport(site), sleep=lambda s: None))
    assert job.main([]) == 0
    assert (share / "215A0").is_dir()
    assert job.main(["--only", "7203"]) == 0
    site.files[URL_Q1] = b"broken"
    site.index += f'<a href="{URL_Q1}">x</a>'
    assert job.main([]) == 1


def tanshin(at: datetime) -> None:
    db = SessionLocal()
    db.add(TanshinCover(disclosure_no=f"d{at:%Y%m%d%H%M}", code="215A0", disclosed_at=at, source="tdnet_pdf", checked_at=at))
    db.commit()
    db.close()


def test_a_known_url_is_fetched_again_only_after_the_recheck_interval(share):
    site = Site({URL_Q1: book(), URL_Q2: book(q2_sales=11600.0)})
    run(site, share, datetime(2026, 12, 10, 16, 0))
    run(site, share, datetime(2026, 12, 15, 16, 0))
    assert (site.hits[URL_Q1], site.hits[URL_Q2]) == (1, 1)
    url_q3 = URL_Q2.replace("Q2", "Q3")
    site.files[url_q3] = book(q2_sales=12000.0)
    site.index += f'<a href="{url_q3}">x</a>'
    run(site, share, datetime(2026, 12, 15, 17, 0))
    assert (site.hits[URL_Q1], site.hits[url_q3]) == (1, 1)
    run(site, share, datetime(2026, 12, 16, 16, 0))
    assert (site.hits[URL_Q1], site.hits[URL_Q2], site.hits[url_q3]) == (2, 2, 1)


def test_pending_looks_only_after_a_tanshin_and_rechecks_after_20_hours(share):
    site = Site({URL_Q2: book()})
    assert run(site, share, datetime(2026, 12, 10, 16, 0), pending_days=7) == []
    assert site.hits[INDEX] == 0
    tanshin(datetime(2026, 12, 10, 15, 30))
    run(site, share, datetime(2026, 12, 10, 16, 0), pending_days=7)
    run(site, share, datetime(2026, 12, 11, 11, 0), pending_days=7)
    assert (site.hits[INDEX], site.hits[URL_Q2]) == (2, 1)
    run(site, share, datetime(2026, 12, 11, 12, 0), pending_days=7)
    assert site.hits[URL_Q2] == 2
    run(site, share, datetime(2026, 12, 17, 16, 0), pending_days=7)
    run(site, share, datetime(2026, 12, 17, 16, 0))
    assert site.hits[INDEX] == 4


def test_text_re_picks_files_whose_names_say_nothing(share):
    hashed = "https://example.co.jp/ir/files/docs/6623dec5129198438e837aed21043661170b71b0.xlsx"
    other = "https://example.co.jp/ir/files/docs/0a1b2c3d4e5f60718293a4b5c6d7e8f901234567.xlsx"
    site = Site({hashed: book(), other: book(q2_sales=1.0)},
                index=f'<a href="{hashed}"><span>2027年3月期 第2四半期</span> 業績データシート</a><a href="{other}">株主名簿</a>')
    assert run(site, share, datetime(2026, 12, 10, 16, 0), link_re=None, text_re=re.compile("データシート")) == []
    assert (site.hits[hashed], site.hits[other]) == (1, 0)


def test_a_recent_only_list_that_dropped_the_file_is_not_a_failure(share, capsys):
    site = Site({URL_Q2: book()})
    tanshin(datetime(2026, 12, 1, 15, 0))
    assert run(site, share, datetime(2026, 12, 3, 16, 0), pending_days=7, recent_only=True) == []
    site.index = '<a href="/a.pdf">x</a>'
    assert run(site, share, datetime(2026, 12, 20, 22, 40), recent_only=True) == []
    assert "新着だけの一覧に合うリンクが無い（失敗にしない）" in capsys.readouterr().out
    assert run(site, share, datetime(2026, 12, 20, 22, 40)) == [INDEX]


def test_a_recent_only_list_warns_when_no_new_version_follows_a_tanshin(share, capsys):
    site = Site({URL_Q2: book()})
    assert run(site, share, datetime(2026, 11, 20, 16, 0), recent_only=True) == []
    tanshin(datetime(2026, 12, 1, 15, 0))
    site.index = '<a href="/a.pdf">x</a>'
    assert run(site, share, datetime(2026, 12, 6, 22, 40), recent_only=True) == []
    assert run(site, share, datetime(2026, 12, 8, 15, 0), pending_days=7, recent_only=True) == [INDEX]
    assert "短信（2026-12-01 15:00）から 7 日たっても新しい版が無い" in capsys.readouterr().out
    url_q3 = URL_Q2.replace("Q2", "Q3")
    site.files[url_q3] = book(q2_sales=12000.0)
    site.index = f'<a href="{url_q3}">x</a>'
    assert run(site, share, datetime(2026, 12, 13, 22, 40), recent_only=True) == []


def test_itmedia_lists_only_recent_topics_on_its_top_page():
    itmedia = next(i for i in m.load_issuers() if i.code == "21480")
    assert itmedia.recent_only and not any(i.recent_only for i in m.load_issuers() if i.code != "21480")
