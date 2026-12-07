from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import insert

from app import corpus
from app.corpus import JST, Document, Source
from app.db import engine as stock_engine
from app.market import briefing_index as bi
from app.models import (
    BriefingDocument, DailyPrice, MonthlyElement, MonthlyPublication, MonthlyTable, MonthlyValue, Statement, Stock, XbrlFiling,
    XbrlFinancial, XbrlSegment, XbrlStdItem,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "analyzer" / "agent_forecast"))
import pit

CODE = "60360"
NOW = datetime(2026, 12, 1)
ITEMS = {1: ("net_sales", "PL", "売上高"), 2: ("operating_income", "PL", "営業利益"), 3: ("total_assets", "BS", "総資産"),
         4: ("eps_basic", "OTHER", "EPS"), 5: ("seg_sales", "SEG", "セグメント売上")}
ONE_MINUTE = timedelta(minutes=1)


def _at(raw: str) -> datetime:
    return datetime.fromisoformat(raw)


def _filing(conn, fid: int, source: str, doc_id: str, doc_type: str, period_type: str, period_end: str, at: str,
            *, amendment: bool = False) -> None:
    conn.execute(insert(XbrlFiling).values(
        id=fid, code=CODE, source=source, doc_id=doc_id, doc_type=doc_type, period_type=period_type,
        fiscal_year_end=date.fromisoformat(period_end), submitted_at=_at(at), is_amendment=amendment,
        raw_path=f"{source}:{doc_id}", parse_status="parsed", created_at=NOW,
    ))


def _value(conn, fid: int, item: int, start: str | None, end: str, yen: float, period_type: str, *, unit: str = "JPY") -> None:
    conn.execute(insert(XbrlFinancial).values(
        code=CODE, filing_id=fid, std_item_id=item, is_consolidated=False, period_type=period_type,
        period_start=date.fromisoformat(start) if start else None, period_end=date.fromisoformat(end), value=yen,
        unit=unit, value_kind="actual", range_side="point", target_period=period_type, generated_at=NOW,
    ))


def _statement(conn, no: str, day: str, clock: str, period: str, fye: str, *, document: str = "FYFinancialStatements",
               **cols) -> None:
    conn.execute(insert(Statement).values(
        disclosure_no=no, code=CODE, disclosed_date=date.fromisoformat(day), disclosed_time=clock, type_of_period=period,
        type_of_document=document, fiscal_year_end=date.fromisoformat(fye), raw_json="{}", **cols,
    ))


