from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple

from sqlalchemy import Connection, Select, String, case, func, null, select, type_coerce, union_all
from sqlalchemy.types import NullType

from app.disclosure_kinds import KINDS, matched
from app.market.forecast_range import CURRENT_KEYS, NEXT_KEYS, half_keys
from app.models import (
    EdinetBuyback, EdinetBuybackResolution, EdinetDocument, LargeHolding, LargeHoldingReport, MonthlyElement,
    MonthlyPastValue, MonthlyPublication, MonthlyValue, Statement, TdnetDisclosure, XbrlFiling, XbrlFinancial,
    XbrlMajorShareholder, XbrlSegment, XbrlShareholderFiling, XbrlStdItem,
)
from app.monthly.tree import MONTHLY_TREES, assign_tree_rows, tree_payload
from app.point_in_time import readable_sql
from app.xbrl.statements import PERIOD_TYPES, RAW_DIV, STANDARD_SUFFIX

FETCH = 5_000
PATH_SEPARATOR = " > "

Derive = Callable[[Any], tuple[Any, ...]]


class Column(NamedTuple):
    name: str
    sql: Any
    about: str


class Derived(NamedTuple):
    name: str
    about: str


@dataclass(frozen=True)
class Dataset:
    name: str
    about: str
    moment: Any
    fields: tuple[Column, ...]
    tables: Any
    order: tuple[Any, ...]
    where: tuple[Any, ...] = ()
    stamp: str = "Disc"
    derived: tuple[Derived, ...] = ()
    derive: Callable[[Connection], Derive] | None = None

    @property
    def columns(self) -> dict[str, str]:
        return {
            f"{self.stamp}Date": "読めるようになった日（YYYY-MM-DD、日本時間）。空は分からない",
            f"{self.stamp}Time": "読めるようになった時刻（HH:MM:SS、日本時間）。日付だけ分かる行は 23:59:59",
            **{c.name: c.about for c in (*self.fields, *self.derived)},
        }

    def statement(self) -> Select:
        at = readable_sql(self.moment)
        shown = (func.substr(at, 1, 10), func.substr(at, 12, 8), *(c.sql for c in self.fields))
        return (
            select(*(type_coerce(sql, NullType()).label(f"c{i}") for i, sql in enumerate(shown)))
            .select_from(self.tables).where(*self.where).order_by(at, *self.order)
        )

    def rows(self, conn: Connection) -> Iterator[Sequence[Any]]:
        derive = self.derive(conn) if self.derive else None
        for row in conn.execution_options(yield_per=FETCH).execute(self.statement()):
            yield row if derive is None else (*row, *derive(row))


def _flag(condition: Any) -> Any:
    return case((condition, "true"), else_="false")


def _clocked(day: Any, clock: Any) -> Any:
    return type_coerce(day, String) + " " + func.coalesce(func.nullif(clock, ""), "00:00:00")


