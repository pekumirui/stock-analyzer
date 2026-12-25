from __future__ import annotations

import gzip
import io
import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analyzer" / "agent_forecast"))
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import forecast_db
import log_mcp as m
import pit_mcp

from app import corpus
from app.corpus import JST, Document, Source, timely
from app.api import stock_decks
from app.api import stock_filings
from app.db import SessionLocal, engine as stock_engine
from app.main import app
from app.market import briefing_index as bi
from app.models import (
    BriefingDocument, DailyPrice, FredObservation, FredSeries, FxRate, JmtbaRelease, JmtbaValue, MonthlyElement, MonthlyPublication, MonthlyTable,
    MonthlyValue, Statement, Stock, TdnetDisclosure, TdnetPdfDocument, XbrlDocument, XbrlFiling, XbrlSegment, XbrlStdItem,
)
from tests.xbrl.test_tdnet_pdf import make_pdf
from tests.xbrl.test_three_statements import _presentation, seed

NOW = datetime(2026, 1, 1)
FAR = datetime(2100, 1, 1)
MINUTE = timedelta(minutes=1)
SEG = "77770"
ACME = "60360"
M = 1_000_000


def _statement(conn, no: str, day: str, clock: str | None, period: str, fye: str, document: str,
               raw: dict | None = None, **cols) -> None:
    conn.execute(insert(Statement).values(
        disclosure_no=no, code=ACME, disclosed_date=date.fromisoformat(day), disclosed_time=clock, type_of_period=period,
        type_of_document=document, fiscal_year_end=date.fromisoformat(fye), raw_json=json.dumps(raw or {}), **cols,
    ))


