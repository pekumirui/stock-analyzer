from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from typing import Literal, NewType

from app.models import Statement
from app.xbrl.context import ParsedContext, assign_relative_periods, shift_years
from app.xbrl.normalize import ALLOWED_MEMBERS
from app.xbrl.parser import ParsedFact, ParsedPackage
from app.xbrl.pdf._layout import COL_TOL, _FURNITURE_TOP, Line, Page, PdfLayoutError, Word, grid, split_amounts

DisclosureNo = NewType("DisclosureNo", str)
_DISCLOSURE_NO = re.compile(r"\d{14}")
_EARNINGS_DOC = re.compile(
    r"^(1Q|2Q|3Q|FY)FinancialStatements_(Consolidated|NonConsolidated)_(JP|IFRS|US)$"
)
_PERIODS = {"1Q": "Q1", "2Q": "Q2", "3Q": "Q3", "FY": "FY"}
_SPAN_OF_PERIOD = {"Q1": "AccumulatedQ1", "Q2": "AccumulatedQ2", "Q3": "AccumulatedQ3", "FY": "Year"}
_URI = "http://stock-analyzer.local/taxonomy/tdnet-pdf/"
_DATE = re.compile(r"(令和)?(\d{4}|\d{1,2})年(\d{1,2})月(\d{1,2})日")
_YEAR_MONTH = re.compile(r"(令和)?(\d{4}|\d{1,2})年(\d{1,2})月期")
_YEAR_MONTH_END = re.compile(r"(令和)?(\d{4}|\d{1,2})年(\d{1,2})月末")
_REIWA_BASE = 2018


def _year(reiwa: str, raw: str, d: PdfDisclosure | None = None) -> int:
    value = int(raw)
    if value >= 1000:
        return value
    if reiwa or d is None:
        return _REIWA_BASE + value
    anchor = d.fiscal_year_end.year
    return min((_REIWA_BASE + value, 2000 + value), key=lambda year: abs(year - anchor))
_DIVIDEND_SLOTS = frozenset({
    "FirstQuarterMember", "SecondQuarterMember", "ThirdQuarterMember", "YearEndMember", "AnnualMember",
})
_LEADING = re.compile(r"^(?:[①-⑳]|※\d*|\(注\d*\)|\(\d+\)|\d+\.)+")
_HEADING_LEAD = re.compile(r"^(?:[①-⑳]|\(\d+\)|\d+\.)+")
_HINTS = re.compile(r"\([△▲][^)]*\)")
_BREAKDOWN_LEAD = re.compile(r"^[（(]内訳[)）]")
_TRAILING_NOTE_REF = re.compile(r"(?:\(\d+\)\([a-z]\))+$")
_CLASS_HEAD = re.compile(r"の部$")
_RUNNING_HEAD = re.compile(r"\(\d{4}\).*決算短信")
_UNIT_ROW = re.compile(r"単位|百万円|千円|億円|兆円|円銭|百万円未満")
_UNIT_TOKENS = frozenset({"百万円", "千円", "億円", "兆円", "円", "円銭", "銭", "%", "％"})
_UNIT_PAREN = re.compile(
    r"^[\(（](" + "|".join(sorted(_UNIT_TOKENS, key=len, reverse=True)) + r")[\)）]$"
)
_NUMERIC_ITEM = re.compile(r"\d")
_ONE_YEAR_LEAD = re.compile(r"^1年以?内")
_TERM_IN_LABEL = re.compile(r"\d+(?:[ヶケヵかカ箇]月|年)(?:超|以内|以上|内|未満)|第\d+条")
_CF_CLASS = re.compile(r"^(?:[IVX]+\.?|\d+\.)?(営業|投資|財務)活動によるキャッシュ・フロー(への調整)?$")
_BS_CLASS = re.compile(
    r"^(資産|負債|純資産|資本|流動資産|固定資産|非流動資産|流動負債|固定負債|非流動負債|株主資本)$"
)
_BS_SUBCLASS = re.compile(
    r"^(有形固定資産|無形固定資産|投資その他の資産|繰延資産|特別法上の準備金|その他の包括利益累計額|評価・換算差額等)$"
)
_TOTAL_WRAP = re.compile(r"^(合計|小計|計|累計額)")
_BS_ONLY_HEAD = re.compile(
    r"^(負債及び資本|親会社の所有者に帰属する持分|資本剰余金|利益剰余金|その他利益剰余金|\([^()]*の部\))$"
)
_BS_DASH = frozenset({"─", "‐"})
_BS_NOTE_PREFIX = re.compile(r"^注\d+\.")
_BS_GRAND_TOTAL = re.compile(r"^負債(及び|・)?(純資産|資本)(の部)?(合計|計)$")
_BS_MARK = "※"
_BS_MARKED_AMOUNT = re.compile(r"^※\s*(△?\s*\d[\d,]*)$")
_BS_AMOUNT_WORD = re.compile(r"^△?\s*\d[\d,]*$")
_BS_MARKED_PEERS = 2
_BS_NOTE_SUFFIX = re.compile(r"\s+\d{1,2}(?:\s*[,、]\s*\d{1,2})+$")
_BS_NOTE_COLUMN = "注記"
_BS_OMITTED = re.compile(r"^[(（]中略[)）]$")
_BS_CORR_BEFORE = re.compile(r"^[〈<《【\[(（]*訂正前[)）】\]》>〉]*$")
_BS_CORR_AFTER = re.compile(r"^[〈<《【\[(（]*訂正後[)）】\]》>〉]*$")
_PL_CLASS = re.compile(r"^収益$")
_ATTR_CLASS = re.compile(r"の帰属:?$")
_ATTR_ITEM = re.compile(r"に帰属する")
_BREAKDOWN = re.compile(r"^[（(]内訳[)）]$")
_CASH_BALANCE = re.compile(r"現金及び現金同等物.*(期首|期末)残高")
_CASH_CLOSING = re.compile(r"現金及び現金同等物.*末残高")
_CF_NOTE_LIST = re.compile(r"(?<=[^\d,])\d{1,2}(?:,\d{1,2})+$")
_CORR_BEFORE = re.compile(r"^[【\[(（]*訂正前[)）】\]]*$")
_CORR_AFTER = re.compile(r"^[【\[(（]*訂正後[)）】\]]*$")
_AMENDMENT_TITLE = re.compile(r"決算短信.*(?:の修正について|の一部修正)")
_CORR_NOTICE = re.compile(
    r"^[【\[(（<＜]*((訂正|変更)(前|後)|訂正版)[)）】\]>＞]*$"
)
_IFRS_EXPENSE_ABS = re.compile(r"^(売上原価|原価|販売費及び一般管理費)(合計)?$")
_PER_SHARE_SIBLING = re.compile(
    r"^[-ー−・]?(?:(?:基本的?|希薄化後|潜在株式調整後)(?:継続事業|非継続事業|合計)?|継続事業|非継続事業|合計)(?:\(円\))?[:：]?$"
)
_STATEMENTS = frozenset({"bs", "pl", "cf"})
_SUMMARY_PAGES = 2
_MIN_STATEMENT_ROWS = 1
_NOTE_HEADING = re.compile(r"^([(（【].*(注記|情報|事項)(等)?[)）】]$|\d\.その他|\(\d\).*注記)")
_LEADER = re.compile(r"[…‥]{2,}|\.{4,}|・{4,}|･{4,}|-{4,}")
_QUARTER_ONLY = re.compile(r"第[2-4]四半期(連結)?会計期間(?!末)")
_PERIOD_PROFIT = re.compile(r"(四半期|中間)(純利益|純損失|利益|損失)")
_OWNERS_PROFIT = re.compile(r"^(当期)?純?利益の帰属:?(親会社の所有者|当社の所有者|当社株主|親会社株主)(持分)?$")
_ALTERNATIVE = re.compile(r"又は.*?損失(?=の帰属|$)")
_PL_OR_LOSS = re.compile(r"(営業|経常|(?:当期|四半期|中間)純?)損益")
_HEADING_NOTE = re.compile(r"[\[【〔(].*$")
_SYNONYMS = (
    (re.compile(r"活動に関するキャッシュ・フロー"), "活動によるキャッシュ・フロー"),
    (re.compile(r"^(営業|投資|財務)活動(から得た|に使用した|から得た又は使用した|による)(正味)?現金(及び現金同等物)?(\(純額\))?$"),
     r"\1活動によるキャッシュ・フロー"),
    (re.compile(r"(四半期末|中間期末|中間会計期間末|四半期会計期間末)残高$"), "期末残高"),
    (re.compile(r"^(基本的|希薄化後)1株当たり(親会社の所有者|当社の所有者|親会社株主|当社株主)に帰属する当期(純)?利益$"),
     r"\g<1>1株当たり当期利益"),
)
_STMT = r"(要約)?(四半期|中間)?(連結|個別)?"
_CI_AS_PL = re.compile(r"^" + _STMT + r"包括利益計算書$")