F, S, I = XbrlFiling, Statement, XbrlStdItem
_CODE = "銘柄コード（5 桁）"
_DISC_NO = "開示番号（14 桁）。J-Quants の DiscNo と同じ"
_DOC_ID = "EDINET の書類管理番号"
_DOC_TYPE = "開示書類種別。J-Quants の DocType と同じ"
_PER_TYPE = "当会計期間の種類（1Q・2Q・3Q・FY）"
_AMENDS = "訂正元の書類の書類管理番号（訂正報告書のみ）"
_REPORTS = "120 有価証券報告書、140 四半期報告書、160 半期報告書、130・150・170 はその訂正"
_DOC_TYPE_CODE = case(
    *(((F.source == "edinet") & (F.doc_type == kind) & F.is_amendment.is_(amended), code)
      for kind, amended, code in (
          ("annual", False, "120"), ("annual", True, "130"), ("quarterly", False, "140"), ("quarterly", True, "150"),
          ("semiannual", False, "160"), ("semiannual", True, "170"))),
)
_FILING_FIELDS = (
    Column("Code", F.code, f"{_CODE}。EDINET の書類は提出したときのコード"),
    Column("Source", F.source, (
        "出どころ。tdnet は決算短信の XBRL、tdnet_pdf は決算短信の PDF から読んだもの、"
        "edinet は有価証券報告書・四半期報告書・半期報告書")),
    Column("DiscNo", F.disclosure_no, f"{_DISC_NO}。EDINET の書類は空"),
    Column("DocId", case((F.source == "edinet", F.doc_id)), f"{_DOC_ID}。決算短信は空"),
    Column("DocType", S.type_of_document, f"{_DOC_TYPE}。EDINET の書類は空"),
    Column("DocTypeCode", _DOC_TYPE_CODE, f"EDINET の書類種別コード（{_REPORTS}）。決算短信は空"),
    Column("IsAmend", _flag(F.is_amendment), "訂正した書類なら true"),
    Column("AcctStd", case({"JPGAAP": "JP", **STANDARD_SUFFIX}, value=F.accounting_standard), "会計基準（JP・IFRS・US）"),
    Column("CurPerType", case(PERIOD_TYPES, value=F.period_type), _PER_TYPE),
    Column("CurFYEn", func.coalesce(S.fiscal_year_end, case((F.doc_type == "annual", F.fiscal_year_end))),
           "当事業年度終了日。EDINET の四半期報告書・半期報告書は空"),
)
_SAME_PERIOD = (
    "同じ期の値が、決算短信と有価証券報告書などの両方にある（Source で見分ける）。"
    "訂正した書類は別の行で、訂正前の行も残る。ある時刻に読めた値は、"
    "DiscDate・DiscTime がその時刻以前の行のうち、いちばん新しい書類の値"
)
_WITHDRAWN = "取り下げ・不開示になった EDINET の書類は、取り下げの前に読めた行も含めて入らない"

FINANCIAL_ITEMS = {
    "cash_and_deposits": "CashDep", "current_assets": "CurAst", "noncurrent_assets": "NonCurAst", "total_assets": "TA",
    "current_liabilities": "CurLiab", "noncurrent_liabilities": "NonCurLiab", "total_liabilities": "TL",
    "shareholders_equity": "StkEq", "net_assets": "Eq",
    "net_sales": "Sales", "cost_of_sales": "COGS", "gross_profit": "GP", "sga": "SGA", "operating_income": "OP",
    "ordinary_income": "OdP", "profit_before_tax": "PBT", "net_income": "NP", "eps_basic": "EPS", "eps_diluted": "DEPS",
    "operating_cf": "CFO", "investing_cf": "CFI", "financing_cf": "CFF", "capex": "Capex", "depreciation": "Dep",
    "cash_end": "CashEq",
    "bps": "BPS", "equity_ratio": "EqAR", "roe": "ROE", "shares_issued": "ShOutFY", "treasury_shares": "TrShFY",
    "employees": "Emp", "employee_avg_age": "EmpAge", "employee_avg_tenure": "EmpTenure",
    "employee_avg_salary": "EmpSalary", "rd_expenses": "RD", "capex_reported": "CapexRpt",
}
SEGMENT_ITEMS = {"seg_net_sales": "SegSales", "seg_external_sales": "SegExtSales", "seg_profit": "SegProfit",
                 "seg_assets": "SegAst"}
DIVIDEND = "dps"
_ITEM = (
    "科目。Sales・OP・OdP・NP・EPS・DEPS・TA・Eq・EqAR・BPS・CFO・CFI・CFF・CashEq・ShOutFY・TrShFY・ROE は "
    "J-Quants の /fins/summary と同じ名前（個別も NC を付けず、Cons で見分ける）。"
    "StkEq は株主資本合計（IFRS は親会社の所有者に帰属する持分）で、J-Quants の ShEq（自己資本）とは別"
)