def _seed_stock() -> None:
    seed(_presentation)
    with stock_engine.begin() as conn:
        conn.execute(insert(Stock).values(code=SEG, name="セグ"))
        conn.execute(insert(Stock).values(code=ACME, name="テスト技研"))
        for sid, key, label in ((27, "seg_net_sales", "セグメント売上高"), (29, "seg_profit", "セグメント利益")):
            conn.execute(insert(XbrlStdItem).values(id=sid, code=key, statement="SEG", section="segment", label_ja=label,
                                                    display_order=sid, sign="natural", is_required=False))
        for fid, doc_type, pt, end, start, at, sales in (
            (9001, "annual", "FY", date(2025, 3, 31), date(2024, 4, 1), datetime(2025, 6, 20, 15), 1100),
            (9002, "semiannual", "Q2", date(2025, 9, 30), date(2025, 4, 1), datetime(2025, 11, 10, 15), 600),
        ):
            conn.execute(insert(XbrlFiling).values(
                id=fid, code=SEG, source="edinet", doc_id=f"S{fid}", doc_type=doc_type, period_type=pt, fiscal_year_end=end,
                submitted_at=at, raw_path=f"x/{fid}", parse_status="parsed", created_at=NOW,
            ))
            conn.execute(insert(XbrlSegment).values(
                code=SEG, filing_id=fid, std_item_id=27, axis="jpcrp_cor:OperatingSegmentsAxis", member="e:RetailMember",
                member_label_ja="小売事業", member_kind="segment", is_consolidated=True, period_type=pt,
                period_start=start, period_end=end, value=Decimal(sales) * M, unit="JPY", source_fact_id=fid,
                generated_at=NOW,
            ))
        _statement(conn, "20260515500004", "2026-05-15", "15:30:00", "3Q", "2026-06-30", "3QFinancialStatements_Consolidated_JP",
                   raw={"ShOutFY": "28280840", "TrShFY": "989726", "AvgSh": "27291168"},
                   period_end=date(2026, 3, 31), net_sales=19000 * M, operating_profit=4500 * M, fy_net_sales=26500 * M)
        _statement(conn, "20260810500006", "2026-08-10", "16:00:00", "FY", "2026-06-30", "EarnForecastRevision",
                   fy_net_sales=26800 * M, is_revision=True)
        _statement(conn, "20260814500005", "2026-08-14", "15:30:00", "FY", "2026-06-30", "FYFinancialStatements_Consolidated_JP",
                   raw={"ShOutFY": "28280840", "TrShFY": "989726", "AvgSh": "27291154"},
                   period_end=date(2026, 6, 30), net_sales=27000 * M, operating_profit=7000 * M)
        conn.execute(insert(DailyPrice).values(code=ACME, date=date(2026, 10, 29), close=3200.0, market_cap=90000.0,
                                               adj_factor=0.5, ex_rt="1"))
        for day, jpy in ((date(2026, 5, 14), 160.0), (date(2026, 5, 15), 161.0)):
            conn.execute(insert(FxRate).values(date=day, quote="JPY", rate=jpy))
            conn.execute(insert(FxRate).values(date=day, quote="USD", rate=1.1))
        conn.execute(insert(FredSeries).values(series_id="CPIAUCSL", title="CPI", fetched_at=NOW))
        for month, rs, value in ((date(2026, 3, 1), date(2026, 4, 14), 330.0), (date(2026, 4, 1), date(2026, 5, 13), 331.0),
                                 (date(2026, 3, 1), date(2026, 5, 20), 330.5)):
            conn.execute(insert(FredObservation).values(series_id="CPIAUCSL", date=month, realtime_start=rs, value=value))
        seen = datetime(2026, 12, 10, 16, 20)
        for month, stage, created, nxt in (
            ("2026-03", "sokuhou", None, datetime(2026, 5, 15, 15, 0)),
            ("2026-04", "sokuhou", datetime(2026, 5, 15, 10, 55), None),
            ("2026-03", "kakuhou", None, datetime(2026, 6, 2, 23, 59, 59)),
            ("2026-04", "kakuhou", datetime(2026, 5, 25, 14, 49), None),
        ):
            conn.execute(insert(JmtbaRelease).values(month=month, stage=stage, source_url=f"https://x/{stage}{month}.pdf",
                                                     sha256="0" * 64, pdf_created_at=created, next_scheduled_at=nxt,
                                                     first_seen_at=seen))
        for stage, value in (("sokuhou", 188000.0), ("kakuhou", 188967.0)):
            conn.execute(insert(JmtbaValue).values(series_id="jmtba.orders.total", month="2026-04", stage=stage,
                                                   value=value, mom=97.7, yoy=145.1))
        for fid, doc_id, at, html in ((9101, "081220260515500004", datetime(2026, 5, 15, 15, 30), "第3四半期の原文"),
                                      (9102, "081220260814500005", datetime(2026, 8, 14, 15, 30), "通期の原文")):
            conn.execute(insert(XbrlFiling).values(
                id=fid, code=ACME, source="tdnet", doc_id=doc_id, doc_type="quarterly", submitted_at=at,
                title=f"短信 {fid}", raw_path=f"t/{fid}", parse_status="parsed", created_at=NOW,
            ))
            body = f"<p>{html}</p>".encode()
            conn.execute(insert(XbrlDocument).values(filing_id=fid, seq=1, part="qualitative", file_name="q.htm",
                                                     html_gz=gzip.compress(body), bytes=len(body), sha256=f"{fid:064d}",
                                                     created_at=NOW))
        for no, day, clock, html in (("20260810500006", date(2026, 8, 10), "16:00:00", "予想修正の原文"),
                                     ("20260812500007", date(2026, 8, 12), None, "時刻なしの原文")):
            body = f"<p>{html}</p>".encode()
            conn.execute(insert(TdnetPdfDocument).values(
                disclosure_no=no, code=ACME, disclosed_date=day, disclosed_time=clock, title=f"業績予想の修正 {no}", status="ok",
                html_gz=gzip.compress(body), bytes=len(body), sha256=f"{no:0>64}", pages=1, created_at=NOW,
            ))
        for doc_id, pubdate in (("b-q3", "2026-05-15 15:30:00"), ("b-day", "2026-08-14 00:00:00")):
            conn.execute(insert(BriefingDocument).values(source="tdnet", document_id=doc_id, code=ACME, pubdate=pubdate,
                                                         title=f"資料 {doc_id}", rel_path=f"6036/{doc_id}.pdf",
                                                         status="saved", saved_at=NOW))
        conn.execute(insert(MonthlyTable).values(code=ACME, year=2026))
        conn.execute(insert(MonthlyElement).values(code=ACME, year=2026, element="売上高前年比", sort_order=1, unit="yoy_index"))
        for month, value, day in ((4, 101.0, date(2026, 5, 8)), (5, 102.0, date(2026, 6, 5))):
            conn.execute(insert(MonthlyValue).values(code=ACME, year=2026, element="売上高前年比", month=month, value=value))
            conn.execute(insert(MonthlyPublication).values(code=ACME, year=2026, month=month, published_on=day,
                                                           published_time="15:00:00", basis="tdnet", confidence="exact",
                                                           recorded_at=NOW))


