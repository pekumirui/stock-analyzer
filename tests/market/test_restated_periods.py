from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import chain, combinations, product

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.edinet import xbrl as edinet_xbrl
from app.market.analytics import restating_doc_ids
from app.models import DailyPrice, EdinetDocument, Statement, XbrlFiling
from app.xbrl import store
from app.xbrl.context import ParsedContext, assign_relative_periods
from app.xbrl.mappings import apply_mappings
from app.xbrl.parser import ParsedFact, ParsedPackage
from tests.xbrl.test_three_statements import Seeder

M = 1_000_000
LABELS = ("1Q", "2Q", "3Q", "FY")
N = {label: n for n, label in enumerate(LABELS, 1)}
XBRL_PERIOD = {"1Q": "Q1", "2Q": "Q2", "3Q": "Q3", "FY": "FY"}
FIRST_YEAR = 2023
SOURCES = ("tdnet", "tdnet_pdf")
EDINET_LAG = timedelta(days=10)
CF_LABELS = ("2Q", "FY")
JP, IFRS = "JPGAAP", "IFRS"
MARK = {JP: "J", IFRS: "I"}
ELEMENTS = {
    ("tdnet", JP): {
        "sales": ("jppfs_cor", "NetSales"), "op": ("jppfs_cor", "OperatingIncome"),
        "profit": ("jppfs_cor", "ProfitLossAttributableToOwnersOfParent"),
        "assets": ("jppfs_cor", "Assets"), "liabilities": ("jppfs_cor", "Liabilities"),
        "equity": ("jppfs_cor", "NetAssets"), "total": ("jppfs_cor", "LiabilitiesAndNetAssets"),
        "cfo": ("jppfs_cor", "NetCashProvidedByUsedInOperatingActivities"),
        "cash": ("jppfs_cor", "CashAndCashEquivalents"),
    },
    ("tdnet", IFRS): {
        "sales": ("jpigp_cor", "RevenueIFRS"), "op": ("jpigp_cor", "OperatingProfitLossIFRS"),
        "profit": ("jpigp_cor", "ProfitLossAttributableToOwnersOfParentIFRS"),
        "assets": ("jpigp_cor", "AssetsIFRS"), "liabilities": ("jpigp_cor", "LiabilitiesIFRS"),
        "equity": ("jpigp_cor", "EquityIFRS"), "total": ("jpigp_cor", "LiabilitiesAndEquityIFRS"),
        "cfo": ("jpigp_cor", "NetCashProvidedByUsedInOperatingActivitiesIFRS"),
        "cash": ("jpigp_cor", "CashAndCashEquivalentsIFRS"),
    },
    ("edinet", JP): {
        "sales": ("jppfs_cor", "NetSales"), "op": ("jppfs_cor", "OperatingIncome"),
        "profit": ("jppfs_cor", "ProfitLossAttributableToOwnersOfParent"),
        "assets": ("jppfs_cor", "Assets"), "liabilities": ("jppfs_cor", "Liabilities"),
        "equity": ("jppfs_cor", "NetAssets"), "total": ("jppfs_cor", "LiabilitiesAndNetAssets"),
        "cfo": ("jppfs_cor", "NetCashProvidedByUsedInOperatingActivities"),
        "cash": ("jppfs_cor", "CashAndCashEquivalents"),
    },
    ("edinet", IFRS): {
        "sales": ("jpigp_cor", "RevenueIFRS"), "op": ("jpigp_cor", "OperatingProfitLossIFRS"),
        "profit": ("jpigp_cor", "ProfitLossAttributableToOwnersOfParentIFRS"),
        "assets": ("jpigp_cor", "AssetsIFRS"), "liabilities": ("jpigp_cor", "LiabilitiesIFRS"),
        "equity": ("jpigp_cor", "EquityIFRS"), "total": ("jpigp_cor", "LiabilitiesAndEquityIFRS"),
        "cfo": ("jpigp_cor", "NetCashProvidedByUsedInOperatingActivitiesIFRS"),
        "cash": ("jpigp_cor", "CashAndCashEquivalentsIFRS"),
    },
    ("tdnet_pdf", JP): {
        "sales": ("pdf-pl", "売上高"), "op": ("pdf-pl", "営業利益"), "profit": ("pdf-pl", "親会社株主に帰属する当期純利益"),
        "assets": ("pdf-bs", "資産合計"), "liabilities": ("pdf-bs", "負債合計"),
        "equity": ("pdf-bs", "純資産合計"), "total": ("pdf-bs", "負債純資産合計"),
        "cfo": ("pdf-cf", "営業活動によるキャッシュ・フロー"),
        "cash": ("pdf-cf", "現金及び現金同等物の期末残高"),
    },
    ("tdnet_pdf", IFRS): {
        "sales": ("pdf-pl", "売上収益"), "op": ("pdf-pl", "営業利益"), "profit": ("pdf-pl", "親会社の所有者に帰属する当期利益"),
        "assets": ("pdf-bs", "資産合計"), "liabilities": ("pdf-bs", "負債合計"),
        "equity": ("pdf-bs", "資本合計"), "total": ("pdf-bs", "負債及び資本合計"),
        "cfo": ("pdf-cf", "営業活動によるキャッシュ・フロー"),
        "cash": ("pdf-cf", "現金及び現金同等物の期末残高"),
    },
}
OP_ROWS = frozenset({"OperatingIncome", "OperatingProfitLossIFRS", "pdf:営業利益"})
CFO_ROWS = frozenset({"NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesIFRS",
                      "pdf:営業活動によるキャッシュ・フロー"})