def _values(table: Any, items: dict[str, str], item_about: str) -> tuple[Column, ...]:
    return (
        Column("Cons", _flag(table.is_consolidated), "連結なら true、個別なら false"),
        Column("CurPerSt", table.period_start, "値の期間の開始日。期末の残高などは空"),
        Column("CurPerEn", table.period_end, "値の期間の終了日（残高はその時点）"),
        Column("Stmt", I.statement, "どの表か（BS 貸借対照表、PL 損益計算書、CF キャッシュ・フロー計算書、OTHER 指標など、SEG セグメント）"),
        Column("Section", I.section, "表の中の区分（current_assets・operating など）"),
        Column("SortOrder", I.display_order, "科目の並び順（小さい順）"),
        Column("Item", case(items, value=I.code, else_=I.code), item_about),
        Column("ItemName", I.label_ja, "科目の日本語名"),
        Column("Val", table.value, "値。金額は円、割合は小数（J-Quants と同じ）"),
        Column("Unit", table.unit, (
            "Val の単位。JPY 円、JPYPerShares 1 株あたりの円、JPYPerUnits 1 口あたりの円、USD・USDPerShares 米ドル、"
            "shares 株、ratio 小数の割合、persons 人、years 年")),
    )


FINANCIALS = Dataset(
    "fins/financials",
    (
        "決算短信・有価証券報告書・四半期報告書・半期報告書の財務 3 表の標準科目（実績）。1 行が 1 書類 × 連結か個別か × 1 科目。"
        "ここにあるのは標準科目だけ。売上債権・棚卸資産・有利子負債などは financial_statements に code を渡す"
        "（既定で主要科目、detail=full で全科目）。1 銘柄ずつなので、先に候補を絞ってから使う。"
        "会社予想と配当は J-Quants の /fins/summary、レンジの予想は fins/forecast-ranges。"
        "合計の科目（TA など）と、その中の科目（CurAst など）が並ぶので、単純に足さない。"
        f"{_SAME_PERIOD}。{_WITHDRAWN}。"
        "有価証券報告書などは 2016 年 11 月から、決算短信は 2021 年 8 月から"
    ),
    F.submitted_at,
    (*_FILING_FIELDS, *_values(XbrlFinancial, FINANCIAL_ITEMS, _ITEM)),
    XbrlFinancial.__table__.join(F, F.id == XbrlFinancial.filing_id).join(I, I.id == XbrlFinancial.std_item_id)
    .outerjoin(S, S.disclosure_no == F.disclosure_no),
    (F.code, F.doc_id, XbrlFinancial.is_consolidated.desc(), I.display_order, I.code, XbrlFinancial.period_end,
     XbrlFinancial.target_period),
    (XbrlFinancial.value_kind == "actual", I.code != DIVIDEND),
)

SEGMENTS = Dataset(
    "fins/segments",
    (
        "決算短信・有価証券報告書などのセグメント情報。1 行が 1 書類 × 1 セグメント × 1 科目。"
        "合計・調整額・報告セグメント計の行も並ぶので、SegKind で分けてから足す。"
        "セグメントの名前と区分は書類ごとの記載のままで、年度の間でそろえていない。"
        f"{_SAME_PERIOD}。{_WITHDRAWN}"
    ),
    F.submitted_at,
    (
        *_FILING_FIELDS,
        Column("Axis", XbrlSegment.axis, "セグメントの切り口（XBRL の軸）"),
        Column("SegId", XbrlSegment.member, "セグメントの識別子（XBRL のメンバー。pdf: で始まるのは PDF から読んだもの）"),
        Column("SegName", XbrlSegment.member_label_ja, "書類に書かれたセグメントの名前。空は名前を持たない標準の区分"),
        Column("SegKind", XbrlSegment.member_kind, (
            "segment 各セグメント、subtotal 報告セグメント計、other その他、reconciling 調整額、total 合計、unknown 分からない")),
        *_values(XbrlSegment, SEGMENT_ITEMS, (
            "科目。SegSales セグメント売上高、SegExtSales 外部顧客への売上高、SegProfit セグメント利益、SegAst セグメント資産")),
    ),
    XbrlSegment.__table__.join(F, F.id == XbrlSegment.filing_id).join(I, I.id == XbrlSegment.std_item_id)
    .outerjoin(S, S.disclosure_no == F.disclosure_no),
    (F.code, F.doc_id, XbrlSegment.is_consolidated.desc(), I.display_order, I.code, XbrlSegment.axis, XbrlSegment.member,
     XbrlSegment.period_end),
    (XbrlSegment.is_prior.is_(False),),
)