def _seed_stock(share: Path) -> None:
    m = 1_000_000
    with stock_engine.begin() as conn:
        conn.execute(insert(Stock).values(code=CODE, name="テスト技研"))
        for i, (code, statement, label) in ITEMS.items():
            conn.execute(insert(XbrlStdItem).values(id=i, code=code, statement=statement, label_ja=label,
                                                    display_order=i, sign="natural", is_required=False))
        _filing(conn, 1, "tdnet_pdf", "20250515500001", "quarterly", "Q3", "2025-03-31", "2025-05-15 15:30:00")
        _value(conn, 1, 1, "2024-07-01", "2025-03-31", 18000 * m, "Q3")
        _value(conn, 1, 2, "2024-07-01", "2025-03-31", 4000 * m, "Q3")
        _value(conn, 1, 3, None, "2025-03-31", 30000 * m, "Q3")
        _filing(conn, 2, "tdnet_pdf", "20250814500002", "annual", "FY", "2025-06-30", "2025-08-14 15:30:00")
        _value(conn, 2, 1, "2024-07-01", "2025-06-30", 25000 * m, "FY")
        _value(conn, 2, 2, "2024-07-01", "2025-06-30", 6000 * m, "FY")
        _filing(conn, 3, "tdnet_pdf", "20250820500003", "annual", "FY", "2025-06-30", "2025-08-20 10:00:00", amendment=True)
        _value(conn, 3, 1, "2024-07-01", "2025-06-30", 25100 * m, "FY")
        _filing(conn, 4, "tdnet_pdf", "20260515500004", "quarterly", "Q3", "2026-03-31", "2026-05-15 15:30:00")
        _value(conn, 4, 1, "2025-07-01", "2026-03-31", 19000 * m, "Q3")
        _value(conn, 4, 2, "2025-07-01", "2026-03-31", 4500 * m, "Q3")
        _value(conn, 4, 1, "2024-07-01", "2025-03-31", 17500 * m, "Q3")
        _filing(conn, 5, "tdnet", "081220260814500005", "annual", "FY", "2026-06-30", "2026-08-14 15:30:00")
        _value(conn, 5, 1, "2025-07-01", "2026-06-30", 27000 * m, "FY")
        _value(conn, 5, 2, "2025-07-01", "2026-06-30", 7000 * m, "FY")
        _value(conn, 5, 4, "2025-07-01", "2026-06-30", 300.0, "FY", unit="JPYPerShares")
        for fid, end, yen in ((1, "2025-03-31", 100), (4, "2026-03-31", 120), (5, "2026-06-30", 999)):
            conn.execute(insert(XbrlSegment).values(
                code=CODE, filing_id=fid, std_item_id=5, axis="a", member="m:A", member_label_ja="A事業", member_kind="segment",
                is_consolidated=False, period_type="Q3", period_start=date.fromisoformat(end) - timedelta(days=270),
                period_end=date.fromisoformat(end), value=yen * m, unit="JPY", generated_at=NOW,
            ))
        _statement(conn, "20250515500001", "2025-05-15", "15:30:00", "3Q", "2025-06-30", period_end=date(2025, 3, 31), eps=150.0)
        _statement(conn, "20260515500004", "2026-05-15", "15:30:00", "3Q", "2026-06-30", period_end=date(2026, 3, 31),
                   fy_net_sales=26500 * m, fy_operating_profit=6500 * m, eps=160.0)
        _statement(conn, "20250814500002", "2025-08-14", "15:30:00", "FY", "2025-06-30", period_end=date(2025, 6, 30),
                   eps=310.0)
        conn.execute(insert(DailyPrice).values(code=CODE, date=date(2025, 7, 1), close=1000.0, ex_rt="1"))
        _statement(conn, "20260810500006", "2026-08-10", "16:00:00", "FY", "2026-06-30", document="EarnForecastRevision",
                   fy_net_sales=26800 * m, fy_operating_profit=6600 * m, is_revision=True)
        _statement(conn, "20260814500005", "2026-08-14", "15:30:00", "FY", "2026-06-30", eps=300.0)
        conn.execute(insert(MonthlyTable).values(code=CODE, year=2026))
        conn.execute(insert(MonthlyElement).values(code=CODE, year=2026, element="売上高前年比", sort_order=1, unit="yoy_index"))
        for month, value in ((4, 101.0), (5, 102.0), (6, 103.0)):
            conn.execute(insert(MonthlyValue).values(code=CODE, year=2026, element="売上高前年比", month=month, value=value))
        conn.execute(insert(MonthlyPublication).values(code=CODE, year=2026, month=4, published_on=date(2026, 5, 8),
                                                       published_time="15:00:00", basis="tdnet", confidence="exact", recorded_at=NOW))
        conn.execute(insert(MonthlyPublication).values(code=CODE, year=2026, month=5, published_on=date(2026, 6, 5),
                                                       basis="ir_page", confidence="exact", recorded_at=NOW))
        conn.execute(insert(MonthlyPublication).values(code=CODE, year=2026, month=6, basis="unknown", confidence="unknown",
                                                       unknown_reason="no_source", recorded_at=NOW))
        for doc_id, pubdate in (("b-q3", "2026-05-15 15:30:00"), ("b-day", "2026-05-20 00:00:00")):
            conn.execute(insert(BriefingDocument).values(
                source="tdnet", document_id=doc_id, code=CODE, pubdate=pubdate, title=f"資料 {doc_id}",
                rel_path=f"6036/{doc_id}.pdf", status="saved", storage="local", sha256=doc_id, saved_at=NOW,
            ))
            (share / "briefing" / "6036").mkdir(parents=True, exist_ok=True)
            (share / "briefing" / "6036" / f"{doc_id}.pdf").write_bytes(b"%PDF-1.4 " + doc_id.encode())