def parse_disclosure_no(raw: str) -> DisclosureNo:
    if not _DISCLOSURE_NO.fullmatch(raw or ""):
        raise ValueError(f"disclosure_no must be 14 digits: {raw!r}")
    return DisclosureNo(raw)


Period = Literal["Q1", "Q2", "Q3", "FY"]
Standard = Literal["JPGAAP", "IFRS", "USGAAP"]


@dataclass(frozen=True)
class Unsupported:
    reason: Literal["doc-type", "reit", "irregular-period", "no-dates"]


@dataclass(frozen=True)
class PdfDisclosure:
    disclosure_no: DisclosureNo
    code: str
    period: Period
    consolidated: bool
    standard: Standard | None
    period_start: date
    period_end: date
    fiscal_year_start: date
    fiscal_year_end: date
    submitted_at: datetime
    title: str

    @classmethod
    def parse(cls, st: Statement) -> PdfDisclosure | Unsupported:
        doc = st.type_of_document or ""
        if "REIT" in doc:
            return Unsupported("reit")
        consolidated = "NonConsolidated" not in doc
        standard: Standard | None = None
        doc_period: str | None = None
        matched = _EARNINGS_DOC.fullmatch(doc)
        if matched is None or matched.group(3) == "US":
            return Unsupported("doc-type")
        doc_period = matched.group(1)
        consolidated = matched.group(2) == "Consolidated"
        standard = "IFRS" if matched.group(3) == "IFRS" else "JPGAAP"
        raw_period = st.type_of_period or doc_period
        if raw_period not in _PERIODS:
            return Unsupported("irregular-period")
        if any(
            value is None
            for value in (
                st.period_start,
                st.period_end,
                st.fiscal_year_start,
                st.fiscal_year_end,
                st.disclosed_date,
            )
        ):
            return Unsupported("no-dates")
        assert st.period_start is not None and st.period_end is not None
        assert st.fiscal_year_start is not None and st.fiscal_year_end is not None
        assert st.disclosed_date is not None
        return cls(
            disclosure_no=parse_disclosure_no(st.disclosure_no),
            code=st.code,
            period=_PERIODS[raw_period],
            consolidated=consolidated,
            standard=standard,
            period_start=st.period_start,
            period_end=st.period_end,
            fiscal_year_start=st.fiscal_year_start,
            fiscal_year_end=st.fiscal_year_end,
            submitted_at=_submitted(st),
            title=(st.type_of_document or "")[:200],
        )

    def filing_meta(self) -> dict:
        doc_type, period_type = ("annual", "FY") if self.period == "FY" else ("quarterly", self.period)
        return {
            "doc_type": doc_type,
            "period_type": period_type,
            "is_amendment": False,
            "accounting_standard": self.standard,
        }


def _submitted(st: Statement) -> datetime:
    clock = (st.disclosed_time or "00:00:00").strip()
    if len(clock) == 5:
        clock = f"{clock}:00"
    return datetime.combine(st.disclosed_date, time.fromisoformat(clock))