@dataclass(frozen=True)
class Report:
    year: int
    label: str

    @property
    def start(self) -> date:
        return date(FIRST_YEAR + self.year, 1, 1)

    @property
    def end(self) -> date:
        month = 3 * N[self.label]
        return (date(FIRST_YEAR + self.year + month // 12, month % 12 + 1, 1)) - timedelta(days=1)

    @property
    def year_end(self) -> date:
        return date(FIRST_YEAR + self.year, 12, 31)

    @property
    def disclosed(self) -> date:
        return self.end + timedelta(days=40)

    @property
    def year_ago(self) -> Report:
        return Report(self.year - 1, self.label)

    @property
    def quarter_before(self) -> Report | None:
        return None if self.label == "1Q" else Report(self.year, LABELS[N[self.label] - 2])


@dataclass(frozen=True)
class Case:
    code: str
    switch: str
    later: frozenset[str]
    source: str

    @property
    def reports(self) -> list[Report]:
        return [Report(y, label) for y in (0, 1) for label in LABELS] + [Report(2, label) for label in LABELS
                                                                          if label in self.later]

    def standard(self, r: Report) -> str:
        return JP if r.year == 0 or (r.year == 1 and N[r.label] < N[self.switch]) else IFRS

    def own(self, r: Report) -> int:
        return (1000 if self.standard(r) == JP else 2000) + 100 * r.year + 10 * N[r.label]

    def exists(self, r: Report | None) -> bool:
        return r is not None and r in self.reports

    def out(self, r: Report) -> date:
        return r.disclosed + EDINET_LAG if self.source == "edinet" else r.disclosed


def printed_prior(period: Report, by: Report) -> int:
    return 3000 + 100 * period.year + 10 * N[period.label] + N[by.label]


def _subsets() -> list[frozenset[str]]:
    return [frozenset(c) for c in chain.from_iterable(combinations(LABELS, n) for n in range(len(LABELS) + 1))]


EDINET_LATER = (frozenset(), frozenset(LABELS))
CASES = [Case(f"9{n:03d}0", switch, later, source)
         for n, (switch, later, source) in enumerate([*product(LABELS, _subsets(), SOURCES),
                                                      *product(LABELS, EDINET_LATER, ("edinet",))])]
SPLIT = Case("80000", "1Q", frozenset({"1Q"}), "tdnet")
SPLIT_DAY = date(FIRST_YEAR + 1, 4, 1)
EPS = ("jpigp_cor", "BasicEarningsLossPerShareIFRS")


def summary_value(case: Case, r: Report, upto: date) -> tuple[int, str]:
    restater = Report(r.year + 1, r.label)
    if (case.standard(r) == JP and case.exists(restater) and case.standard(restater) == IFRS
            and case.out(restater) <= upto):
        return printed_prior(r, restater), IFRS
    return case.own(r), case.standard(r)


def summary_single(case: Case, r: Report, upto: date) -> int | None:
    cum, standard = summary_value(case, r, upto)
    before = r.quarter_before
    if before is None:
        return cum
    if not case.exists(before):
        return None
    prev, prev_standard = summary_value(case, before, upto)
    return cum - prev if standard == prev_standard else None


def growth(cur: int, prev: int) -> float:
    return round((cur / prev - 1) * 100, 1)


def summary_yoy(case: Case, r: Report, upto: date) -> float | None:
    if not case.exists(r.year_ago):
        return None
    return growth(summary_value(case, r, upto)[0], summary_value(case, r.year_ago, upto)[0])


def statement_value(case: Case, r: Report) -> tuple[int, str]:
    return summary_value(case, r, date.max)


def balance_value(case: Case, r: Report) -> tuple[int, str]:
    restaters = [q for q in case.reports if q.year == r.year + 1 and case.standard(q) != case.standard(r)]
    if r.label != "FY" or not restaters:
        return case.own(r), case.standard(r)
    latest = max(restaters, key=lambda q: q.disclosed)
    return printed_prior(r, latest), case.standard(latest)


def statement_quarter(case: Case, r: Report) -> tuple[int | None, bool]:
    cum, standard = statement_value(case, r)
    before = r.quarter_before
    if before is None:
        return cum, False
    if not case.exists(before):
        return None, False
    prev, prev_standard = statement_value(case, before)
    return (cum - prev, False) if standard == prev_standard else (None, True)


def _relative(at: date, r: Report) -> str | None:
    year_ago = r.end.replace(year=r.end.year - 1)
    return "prior1" if abs((at - year_ago).days) <= 30 else None


def _statements(s: Seeder, fid: int, names: dict[str, tuple[str, str]], r: Report, own: int, *, prior: bool) -> None:
    columns = [(r, own, "current")]
    if prior:
        columns.append((r.year_ago, printed_prior(r.year_ago, r), _relative(r.year_ago.end, r)))
    for period, v, relative in columns:
        s.facts(fid, period.end.isoformat(), [(*names["sales"], "d", 2 * v * M), (*names["op"], "d", v * M),
                                              (*names["profit"], "d", v * M / 2)],
                relative=relative, start=period.start.isoformat())
        if r.label in CF_LABELS:
            s.facts(fid, period.end.isoformat(), [(*names["cfo"], "d", 3 * v * M)],
                    relative=relative, start=period.start.isoformat())
            s.facts(fid, period.end.isoformat(), [(*names["cash"], "i", 7 * v * M)], relative=relative)
    balance = [(r.end, own, "current")]
    if prior:
        year_end = Report(r.year - 1, "FY")
        balance.append((year_end.end, printed_prior(year_end, r), _relative(year_end.end, r)))
    for end, v, relative in balance:
        s.facts(fid, end.isoformat(), [(*names["assets"], "i", 5 * v * M), (*names["liabilities"], "i", 2 * v * M),
                                       (*names["equity"], "i", 3 * v * M), (*names["total"], "i", 5 * v * M)],
                relative=relative)


def _edinet_package(names: dict[str, tuple[str, str]], r: Report, own: int, standard: str, *,
                    prior: bool) -> ParsedPackage:
    contexts: dict[tuple[date | None, date], ParsedContext] = {}
    facts: list[ParsedFact] = []

    def add(name: tuple[str, str], start: date | None, end: date, value: float) -> None:
        if (start, end) not in contexts:
            contexts[(start, end)] = ParsedContext(f"C{len(contexts)}", "duration" if start else "instant", start, end,
                                                   1, None)
        facts.append(ParsedFact(f"uri:{name[0]}", *name, contexts[(start, end)].context_ref, "JPY", None,
                                Decimal(str(value)), None, False, True))

    columns = [(r, own)] + ([(r.year_ago, printed_prior(r.year_ago, r))] if prior else [])
    for period, v in columns:
        for key, scale in (("sales", 2), ("op", 1), ("profit", 0.5)):
            add(names[key], period.start, period.end, scale * v * M)
        if r.label in CF_LABELS:
            add(names["cfo"], period.start, period.end, 3 * v * M)
            add(names["cash"], None, period.end, 7 * v * M)
    year_end = Report(r.year - 1, "FY")
    balance = [(r.end, own)] + ([(year_end.end, printed_prior(year_end, r))] if prior else [])
    for end, v in balance:
        for key, scale in (("assets", 5), ("liabilities", 2), ("equity", 3), ("total", 5)):
            add(names[key], None, end, scale * v * M)
    filed = ParsedContext("FilingDateInstant", "instant", None, r.disclosed + EDINET_LAG, 1, None)
    facts.append(ParsedFact("uri:jpdei_cor", "jpdei_cor", "AccountingStandardsDEI", filed.context_ref, None, None, None,
                            "IFRS" if standard == IFRS else "Japan GAAP", False, False))
    found = [*contexts.values(), filed]
    assign_relative_periods(found, r.end)
    return ParsedPackage(found, facts, {}, [], r.end, [])


def _edinet_document(doc_id: str, code: str, r: Report, case: Case) -> EdinetDocument:
    submitted = datetime.combine(case.out(r), datetime.min.time()).replace(hour=15)
    quarterly = r.label != "FY"
    return EdinetDocument(
        file_date=submitted.date(), seq_number=1, doc_id=doc_id, code=code, doc_type_code="140" if quarterly else "120",
        doc_description=f"四半期報告書－第1期第{N[r.label]}四半期" if quarterly else "有価証券報告書－第1期",
        submit_datetime=submitted, withdrawal_status="0", doc_info_edit_status="0", disclosure_status="0",
        xbrl_flag=True,
    )


class _Archive:
    content = b""

    def download(self, doc_id: str, file_type: int) -> _Archive:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("XBRL/PublicDoc/x.htm", doc_id)
        self.content = buf.getvalue()
        return self


def _ingest_edinet(packages: dict[str, ParsedPackage], docs: list[EdinetDocument], archive) -> None:
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("EDINET_ARCHIVE_DIR", str(archive))
        patch.setattr(store, "parse_zip", lambda *a, doc_id, **k: packages[doc_id])
        with SessionLocal() as db:
            got = edinet_xbrl.run(db, _Archive(), docs)
    assert got["parsed"] == len(docs)


def _seed(archive) -> None:
    s = Seeder()
    fid = 70_000
    packages: dict[str, ParsedPackage] = {}
    docs: list[EdinetDocument] = []
    for case in [*CASES, SPLIT]:
        s.stock(case.code, "組替")
        for r in case.reports:
            fid += 1
            standard = case.standard(r)
            if case.source == "edinet":
                packages[f"E{fid}"] = _edinet_package(ELEMENTS[(case.source, standard)], r, case.own(r), standard,
                                                      prior=r.year > 0)
                docs.append(_edinet_document(f"E{fid}", case.code, r, case))
                continue
            s.filing(fid, case.source, XBRL_PERIOD[r.label], r.end.isoformat(), f"{r.disclosed.isoformat()} 15:00:00",
                     code=case.code, standard=standard)
            _statements(s, fid, ELEMENTS[(case.source, standard)], r, case.own(r), prior=r.year > 0)
            if case is SPLIT and standard == IFRS:
                s.facts(fid, r.end.isoformat(), [(*EPS, "d", case.own(r) / 100, "JPYPerShares")],
                        start=r.start.isoformat())
                s.facts(fid, r.year_ago.end.isoformat(), [(*EPS, "d", printed_prior(r.year_ago, r) / 100, "JPYPerShares")],
                        relative="prior1", start=r.year_ago.start.isoformat())
            if case.source == "tdnet_pdf" and r.label == "FY" and r.year < 2:
                fid += 1
                s.filing(fid, "edinet", "FY", r.end.isoformat(), f"{(r.disclosed + timedelta(days=45)).isoformat()} 15:00:00",
                         code=case.code, standard=standard)
                _statements(s, fid, ELEMENTS[("tdnet", standard)], r, case.own(r), prior=False)
    s.close()
    with SessionLocal() as db:
        apply_mappings(db)
    _ingest_edinet(packages, docs, archive)
    with SessionLocal() as db:
        for case in [*CASES, SPLIT]:
            for r in case.reports:
                value = case.own(r) * M
                suffix = "JP" if case.standard(r) == JP else "IFRS"
                db.add(Statement(
                    disclosure_no=f"{case.code}{r.year}{N[r.label]}", code=case.code, disclosed_date=r.disclosed,
                    disclosed_time="15:00", type_of_period=r.label,
                    type_of_document=f"{r.label}FinancialStatements_Consolidated_{suffix}",
                    period_start=r.start, period_end=r.end, fiscal_year_start=r.start, fiscal_year_end=r.year_end,
                    net_sales=2 * value, operating_profit=value,
                    ordinary_profit=value if suffix == "JP" else None, profit=value, eps=case.own(r) / 100,
                    is_revision=False,
                ))
        for case in CASES:
            for r in case.reports:
                for day in (r.disclosed, r.disclosed + timedelta(days=1)):
                    db.add(DailyPrice(code=case.code, date=day, close=100.0, adj_close=100.0, adj_factor=1.0))
        db.add(DailyPrice(code=SPLIT.code, date=SPLIT_DAY, close=50.0, adj_close=50.0, adj_factor=0.5))
        db.commit()


@pytest.fixture(scope="module")
def client(_fresh_db_per_file, tmp_path_factory):
    from fastapi.testclient import TestClient

    from app.main import app

    _seed(tmp_path_factory.mktemp("edinet-archive"))
    with TestClient(app) as c:
        yield c


def _at(case: Case) -> dict[str, Report]:
    return {r.disclosed.isoformat(): r for r in case.reports}


def test_the_summary_takes_the_prior_year_column_of_a_later_report_in_the_new_standard(client) -> None:
    bad, replaced = [], 0
    for case in CASES:
        latest = case.reports[-1]
        d = client.get(f"/api/earnings/detail/{case.code}",
                       params={"disclosure_no": f"{case.code}{latest.year}{N[latest.label]}"}).json()
        at = _at(case)
        for row in d["cumulative"]:
            if row["kind"].startswith("forecast"):
                continue
            r = at[row["disclosed_date"]]
            value, standard = summary_value(case, r, latest.disclosed)
            replaced += standard != case.standard(r)
            yoy = summary_yoy(case, r, latest.disclosed) if row["kind"] != "actual_fy_prev" else None
            got = (row["values"]["operating_profit"], row["accounting_standard"], (row["growth"] or {}).get(
                "operating_profit", {}).get("pct"))
            if got != (value * M, standard, yoy):
                bad.append((case, "cumulative", r, got, (value * M, standard, yoy)))
        for row in d["quarterly"]:
            r = at[row["disclosed_date"]]
            single = summary_single(case, r, latest.disclosed)
            want = (None if single is None else single * M, summary_value(case, r, latest.disclosed)[1])
            if (row["values"]["operating_profit"], row["accounting_standard"]) != want:
                bad.append((case, "quarterly", r, row["values"]["operating_profit"], want))
    assert bad[:10] == []
    assert replaced > 100


def test_the_list_uses_only_reports_out_by_that_day(client) -> None:
    bad, checked = [], 0
    days = sorted({r.disclosed for case in CASES for r in case.reports})
    by_code = {case.code: case for case in CASES}
    for day in days:
        rows = client.get("/api/earnings", params={"date": day.isoformat(), "today": day.isoformat()}).json()
        for row in rows.get("actuals") or []:
            if row["code"] not in by_code:
                continue
            case = by_code[row["code"]]
            r = _at(case)[day.isoformat()]
            single = summary_single(case, r, day)
            want = (case.own(r) * M, None if single is None else single * M, summary_yoy(case, r, day))
            got = (row["cumulative"]["operating_profit"], (row["single"] or {}).get("operating_profit"),
                   (row["yoy"] or {}).get("operating_profit", {}).get("pct"))
            checked += 1
            if got != want:
                bad.append((case, r, got, want))
    assert checked == sum(len(case.reports) for case in CASES)
    assert bad[:10] == []


def _cells(d: dict, keys: frozenset[str]) -> dict[str, tuple[float | None, float | None, str, bool]]:
    out = {}
    for t in (d, *d["earlier"]):
        rows = [row for row in t["rows"] if row["key"] in keys]
        for i, p in enumerate(t["periods"]):
            cell = next((row["cells"][i] for row in rows if row["cells"][i]), None) or {}
            out[p["period_end"]] = (cell.get("value"), cell.get("quarter"), p["accounting_standard"],
                                    p["mixed_quarter"])
    return out


def test_the_statements_take_the_prior_year_column_of_the_last_report_in_the_new_standard(client) -> None:
    bad, replaced = [], 0
    for case in CASES:
        pl = _cells(client.get(f"/api/stock/{case.code}/financials", params={"statement": "PL", "periods": 20}).json(),
                    OP_ROWS)
        bs = _cells(client.get(f"/api/stock/{case.code}/financials", params={"statement": "BS", "periods": 20}).json(),
                    frozenset({"total_assets"}))
        cf = _cells(client.get(f"/api/stock/{case.code}/financials", params={"statement": "CF", "periods": 20}).json(),
                    CFO_ROWS)
        want_pl, want_bs, want_cf = {}, {}, {}
        for r in case.reports:
            value, standard = statement_value(case, r)
            quarter, mixed = statement_quarter(case, r)
            want_pl[r.end.isoformat()] = (value * M, None if quarter is None else quarter * M, standard, mixed)
            assets, assets_standard = balance_value(case, r)
            want_bs[r.end.isoformat()] = (5 * assets * M, assets_standard)
            if r.label in CF_LABELS:
                want_cf[r.end.isoformat()] = (3 * value * M, standard)
            replaced += (standard != case.standard(r)) + (assets_standard != case.standard(r))
        if pl != want_pl:
            bad.append((case, "PL", pl, want_pl))
        if {k: (v[0], v[2]) for k, v in bs.items()} != want_bs:
            bad.append((case, "BS", bs, want_bs))
        if {k: (v[0], v[2]) for k, v in cf.items()} != want_cf:
            bad.append((case, "CF", cf, want_cf))
    for case, kind, got, want in bad[:3]:
        print(case, kind)
        for k in sorted(set(got) | set(want)):
            print("  ", k, got.get(k), want.get(k), "" if got.get(k) == want.get(k) else "<<<")
    assert bad[:5] == []
    assert replaced > 100


def test_a_split_before_the_later_report_is_not_applied_twice_to_its_eps(client) -> None:
    latest = SPLIT.reports[-1]
    d = client.get(f"/api/earnings/detail/{SPLIT.code}",
                   params={"disclosure_no": f"{SPLIT.code}{latest.year}{N[latest.label]}"}).json()
    got = {row["disclosed_date"]: row["values"]["eps"] for row in d["cumulative"] if row["kind"].startswith("actual")}
    first, second = Report(0, "1Q"), Report(1, "1Q")
    assert first.disclosed < SPLIT_DAY < second.disclosed
    assert got[first.disclosed.isoformat()] == printed_prior(first, second) / 100
    assert got[second.disclosed.isoformat()] == SPLIT.own(second) / 100


def test_the_reparse_picks_the_edinet_reports_a_year_after_a_period_in_another_standard(client) -> None:
    with SessionLocal() as db:
        doc = {(code, end): doc_id for code, end, doc_id in db.execute(
            select(XbrlFiling.code, XbrlFiling.fiscal_year_end, XbrlFiling.doc_id).where(XbrlFiling.source == "edinet"))}
        got = restating_doc_ids(db, "edinet")
    want = {doc[(case.code, r.end)] for case in CASES for r in case.reports if (case.code, r.end) in doc
            and case.exists(r.year_ago) and case.standard(r.year_ago) != case.standard(r)}
    assert len(doc) > len(want) > 0
    assert got == want