def _seed_share(share: Path) -> None:
    e = corpus.open_engine(share / "corpus" / "corpus.db")
    for source, doc_id, at, pt, end, sections in (
        (Source.TDNET, "081220260515500004", "2026-05-15 15:30", "Q3", "2026-03-31", {"results": "今年の第3四半期の経営成績。"}),
        (Source.TDNET, "081220260814500005", "2026-08-14 15:30", "FY", "2026-06-30", {"results": "通期の経営成績。"}),
        (Source.EDINET, "S100DAYONLY", "2026-08-13 00:00", "FY", "2026-06-30", {"BusinessRisksTextBlock": "日付だけの経営成績。"}),
    ):
        corpus.add(e, Document(source, doc_id, ACME, "annual", datetime.fromisoformat(at).replace(tzinfo=JST), "x-1",
                               sections, pt, date.fromisoformat(end)))
    be = bi.open_engine(share / "corpus" / "briefings.db")
    for doc_id, pubdate, text in (("b-q3", "2026-05-15 15:30:00", "受注は好調。"), ("b-day", "2026-08-14 00:00:00", "受注は通期で過去最高。")):
        bi.store_document(
            be, bi.SourceDocument(doc_id, "tdnet", ACME, pubdate, f"資料 {doc_id}", f"6036/{doc_id}.pdf", "local", doc_id),
            [bi.ExtractedPage(1, "通期の見通し", text, len(text), False, 0.0, 0, bi.PAGE_KIND_TEXT_ONLY, False)],
            bi.ExtractedMeta(1, 1, 0, 0, bi.TEXT_STATUS_NATIVE, False, None, None),
        )


@pytest.fixture(scope="module", autouse=True)
def world(tmp_path_factory):
    share = tmp_path_factory.mktemp("pit-mcp-share")
    (share / "corpus").mkdir()
    _seed_stock()
    _seed_share(share)
    patch = pytest.MonkeyPatch()
    patch.setenv("SHARE_ROOT", str(share))
    patch.setattr(m, "_earnings_get", m._earnings_get)
    patch.setattr(m, "call_monthly_api", m.call_monthly_api)
    pit_mcp.route_in_process(m)
    yield share
    patch.undo()


def _locked(at: str | datetime) -> pit_mcp.Locked:
    return pit_mcp.Locked(m, at if isinstance(at, datetime) else datetime.fromisoformat(at))


def _minute_before(at: str) -> datetime:
    return datetime.fromisoformat(at) - MINUTE