RANGE_ITEMS = (
    *CURRENT_KEYS.values(), *half_keys(CURRENT_KEYS).values(), *NEXT_KEYS.values(), *half_keys(NEXT_KEYS).values(),
    *(f"F{k}" for k in RAW_DIV.values()), *(f"NxF{k}" for k in RAW_DIV.values()),
)

FORECAST_RANGES = Dataset(
    "fins/forecast-ranges",
    (
        "会社の予想のうち、レンジ（下限〜上限）で出たもの。1 行が 1 開示。"
        "J-Quants の /fins/summary はレンジの予想を収録しない（空になる）ので、DiscNo でつないで補う。"
        "列は /fins/summary の項目名のあとに Lo（下限）・Hi（上限）を付けたもの。1 つの値で出た項目は空。"
        "訂正・修正は別の開示の行で、前の行も残る。2026-08-10 の開示から。それより前は入っていない"
    ),
    _clocked(S.disclosed_date, S.disclosed_time),
    (
        Column("Code", S.code, _CODE),
        Column("DiscNo", S.disclosure_no, _DISC_NO),
        Column("DocType", S.type_of_document, _DOC_TYPE),
        Column("CurPerType", S.type_of_period, _PER_TYPE),
        Column("CurPerSt", S.period_start, "当会計期間開始日"),
        Column("CurPerEn", S.period_end, "当会計期間終了日"),
        Column("CurFYSt", S.fiscal_year_start, "当事業年度開始日"),
        Column("CurFYEn", S.fiscal_year_end, "当事業年度終了日"),
        *(
            Column(f"{item}{side}", func.json_extract(S.forecast_ranges, f"$.{item}[{i}]"), f"J-Quants の {item} の{label}")
            for item in RANGE_ITEMS for i, (side, label) in enumerate((("Lo", "下限（円）"), ("Hi", "上限（円）")))
        ),
    ),
    S.__table__,
    (S.disclosure_no,),
    (S.forecast_ranges.isnot(None),),
)


def _monthly_versions():
    same = ("code", "year", "element", "month")
    past, now = MonthlyPastValue, MonthlyValue
    every = union_all(
        select(*(getattr(past, k) for k in same), past.value, type_coerce(past.until, NullType()).label("until")),
        select(*(getattr(now, k) for k in same), now.value, null().label("until")),
    ).cte("versions")
    keys = [every.c[k] for k in same]
    before = func.lag(every.c.until).over(partition_by=keys, order_by=(every.c.until.is_(None), every.c.until))
    return select(*keys, every.c.value, every.c.until, before.label("since")).cte("revisions")


V, E, P = _monthly_versions(), MonthlyElement, MonthlyPublication
_PUBLISHED = readable_sql(case((P.published_on.isnot(None), _clocked(P.published_on, P.published_time))))


