from __future__ import annotations

import csv
import gzip
import os
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
import yaml

from app.bulk import datasets, files
from app.db import SessionLocal
from app.models import (
    EdinetBuyback, EdinetBuybackResolution, LargeHolding, LargeHoldingReport, MonthlyElement, MonthlyPastValue,
    MonthlyPublication, MonthlyTable, MonthlyValue, Statement, TdnetDisclosure, XbrlFiling, XbrlFinancial,
    XbrlMajorShareholder, XbrlSegment, XbrlShareholderFiling, XbrlStdItem,
)
from app.monthly.past_values import value_by
from app.monthly.publications import readable_by
from jobs.ops import bulk_files

ROOT = Path(__file__).resolve().parents[2]
TODAY = date(2026, 12, 25)
NOW = datetime(2026, 12, 25, 0, 0)
NASTY = '注1,"当社,\n子会社"\r\nについて'


@pytest.fixture(scope="module", autouse=True)
def _rows(_fresh_db_per_file):
    with SessionLocal() as db:
        items = {}
        for i, (code, statement, section, label) in enumerate([
                ("total_assets", "BS", "assets", "資産合計"), ("net_sales", "PL", "operating", "売上高"),
                ("dps", "OTHER", None, "1株当たり配当金"), ("seg_profit", "SEG", "segment", "セグメント利益")], 9001):
            items[code] = i
            if db.query(XbrlStdItem).filter_by(code=code).one_or_none() is None:
                db.add(XbrlStdItem(id=i, code=code, statement=statement, section=section, label_ja=label, display_order=i))
            else:
                items[code] = db.query(XbrlStdItem.id).filter_by(code=code).scalar()

        def filing(fid, source, doc_id, at, doc_type="quarterly", period="Q2", end=date(2026, 9, 30), **kw):
            db.add(XbrlFiling(id=fid, code=kw.pop("code", "33600"), source=source, doc_id=doc_id, doc_type=doc_type,
                              period_type=period, fiscal_year_end=end, submitted_at=at, accounting_standard="JPGAAP",
                              raw_path=doc_id, parse_status="parsed", created_at=NOW, **kw))
            db.flush()

        def value(fid, item, val, *, kind="actual", side="point", start=date(2026, 4, 1), end=date(2026, 9, 30), target="Q2"):
            db.add(XbrlFinancial(code="33600", filing_id=fid, std_item_id=items[item], is_consolidated=True, period_type="Q2",
                                 period_start=start, period_end=end, value=val, unit="JPY", value_kind=kind, range_side=side,
                                 target_period=target, generated_at=NOW))

        filing(1, "tdnet", "08122026111450000120261114500001"[-32:], datetime(2026, 11, 14, 15, 30))
        value(1, "net_sales", 100)
        value(1, "total_assets", 900, start=None)
        value(1, "net_sales", 220, kind="forecast", end=date(2027, 3, 31), target="FY")
        value(1, "dps", 10, target="Q2")
        filing(2, "edinet", "S100AAAA", datetime(2026, 11, 30, 23, 59, 59), "semiannual")
        value(2, "net_sales", 101)
        filing(3, "edinet", "S100BBBB", datetime(2026, 12, 1), "semiannual", is_amendment=True)
        value(3, "net_sales", 102)
        filing(4, "edinet", "S100CCCC", datetime(2020, 6, 26, 9, 0), "annual", "FY", date(2020, 3, 31), code="99990")
        db.add(XbrlSegment(code="99990", filing_id=4, std_item_id=items["seg_profit"], axis="a:Axis", member="a:M",
                           member_label_ja="国内,海外", member_kind="reconciling", is_consolidated=True, period_type="FY",
                           period_start=date(2019, 4, 1), period_end=date(2020, 3, 31), value=-5, generated_at=NOW))
        db.add(XbrlShareholderFiling(filing_id=4, code="99990", doc_id="S100CCCC", as_of=date(2020, 3, 31), basis="both",
                                     original_doc_id="S100CCCC", generated_at=NOW))
        db.add(XbrlMajorShareholder(filing_id=4, rank=1, basis="shares", name='A, "B"\nC', shares_held=1000, shareholding_ratio=0.1234))
        db.add(XbrlMajorShareholder(filing_id=4, rank=1, basis="voting_rights", name="議決権", voting_rights=10))

        db.add(Statement(disclosure_no="20261114500001", code="33600", disclosed_date=date(2026, 11, 14), disclosed_time="15:30:00",
                         type_of_period="2Q", type_of_document="2QFinancialStatements_Consolidated_JP",
                         fiscal_year_end=date(2027, 3, 31)))
        db.add(Statement(disclosure_no="20261222500955", code="33600", disclosed_date=date(2026, 12, 22), disclosed_time="16:00:00",
                         type_of_period="FY", type_of_document="EarnForecastRevision", fiscal_year_end=date(2027, 3, 31),
                         source="xbrl", forecast_ranges={"FNP": [19e9, 21e9], "FEPS": [209.45, 231.5]}))
        db.add(TdnetDisclosure(disclosure_no="20261224500001", code="262A0", disclosed_at=datetime(2026, 12, 24, 11, 0),
                               title=NASTY, origin="tdnet_list"))
        db.add(TdnetDisclosure(disclosure_no="20261224500002", code="01230", disclosed_at=datetime(2026, 12, 24),
                               title="自己株式の取得に関するお知らせ", origin="irbank"))

        elements = [("店舗数", "number"), ("FC 店舗数", "number"), ("直営 店舗数", "number"), ("直轄エリア 店舗数", "number"),
                    ("地方エリア 店舗数", "number"), ("売上高(前年比)", "yoy_index")]
        for code, rows in (("30380", elements), ("11110", [("FC 店舗数", "number")])):
            db.add(MonthlyTable(code=code, year=2026))
            for i, (element, unit) in enumerate(rows, 1):
                db.add(MonthlyElement(code=code, year=2026, element=element, sort_order=i, unit=unit))
                db.add(MonthlyValue(code=code, year=2026, element=element, month=10, value=i))
        db.add(MonthlyValue(code="30380", year=2026, element="店舗数", month=9, value=7))
        db.add(MonthlyPublication(code="30380", year=2026, month=10, published_on=date(2026, 11, 20), basis="tdnet",
                                  confidence="exact", recorded_at=NOW))
        db.add(MonthlyPublication(code="30380", year=2026, month=9, basis="unknown", confidence="unknown",
                                  unknown_reason="manual", recorded_at=NOW))
        db.add(MonthlyPastValue(code="30380", year=2026, element="店舗数", month=10, until=datetime(2026, 12, 21, 15, 0), value=99))
        db.add(MonthlyPastValue(code="30380", year=2026, element="直営 店舗数", month=10, until=datetime(2026, 11, 20, 13, 20), value=98))

        for doc, at, kind, amends, ratio in (("S100LH01", datetime(2026, 11, 5, 9, 1), "350", None, 0.05),
                                             ("S100LH02", datetime(2026, 12, 3, 9, 1), "360", "S100LH01", 0.06)):
            db.add(LargeHoldingReport(doc_id=doc, file_date=at.date(), submit_datetime=at, doc_type_code=kind,
                                      form_code="010000" if amends is None else "090001", issuer_sec_code="99990", holding_ratio=ratio,
                                      amends_doc_id=amends, original_doc_id="S100LH01", is_latest=amends is not None,
                                      is_amendment=amends is not None, parse_status="parsed", fetched_at=NOW))
            for no in (1, 2):
                db.add(LargeHolding(doc_id=doc, holder_no=no, name=f"保有者{no}", holding_ratio=ratio / 2))
        db.add(LargeHoldingReport(doc_id="S100LH03", file_date=date(2026, 11, 6), doc_type_code="350", original_doc_id="S100LH03",
                                  withdrawn=True, parse_status="parsed", fetched_at=NOW))
        db.add(EdinetBuyback(doc_id="S100BB01", file_date=date(2026, 12, 10), submit_datetime=datetime(2026, 12, 10, 10, 0),
                             doc_type_code="220", code="33600", month_shares=5, original_doc_id="S100BB01", parse_status="parsed",
                             fetched_at=NOW))
        db.add(EdinetBuybackResolution(doc_id="S100BB01", resolution_no=1, kind="board", body="取締役会", cumulative_shares=50))
        db.commit()