PARITY = [
    ("corpus_search", {"query": "経営成績", "code": "6036"}),
    ("corpus_read", {"doc_id": "081220260814500005"}),
    ("briefing_search", {"query": "受注", "code": "6036"}),
    ("briefing_toc", {"code": "6036"}),
    ("briefing_toc", {"document_id": "b-day"}),
    ("briefing_page", {"document_id": "b-day", "page": 1}),
    ("fx_rate", {"date": "2026-05-16", "pair": "USD/JPY"}),
    ("fx_rates", {"from": "2026-05-01", "to": "2026-05-31", "pair": "USD/JPY"}),
    ("macro_list", {}),
    ("macro_series", {"series_id": "CPIAUCSL", "from": "2026-01-01", "to": "2026-12-31"}),
    ("macro_value", {"series_id": "CPIAUCSL", "date": "2026-03-01"}),
    ("macro_series", {"series_id": "jmtba.orders.total", "from": "2026-01-01", "to": "2026-12-31"}),
    ("macro_value", {"series_id": "jmtba.orders.total", "date": "2026-04-01"}),
    ("financial_statements", {"code": "1234", "statement": "BS"}),
    ("financial_statements", {"code": "1234", "statement": "PL", "periods": 3}),
    ("financial_statements", {"code": "1234", "statement": "BS", "detail": "full"}),
    ("segments", {"code": SEG, "years": 2}),
    ("earnings_detail", {"code": "6036"}),
    ("earnings_detail", {"code": "6036", "disclosure_no": "20260515500004"}),
    ("share_actions", {"code": "6036"}),
    ("monthly_list", {}),
    ("monthly_list", {"code": "6036"}),
    ("monthly_get", {"code": "6036", "year": 2026}),
    ("earnings_docs", {"code": "6036"}),
]


def test_pit_tools_are_a_subset_of_the_analyst_tools() -> None:
    assert set(pit_mcp.POLICIES) <= m.ANALYST_TOOLS


def test_every_exposed_tool_has_a_parity_case() -> None:
    assert {name for name, _ in PARITY} == set(pit_mcp.POLICIES)


@pytest.mark.parametrize(("name", "args"), PARITY)
def test_far_future_lock_returns_the_production_text(name: str, args: dict) -> None:
    prod, prod_err = m.call_tool(name, dict(args))
    pit, pit_err = _locked(FAR).call(name, dict(args))
    assert not prod_err, prod
    assert (pit, pit_err) == (prod, prod_err)


LEAKS = [
    ("corpus_search", {"query": "経営成績", "code": "6036"}, "2026-08-14T15:30", "通期の経営成績"),
    ("corpus_search", {"query": "経営成績", "code": "6036"}, "2026-08-13T23:59:59", "日付だけの経営成績"),
    ("corpus_read", {"doc_id": "081220260814500005"}, "2026-08-14T15:30", "通期の経営成績"),
    ("briefing_search", {"query": "受注", "code": "6036"}, "2026-08-14T23:59:59", "過去最高"),
    ("briefing_toc", {"code": "6036"}, "2026-08-14T23:59:59", "b-day"),
    ("briefing_toc", {"document_id": "b-day"}, "2026-08-14T23:59:59", "過去最高"),
    ("briefing_page", {"document_id": "b-day", "page": 1}, "2026-08-14T23:59:59", "過去最高"),
    ("fx_rate", {"date": "2099-12-31", "pair": "USD/JPY"}, "2026-05-15T23:59:59", '"as_of": "2026-05-15"'),
    ("fx_rates", {"from": "2026-05-01", "to": "2099-12-31", "pair": "USD/JPY"}, "2026-05-15T23:59:59", "2026-05-15\t"),
    ("macro_list", {}, "2026-05-14T23:59:59", "2026-04-01\t331"),
    ("macro_series", {"series_id": "CPIAUCSL", "from": "2026-01-01", "to": "2099-12-31"}, "2026-05-21T23:59:59",
     "2026-03-01\t330.5\t2026-05-20"),
    ("macro_value", {"series_id": "CPIAUCSL", "date": "2099-12-31"}, "2026-05-14T23:59:59", '"value": 331.0'),
    ("macro_value", {"series_id": "jmtba.orders.total", "date": "2099-12-31"}, "2026-05-15T15:00", '"value": 188000.0'),
    ("macro_value", {"series_id": "jmtba.orders.total", "date": "2099-12-31"}, "2026-06-02T23:59:59", '"release": "確報"'),
    ("macro_series", {"series_id": "jmtba.orders.total", "from": "2026-01-01", "to": "2099-12-31"}, "2026-06-02T23:59:59",
     "2026-04-01\t188967\t確報"),
    ("financial_statements", {"code": "1234", "statement": "BS"}, "2026-02-10T15:00", "25.12"),
    ("financial_statements", {"code": "1234", "statement": "BS", "detail": "full"}, "2026-02-10T15:00", "25.12"),
    ("segments", {"code": SEG}, "2025-11-10T15:00", "25.09"),
    ("earnings_detail", {"code": "6036"}, "2026-08-14T15:30", "20260814500005"),
    ("earnings_detail", {"code": "6036", "disclosure_no": "20260814500005"}, "2026-08-14T15:30", "20260814500005"),
    ("share_actions", {"code": "6036"}, "2026-10-29T23:59:59", "2026-10-29\t分割・無償割当\t0.5"),
    ("share_actions", {"code": "6036"}, "2026-08-14T15:30", "27,291,154"),
    ("monthly_list", {}, "2026-05-08T15:00", ACME),
    ("monthly_get", {"code": "6036", "year": 2026}, "2026-06-05T15:00", "\t101\t102\t"),
    ("earnings_docs", {"code": "6036"}, "2026-08-14T15:30", "\t081220260814500005\t"),
    ("earnings_docs", {"code": "6036"}, "2026-08-10T16:00", "\t20260810500006\t"),
    ("earnings_docs", {"code": "6036"}, "2026-08-12T23:59:59", "\t20260812500007\t"),
    ("earnings_docs", {"code": "6036"}, "2026-08-14T23:59:59", "\tb-day\t"),
]