def _places(conn: Connection) -> Derive:
    years: dict[tuple[str, int], dict[str, str]] = {}
    query = (
        select(E.code, E.year, E.element, E.unit)
        .where(select(MonthlyValue.code).where(
            MonthlyValue.code == E.code, MonthlyValue.year == E.year, MonthlyValue.element == E.element).exists())
        .order_by(E.code, E.year, E.sort_order)
    )
    for code, year, element, unit in conn.execute(query):
        if code in MONTHLY_TREES:
            years.setdefault((code, year), {})[element] = unit
    found = {(code, year, element): place for (code, year), units in years.items()
             for element, place in year_places(code, units).items()}
    return lambda row: found.get((row.c2, row.c3, row.c5), (None, None, None))


def year_places(code: str, units: dict[str, str]) -> dict[str, tuple[str, str | None, str | None]]:
    rows = assign_tree_rows(code, list(units))
    paths = {element: tuple(row["path"]) for element, row in rows.items()}
    memo = _memo_paths((tree_payload(code, list(units)) or {"tree": []})["tree"])
    peers: dict[tuple[Any, ...], list[str]] = {}
    for element, row in rows.items():
        if row["metric"]:
            peers.setdefault((paths[element], row["metric"], units[element]), []).append(element)

    def parent_of(element: str) -> str | None:
        for depth in range(len(paths[element]) - 1, 0, -1):
            above = peers.get((paths[element][:depth], rows[element]["metric"], units[element]))
            if above:
                return above[0] if len(above) == 1 else None
        return None

    parents = {element: parent_of(element) for element in rows}
    broken_down = Counter(parent for element, parent in parents.items() if parent and paths[element] not in memo)

    def kind(element: str) -> str | None:
        if parents[element]:
            return "memo" if paths[element] in memo else "subtotal" if broken_down[element] else "part"
        return "total" if broken_down[element] else None

    return {element: (PATH_SEPARATOR.join(paths[element]), parents[element], kind(element)) for element in rows}


def _memo_paths(nodes: list[dict[str, Any]], above: tuple[str, ...] = ()) -> set[tuple[str, ...]]:
    found: set[tuple[str, ...]] = set()
    for node in nodes:
        path = (*above, node["name"])
        found |= ({path} if node["part"] else set()) | _memo_paths(node["children"], path)
    return found


MONTHLY = Dataset(
    "monthly/values",
    (
        "会社が出す月次の数字。1 行が 1 銘柄 × 1 か月 × 1 項目 × 1 つの版。月次の表を作っている約 230 社だけで、全銘柄ではない。"
        "会社が値を訂正したときは、訂正前と訂正後が別の行になる。ある時刻に読めた値は、DiscDate・DiscTime がその時刻以前で、"
        "RevDate・RevTime が空か、その時刻より後の行。2026 年 12 月より前に置き換わった値は、訂正前が残っていないことがある。"
        "公表日が分からない月は DiscDate が空で、Key に undated の付くファイルに入る（いつ読めたか分からないので、過去の検証には使わない）。"
        "合計の行と内訳の行が並び、前年比の行もあるので、単純に足さない。"
        "Path・ParentItem・RowType は今の表示の設定で付けたもので、当時の書類の記載ではない。設定の無い会社と、設定で決まらない行は空"
    ),
    func.max(func.coalesce(V.c.since, _PUBLISHED), func.coalesce(_PUBLISHED, V.c.since)),
    (
        Column("Code", V.c.code, _CODE),
        Column("Year", V.c.year, "対象の年（暦年）"),
        Column("Month", V.c.month, "対象の月（1〜12）"),
        Column("Item", V.c.element, "項目名（会社の月次の表の行）"),
        Column("SortOrder", E.sort_order, "その年の表の中の行の順（小さい順）"),
        Column("Unit", E.unit, "number は会社の表のままの数（円か千円か件かなどは項目による）、yoy_index は前年比（前年と同じなら 100）"),
        Column("Val", V.c.value, "値"),
        Column("RevDate", func.substr(V.c.until, 1, 10), "この値が次の値に置き換わった日。空は今も同じ値"),
        Column("RevTime", func.substr(V.c.until, 12, 8), "この値が次の値に置き換わった時刻"),
        Column("DateBasis", P.basis, (
            "その月の最初の公表日の出どころ。tdnet 開示の日、ir_page 会社のページの日付、manual 人が調べた日、"
            "first_seen ページで初めて見た日（実際の公表はそれ以前）、unknown 分からない")),
        Column("DateConf", P.confidence, "その公表日の確かさ。exact 特定できた、estimated 推定、unknown 分からない"),
    ),
    V.join(E, (E.code == V.c.code) & (E.year == V.c.year) & (E.element == V.c.element))
    .outerjoin(P, (P.code == V.c.code) & (P.year == V.c.year) & (P.month == V.c.month)),
    (V.c.code, V.c.year, V.c.month, E.sort_order, V.c.element, V.c.until.is_(None), V.c.until),
    derived=(
        Derived("Path", f"表の階層の道筋。親から順に「{PATH_SEPARATOR.strip()}」で区切る"),
        Derived("ParentItem", "この行を内訳に持つ、同じ年の表の行の Item。空は、無いか分からない"),
        Derived("RowType", (
            "total 内訳の行がある合計、subtotal 上の行の内訳でもある小計、part 内訳、"
            "memo 内数（上の行に含まれるが、ほかの内訳と足して合計にはならない）。空は分からない")),
    ),
    derive=_places,
)