@dataclass(frozen=True)
class Namespace:
    key: str
    uri: str


NS_SUMMARY = Namespace("pdf-sum", _URI + "pdf-sum")
NS_BS = Namespace("pdf-bs", _URI + "pdf-bs")
NS_PL = Namespace("pdf-pl", _URI + "pdf-pl")
NS_CF = Namespace("pdf-cf", _URI + "pdf-cf")


class Axis(Enum):
    ITEM_ROWS = "item_rows"
    ITEM_COLUMNS = "item_columns"


class Shape(Enum):
    INSTANT = "instant"
    DURATION = "duration"


@dataclass(frozen=True)
class SectionSpec:
    name: str
    headings: re.Pattern[str]
    namespace: Namespace | None
    axis: Axis
    shape: Shape


def _h(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec("summary_pl", _h(r"^\(\d\)(連結|個別)?経営成績(?!に関する)"), NS_SUMMARY, Axis.ITEM_COLUMNS, Shape.DURATION),
    SectionSpec("summary_bs", _h(r"^\(\d\)(連結|個別)?財政状態(?!計算書|に関する)"), NS_SUMMARY, Axis.ITEM_COLUMNS, Shape.INSTANT),
    SectionSpec(
        "summary_cf",
        _h(r"^\(\d\)(連結)?キャッシュ・フローの状況"),
        NS_SUMMARY, Axis.ITEM_COLUMNS, Shape.DURATION,
    ),
    SectionSpec("summary_div", _h(r"^\d\.配当の状況"), NS_SUMMARY, Axis.ITEM_COLUMNS, Shape.DURATION),
    SectionSpec("summary_fc", _h(r"^\d\..*(連結)?業績予想"), NS_SUMMARY, Axis.ITEM_COLUMNS, Shape.DURATION),
    SectionSpec("summary_solo", _h(r"^\(参考\)個別"), NS_SUMMARY, Axis.ITEM_COLUMNS, Shape.DURATION),
    SectionSpec(
        "bs",
        _h(r"^" + _STMT + r"(貸借対照表|財政状態計算書)$"),
        NS_BS, Axis.ITEM_ROWS, Shape.INSTANT,
    ),
    SectionSpec(
        "pl",
        _h(r"^" + _STMT + r"(純?損益計算書|損益及び包括利益計算書|包括利益計算書)(及び" + _STMT + r"包括利益計算書)?$"),
        NS_PL, Axis.ITEM_ROWS, Shape.DURATION,
    ),
    SectionSpec(
        "cf",
        _h(r"^" + _STMT + r"キャッシュ・フロー計算書$"),
        NS_CF, Axis.ITEM_ROWS, Shape.DURATION,
    ),
    SectionSpec("ci", _h(r"^" + _STMT + r"包括利益計算書$"), None, Axis.ITEM_ROWS, Shape.DURATION),
    SectionSpec("equity", _h(r"株主資本等変動計算書$|持分変動計算書$"), None, Axis.ITEM_ROWS, Shape.DURATION),
    SectionSpec("segment", _h(r"セグメント情報"), None, Axis.ITEM_ROWS, Shape.DURATION),
    SectionSpec("other_statement", _h(r"^.{0,40}(計算書|対照表|明細書)$"), None, Axis.ITEM_ROWS, Shape.DURATION),
)


class PeriodRef(Enum):
    CURRENT = "Current"
    PRIOR = "Prior1"
    NEXT = "Next"


class Span(Enum):
    YEAR = "Year"
    ACC_Q1 = "AccumulatedQ1"
    ACC_Q2 = "AccumulatedQ2"
    ACC_Q3 = "AccumulatedQ3"
    INSTANT = "Instant"


@dataclass(frozen=True)
class Role:
    period: PeriodRef
    span: Span
    members: frozenset[str]


ROLE_WORDS: tuple[tuple[re.Pattern[str], dict], ...] = (
    (_h(r"増減率|増減|対前期"), {"skip": True}),
    (_h(r"[%％]$|^[%％]|収益比|売上比|同期比|構成比|前年比|^比較$"), {"skip_rows": True}),
    (_h(r"前回発表予想|前回予想|前回予定|\(A\)"), {"add": frozenset({"ForecastMember", "PreviousMember"})}),
    (_h(r"今回修正予想|今回発表予想|今回予想|今回予定|今回決定|\(B\)"), {"add": frozenset({"ForecastMember", "CurrentMember"})}),
    (_h(r"第1四半期末"), {"add": frozenset({"FirstQuarterMember"})}),
    (_h(r"第2四半期末|中間期末"), {"add": frozenset({"SecondQuarterMember"})}),
    (_h(r"第3四半期末"), {"add": frozenset({"ThirdQuarterMember"})}),
    (_h(r"^期末$"), {"add": frozenset({"YearEndMember"})}),
    (_h(r"^(年間)?合計$|^年間$"), {"add": frozenset({"AnnualMember"})}),
    (_h(r"下限"), {"add": frozenset({"LowerMember"})}),
    (_h(r"上限"), {"add": frozenset({"UpperMember"})}),
    (_h(r"第2四半期(?!末)|中間期|上期"), {"span": Span.ACC_Q2}),
    (_h(r"第1四半期(?!末)"), {"span": Span.ACC_Q1}),
    (_h(r"第3四半期(?!末)"), {"span": Span.ACC_Q3}),
    (_h(r"通期"), {"span": Span.YEAR}),
    (_h(r"^当|当期|当第\d四半期|当中間"), {"period": PeriodRef.CURRENT}),
    (_h(r"^(?!前回)(?:前|前期|前第\d四半期|前中間)"), {"period": PeriodRef.PRIOR}),
    (_h(r"次期|翌期"), {"period": PeriodRef.NEXT}),
    (_h(r"予想"), {"add": frozenset({"ForecastMember"})}),
    (_h(r"実績"), {"add": frozenset({"ResultMember"})}),
)