def test_every_exposed_tool_has_a_leak_case() -> None:
    assert {name for name, *_ in LEAKS} == set(pit_mcp.POLICIES)


@pytest.mark.parametrize(("name", "args", "at", "marker"), LEAKS)
def test_nothing_newer_than_the_lock_even_by_one_minute(name: str, args: dict, at: str, marker: str) -> None:
    shown, _ = _locked(at).call(name, dict(args))
    assert marker in shown
    before = _minute_before(at)
    hidden, _ = _locked(before).call(name, dict(args))
    assert marker not in hidden
    pushed, _ = _locked(before).call(name, {**args, "as_of": "2100-01-01T00:00"})
    assert pushed == hidden


def test_future_ids_fail_like_ids_that_never_existed() -> None:
    at = _minute_before("2026-08-14T15:30")
    future, future_err = _locked(at).call("corpus_read", {"doc_id": "081220260814500005"})
    missing, missing_err = _locked(at).call("corpus_read", {"doc_id": "081220269999999999"})
    assert future_err and missing_err
    assert future.replace("081220260814500005", "X") == missing.replace("081220269999999999", "X")
    late = _minute_before("2026-08-14T23:59:59")
    for name, args in (("briefing_toc", {"document_id": "{}"}), ("briefing_page", {"document_id": "{}", "page": 1})):
        f, f_err = _locked(late).call(name, {**args, "document_id": "b-day"})
        u, u_err = _locked(late).call(name, {**args, "document_id": "b-none"})
        assert f_err and u_err and f.replace("b-day", "X") == u.replace("b-none", "X")
    detail = _locked(at).call("earnings_detail", {"code": "6036", "disclosure_no": "20260814500005"})
    unknown = _locked(at).call("earnings_detail", {"code": "6036", "disclosure_no": "20991231999999"})
    assert detail == unknown


def test_earnings_docs_doc_id_reads_in_corpus_read() -> None:
    listed, _ = _locked(FAR).call("earnings_docs", {"code": "6036", "since": "2026-01-01"})
    block = listed.split("## 開示\n", 1)[1].split("\n\n", 1)[0].splitlines()
    head = block[0].split("\t")
    rows = (dict(zip(head, ln.split("\t"))) for ln in block[1:])
    row = next(r for r in rows if r["章"] == "results")
    text, is_error = _locked(FAR).call("corpus_read", {"doc_id": row["doc_id"], "section": row["章"]})
    assert not is_error and "通期の経営成績" in text