T = TdnetDisclosure


def _kind(_conn: Connection) -> Derive:
    def kind(row: Any) -> tuple[str | None, str | None]:
        found = matched(row.c4 or "")
        return (found[0], KINDS[found[0]][1]) if found else (None, None)
    return kind


DISCLOSURES = Dataset(
    "td/list",
    "TDnet の適時開示の一覧。1 行が 1 開示。2021-08-02 から。訂正の開示は別の番号の別の行になる。種類は題名の言葉から付けたもの",
    T.disclosed_at,
    (
        Column("Code", T.code, _CODE),
        Column("DiscNo", T.disclosure_no, _DISC_NO),
        Column("Title", T.title, "開示の題名。空は題名が分からない開示"),
    ),
    T.__table__,
    (T.disclosure_no,),
    derived=(
        Derived("Kind", "題名から付けた種類（" + "・".join(KINDS) + "）。どれにも当たらなければ空"),
        Derived("KindName", "種類の日本語名"),
    ),
    derive=_kind,
)

H, M = XbrlShareholderFiling, XbrlMajorShareholder

MAJOR_SHAREHOLDERS = Dataset(
    "edinet/major-shareholders",
    (
        "有価証券報告書・半期報告書・四半期報告書の大株主の状況。1 行が 1 書類 × 1 株主。列は J-Quants の /edinet/major-shareholders に合わせた。"
        "所有株式数の表だけで、議決権の表は入らない。大株主の表を読み取れていない書類は行が無い。"
        f"訂正した書類は別の行で、訂正前の行も残る。{_WITHDRAWN}"
    ),
    F.submitted_at,
    (
        Column("DocId", F.doc_id, _DOC_ID),
        Column("Code", F.code, f"提出会社の{_CODE}"),
        Column("DocTypeCode", _DOC_TYPE_CODE, f"書類種別コード（{_REPORTS}）"),
        Column("ParDocId", H.amends_doc_id, _AMENDS),
        Column("CurPerEn", H.as_of, "当会計期間の終了日（大株主の状況の時点）"),
        Column("Rank", M.rank, "順位"),
        Column("HldrName", M.name, "株主の氏名又は名称"),
        Column("HldrAddr", M.address, "株主の住所"),
        Column("ShsHeld", M.shares_held, "所有株式数（株）"),
        Column("ShsRatio", M.shareholding_ratio, "発行済株式（自己株式を除く）に対する所有割合。小数（0.1881 = 18.81%）"),
    ),
    M.__table__.join(H, H.filing_id == M.filing_id).join(F, F.id == M.filing_id),
    (F.doc_id, M.rank),
    (M.basis == "shares", H.withdrawn.is_(False)),
    stamp="Sub",
)