_AXIS = {
    "ResultMember": "ResultForecastAxis",
    "ForecastMember": "ResultForecastAxis",
    "PreviousMember": "RevisionAxis",
    "CurrentMember": "RevisionAxis",
    "LowerMember": "RangeAxis",
    "UpperMember": "RangeAxis",
    "FirstQuarterMember": "DividendAxis",
    "SecondQuarterMember": "DividendAxis",
    "ThirdQuarterMember": "DividendAxis",
    "YearEndMember": "DividendAxis",
    "AnnualMember": "DividendAxis",
}


def _emitted_members() -> frozenset[str]:
    found: set[str] = set()
    for _pattern, patch in ROLE_WORDS:
        found |= set(patch.get("add") or ())
    return frozenset(found)


assert _emitted_members() <= ALLOWED_MEMBERS


class UnitKind(Enum):
    YEN = ("JPY", 0)
    YEN_THOUSANDS = ("JPY", 3)
    YEN_MILLIONS = ("JPY", 6)
    YEN_HUNDRED_MILLIONS = ("JPY", 8)
    YEN_TRILLIONS = ("JPY", 12)
    PER_SHARE = ("JPYPerShares", 0)
    PERCENT = ("pure", -2)


_PER_SHARE_ABS_MAX = Decimal(100000)