def test_document_list_is_cut_before_the_limit(monkeypatch) -> None:
    monkeypatch.setattr(stock_filings, "FILINGS_LIMIT", 1)
    monkeypatch.setattr(stock_decks, "DECKS_LIMIT", 1)
    client = TestClient(app)

    def shown(as_of: str | None) -> tuple[list[str], list[str]]:
        docs, decks = (client.get(f"/api/stock/{ACME}/{kind}", params={"as_of": as_of} if as_of else {}).json()[kind]
                       for kind in ("filings", "decks"))
        return [d["doc_id"] for d in docs], [d["document_id"] for d in decks]

    assert shown(None) == (["081220260814500005"], ["b-day"])
    assert shown("2026-05-15T15:30") == (["081220260515500004"], ["b-q3"])


def test_the_document_list_reaches_past_the_screen_limit(monkeypatch) -> None:
    monkeypatch.setattr(stock_filings, "FILINGS_LIMIT", 1)
    text, _ = _locked(FAR).call("earnings_docs", {"code": "6036", "since": "2026-01-01"})
    assert "\t081220260814500005\t" in text and "\t081220260515500004\t" in text


@pytest.mark.parametrize(("at", "filings", "decks"), [
    ("2026-05-15T15:29", 1, 0), ("2026-05-15T15:30", 2, 1), ("2026-08-10T15:59", 3, 1), ("2026-08-10T16:00", 4, 1),
    ("2026-08-14T15:29", 5, 1), ("2026-08-14T15:30", 6, 1), ("2026-08-14T23:59:59", 6, 2),
])
def test_the_count_outside_the_range_is_cut_by_the_lock(at: str, filings: int, decks: int) -> None:
    text, _ = _locked(at).call("earnings_docs", {"code": "6036", "since": "2026-12-01", "as_of": "2100-01-01"})
    assert f"これより前に開示 {filings} 件・説明資料 {decks} 件がある" in text.splitlines()[1]


NEW_KINDS = {
    "20260814500101": "第三者割当による新株式発行に関するお知らせ",
    "20260814500102": "当社システムへの不正アクセスに関するお知らせ",
    "20260814500103": "剰余金の配当に関するお知らせ",
    "20260814500104": "自己株式取得に係る事項の決定に関するお知らせ",
    "20260814500105": "固定資産の取得に関するお知らせ",
    "20260814500106": "2026年6月期 決算補足資料",
}


def test_the_added_kinds_are_read_from_the_minute_they_were_disclosed(world: Path) -> None:
    at = datetime(2026, 8, 14, 15, 30)
    with SessionLocal() as db:
        db.add_all([TdnetDisclosure(disclosure_no=no, code=SEG, disclosed_at=at, title=title, origin="tdnet_list")
                    for no, title in {**NEW_KINDS, "20260814500107": "人事異動に関するお知らせ"}.items()])
        db.commit()
        timely.ingest(corpus.open_engine(world / "corpus" / "corpus.db"), db, timely.notices(db, code=SEG),
                      lambda n: make_pdf("body of", n.no), world / "timely", log=lambda s: None)
    for no, title in NEW_KINDS.items():
        calls = (("corpus_search", {"query": no, "code": SEG}), ("corpus_read", {"doc_id": no}),
                 ("earnings_docs", {"code": SEG, "since": "2026-08-01"}))
        for name, args in calls:
            assert no in _locked(at).call(name, args)[0]
            hidden = _locked(at - MINUTE).call(name, {**args, "as_of": "2100-01-01"})[0]
            assert title not in hidden and f"body of {no}" not in hidden and f"\t{no}\t" not in hidden
    listed = [_locked(t).call("earnings_docs", {"code": SEG, "since": "2026-08-01"})[0] for t in (at - MINUTE, at)]
    assert "その他（" not in listed[0] and "は 1 件で、下の表に出していない" in listed[1]
    assert "人事異動" not in listed[1]


def test_the_default_range_counts_one_year_back_from_the_lock() -> None:
    text, _ = _locked("2026-08-14T15:30").call("earnings_docs", {"code": "6036"})
    assert text.splitlines()[1].startswith("2025-08-14 以降の書類")