R, N = LargeHoldingReport, LargeHolding
_LARGE_FORMS = {"010000": "1", "010002": "2", "020002": "3", "030000": "4", "030002": "5", "090001": "6"}

LARGE_HOLDINGS = Dataset(
    "edinet/large-volume-shareholders",
    (
        "大量保有報告書・変更報告書とその訂正。1 行が 1 書類 × 1 保有者。列は J-Quants の /edinet/large-volume-shareholders に合わせた。"
        "TotalShs で始まる列と TotalOutStks は書類の合計で、同じ書類の行に同じ値が並ぶので足さない。"
        f"訂正報告書は別の書類の行で、訂正前の行も残る。{_WITHDRAWN}"
    ),
    func.coalesce(R.submit_datetime, _clocked(R.file_date, null())),
    (
        Column("DocId", R.doc_id, _DOC_ID),
        Column("Code", func.coalesce(R.code, R.issuer_sec_code), (
            f"発行者（保有された銘柄）の{_CODE}。上場廃止などで今の銘柄一覧に無ければ、書類に書かれたコード")),
        Column("EdinetCode", R.issuer_edinet_code, "発行者の EDINET コード"),
        Column("IsrName", R.issuer_name, "発行者名"),
        Column("DocTypeCode", R.doc_type_code, "書類種別コード（350 大量保有報告書・変更報告書、360 訂正）"),
        Column("RptOblgDate", R.obligation_date, "報告義務発生日"),
        Column("ParDocId", R.amends_doc_id, _AMENDS),
        Column("LargeHldgTypeCode", case(_LARGE_FORMS, value=R.form_code, else_="0"), (
            "1 大量保有報告書、2 変更報告書、3 変更報告書（短期大量譲渡）、4 大量保有報告書（特例対象株券等）、"
            "5 変更報告書（特例対象株券等）、6 訂正報告書、0 不明")),
        Column("DocTitle", R.title, "書類表題"),
        Column("ChgRsn", R.reason, "変更事由（変更報告書のみ）"),
        Column("TotalShsHeld", R.shares_held, "保有株券等の数の合計（株）"),
        Column("TotalShsRatio", R.holding_ratio, "株券等保有割合の合計。小数（0.1343 = 13.43%）"),
        Column("TotalShsRatioLast", R.holding_ratio_prev, "直前の報告書の株券等保有割合の合計（変更報告書のみ）"),
        Column("TotalOutStks", R.outstanding_shares, "発行済株式等総数（株）"),
        Column("HldrNo", N.holder_no, "書類の中の保有者の番号（1 から）"),
        Column("HldrName", N.name, "保有者の氏名又は名称"),
        Column("HldrEdinetCode", N.edinet_code, "保有者の EDINET コード"),
        Column("LargeHldrTypeRaw", N.holder_type, "保有者区分（個人・法人の別）の書類の記載"),
        Column("HldgPurp", N.purpose, "保有目的"),
        Column("ImpProp", N.important_proposal, "重要提案行為等"),
        Column("ShsHeld", N.shares_held, "この保有者の保有株券等の数（株）"),
        Column("ShsRatio", N.holding_ratio, "この保有者の株券等保有割合。小数"),
        Column("ShsRatioLast", N.holding_ratio_prev, "この保有者の直前の報告書の株券等保有割合（変更報告書のみ）"),
        Column("OwnFund", N.own_funds, "取得資金のうち自己資金額（円）"),
        Column("TotalBrw", N.borrowings, "取得資金のうち借入金額計（円）"),
        Column("TotalOther", N.other_funds, "取得資金のうちその他金額計（円）"),
        Column("TotalFund", N.total_funds, "取得資金合計（円）"),
    ),
    R.__table__.outerjoin(N, N.doc_id == R.doc_id),
    (R.doc_id, N.holder_no),
    (R.parse_status == "parsed", R.withdrawn.is_(False)),
    stamp="Sub",
)