def _compact(raw: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", raw or ""))


def drop_pre_correction(pages: list[Page], *, bs: bool = False) -> list[Page]:
    before, after = (_BS_CORR_BEFORE, _BS_CORR_AFTER) if bs else (_CORR_BEFORE, _CORR_AFTER)
    dropping = False
    out: list[Page] = []
    for page in pages:
        kept: list[Line] = []
        for line in page.lines:
            compact = _compact(line.text)
            if before.fullmatch(compact):
                dropping = True
                continue
            if after.fullmatch(compact):
                dropping = False
                continue
            if not dropping:
                kept.append(line)
        out.append(Page(page.index, tuple(kept), page.drawings))
    return out


def is_amendment_notice(title: str | None, pages: list[Page]) -> bool:
    compact_title = _compact(title or "")
    if "訂正" in compact_title or _AMENDMENT_TITLE.search(compact_title):
        return True
    for page in pages:
        for line in page.lines:
            if _CORR_NOTICE.fullmatch(_compact(line.text)):
                return True
    return False


def label_key(raw: str) -> str:
    text = unicodedata.normalize("NFKC", raw or "")
    text = text.replace("·", "・").replace("･", "・")
    text = text.replace("－", "ー").replace("−", "ー").replace("‐", "ー")
    text = text.replace("当り", "当たり")
    text = re.sub(r"\s+", "", text)
    previous = None
    while previous != text:
        previous = text
        text = _LEADING.sub("", text)
        text = _HINTS.sub("", text)
        text = _BREAKDOWN_LEAD.sub("", text)
        text = _TRAILING_NOTE_REF.sub("", text)
    head = _ALTERNATIVE.sub("", text)
    if head:
        text = head
    text = _PL_OR_LOSS.sub(r"\1利益", text)
    text = _PERIOD_PROFIT.sub(r"当期\2", text)
    for pattern, repl in _SYNONYMS:
        text = pattern.sub(repl, text)
    if _OWNERS_PROFIT.fullmatch(text):
        text = "親会社の所有者に帰属する当期利益"
    text = re.sub(r"[\(（][ABＡＢ][\)）]$", "", text)
    return text


def _add_months(day: date, months: int) -> date:
    index = day.month - 1 + months
    year = day.year + index // 12
    month = index % 12 + 1
    return date(year, month, min(day.day, _month_days(year, month)))


def _shift_years(day: date, years: int) -> date:
    year = day.year + years
    if day.day == _month_days(day.year, day.month):
        return date(year, day.month, _month_days(year, day.month))
    return shift_years(day, years)


def _month_days(year: int, month: int) -> int:
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    return (nxt - timedelta(days=1)).day


def _dates_in(texts: tuple[str, ...], d: PdfDisclosure | None = None) -> list[date]:
    found: list[date] = []
    for text in texts:
        for reiwa, year, month, day in _DATE.findall(text):
            try:
                found.append(date(_year(reiwa, year, d), int(month), int(day)))
            except ValueError:
                continue
    return found


def _near(left: date, right: date) -> bool:
    return abs((left - right).days) <= 3


def _span_for(d: PdfDisclosure, spec: SectionSpec) -> Span:
    if spec.shape is Shape.INSTANT:
        return Span.YEAR
    name = _SPAN_OF_PERIOD[d.period]
    return Span(name)


def _period_from_date(end: date, d: PdfDisclosure, spec: SectionSpec) -> tuple[PeriodRef, Span] | None:
    reported = _span_for(d, spec)
    if _near(end, d.period_end):
        return PeriodRef.CURRENT, reported
    if _near(end, _shift_years(d.period_end, -1)):
        return PeriodRef.PRIOR, reported
    if _near(end, d.fiscal_year_end):
        return PeriodRef.CURRENT, Span.YEAR
    if _near(end, _shift_years(d.fiscal_year_end, -1)):
        return PeriodRef.PRIOR, Span.YEAR
    if _near(end, _shift_years(d.fiscal_year_end, 1)):
        return PeriodRef.NEXT, Span.YEAR
    return None


def _period_from_year_month(
    year: int, month: int, d: PdfDisclosure, spec: SectionSpec,
) -> tuple[PeriodRef, Span] | None:
    reported = _span_for(d, spec)
    for end, period, span in (
        (d.period_end, PeriodRef.CURRENT, reported),
        (_shift_years(d.period_end, -1), PeriodRef.PRIOR, reported),
        (d.fiscal_year_end, PeriodRef.CURRENT, Span.YEAR),
        (_shift_years(d.fiscal_year_end, -1), PeriodRef.PRIOR, Span.YEAR),
        (_shift_years(d.fiscal_year_end, 1), PeriodRef.NEXT, Span.YEAR),
    ):
        if end.year == year and end.month == month:
            return period, span
    return None


def _heading_key(raw: str) -> str:
    text = _HEADING_LEAD.sub("", raw or "")
    text = _compact(text)
    text = _HEADING_LEAD.sub("", text)
    if len(text) >= 2 and text[0] in "(（【〔[" and text[-1] in ")）】〕]":
        text = text[1:-1]
    trimmed = _HEADING_NOTE.sub("", text)
    if trimmed != text and re.search(r"(計算書|対照表)$", trimmed):
        text = trimmed
    return text


def _is_unit_token(raw: str) -> bool:
    key = _compact(raw)
    if key in _UNIT_TOKENS or _UNIT_PAREN.fullmatch(key):
        return True
    return "単位" in key and len(key) <= 12


def _skipped_column(norm: tuple[str, ...], spec: SectionSpec) -> bool:
    for text in norm:
        for pattern, patch in ROLE_WORDS:
            if patch.get("skip") and pattern.search(text):
                return True
            if patch.get("skip_rows") and pattern.search(text):
                return True
    return False


def role_of(
    texts: tuple[str, ...],
    spec: SectionSpec,
    d: PdfDisclosure,
    *,
    rightmost: bool = False,
) -> Role | None:
    norm = tuple(_compact(text) for text in texts if text and _compact(text))
    if _skipped_column(norm, spec):
        return None
    if spec.shape is Shape.DURATION and any(_QUARTER_ONLY.search(t) for t in norm):
        return None
    members: set[str] = set()
    period: PeriodRef | None = None
    span: Span | None = None
    for text in norm:
        for pattern, patch in ROLE_WORDS:
            if patch.get("skip") or patch.get("skip_rows") or not pattern.search(text):
                continue
            if "period" in patch:
                period = patch["period"]
            if "span" in patch:
                span = patch["span"]
            if "add" in patch:
                members |= set(patch["add"]) - _DIVIDEND_SLOTS
    if "ForecastMember" in members:
        return None
    joined = ("".join(norm),)
    dated = None
    by_month = False
    if _dates_in(norm, d):
        dated = _period_from_date(_dates_in(norm, d)[-1], d, spec)
    if dated is None and _dates_in(joined, d):
        dated = _period_from_date(_dates_in(joined, d)[-1], d, spec)
    if dated is None:
        for text in (*reversed(norm), joined[0]):
            found = _YEAR_MONTH.findall(text) or _YEAR_MONTH_END.findall(text)
            if found:
                reiwa, year, month = found[-1]
                dated = _period_from_year_month(_year(reiwa, year, d), int(month), d, spec)
                if dated is not None:
                    by_month = True
                    break
    if dated is not None:
        if by_month and span is not None:
            period = dated[0]
        else:
            period, span = dated
    if period is None:
        period = PeriodRef.CURRENT if rightmost else PeriodRef.PRIOR
    if span is None:
        span = _span_for(d, spec)
    if spec.shape is Shape.INSTANT:
        span = Span.YEAR
    assert period is not None and span is not None
    return Role(period, span, frozenset(members))


def _bounds(role: Role, d: PdfDisclosure, instant: bool) -> tuple[date | None, date]:
    if instant:
        end = d.period_end
        if role.period is PeriodRef.PRIOR and role.span is Span.YEAR:
            end = d.fiscal_year_start - timedelta(days=1)
        elif role.period is PeriodRef.PRIOR:
            end = _shift_years(end, -1)
        elif role.period is PeriodRef.NEXT:
            end = _shift_years(end, 1)
        return None, end
    if role.span is Span.ACC_Q1:
        start, end = d.fiscal_year_start, _add_months(d.fiscal_year_start, 3) - timedelta(days=1)
    elif role.span is Span.ACC_Q2:
        start, end = d.fiscal_year_start, _add_months(d.fiscal_year_start, 6) - timedelta(days=1)
    elif role.span is Span.ACC_Q3:
        start, end = d.fiscal_year_start, _add_months(d.fiscal_year_start, 9) - timedelta(days=1)
    else:
        start, end = d.fiscal_year_start, d.fiscal_year_end
    if role.period is PeriodRef.PRIOR:
        return _shift_years(start, -1), _shift_years(end, -1)
    if role.period is PeriodRef.NEXT:
        return _shift_years(start, 1), _shift_years(end, 1)
    return start, end


def _instant_span(role: Role, spec: SectionSpec) -> Span:
    if role.period is PeriodRef.PRIOR and spec.shape is not Shape.INSTANT:
        return role.span
    return Span.YEAR


def context_for(
    role: Role,
    spec: SectionSpec,
    d: PdfDisclosure,
    *,
    consolidated: bool,
    instant: bool | None = None,
) -> ParsedContext:
    use_instant = spec.shape is Shape.INSTANT if instant is None else instant
    used = replace(role, span=_instant_span(role, spec)) if use_instant else role
    start, end = _bounds(used, d, use_instant)
    suffix = "Instant" if use_instant else "Duration"
    ref = f"{used.period.value}{used.span.value}{suffix}"
    if used.members:
        ref = f"{ref}_{'_'.join(sorted(used.members))}"
    if not consolidated:
        ref = f"{ref}_NonConsolidated"
    dimensions = {f"pdf:{_AXIS.get(member, member)}:{member}": member for member in used.members}
    return ParsedContext(
        context_ref=ref,
        period_type="instant" if use_instant else "duration",
        start_date=None if use_instant else start,
        end_date=end,
        is_consolidated=1 if consolidated else 0,
        relative_period=None,
        dimensions=dimensions,
    )


def unit_of(grid_note: str | None, texts: tuple[str, ...]) -> UnitKind:
    joined = "".join(_compact(text) for text in texts)
    tokens = [_compact(text) for text in texts]
    if "銭" in joined.replace("金銭", "") or "株当" in joined:
        return UnitKind.PER_SHARE
    if "%" in joined or "％" in joined or "比率" in joined:
        return UnitKind.PERCENT
    if "兆円" in joined:
        return UnitKind.YEN_TRILLIONS
    if "億円" in joined:
        return UnitKind.YEN_HUNDRED_MILLIONS
    if "百万円" in joined:
        return UnitKind.YEN_MILLIONS
    if "千円" in joined:
        return UnitKind.YEN_THOUSANDS
    if "(円)" in joined or "円" in tokens:
        return UnitKind.PER_SHARE
    note = _compact(grid_note or "")
    if "兆円" in note:
        return UnitKind.YEN_TRILLIONS
    if "億円" in note:
        return UnitKind.YEN_HUNDRED_MILLIONS
    if "百万円" in note:
        return UnitKind.YEN_MILLIONS
    if "千円" in note:
        return UnitKind.YEN_THOUSANDS
    if "円銭" in note:
        return UnitKind.PER_SHARE
    if "円" in note:
        return UnitKind.YEN
    raise PdfLayoutError("no unit")


def scaled(value: Decimal, unit: UnitKind) -> Decimal:
    return value * (Decimal(10) ** unit.value[1])


def _implausible_per_share(unit: UnitKind, value: Decimal, local_name: str, spec: SectionSpec) -> bool:
    if abs(value) < _PER_SHARE_ABS_MAX:
        return False
    return unit is UnitKind.PER_SHARE or "1株" in local_name or "一株" in local_name


def _consolidation(text: str, d: PdfDisclosure, spec: SectionSpec | None = None) -> bool | None:
    solo = "個別" in text or "単体" in text
    cons = "連結" in text
    if d.consolidated and solo and not cons:
        if spec is not None and spec.axis is Axis.ITEM_COLUMNS:
            return False
        return None
    if not d.consolidated and cons and not solo:
        return None
    return d.consolidated


def _summary_origin(pages: list[Page], specs: tuple[SectionSpec, ...]) -> int:
    summary = tuple(spec for spec in specs if spec.name.startswith("summary_"))
    if not summary:
        return 0
    for page in pages:
        for line in page.lines:
            compact = _compact(line.text)
            if _LEADER.search(compact):
                continue
            heading = _heading_key(line.text)
            if any(spec.headings.search(heading) or spec.headings.search(compact) for spec in summary):
                return page.index
    return 0


def _repeated_running_head(
    hits: list[tuple[int, SectionSpec, str]], lines: list[Line], index: int, spec: SectionSpec, text: str,
) -> bool:
    if spec.name not in _STATEMENTS or not hits or lines[index].base >= _FURNITURE_TOP:
        return False
    _prev_index, prev_spec, prev_text = hits[-1]
    return prev_spec.name == spec.name and prev_text == text


def _blocks(pages: list[Page], d: PdfDisclosure) -> list[tuple[SectionSpec, list[Line], bool, str]]:
    specs = SECTIONS
    origin = _summary_origin(pages, specs)
    lines = [line for page in pages for line in page.lines]
    page_of = [page.index for page in pages for _line in page.lines]
    hits: list[tuple[int, SectionSpec, str]] = []
    for index, line in enumerate(lines):
        compact = _compact(line.text)
        if _LEADER.search(compact):
            continue
        heading = _heading_key(line.text)
        for spec in specs:
            if spec.headings.search(heading) or spec.headings.search(compact):
                if spec.name.startswith("summary_") and page_of[index] - origin >= _SUMMARY_PAGES:
                    break
                if _repeated_running_head(hits, lines, index, spec, heading or compact):
                    break
                hits.append((index, spec, heading or compact))
                break
    candidates: list[tuple[SectionSpec, list[Line], bool, str]] = []
    for nth, (index, spec, text) in enumerate(hits):
        end = hits[nth + 1][0] if nth + 1 < len(hits) else len(lines)
        if spec.axis is Axis.ITEM_COLUMNS:
            while end > index + 1 and page_of[end - 1] != page_of[index]:
                end -= 1
        if spec.namespace is None:
            continue
        consolidated = _consolidation(text, d, spec)
        if consolidated is None:
            continue
        if spec.name == "summary_solo":
            consolidated = False
        body = lines[index + 1:end]
        if spec.name in _STATEMENTS:
            body = _statement_body(body)
        candidates.append((spec, _table_lines(body, bs=spec.namespace is NS_BS, dash=spec.namespace in (NS_BS, NS_CF)), consolidated, text))
    blocks: list[tuple[SectionSpec, list[Line], bool, str]] = []
    taken: set[str] = set()
    has_income_pl = any(
        other.name == "pl" and body and not _ci_as_pl_heading(other_text)
        for other, body, _cons, other_text in candidates
    )
    for spec, body, consolidated, text in candidates:
        if spec.name in _STATEMENTS:
            if spec.name in taken or sum(1 for line in body if split_amounts(line)[1]) < _MIN_STATEMENT_ROWS:
                continue
            if spec.name == "pl" and _ci_as_pl_heading(text) and has_income_pl:
                continue
            if not _statement_matches(text, spec, d, candidates):
                continue
            taken.add(spec.name)
        blocks.append((spec, body, consolidated, text))
    return [block for block in blocks if block[0].namespace is not NS_SUMMARY]


def _ci_as_pl_heading(text: str) -> bool:
    return bool(_CI_AS_PL.fullmatch(_heading_key(text)) or _CI_AS_PL.fullmatch(_compact(text)))


def _statement_body(lines: list[Line]) -> list[Line]:
    seen_numeric = False
    for index, line in enumerate(lines):
        compact = _compact(line.text)
        if split_amounts(line)[1]:
            seen_numeric = True
            continue
        if seen_numeric and (_NOTE_HEADING.match(compact) or "。" in compact):
            return lines[:index]
    return lines


def _statement_matches(text: str, spec: SectionSpec, d: PdfDisclosure, candidates) -> bool:
    has_cons = "連結" in text
    if not d.consolidated:
        return not has_cons
    if has_cons:
        return True
    return not any(
        other.name == spec.name and body and "連結" in other_text
        for other, body, _cons, other_text in candidates
    )


def _attr_class_heading(line: Line, rest: list[Line]) -> bool:
    if not _ATTR_CLASS.search(_compact(line.text)) or split_amounts(line)[1]:
        return False
    nxt = next((other for other in rest if split_amounts(other)[1]), None)
    return nxt is None or bool(_ATTR_ITEM.search(_compact(nxt.text)))


def _wraps_into_total(rest: list[Line]) -> bool:
    nxt = next((other for other in rest if _compact(other.text)), None)
    return nxt is not None and bool(_TOTAL_WRAP.match(_compact(nxt.text)))


def _bs_dash_cells(line: Line) -> Line:
    if not any(word.text.strip() in _BS_DASH for word in line.words):
        return line
    return replace(line, words=tuple(
        replace(word, text="－") if word.text.strip() in _BS_DASH else word for word in line.words
    ))


def _bs_marked_amounts(lines: list[Line]) -> list[Line]:
    edges = [amount.x1 for line in lines for amount in split_amounts(line)[1]]

    def column_cell(word: Word) -> bool:
        return sum(1 for x1 in edges if abs(x1 - word.x1) <= COL_TOL) >= _BS_MARKED_PEERS

    def split_mark(words: tuple[Word, ...], n: int) -> bool:
        return (
            words[n].text.strip() == _BS_MARK and n + 1 < len(words)
            and bool(_BS_AMOUNT_WORD.fullmatch(words[n + 1].text.strip())) and column_cell(words[n + 1])
        )

    out: list[Line] = []
    for line in lines:
        words: list[Word] = []
        for n, word in enumerate(line.words):
            if split_mark(line.words, n):
                continue
            found = _BS_MARKED_AMOUNT.fullmatch(word.text.strip())
            if found and column_cell(word):
                word = replace(word, text=re.sub(r"\s+", "", found.group(1)))
            words.append(word)
        out.append(line if tuple(words) == line.words else replace(line, words=tuple(words)))
    return out


def _table_lines(lines: list[Line], *, bs: bool = False, dash: bool = False) -> list[Line]:
    if dash:
        lines = [_bs_dash_cells(line) for line in lines]
    if bs:
        lines = _bs_marked_amounts(lines)
    kept: list[Line] = []
    for index, line in enumerate(lines):
        compact = _compact(line.text)
        if not compact:
            continue
        if bs and _BS_OMITTED.fullmatch(compact):
            continue
        if _CLASS_HEAD.search(compact):
            continue
        if _CF_CLASS.fullmatch(compact) and not split_amounts(line)[1]:
            continue
        if _BS_CLASS.fullmatch(compact) and not split_amounts(line)[1]:
            continue
        if _PL_CLASS.fullmatch(compact) and not split_amounts(line)[1]:
            continue
        if _BS_SUBCLASS.fullmatch(compact) and not split_amounts(line)[1] and not _wraps_into_total(lines[index + 1:]):
            continue
        if _BREAKDOWN.fullmatch(compact) and not split_amounts(line)[1]:
            continue
        if (
            bs and _BS_ONLY_HEAD.fullmatch(compact) and not split_amounts(line)[1]
            and not _wraps_into_total(lines[index + 1:])
        ):
            continue
        if _attr_class_heading(line, lines[index + 1:]):
            continue
        if _RUNNING_HEAD.search(compact):
            continue
        if _LEADER.search(compact):
            amounts = split_amounts(line)[1]
            if not any(amount.value is None and not amount.tilde for amount in amounts):
                continue
        heading = _heading_key(line.text)
        if any(
            spec.headings.search(heading) or spec.headings.search(compact)
            for spec in SECTIONS
        ):
            continue
        kept.append(line)
    return kept


def _split_grids(lines: list[Line]) -> list[list[Line]]:
    chunks: list[list[Line]] = [[]]
    saw_numeric = False
    for line in lines:
        compact = _compact(line.text)
        is_unit = bool(_UNIT_ROW.search(compact))
        amounts = split_amounts(line)[1]
        if is_unit and not amounts and saw_numeric and chunks[-1]:
            prev = chunks[-1]
            moved: list[Line] = []
            while prev and not split_amounts(prev[-1])[1]:
                moved.append(prev.pop())
            moved.reverse()
            chunks.append(moved)
            saw_numeric = False
        chunks[-1].append(line)
        if amounts:
            saw_numeric = True
    return [chunk for chunk in chunks if chunk]


def _mixed_periods(headers: tuple[str, ...], spec: SectionSpec, d: PdfDisclosure) -> bool:
    if spec.shape is not Shape.INSTANT:
        return False
    texts = tuple(_compact(text) for text in headers if _compact(text))
    periods = {
        dated[0]
        for day in _dates_in(texts, d)
        if (dated := _period_from_date(day, d, spec)) is not None
    }
    return len(periods) > 1


def _statement_roles(table, spec: SectionSpec, d: PdfDisclosure) -> list[Role | None]:
    count = len(table.columns)
    roles: list[Role | None] = []
    explicit: list[bool] = []
    filled = [
        any(row.cells[index] is not None and row.cells[index].value is not None for row in table.rows)
        for index in range(count)
    ]
    headers_of = [() if _mixed_periods(column.headers, spec, d) else column.headers for column in table.columns]
    priced = [
        filled[index] and not _skipped_column(tuple(_compact(text) for text in headers if text and _compact(text)), spec)
        for index, headers in enumerate(headers_of)
    ]
    last = max(
        (index for index in range(count) if priced[index]),
        default=max((index for index in range(count) if filled[index]), default=count - 1),
    )
    for index in range(count):
        if not filled[index]:
            roles.append(None)
            explicit.append(False)
            continue
        right = role_of(headers_of[index], spec, d, rightmost=True)
        left = role_of(headers_of[index], spec, d, rightmost=False)
        role = right if index == last else left
        if role is not None and "ForecastMember" in role.members:
            role = None
        roles.append(role)
        explicit.append(right is not None and left is not None and right.period is left.period)
    by_key: dict[tuple, list[int]] = {}
    for index, role in enumerate(roles):
        if role is not None:
            by_key.setdefault((role.period, role.span, role.members), []).append(index)
    for indexes in by_key.values():
        if len(indexes) < 2:
            continue
        sure = [index for index in indexes if explicit[index]]
        for index in indexes:
            if len(sure) != 1 or index != sure[0]:
                roles[index] = None
    return roles


def sides(role: Role, amount) -> list[tuple[Role, Decimal]]:
    if amount.value is None:
        return []
    if amount.upper is None:
        return [(role, amount.value)]
    low = replace(role, members=frozenset(set(role.members) - {"UpperMember"} | {"LowerMember"}))
    high = replace(role, members=frozenset(set(role.members) - {"LowerMember"} | {"UpperMember"}))
    return [(low, amount.value), (high, amount.upper)]


def _with_bs_blocks(
    blocks: list[tuple[SectionSpec, list[Line], bool, str]], bs_blocks: list[tuple[SectionSpec, list[Line], bool, str]],
) -> list[tuple[SectionSpec, list[Line], bool, str]]:
    fresh = [block for block in bs_blocks if block[0].namespace is NS_BS]
    out: list[tuple[SectionSpec, list[Line], bool, str]] = []
    for block in blocks:
        if block[0].namespace is not NS_BS:
            out.append(block)
        elif fresh:
            out.extend(fresh)
            fresh = []
    return out + fresh


def package(pages: list[Page], d: PdfDisclosure, bs_pages: list[Page] | None = None) -> ParsedPackage:
    contexts: dict[str, ParsedContext] = {}
    facts: list[ParsedFact] = []
    labels: dict[tuple[str, str], dict[str, str]] = {}
    seen: Counter[tuple[str, str, str, str]] = Counter()

    def add(fact: ParsedFact, label: str) -> None:
        slot = (fact.namespace_key, fact.local_name, fact.context_ref, fact.unit)
        seen[slot] += 1
        if seen[slot] > 1:
            fact = replace(fact, local_name=f"{fact.local_name}#{seen[slot]}")
        facts.append(fact)
        labels.setdefault((fact.namespace_key, fact.local_name), {"label_ja": label})

    blocks = _blocks(pages, d)
    if bs_pages is not None and bs_pages != pages:
        blocks = _with_bs_blocks(blocks, _blocks(bs_pages, d))
    for spec, lines, consolidated, _heading in blocks:
        if spec.namespace is None or not lines:
            continue
        cf_closed = False
        for chunk in _split_grids(lines):
            if cf_closed:
                break
            try:
                table = grid(chunk, label_below=spec.namespace is NS_BS)
            except PdfLayoutError:
                continue
            cf_closed = spec.namespace is NS_CF and any(_CASH_CLOSING.search(label_key(row.label)) for row in table.rows)
            closed = False
            column_roles = _statement_roles(table, spec, d)
            note_column = spec.namespace is NS_BS and any(
                _BS_NOTE_COLUMN in _compact(header) for column in table.columns for header in column.headers
            )
            per_share_above = False
            for row in table.rows:
                row_label = _compact(row.label)
                if closed:
                    break
                closed = spec.namespace is NS_BS and bool(_BS_GRAND_TOTAL.fullmatch(label_key(row.label)))
                per_share_row = per_share_above and bool(_PER_SHARE_SIBLING.fullmatch(row_label))
                per_share_above = "株当" in row_label or per_share_row
                for index, (column, amount) in enumerate(zip(table.columns, row.cells)):
                    if amount is None or amount.value is None:
                        continue
                    item_text = _BS_NOTE_SUFFIX.sub("", row.label) if note_column else row.label
                    role_texts = column.headers
                    role = column_roles[index]
                    if role is None or not item_text.strip() or _is_unit_token(item_text):
                        continue
                    try:
                        unit = UnitKind.PER_SHARE if per_share_row else unit_of(table.unit_note, (item_text, *role_texts))
                    except PdfLayoutError:
                        continue
                    base_local = label_key(item_text)
                    if spec.namespace is NS_BS:
                        base_local = _BS_NOTE_PREFIX.sub("", base_local)
                    if spec.namespace is NS_CF:
                        base_local = _CF_NOTE_LIST.sub("", base_local)
                    if not base_local:
                        continue
                    numeric_base = _ONE_YEAR_LEAD.sub("", base_local)
                    if spec.namespace in (NS_BS, NS_CF):
                        numeric_base = _TERM_IN_LABEL.sub("", numeric_base)
                    if _NUMERIC_ITEM.search(numeric_base) and "株" not in base_local:
                        continue
                    if unit is UnitKind.PERCENT and "率" not in base_local:
                        continue
                    for side, raw in sides(role, amount):
                        value = scaled(raw, unit)
                        if _implausible_per_share(unit, value, base_local, spec):
                            continue
                        if (
                            spec.namespace is NS_PL
                            and d.standard == "IFRS"
                            and _IFRS_EXPENSE_ABS.fullmatch(base_local)
                            and value < 0
                        ):
                            value = -value
                        cash_instant = spec.namespace is NS_CF and bool(_CASH_BALANCE.search(base_local))
                        ctx = context_for(
                            side, spec, d,
                            consolidated=consolidated,
                            instant=True if cash_instant else None,
                        )
                        contexts.setdefault(ctx.context_ref, ctx)
                        fact = ParsedFact(
                            namespace_uri=spec.namespace.uri,
                            namespace_key=spec.namespace.key,
                            local_name=base_local,
                            context_ref=ctx.context_ref,
                            unit=unit.value[0],
                            scale=unit.value[1],
                            value_num=value,
                            value_text=None,
                            is_nil=False,
                            is_numeric=True,
                        )
                        add(fact, item_text)
    if not facts:
        raise PdfLayoutError("no in-scope table")
    assign_relative_periods(list(contexts.values()), d.period_end)
    return ParsedPackage(
        contexts=list(contexts.values()),
        facts=facts,
        labels=labels,
        ixbrl_files=[],
        fiscal_year_end=d.period_end,
    )