@pytest.fixture
def bulk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path))
    monkeypatch.setattr(bulk_files, "jst_today", lambda: TODAY)
    assert bulk_files.main([]) == 0
    return tmp_path / "bulk"


def _read(root: Path, key: str) -> list[dict[str, str]]:
    with gzip.open(root / key, "rt", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _keys(root: Path, name: str) -> list[str]:
    return [f.key for f in files.list_files(root, [name])]


def _all(root: Path, name: str) -> list[dict[str, str]]:
    return [row for key in _keys(root, name) for row in _read(root, key)]


def test_past_months_are_one_file_and_this_month_is_one_file_a_day(bulk: Path) -> None:
    assert _keys(bulk, "fins/financials") == [
        "fins/financials/historical/2026/fins_financials_202611.csv.gz",
        "fins/financials/live/fins_financials_20261201.csv.gz",
    ]
    assert _keys(bulk, "edinet/major-shareholders") == [
        "edinet/major-shareholders/historical/2020/edinet_major-shareholders_202006.csv.gz"]


def test_every_file_starts_with_the_documented_columns(bulk: Path) -> None:
    for name, dataset in datasets.DATASETS.items():
        assert _keys(bulk, name), name
        assert all(dataset.columns.values())
        for key in _keys(bulk, name):
            raw = gzip.decompress((bulk / key).read_bytes())
            assert not raw.startswith(b"\xef\xbb\xbf")
            assert raw.decode("utf-8").split("\n")[0] == ",".join(dataset.columns)


def test_the_same_period_from_two_sources_and_its_correction_stay_apart(bulk: Path) -> None:
    sales = [r for r in _all(bulk, "fins/financials") if r["Item"] == "Sales"]
    assert [(r["DiscDate"], r["DiscTime"], r["Source"], r["DiscNo"], r["DocId"], r["DocTypeCode"], r["IsAmend"], r["Val"]) for r in sales] == [
        ("2026-11-14", "15:30:00", "tdnet", "20261114500001", "", "", "false", "100"),
        ("2026-11-30", "23:59:59", "edinet", "", "S100AAAA", "160", "false", "101"),
        ("2026-12-01", "23:59:59", "edinet", "", "S100BBBB", "170", "true", "102"),
    ]
    assert sales[0]["DocType"] == "2QFinancialStatements_Consolidated_JP"
    assert (sales[0]["CurPerType"], sales[0]["CurPerSt"], sales[0]["CurPerEn"], sales[0]["CurFYEn"]) == (
        "2Q", "2026-04-01", "2026-09-30", "2027-03-31")
    assert (sales[1]["CurPerEn"], sales[1]["CurFYEn"]) == ("2026-09-30", "")


def test_financials_hold_actuals_with_their_statement_and_section(bulk: Path) -> None:
    rows = _read(bulk, _keys(bulk, "fins/financials")[0])
    assert {(r["Item"], r["Stmt"], r["Section"], r["CurPerSt"]) for r in rows} == {
        ("TA", "BS", "assets", ""), ("Sales", "PL", "operating", "2026-04-01")}


def test_every_standard_item_has_a_column_name() -> None:
    items = yaml.safe_load((ROOT / "config/xbrl/std_items.yaml").read_text(encoding="utf-8"))
    named = datasets.FINANCIAL_ITEMS.keys() | datasets.SEGMENT_ITEMS.keys() | {datasets.DIVIDEND}
    assert {i["code"] for i in items} == named


def test_range_forecasts_are_named_after_the_jquants_fields(bulk: Path) -> None:
    [row] = _read(bulk, "fins/forecast-ranges/live/fins_forecast-ranges_20261222.csv.gz")
    assert (row["DiscNo"], row["DiscTime"]) == ("20261222500955", "16:00:00")
    filled = {k: float(v) for k, v in row.items() if v and k.endswith(("Lo", "Hi"))}
    assert filled == {"FNPLo": 19e9, "FNPHi": 21e9, "FEPSLo": 209.45, "FEPSHi": 231.5}


def test_a_revised_month_keeps_the_value_that_was_readable_then(bulk: Path) -> None:
    rows = [r for r in _all(bulk, "monthly/values") if r["Code"] == "30380" and r["Item"] == "店舗数" and r["Month"] == "10"]
    assert [(r["DiscDate"], r["DiscTime"], r["Val"], r["RevDate"], r["RevTime"]) for r in rows] == [
        ("2026-11-20", "23:59:59", "99.0", "2026-12-21", "15:00:00"),
        ("2026-12-21", "15:00:00", "1.0", "", ""),
    ]


def test_the_values_readable_at_a_time_match_the_as_of_reader(bulk: Path) -> None:
    rows = [r for r in _all(bulk, "monthly/values") if r["DiscDate"]]
    for as_of in (datetime(2026, 11, 20, 14, 0), datetime(2026, 11, 20, 23, 59, 59), datetime(2026, 12, 21, 14, 59, 59), datetime(2026, 12, 21, 15, 0)):
        at = as_of.isoformat(" ")
        mine = {(r["Code"], r["Item"], r["Month"]): float(r["Val"]) for r in rows
                if f"{r['DiscDate']} {r['DiscTime']}" <= at and (not r["RevDate"] or f"{r['RevDate']} {r['RevTime']}" > at)}
        with SessionLocal() as db:
            read = db.query(MonthlyValue.code, MonthlyValue.element, MonthlyValue.month, value_by(as_of)).join(
                MonthlyPublication, (MonthlyPublication.code == MonthlyValue.code) & (MonthlyPublication.year == MonthlyValue.year)
                & (MonthlyPublication.month == MonthlyValue.month)).filter(readable_by(as_of)).all()
        assert mine == {(code, element, str(month)): value for code, element, month, value in read}, as_of


def test_months_without_a_publication_date_go_to_the_undated_file(bulk: Path) -> None:
    rows = _read(bulk, "monthly/values/undated/monthly_values_undated.csv.gz")
    assert {(r["Code"], r["Month"], r["DiscDate"], r["DiscTime"], r["DateBasis"]) for r in rows} == {
        ("30380", "9", "", "", "unknown"), ("11110", "10", "", "", "")}


def test_monthly_rows_show_which_row_they_break_down(bulk: Path) -> None:
    rows = _read(bulk, "monthly/values/historical/2026/monthly_values_202611.csv.gz")
    assert {r["Item"]: (r["Path"], r["ParentItem"], r["RowType"]) for r in rows} == {
        "店舗数": ("全体", "", "total"),
        "FC 店舗数": ("全体 > FC", "店舗数", "subtotal"),
        "直営 店舗数": ("全体 > 直営", "店舗数", "part"),
        "直轄エリア 店舗数": ("全体 > FC > 直轄", "FC 店舗数", "part"),
        "地方エリア 店舗数": ("全体 > FC > 地方エリア", "FC 店舗数", "part"),
        "売上高(前年比)": ("全体", "", ""),
    }
    [plain] = [r for r in _all(bulk, "monthly/values") if r["Code"] == "11110"]
    assert (plain["Path"], plain["ParentItem"], plain["RowType"]) == ("", "", "")


def test_a_row_inside_its_parent_but_outside_the_sum_is_a_memo() -> None:
    units = {"店舗数": "number", "直営 店舗数": "number", "休業 店舗数": "number"}
    places = datasets.year_places("33290", units)
    assert places["休業 店舗数"][1:] == ("店舗数", "memo")


def test_text_with_commas_quotes_and_newlines_survives_csv_readers(bulk: Path) -> None:
    key = "td/list/live/td_list_20261224.csv.gz"
    rows = _read(bulk, key)
    assert [(r["Code"], r["Title"], r["DiscTime"], r["Kind"]) for r in rows] == [
        ("262A0", NASTY, "11:00:00", ""), ("01230", "自己株式の取得に関するお知らせ", "23:59:59", "buyback")]
    frame = pd.read_csv(bulk / key, dtype={"Code": str, "DiscNo": str})
    assert frame["Code"].tolist() == ["262A0", "01230"]
    assert frame["Title"].tolist() == [NASTY, "自己株式の取得に関するお知らせ"]
    [holder] = _all(bulk, "edinet/major-shareholders")
    assert (holder["HldrName"], holder["ShsHeld"], holder["ShsRatio"]) == ('A, "B"\nC', "1000", "0.1234")


def test_nested_filings_open_into_one_row_per_holder_and_keep_the_original(bulk: Path) -> None:
    rows = _all(bulk, "edinet/large-volume-shareholders")
    assert [(r["SubDate"], r["DocId"], r["Code"], r["ParDocId"], r["LargeHldgTypeCode"], r["TotalShsRatio"], r["HldrNo"], r["ShsRatio"])
            for r in rows] == [
        ("2026-11-05", "S100LH01", "99990", "", "1", "0.05", "1", "0.025"),
        ("2026-11-05", "S100LH01", "99990", "", "1", "0.05", "2", "0.025"),
        ("2026-12-03", "S100LH02", "99990", "S100LH01", "6", "0.06", "1", "0.03"),
        ("2026-12-03", "S100LH02", "99990", "S100LH01", "6", "0.06", "2", "0.03"),
    ]
    [bought] = _all(bulk, "edinet/buybacks")
    assert (bought["TotalMonShs"], bought["ResBody"], bought["CumShs"]) == ("5", "取締役会", "50")


def test_segments_say_which_rows_are_totals_and_adjustments(bulk: Path) -> None:
    [row] = _all(bulk, "fins/segments")
    assert (row["Code"], row["SegName"], row["SegKind"], row["Item"], row["Val"]) == (
        "99990", "国内,海外", "reconciling", "SegProfit", "-5")


def test_rebuilding_touches_only_the_files_whose_contents_changed(bulk: Path) -> None:
    def stamps():
        return {f.key: f.mtime_ns for f in files.list_files(bulk, datasets.DATASETS)}

    for key in stamps():
        os.utime(bulk / key, (1_700_000_000, 1_700_000_000))
    before = stamps()
    with SessionLocal() as db:
        db.query(XbrlMajorShareholder).filter_by(filing_id=4, basis="shares").update({"shares_held": 1001})
        db.commit()
    assert bulk_files.main([]) == 0
    after = stamps()
    assert {k for k in after if after[k] != before[k]} == {
        "edinet/major-shareholders/historical/2020/edinet_major-shareholders_202006.csv.gz"}
    with SessionLocal() as db:
        db.query(XbrlMajorShareholder).filter_by(filing_id=4, basis="shares").update({"shares_held": 1000})
        db.commit()


def test_daily_files_become_one_monthly_file_when_the_month_ends(bulk: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (bulk / "td/list/live/td_list_20261230.csv.gz.part").write_bytes(b"half written")
    monkeypatch.setattr(bulk_files, "jst_today", lambda: date(2027, 1, 1))
    assert bulk_files.main(["--only", "td/list"]) == 0
    assert [p.relative_to(bulk).as_posix() for p in (bulk / "td/list").rglob("*.gz*")] == [
        "td/list/historical/2026/td_list_202612.csv.gz"]


def test_a_second_run_leaves_the_first_one_alone(bulk: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with files.build_lock(bulk) as free:
        assert free
        assert bulk_files.main(["--only", "td/list"]) == 0
    assert capsys.readouterr().out.endswith("bulk_files already running\n")


@pytest.mark.parametrize("key", [
    "", "td/list", "td/list/live/../../../../../stock.db", "../td/list/live/td_list_20261224.csv.gz",
    "td/list/live/td_list_20261224.csv.gz/", "/td/list/live/td_list_20261224.csv.gz", "td/list/live/td_list_20261224.csv.gz.part",
    "td/list/live/td_list_20261332.csv.gz", "td/list/historical/2026/td_list_20261224.csv.gz", "td/list/historical/2025/td_list_202611.csv.gz",
    "td/list//live/td_list_20261224.csv.gz", "td/list/live/fins_segments_20261224.csv.gz", "td/list/live/td_list_２０２６１２２４.csv.gz",
    "td/list/live/td_list_20261224.csv.gz\n", "td/list/.built", "oauth.db",
])
def test_only_exact_keys_are_keys(key: str) -> None:
    assert files.parse_key(key) is None


def test_every_listed_key_reads_back(bulk: Path) -> None:
    listed = files.list_files(bulk, datasets.DATASETS)
    assert listed and all(files.parse_key(f.key) == (f.key.split(f"/{part}/")[0], f.period)
                          for f in listed for part in ("live", "historical", "undated") if f"/{part}/" in f.key)