B, D = EdinetBuyback, EdinetBuybackResolution
_LISTED_CODE = (
    select(func.max(EdinetDocument.sec_code)).where(EdinetDocument.doc_id == B.doc_id).correlate(B).scalar_subquery()
)

BUYBACKS = Dataset(
    "edinet/buybacks",
    (
        "自己株券買付状況報告書とその訂正（EDINET）。1 行が 1 書類 × 1 つの決議で、決議の無い書類も 1 行出る。"
        "Total で始まる列と ShOut・TrSh は書類の値で、同じ書類の行に同じ値が並ぶので足さない。"
        "取得を決めた日の開示は td/list の Kind が buyback の行で、この報告書は翌月に出る。"
        f"訂正報告書は別の書類の行で、訂正前の行も残る。{_WITHDRAWN}"
    ),
    func.coalesce(B.submit_datetime, _clocked(B.file_date, null())),
    (
        Column("DocId", B.doc_id, _DOC_ID),
        Column("Code", func.coalesce(B.code, _LISTED_CODE), (
            f"{_CODE}。上場廃止などで今の銘柄一覧に無ければ、提出したときのコード。空は、書類一覧にも証券コードが無い会社や投資法人")),
        Column("EdinetCode", B.edinet_code, "提出者の EDINET コード"),
        Column("FilerName", B.filer_name, "提出者名"),
        Column("DocTypeCode", B.doc_type_code, "書類種別コード（220 自己株券買付状況報告書、230 訂正）"),
        Column("ParDocId", B.amends_doc_id, _AMENDS),
        Column("PerSt", B.period_start, "報告期間の開始日"),
        Column("PerEn", B.period_end, "報告期間の終了日"),
        Column("ShOut", B.issued_shares, "報告月末の発行済株式総数（投資法人は投資口）"),
        Column("TrSh", B.treasury_shares, "報告月末の保有自己株式数"),
        Column("TotalMonShs", B.month_shares, "報告月に取得した株数（決議の合計）"),
        Column("TotalMonAmt", B.month_amount, "報告月に取得した価額の総額（円。決議の合計）"),
        Column("ResNo", D.resolution_no, "書類の中の決議の番号（1 から）。空は決議の無い書類"),
        Column("ResBody", D.body, "決議した機関"),
        Column("ResDate", D.resolution_date, "決議日"),
        Column("AcqSt", D.acquire_from, "取得期間の開始日"),
        Column("AcqEn", D.acquire_to, "取得期間の終了日"),
        Column("LimShs", D.limit_shares, "決議の枠（株）"),
        Column("LimAmt", D.limit_amount, "決議の枠（価額の総額、円）"),
        Column("MonShs", D.month_shares, "報告月に取得した株数"),
        Column("MonAmt", D.month_amount, "報告月に取得した価額（円）"),
        Column("CumShs", D.cumulative_shares, "報告月末までに取得した株数の累計"),
        Column("CumAmt", D.cumulative_amount, "報告月末までに取得した価額の累計（円）"),
        Column("ShsProg", D.progress_shares, "株数の進捗。小数（0.5297 = 52.97%）"),
        Column("AmtProg", D.progress_amount, "価額の進捗。小数"),
    ),
    B.__table__.outerjoin(D, D.doc_id == B.doc_id),
    (B.doc_id, D.resolution_no),
    (B.parse_status == "parsed", B.withdrawn.is_(False)),
    stamp="Sub",
)

DATASETS: dict[str, Dataset] = {d.name: d for d in (
    FINANCIALS, SEGMENTS, FORECAST_RANGES, MONTHLY, DISCLOSURES, MAJOR_SHAREHOLDERS, LARGE_HOLDINGS, BUYBACKS,
)}