@pytest.mark.parametrize(("name", "args"), [
    ("financial_statements", {"code": "1234"}), ("segments", {"code": SEG}), ("earnings_detail", {"code": "6036"}),
    ("monthly_list", {}), ("monthly_get", {"code": "6036", "year": 2026}),
])
def test_production_tools_reject_a_bad_as_of_with_the_same_error_body(name: str, args: dict) -> None:
    text, is_error = m.call_tool(name, {**args, "as_of": "20250207"})
    assert is_error and text.startswith("HTTP 400")
    assert json.loads(text.split("\n", 1)[1]) == {"error": {
        "code": "INVALID_PARAM", "message": "as_of は YYYY-MM-DD か YYYY-MM-DDTHH:MM[:SS][+09:00] です。"}}


def test_dates_and_as_of_from_the_model_are_clamped_to_the_lock() -> None:
    lock = datetime(2026, 5, 15, 12, 0)
    args = pit_mcp.locked_args("fx_rates", {"from": "2026-05-01", "to": "2099-01-01", "as_of": "2099-01-01"}, lock)
    assert args == {"from": "2026-05-01", "to": "2026-05-15", "as_of": "2026-05-15T12:00:00+09:00"}
    text, _ = _locked(lock).call("fx_rate", {"date": "2026-05-15", "pair": "USD/JPY", "as_of": "2100-01-01"})
    assert json.loads(text)["as_of"] == "2026-05-14"
    assert pit_mcp.locked_args("macro_value", {"series_id": "CPIAUCSL", "date": "2099-01-01"}, lock)["date"] == "2026-05-15"
    text, _ = _locked(datetime(2026, 5, 20, 23, 59, 59)).call("macro_value", {"series_id": "CPIAUCSL", "date": "2026-03-01"})
    assert json.loads(text)["value"] == 330.0


def test_only_whitelisted_read_tools_are_listed_and_without_as_of() -> None:
    reply = _locked(FAR).handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    listed = reply["result"]["tools"]
    assert [t["name"] for t in listed] == list(pit_mcp.POLICIES)
    assert all(t["annotations"]["readOnlyHint"] for t in listed)
    assert not any("as_of" in t["description"] or "as_of" in t["inputSchema"].get("properties", {}) for t in listed)
    for name in ("db_query", "db_lookup", "db_schema", "fs_read", "stock_overview", "earnings_day", "market_context",
                 "monthly_put_values", "metrics_query", "app_logs"):
        text, is_error = _locked(FAR).call(name, {})
        assert is_error and text == f"unknown tool: {name}"


def test_stdio_answers_initialize_list_and_call() -> None:
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "monthly_get", "arguments": {"code": "6036", "year": 2026}}},
    ]
    out = io.StringIO()
    pit_mcp.serve(_locked("2026-05-08T15:00"), io.StringIO("\n".join(json.dumps(x) for x in lines) + "\n"), out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r["id"] for r in replies] == [1, 2]
    assert replies[0]["result"]["protocolVersion"] == "2025-06-18"
    body = replies[1]["result"]["content"][0]["text"]
    assert "\t101\t" in body and "\t102\t" not in body


def test_initialize_instructions_list_only_exposed_tools() -> None:
    reply = _locked(FAR).handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
    text = reply["result"]["instructions"]
    assert set(re.findall(r"[a-z][a-z0-9_]*", text)) & m.TOOLS.keys() == set(pit_mcp.POLICIES)
    assert "as_of" not in text
    assert "締切" not in text


def test_share_actions_never_exposes_price_or_market_cap() -> None:
    text, err = _locked("2026-11-01T15:00").call("share_actions", {"code": "6036"})
    assert not err
    assert "2026-10-29\t分割・無償割当\t0.5" in text
    assert "28,280,840" in text and "27,291,154" in text
    assert "3200" not in text and "3,200" not in text and "90000" not in text and "90,000" not in text