def _seed_corpus(path: Path) -> None:
    e = corpus.open_engine(path)

    def add(source: Source, doc_id: str, at: str, period_type: str, period_end: str, sections: dict[str, str]) -> None:
        corpus.add(e, Document(source, doc_id, CODE, "annual", datetime.fromisoformat(at).replace(tzinfo=JST), "x-1",
                               sections, period_type, date.fromisoformat(period_end)))

    add(Source.TDNET, "20250515500001", "2025-05-15 15:30", "Q3", "2025-03-31", {"results": "前年の第3四半期の経営成績。"})
    add(Source.EDINET, "S100AAAA", "2025-09-25 16:00", "FY", "2025-06-30", {"BusinessRisksTextBlock": "有報の事業等のリスク。"})
    add(Source.TDNET, "081220260515500004", "2026-05-15 15:30", "Q3", "2026-03-31", {"results": "今年の第3四半期の経営成績。"})
    add(Source.TDNET, "20260515500004", "2026-05-15 15:30", "Q3", "2026-03-31", {"qualitative": "PDF から読んだ同じ短信。"})
    add(Source.TDNET, "081220260814500005", "2026-08-14 15:30", "FY", "2026-06-30", {"results": "通期の経営成績。"})


@pytest.fixture(scope="module")
def share(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("pit-share")
    _seed_stock(root)
    _seed_corpus(root / "corpus.db")
    bi_engine = bi.open_engine(root / "briefings.db")
    bi.store_document(
        bi_engine, bi.SourceDocument("b-q3", "tdnet", CODE, "2026-05-15 15:30:00", "資料 b-q3", "6036/b-q3.pdf", "local", "b-q3"),
        [bi.ExtractedPage(1, "通期の見通し", "受注は好調。", 6, False, 0.0, 0, bi.PAGE_KIND_TEXT_ONLY, False)],
        bi.ExtractedMeta(1, 1, 0, 0, bi.TEXT_STATUS_NATIVE, False, None, None),
    )
    return root


def _build(share: Path, tmp_path: Path, as_of: str, *, period_type: str = "FY", period_end: str = "2026-06-30") -> Path:
    src = pit.Sources(Path(stock_engine.url.database), share / "corpus.db", share / "briefings.db", share / "briefing")
    target = pit.Target(CODE, period_type, date.fromisoformat(period_end), pit.parse_as_of(as_of))
    pit.build(target, src, tmp_path, years=0)
    return tmp_path / target.id


def _fin(base: Path) -> dict:
    return json.loads((base / "inputs" / "data" / "financials.json").read_text())


def _cum(fin: dict, start: str, end: str) -> dict | None:
    return next((c["values"] for c in fin["cumulative"] if c["period_start"] == start and c["period_end"] == end), None)


def _text_files(base: Path) -> list[str]:
    root = base / "inputs" / "data" / "text"
    return sorted(p.read_text() for p in root.rglob("*.txt")) if root.exists() else []


def _minute_before(at: str) -> str:
    return (datetime.fromisoformat(at) - ONE_MINUTE).isoformat()


def test_financials_leave_out_a_filing_one_minute_after_as_of(share: Path, tmp_path: Path) -> None:
    before = _fin(_build(share, tmp_path / "a", _minute_before("2026-05-15T15:30")))
    at = _fin(_build(share, tmp_path / "b", "2026-05-15T15:30"))
    assert _cum(before, "2025-07-01", "2026-03-31") is None
    assert _cum(at, "2025-07-01", "2026-03-31")["net_sales"] == 19000.0
    assert all(c["period_end"] <= "2026-03-31" for c in at["cumulative"])
    assert [s["period_end"] for s in before["segments"]] == ["2025-03-31"]


def test_later_tanshin_prior_year_column_is_used_only_after_it_is_out(share: Path, tmp_path: Path) -> None:
    before = _fin(_build(share, tmp_path / "a", _minute_before("2026-05-15T15:30")))
    at = _fin(_build(share, tmp_path / "b", "2026-05-15T15:30"))
    assert _cum(before, "2024-07-01", "2025-03-31")["net_sales"] == 18000.0
    assert _cum(at, "2024-07-01", "2025-03-31")["net_sales"] == 17500.0


def test_amended_tanshin_replaces_the_original_only_after_it_is_out(share: Path, tmp_path: Path) -> None:
    before = _fin(_build(share, tmp_path / "a", _minute_before("2025-08-20T10:00")))
    at = _fin(_build(share, tmp_path / "b", "2025-08-20T10:00"))
    assert _cum(before, "2024-07-01", "2025-06-30")["net_sales"] == 25000.0
    assert _cum(at, "2024-07-01", "2025-06-30")["net_sales"] == 25100.0
    assert [d["amendment"] for d in at["cumulative"][-1]["docs"]] == [False, True]


def test_after_close_disclosure_is_out_of_a_same_day_as_of(share: Path, tmp_path: Path) -> None:
    base = _build(share, tmp_path, _minute_before("2026-08-14T15:30"))
    fin = _fin(base)
    assert _cum(fin, "2025-07-01", "2026-06-30") is None
    assert "20260814500005" not in {s["disclosure_no"] for s in fin["summaries"]}
    assert "通期の経営成績。" not in _text_files(base)


def test_forecast_revision_and_summaries_are_cut_by_disclosure_time(share: Path, tmp_path: Path) -> None:
    before = _fin(_build(share, tmp_path / "a", _minute_before("2026-08-10T16:00")))
    at = _fin(_build(share, tmp_path / "b", "2026-08-10T16:00"))
    assert [s["disclosure_no"] for s in before["summaries"]] == ["20250515500001", "20250814500002", "20260515500004"]
    assert at["summaries"][-1]["revision"] is True
    assert at["summaries"][-1]["forecasts"] == [
        {"fiscal_year_end": "2026-06-30", "span": "FY", "net_sales": 26800.0, "operating_profit": 6600.0},
    ]


def test_texts_are_cut_by_available_at_and_zip_wins_over_pdf(share: Path, tmp_path: Path) -> None:
    before = _build(share, tmp_path / "a", _minute_before("2026-05-15T15:30"))
    at = _build(share, tmp_path / "b", "2026-05-15T15:30")
    assert _text_files(before) == ["前年の第3四半期の経営成績。", "有報の事業等のリスク。"]
    assert _text_files(at) == ["今年の第3四半期の経営成績。", "前年の第3四半期の経営成績。", "有報の事業等のリスク。"]
    index = json.loads((at / "inputs" / "data" / "text" / "index.json").read_text())
    assert [(p["series"], p["period_end"], p["prev_period_end"]) for p in index["yoy"]] == [("results", "2026-03-31", "2025-03-31")]
    assert json.loads((before / "inputs" / "data" / "text" / "index.json").read_text())["yoy"] == []


def test_monthly_months_are_cut_by_publication_and_undated_months_never_enter(share: Path, tmp_path: Path) -> None:
    def months(as_of: str) -> dict:
        path = _build(share, tmp_path / as_of.replace(":", ""), as_of) / "inputs" / "data" / "monthly.json"
        return json.loads(path.read_text())["series"][0]["values"] if path.exists() else {}

    assert months(_minute_before("2026-05-08T15:00")) == {}
    assert months("2026-05-08T15:00") == {"2026-04": 101.0}
    assert months("2026-06-05T23:58") == {"2026-04": 101.0}
    assert months("2026-06-05T23:59:59") == {"2026-04": 101.0, "2026-05": 102.0}
    assert months("2026-12-01T00:00") == {"2026-04": 101.0, "2026-05": 102.0}


def test_briefings_are_cut_by_pubdate_and_a_date_only_pubdate_counts_as_end_of_day(share: Path, tmp_path: Path) -> None:
    def titles(as_of: str) -> list[str]:
        path = _build(share, tmp_path / as_of.replace(":", ""), as_of) / "inputs" / "data" / "briefing" / "index.json"
        return [d["title"] for d in json.loads(path.read_text())] if path.exists() else []

    assert titles(_minute_before("2026-05-15T15:30")) == []
    assert titles("2026-05-15T15:30") == ["資料 b-q3"]
    assert titles("2026-05-20T12:00") == ["資料 b-q3"]
    assert titles("2026-05-21T00:00") == ["資料 b-q3", "資料 b-day"]
    base = _build(share, tmp_path / "pages", "2026-05-15T15:30")
    doc = json.loads((base / "inputs" / "data" / "briefing" / "index.json").read_text())[0]
    assert (base / "inputs" / "data" / "briefing" / doc["pdf"]).read_bytes() == b"%PDF-1.4 b-q3"
    assert "受注は好調。" in (base / "inputs" / "data" / "briefing" / doc["text"]).read_text()


def test_answer_stays_outside_inputs_with_actual_and_baselines(share: Path, tmp_path: Path) -> None:
    base = _build(share, tmp_path, _minute_before("2026-08-14T15:30"))
    actual = json.loads((base / "answer" / "actual.json").read_text())
    assert actual["announced_at"] == "2026-08-14 15:30"
    assert actual["standalone"] == {"values": {"net_sales": 8000.0, "operating_income": 2500.0, "eps": 140.0}, "excluded": {}}
    assert actual["baselines"]["company_forecast"]["values"] == {"net_sales": 7800.0, "operating_income": 2100.0}
    prior = actual["baselines"]["prior_year"]
    assert prior["values"] == {"net_sales": 7600.0, "operating_income": 2000.0}
    assert list(prior["excluded"]) == ["eps"] and "2025-07-01" in prior["excluded"]["eps"]
    assert "prices" not in actual
    inputs = "\n".join(p.read_text(errors="ignore") for p in (base / "inputs").rglob("*") if p.is_file())
    assert "27000" not in inputs and "081220260814500005" not in inputs
    assert not any(p.is_symlink() for p in (base / "inputs").rglob("*"))


def test_find_targets_lists_first_tanshin_after_the_cutoff_with_as_of_one_minute_before() -> None:
    with pit.connect(Path(stock_engine.url.database)) as con:
        targets = pit.find_targets(con, datetime(2025, 8, 1))
    assert [(t.period_type, t.period_end.isoformat(), t.as_of.isoformat()) for t in targets] == [
        ("FY", "2025-06-30", "2025-08-14T15:29:00"),
        ("Q3", "2026-03-31", "2026-05-15T15:29:00"),
        ("FY", "2026-06-30", "2026-08-14T15:29:00"),
    ]


def test_prior_year_eps_is_left_out_when_a_split_comes_after_the_prior_year_disclosure(share: Path, tmp_path: Path) -> None:
    base = _build(share, tmp_path, _minute_before("2026-05-15T15:30"), period_type="Q3", period_end="2026-03-31")
    prior = json.loads((base / "answer" / "actual.json").read_text())["baselines"]["prior_year"]
    assert "2025-07-01" in prior["excluded"]["eps"]
    assert "eps" not in prior["values"]


def test_forecast_revision_between_the_previous_quarter_and_as_of_is_flagged(share: Path, tmp_path: Path) -> None:
    def flag(as_of: str) -> dict:
        return json.loads((_build(share, tmp_path / as_of.replace(":", ""), as_of) / "manifest.json").read_text())["forecast_revision"]

    assert flag(_minute_before("2026-08-10T16:00")) == {
        "previous_announcement": "2026-05-15 15:30", "revisions": [], "revised": False,
    }
    after = flag("2026-08-14T15:29")
    assert after["revised"] is True
    assert after["revisions"] == [{"disclosed_at": "2026-08-10 16:00", "disclosure_no": "20260810500006"}]


def _forecasts(*spans: tuple[str, dict]) -> list[dict]:
    return [{"disclosed_at": f"2026-0{i + 1}-01 15:00", "disclosure_no": str(i),
             "forecasts": [{"fiscal_year_end": "2027-03-31", "span": span, **values}]} for i, (span, values) in enumerate(spans)]


PREV = {"period_end": "2026-06-30", "consolidated": True, "values": {"net_sales": 100.0, "operating_income": 10.0, "eps_basic": 5.0}}


@pytest.mark.parametrize(("period_type", "spans", "expected"), [
    ("FY", [("FY", {"net_sales": 500.0}), ("FY", {"net_sales": 520.0, "operating_profit": 50.0})],
     {"net_sales": 420.0, "operating_income": 40.0}),
    ("Q2", [("FY", {"net_sales": 500.0}), ("H1", {"net_sales": 230.0, "eps": 12.0})], {"net_sales": 130.0, "eps": 7.0}),
    ("Q2", [("FY", {"net_sales": 500.0})], None),
    ("Q1", [("FY", {"net_sales": 500.0}), ("H1", {"net_sales": 230.0})], None),
    ("Q3", [("FY", {"net_sales": 500.0}), ("H1", {"net_sales": 230.0})], None),
])
def test_company_forecast_baseline_only_where_a_subtraction_decides_the_quarter(period_type, spans, expected) -> None:
    target = pit.Target(CODE, period_type, date(2026, 9, 30), datetime(2026, 10, 30))
    got = pit.forecast_baseline(target, "2026-04-01", PREV, _forecasts(*spans), {})
    assert got["values"] == expected
    assert expected is not None or got["reason"]


@pytest.mark.parametrize(("splits", "prev_shares", "cur_shares", "prev_consolidated", "expected"), [
    ([], 1_000_000, 1_010_000, True, set()),
    ([date(2026, 8, 1)], None, None, True, {"eps"}),
    ([date(2026, 5, 1), date(2026, 12, 1)], None, None, True, set()),
    ([], 1_000_000, 2_000_000, True, {"eps"}),
    ([], None, None, False, {"all"}),
])
def test_broken_difference_marks_splits_and_consolidation_changes(splits, prev_shares, cur_shares, prev_consolidated, expected) -> None:
    prev = {**PREV, "consolidated": prev_consolidated}
    reasons = pit.broken_difference(prev, datetime(2026, 7, 31, 15, 30), datetime(2026, 10, 30, 15, 30), True, splits,
                                    prev_shares, cur_shares)
    assert set(reasons) == expected


def test_split_removes_eps_from_the_standalone_but_keeps_amounts() -> None:
    got = pit._standalone({"net_sales": 300.0, "eps_basic": 3.0}, PREV, False, {"eps": "分割"})
    assert got == {"values": {"net_sales": 200.0}, "excluded": {"eps": "分割"}}


def test_summary_uses_medians_and_profit_error_against_sales() -> None:
    import pit_run

    truths = [{"net_sales": 1000.0, "operating_income": 0.5}, {"net_sales": 1000.0, "operating_income": 100.0},
              {"net_sales": 1000.0, "operating_income": 50.0}]
    preds = [{"net_sales": 1010.0, "operating_income": 20.5}, {"net_sales": 900.0, "operating_income": 90.0},
             {"net_sales": 1000.0, "operating_income": 60.0}]
    scores = [
        {"revised": i == 2, "errors": pit_run.errors({"予想": p, "会社予想から": None, "前年同期": None}, t)}
        for i, (t, p) in enumerate(zip(truths, preds, strict=True))
    ]
    assert scores[0]["errors"]["予想"]["pct"]["operating_income"] == 4000.0
    assert scores[0]["errors"]["予想"]["margin_pp"]["operating_income"] == 2.0
    rows = {(r["revised"], r["row"], r["item"]): r for r in pit_run.summarize(scores)}
    assert rows[(None, "予想", "operating_income")]["median_abs_pct"] == 20.0
    assert rows[(None, "予想", "operating_income")]["median_abs_margin_pp"] == 1.0
    assert rows[(None, "予想", "net_sales")]["median_abs_margin_pp"] is None
    assert rows[(False, "予想", "operating_income")]["n"] == 2
    assert rows[(True, "予想", "operating_income")]["n"] == 1
    assert not any(r["row"] == "前年同期" for r in rows.values())