def test_every_call_is_recorded_with_kind_ref_and_args(tmp_path: Path) -> None:
    ledger = forecast_db.open_db(tmp_path / "forecasts.db")
    manifest = {"id": "6036_FY_20260630", "code": ACME, "period_type": "FY", "period_end": "2026-06-30",
                "as_of": "2026-08-14T15:29:00", "announced_at": None, "forecast_revision": {"revised": True}}
    run_id = forecast_db.start_run(ledger, forecast_db.put_target(ledger, manifest, "x"), condition="pit_mcp",
                                   vendor="claude", model="sonnet", prompt="p")
    locked = pit_mcp.Locked(m, datetime(2026, 8, 14, 15, 29), ledger, run_id)
    locked.call("corpus_read", {"doc_id": "081220260515500004", "section": "results"})
    locked.call("briefing_page", {"document_id": "b-q3", "page": 1})
    locked.call("monthly_get", {"code": "6036", "year": 2026})
    locked.call("corpus_read", {"doc_id": "081220260814500005"})
    locked.call("db_query", {"sql": "select 1"})
    rows = ledger.execute(
        "SELECT seq, tool, kind, ref_id, sub_ref, args_json, result_chars > 0, is_error FROM forecast_reads "
        "WHERE run_id = ? ORDER BY seq", (run_id,),
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        (1, "corpus_read", "corpus", "081220260515500004", "section=results",
         json.dumps({"doc_id": "081220260515500004", "section": "results"}, ensure_ascii=False), 1, 0),
        (2, "briefing_page", "briefing", "b-q3", "page=1", json.dumps({"document_id": "b-q3", "page": 1}), 1, 0),
        (3, "monthly_get", "monthly", "6036", "year=2026", json.dumps({"code": "6036", "year": 2026}), 1, 0),
        (4, "corpus_read", "corpus", "081220260814500005", None, json.dumps({"doc_id": "081220260814500005"}), 1, 1),
        (5, "db_query", "other", None, None, json.dumps({"sql": "select 1"}), 1, 1),
    ]


def _modern(req_id: int, method: str, params: dict | None = None, version: str = "2026-07-28") -> dict:
    meta = {"io.modelcontextprotocol/protocolVersion": version, "io.modelcontextprotocol/clientCapabilities": {}}
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": {**(params or {}), "_meta": meta}}


def test_stdio_answers_2026_07_28_requests_without_initialize() -> None:
    lines = [
        _modern(1, "server/discover"),
        _modern(2, "tools/list"),
        _modern(3, "tools/call", {"name": "monthly_get", "arguments": {"code": "6036", "year": 2026}}),
        _modern(4, "tools/call", {"name": "db_query", "arguments": {}}),
        _modern(5, "tools/list", version="2099-01-01"),
    ]
    out = io.StringIO()
    pit_mcp.serve(_locked("2026-05-08T15:00"), io.StringIO("\n".join(json.dumps(x) for x in lines) + "\n"), out)
    discover, listed, called, unknown, unsupported = (json.loads(x) for x in out.getvalue().splitlines())

    assert discover["result"]["supportedVersions"] == ["2026-07-28"]
    assert discover["result"]["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "stock-analyzer-pit"
    assert [t["name"] for t in listed["result"]["tools"]] == list(pit_mcp.POLICIES)
    assert {r["resultType"] for r in (discover["result"], listed["result"], called["result"])} == {"complete"}
    assert listed["result"]["cacheScope"] == "private" and listed["result"]["ttlMs"] >= 0
    body = called["result"]["content"][0]["text"]
    assert "\t101\t" in body and "\t102\t" not in body
    assert unknown["error"]["code"] == -32602
    assert unsupported["error"]["code"] == -32022
    assert unsupported["error"]["data"] == {"supported": ["2026-07-28"], "requested": "2099-01-01"}


def test_initialize_never_negotiates_the_2026_07_28_version() -> None:
    reply = _locked(FAR).handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2026-07-28"}})
    assert reply["result"]["protocolVersion"] == "2025-11-25"
