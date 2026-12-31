from __future__ import annotations

from datetime import date

from app.xbrl.major_customers import read_customers
from tests.xbrl.customer_fixture import (
    CURRENT,
    IFRS_CUSTOMERS,
    IFRS_NOTES,
    JP_CUSTOMERS,
    JP_SEGMENT_NOTES,
    NONCONSOLIDATED,
    PRIOR,
    customers_zip,
    para,
    table,
)

THOUSAND, MILLION = 1_000, 1_000_000
HEAD = ["顧客の名称又は氏名", "売上高", "関連するセグメント名"]


def _read(html: str, sales: int | None, *, element: str = JP_CUSTOMERS, ctx: str = CURRENT, sales_ctx: str = CURRENT,
          extra: dict[str, str] | None = None):
    facts = [("NetSales", sales, sales_ctx)] if sales is not None else []
    return read_customers(customers_zip([(element, html, ctx)], facts, extra))


def _rows(reading) -> list[tuple]:
    return [(r.name, r.segment, r.value_yen) for r in reading.rows]


def test_header_table_in_thousands_keeps_names_verbatim_and_checks_sales():
    html = para("３．主要な顧客ごとの情報", "（単位：千円）") + table(
        HEAD, ["Apple Inc.", "300,000", "電子部品事業"], ["株式会社　山田  商店", "150,000", "電子部品事業"],
        ["合計", "450,000", ""],
    )
    got = _read(html, 1_000_000 * THOUSAND)
    assert (got.status, got.reason, got.unit_yen, got.unit_guessed, got.sales_yen) == (
        "parsed", None, THOUSAND, False, 1_000_000 * THOUSAND)
    assert (got.period_start, got.period_end, got.is_consolidated) == (date(2025, 4, 1), date(2026, 3, 31), True)
    assert _rows(got) == [
        ("Apple Inc.", "電子部品事業", 300_000 * THOUSAND),
        ("株式会社 山田 商店", "電子部品事業", 150_000 * THOUSAND),
    ]
    assert [r.seq for r in got.rows] == [0, 1]


def test_millions_with_the_segment_column_first():
    html = para("(単位：百万円)") + table(["関連するセグメント名", "相手先", "売上高"], ["自動車部品", "トヨタ自動車㈱", "12,345"])
    got = _read(html, 50_000 * MILLION)
    assert (got.status, got.unit_yen) == ("parsed", MILLION)
    assert _rows(got) == [("トヨタ自動車㈱", "自動車部品", 12_345 * MILLION)]


def test_two_period_table_takes_the_current_column_and_skips_dashes():
    html = para("(単位：百万円)") + table(
        ["", "関連するセグメント名", "前連結会計年度 (自 2024年４月１日 至 2025年３月31日)",
         "当連結会計年度 (自 2025年４月１日 至 2026年３月31日)"],
        ["A社", "機械", "9,000", "－"], ["B社", "機械", "3,000", "4,000"],
    )
    got = _read(html, 20_000 * MILLION)
    assert got.status == "parsed"
    assert _rows(got) == [("B社", "機械", 4_000 * MILLION)]

    only_prior = para("(単位：千円)") + table(
        ["", "関連する主な事業セグメント", "前連結会計年度", "当連結会計年度"], ["任天堂株式会社", "マーケティング", "5,223,580", "－"],
    ) + para("（注）当連結会計年度において連結売上収益の10％未満であるため、記載を省略しております。")
    none = _read(only_prior, 30_000_000 * THOUSAND, element=IFRS_CUSTOMERS)
    assert (none.status, none.rows) == ("none", ())
    assert "10%未満" in none.reason


def test_unit_in_its_own_table_and_a_table_split_by_a_page_break():
    html = para("３．主要な顧客ごとの情報") + table(["（単位：千円）"]) + table(
        ["顧客の名称又は氏名", "売上高に占める割合(%)", "売上高", "関連するセグメント名"], ["株式会社マクニカ", "27.1", "786,538", "LSI事業"],
    ) + table(["緑屋電気株式会社", "24.2", "703,594", "LSI事業"])
    got = _read(html, 2_900_000 * THOUSAND)
    assert (got.status, got.unit_yen, got.unit_guessed) == ("parsed", THOUSAND, False)
    assert _rows(got) == [("株式会社マクニカ", "LSI事業", 786_538 * THOUSAND), ("緑屋電気株式会社", "LSI事業", 703_594 * THOUSAND)]


def test_unit_written_in_the_cell_or_the_next_cell():
    suffix = table(HEAD, ["コクヨ㈱", "1,024,208千円", "鋼製品事業"])
    got = _read(suffix, 5_000_000 * THOUSAND)
    assert (got.status, got.unit_yen, got.unit_guessed) == ("parsed", THOUSAND, False)
    assert _rows(got) == [("コクヨ㈱", "鋼製品事業", 1_024_208 * THOUSAND)]

    split = ('<table><tr><td>顧客の名称</td><td colspan="2">売上高</td><td>関連するセグメント名</td></tr>'
             "<tr><td>ＫＤＤＩ株式会社</td><td>465,512</td><td>千円</td><td>占いコンテンツ事業</td></tr></table>")
    got = _read(split, 2_000_000 * THOUSAND)
    assert (got.status, got.unit_yen) == ("parsed", THOUSAND)
    assert _rows(got) == [("ＫＤＤＩ株式会社", "占いコンテンツ事業", 465_512 * THOUSAND)]


def test_missing_unit_is_guessed_only_when_one_unit_fits_every_row():
    html = table(HEAD, ["株式会社マクニカ", "786,538", "LSI事業"], ["緑屋電気株式会社", "703,594", "LSI事業"])
    got = _read(html, 2_900_000 * THOUSAND)
    assert (got.status, got.unit_yen, got.unit_guessed) == ("parsed", THOUSAND, True)
    assert _rows(got)[0] == ("株式会社マクニカ", "LSI事業", 786_538 * THOUSAND)

    spread = table(HEAD, ["大口", "786,538", "LSI事業"], ["小口", "5,000", "LSI事業"])
    failed = _read(spread, 2_900_000 * THOUSAND)
    assert (failed.status, failed.rows) == ("failed", ())
    assert failed.reason.startswith("unit_unknown fits=0")

    two_units_fit = _read(table(HEAD, ["顧客", "99", "X"]), 10_000_000_000)
    assert (two_units_fit.status, two_units_fit.reason[:20]) == ("failed", "unit_unknown fits=2 ")


def test_headless_rows_need_exactly_a_name_and_a_number():
    html = para("(単位：百万円)") + table(["株式会社タカダ", "3,545"], ["(注)", "顧客の内訳", "1"])
    got = _read(html, 10_000 * MILLION)
    assert got.status == "parsed"
    assert _rows(got) == [("株式会社タカダ", None, 3_545 * MILLION)]


def test_segment_notes_fallback_reads_the_current_year_and_stops_at_the_next_note():
    jp = para("【関連情報】", "前連結会計年度(自 2024年４月１日 至 2025年３月31日)", "３ 主要な顧客ごとの情報", "(単位：千円)") + table(
        ["顧客の名称", "売上高"], ["前期の顧客", "900,000"],
    ) + para("当連結会計年度(自 2025年４月１日 至 2026年３月31日)", "３ 主要な顧客ごとの情報", "(単位：千円)") + table(
        ["顧客の名称", "売上高"], ["当期の顧客", "800,000"],
    ) + para("【報告セグメントごとの固定資産の減損損失に関する情報】") + table(["減損", "1,000"])
    got = _read(jp, 4_000_000 * THOUSAND, element=JP_SEGMENT_NOTES)
    assert got.status == "parsed"
    assert _rows(got) == [("当期の顧客", None, 800_000 * THOUSAND)]

    ifrs = para("(5) 主要な顧客に関する情報", "(単位：百万円)") + table(["顧客の名称", "売上収益"], ["ソニー㈱", "2,000"]) + para(
        "６ 現金及び現金同等物") + table(["現金及び預金", "5,000"], ["短期投資", "1,000"])
    got = _read(ifrs, 10_000 * MILLION, element=IFRS_NOTES)
    assert got.status == "parsed"
    assert _rows(got) == [("ソニー㈱", None, 2_000 * MILLION)]


def test_ifrs_notes_with_the_heading_and_unit_in_a_caption_table():
    receivables = table(["主要顧客に対する売掛金", "（単位：百万円）"]) + table(
        ["", "当連結会計年度 （2026年３月31日）", "前連結会計年度 （2025年３月31日）"], ["アルフレッサ株式会社", "30,979", "29,866"],
    ) + para("５．金融商品")
    customers = table(["主要顧客に関する情報", "（単位：百万円）"]) + table(
        ["", "当連結会計年度 （自 2025年４月１日 至 2026年３月31日）", "前連結会計年度 （自 2024年４月１日 至 2025年３月31日）"],
        ["エフ・ホフマン・ラ・ロシュ・ リミテッド", "482,737", "450,217"], ["厚生労働省", "203,655", "77,449"],
    ) + para("３．収益")
    got = _read(receivables + customers, 1_259_946 * MILLION, element=IFRS_NOTES)
    assert (got.status, got.unit_yen, got.unit_guessed) == ("parsed", MILLION, False)
    assert _rows(got) == [("エフ・ホフマン・ラ・ロシュ・ リミテッド", None, 482_737 * MILLION), ("厚生労働省", None, 203_655 * MILLION)]


def test_no_customer_over_ten_percent_is_none_with_the_sentence():
    got = _read(para("３．主要な顧客ごとの情報", "該当事項はありません。"), 100)
    assert (got.status, got.reason, got.rows) == ("none", "該当事項はありません。", ())
    dashes = _read(table(HEAD, ["－", "－", "－"]), 100)
    assert (dashes.status, dashes.reason) == ("none", "dash_only")


def test_prior_year_section_of_an_ifrs_block_is_not_read():
    html = para("(5) 主要顧客に関する情報", "前事業年度（自 2024年４月１日 至 2025年３月31日）", "(単位：千円)") + table(
        ["", "前事業年度"], ["株式会社博報堂", "200,577"],
    ) + para("当連結会計年度（自 2025年４月１日 至 2026年３月31日）", "連結売上収益の10％以上を占める顧客が存在しないため、記載を省略しております。")
    got = _read(html, 2_000_000 * THOUSAND, element=IFRS_CUSTOMERS)
    assert (got.status, got.rows) == ("none", ())


def test_a_row_above_sales_is_a_mismatch_and_not_corrected():
    html = para("(単位：百万円)") + table(HEAD, ["株式会社ディーエイチシー", "1,481,247", "通販"])
    got = _read(html, 1_034_520 * THOUSAND)
    assert (got.status, got.rows, got.unit_yen, got.sales_yen) == ("mismatch", (), MILLION, 1_034_520 * THOUSAND)
    assert got.reason.startswith("株式会社ディーエイチシー=")


def test_a_block_that_runs_into_the_next_note_stops_at_its_heading():
    html = para("主要な顧客に関する情報", "売上収益の10%以上の相手先は、Ａ社であります。", "その他の収益に関する情報",
                "当社グループの契約残高は、以下のとおりであります。", "(単位：百万円)") + table(
        ["", "前年度", "当年度"], ["契約負債", "4,862", "7,920"])
    got = _read(html, 2_000_000 * MILLION, element=IFRS_CUSTOMERS)
    assert (got.status, got.reason.split(":")[0], got.rows) == ("failed", "text_only", ())


def test_a_block_that_starts_with_another_note_reads_on_to_the_customer_heading():
    html = para("地域ごとの情報", "本邦の外部顧客への売上高が90％を超えるため、記載を省略しております。",
                "主要な顧客ごとの情報", "該当事項はありません。")
    got = _read(html, 1_000_000 * THOUSAND)
    assert (got.status, got.reason) == ("none", "該当事項はありません。")


def test_small_customers_below_ten_percent_are_kept():
    html = para("(単位：千円)") + table(HEAD, ["リズム株式会社", "110,923", "IT"])
    got = _read(html, 1_422_760 * THOUSAND)
    assert (got.status, _rows(got)) == ("parsed", [("リズム株式会社", "IT", 110_923 * THOUSAND)])


def test_company_extension_element_and_non_consolidated_sales():
    html = para("(単位：千円)") + table(HEAD, ["オートリブ株式会社", "500,000", "IT"])
    got = _read(html, 2_000_000 * THOUSAND, element="ext:InformationForEachOfMainCustomersNonConsolidatedTextBlock",
                ctx=NONCONSOLIDATED, sales_ctx=NONCONSOLIDATED)
    assert (got.status, got.is_consolidated, got.sales_yen) == ("parsed", False, 2_000_000 * THOUSAND)
    assert _rows(got) == [("オートリブ株式会社", "IT", 500_000 * THOUSAND)]


def test_consolidated_block_wins_and_prior_contexts_are_ignored():
    current = para("(単位：百万円)") + table(HEAD, ["当期", "100", "X"])
    content = customers_zip(
        [(JP_CUSTOMERS, para("(単位：百万円)") + table(HEAD, ["前期", "900", "X"]), PRIOR),
         (JP_CUSTOMERS, para("(単位：百万円)") + table(HEAD, ["個別", "50", "X"]), NONCONSOLIDATED),
         (JP_CUSTOMERS, current, CURRENT)],
        [("NetSales", 1_000 * MILLION, CURRENT), ("NetSales", 400 * MILLION, NONCONSOLIDATED)],
    )
    got = read_customers(content)
    assert (got.status, got.is_consolidated, got.sales_yen, _rows(got)) == (
        "parsed", True, 1_000 * MILLION, [("当期", "X", 100 * MILLION)])


def test_bare_instance_text_is_read_from_the_inline_xbrl_document():
    body = para("(単位：千円)") + table(HEAD, ["カルビー株式会社", "322,405", "食品"])
    htm = ('<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"><body>'
           f'<ix:nonNumeric name="{JP_CUSTOMERS}" contextRef="{CURRENT}" escape="true">{body}'
           "</ix:nonNumeric></body></html>")
    got = _read("(単位：千円) 顧客の名称又は氏名 売上高 カルビー株式会社 322,405 食品", 1_000_000 * THOUSAND,
                extra={"XBRL/PublicDoc/0105000_honbun_ixbrl.htm": htm})
    assert (got.status, _rows(got)) == ("parsed", [("カルビー株式会社", "食品", 322_405 * THOUSAND)])


def test_header_in_its_own_table_with_spaced_or_other_money_labels():
    for money in ("売 上 高", "営業収入", "完成工事高", "事業収益"):
        html = (para("３．主要な顧客ごとの情報", "（単位：千円）") + table(["顧客の名称又は氏名", money, "関連するセグメント名"])
                + table(["鹿島建設株式会社", "7,472,172", "建設業"]) + table(["清水建設株式会社", "4,883,350", "建設業"]))
        got = _read(html, 24_000_000 * THOUSAND)
        assert (got.status, _rows(got)) == ("parsed", [
            ("鹿島建設株式会社", "建設業", 7_472_172 * THOUSAND), ("清水建設株式会社", "建設業", 4_883_350 * THOUSAND)]), money
    spaced = para("（単位：千円）") + table(["相 手 先", "売 上 高（千円）", "割 合（％）"], ["日本製紙(株)", "1,126,470", "11.6"])
    assert _rows(_read(spaced, 9_700_000 * THOUSAND)) == [("日本製紙(株)", None, 1_126_470 * THOUSAND)]


def test_customer_named_in_the_sentence_above_a_two_period_table():
    html = para("（５）主要な顧客に関する情報", "主要な顧客はトヨタ自動車㈱グループであり、すべてのセグメントにおいて収益を計上しております。",
                "（単位：百万円）") + table(
        ["前連結会計年度 （自 2024年４月１日 至 2025年３月31日）", "当連結会計年度 （自 2025年４月１日 至 2026年３月31日）"],
        ["1,776,723", "1,916,254"])
    got = _read(html, 10_000_000 * MILLION, element=IFRS_CUSTOMERS)
    assert (got.status, got.unit_yen, _rows(got)) == ("parsed", MILLION, [("トヨタ自動車㈱グループ", None, 1_916_254 * MILLION)])
    unnamed = para("（単位：百万円）") + table(["前連結会計年度", "当連結会計年度"], ["1,776,723", "1,916,254"])
    assert (_read(unnamed, 10_000_000 * MILLION).status, _read(unnamed, 10_000_000 * MILLION).reason) == ("failed", "table_unread")


def test_customers_stacked_in_one_cell_are_split_only_when_every_column_has_the_same_count():
    html = para("（単位：百万円）") + table(
        ["顧客の氏名又は名称", "売上高", "関連するセグメント名"],
        ["緑屋電気株式会社 岡谷エレクトロニクス株式会社", "5,729 1,019", "半導体製品 半導体製品"])
    assert _rows(_read(html, 8_000 * MILLION)) == [
        ("緑屋電気株式会社", "半導体製品", 5_729 * MILLION), ("岡谷エレクトロニクス株式会社", "半導体製品", 1_019 * MILLION)]
    one = para("（単位：百万円）") + table(HEAD, ["株式会社 東芝", "3,000", "電子部品"])
    assert _rows(_read(one, 8_000 * MILLION)) == [("株式会社 東芝", "電子部品", 3_000 * MILLION)]


def test_none_sentence_written_in_a_table_cell():
    html = para("３．主要な顧客ごとの情報") + table(
        ["外部顧客への売上高のうち、特定の顧客への売上高が連結損益計算書の売上高の10％に満たないため、主要な顧客ごとの情報の記載を省略しております。"])
    assert _read(html, 100).status == "none"


def test_unreadable_or_missing_tables():
    ranges = table(["顧客の名称又は氏名", "総販売高に対する割合・金額", "関連するセグメント名"], ["FENG LI", "10%～40%", "船舶事業"])
    assert (_read(ranges, 100).status, _read(ranges, 100).reason) == ("failed", "table_unread")
    dollars = para("(単位：千米ドル)") + table(HEAD, ["Acme", "5,000", "X"])
    assert (_read(dollars, 100).status, _read(dollars, 100).reason) == ("failed", "unit=千米ドル")
    prose = para("(4) 主要な顧客に関する情報", "当社グループは本田技研工業株式会社に対して製品を販売しております。")
    assert _read(prose, 100).status == "failed"
    nothing = read_customers(customers_zip([], [("NetSales", 100, CURRENT)]))
    assert (nothing.status, nothing.reason) == ("no_table", "no_element")
    assert read_customers(b"not a zip").status == "failed"


def test_text_only_segment_note_falls_back_to_mda_sales_by_customer_table():
    note = para(
        "(6)主要な顧客に関する情報",
        "前連結会計年度において、外部顧客への売上高のうち連結損益計算書の売上高の10%以上を占める顧客グループはTaiwan Semiconductor Manufacturing Co., Ltd.グループであります。",
    )
    mda = (
        para("① 生産実績")
        + table(["セグメント", "金額（百万円）"], ["テストシステム", "900,000"])
        + para("2.最近2連結会計年度において、主な相手先別の販売実績及び当該販売実績の総販売実績に対する割合は次のとおりであります。")
        + "<table>"
          "<tr><th rowspan='2'>相手先</th><th colspan='2'>前連結会計年度</th><th colspan='2'>当連結会計年度</th></tr>"
          "<tr><th>金額（百万円）</th><th>割合（％）</th><th>金額（百万円）</th><th>割合（％）</th></tr>"
          "<tr><td>Taiwan Semiconductor Manufacturing Co., Ltd.</td><td>96,158</td><td>12.3</td><td>124,922</td><td>11.1</td></tr>"
          "</table>"
        + para("③ セグメントの業績")
        + table(["セグメント", "金額（百万円）"], ["その他", "50,000"])
    )
    content = customers_zip(
        [(IFRS_CUSTOMERS, note, CURRENT),
         ("jpcrp_cor:ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock", mda, "FilingDateInstant")],
        [("RevenueIFRS", 1_128_610 * MILLION, CURRENT)],
    )
    got = read_customers(content)
    assert (got.status, got.unit_yen, got.unit_guessed, got.sales_yen) == ("parsed", MILLION, False, 1_128_610 * MILLION)
    assert (got.period_start, got.period_end) == (date(2025, 4, 1), date(2026, 3, 31))
    assert _rows(got) == [("Taiwan Semiconductor Manufacturing Co., Ltd.", None, 124_922 * MILLION)]


def test_mda_fallback_does_not_override_none_or_parsed_segment_note():
    mda = (
        para("2.主な相手先別の販売実績及び総販売実績に対する割合は次のとおりであります。")
        + table(["相手先", "金額（百万円）", "割合（％）"], ["誤読防止社", "200", "20.0"])
    )
    none_zip = customers_zip(
        [(IFRS_CUSTOMERS, para("(6)主要な顧客に関する情報", "10%以上を占める顧客がないため記載を省略しております。"), CURRENT),
         ("jpcrp_cor:ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock", mda, CURRENT)],
        [("RevenueIFRS", 1_000 * MILLION, CURRENT)],
    )
    assert read_customers(none_zip).status == "none"

    parsed_zip = customers_zip(
        [(IFRS_CUSTOMERS, para("（単位：百万円）") + table(HEAD, ["注記の顧客", "300", "本体"]), CURRENT),
         ("jpcrp_cor:ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock", mda, CURRENT)],
        [("RevenueIFRS", 1_000 * MILLION, CURRENT)],
    )
    got = read_customers(parsed_zip)
    assert (got.status, _rows(got)) == ("parsed", [("注記の顧客", "本体", 300 * MILLION)])


def test_prior_only_none_sentence_does_not_mask_current_year_customer():
    note = para(
        "(6)主要な顧客に関する情報",
        "前連結会計年度において、外部顧客への売上高のうち連結損益計算書の売上高の10％以上を占める顧客グループがないため、記載を省略しております。",
        "当連結会計年度において、外部顧客への売上高のうち連結損益計算書の売上高の10％以上を占める顧客グループはSamsungグループであります。",
    )
    mda = (
        para("２．当連結会計年度において、主な相手先別の販売実績および当該販売実績の総販売実績に対する割合は次のとおりであります。")
        + table(["相手先", "金額 (百万円)", "割合 (％)"], ["Samsung Electronics Co., Ltd.", "55,325", "11.4％"])
    )
    content = customers_zip(
        [(IFRS_CUSTOMERS, note, CURRENT),
         ("jpcrp_cor:ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock", mda, "FilingDateInstant")],
        [("RevenueIFRS", 486_507 * MILLION, CURRENT)],
    )
    got = read_customers(content)
    assert (got.status, got.period_end, _rows(got)) == (
        "parsed", date(2026, 3, 31), [("Samsung Electronics Co., Ltd.", None, 55_325 * MILLION)]
    )

    both_none = _read(
        para(
            "（ｃ）主要な顧客の情報",
            "単独で当社グループの収益の10％以上に貢献する顧客グループは、前連結会計年度においては存在しておりません。",
            "なお、当連結会計年度で当社グループの収益の10％以上に貢献する顧客グループは存在しておりません。",
        ),
        1_000 * MILLION,
        element=IFRS_CUSTOMERS,
    )
    assert both_none.status == "none"

    wrapped_prior = _read(
        para(
            "（４）主要な顧客に関する情報",
            "当社グループの連結売上収益の10％以上を占める顧客グループが存在しております。",
            "なお、前連結会計年度においては連結売上収益の10％以上を占める顧客グループが存在しないため、記載",
            "しておりません。",
        ),
        1_000 * MILLION,
        element=IFRS_CUSTOMERS,
    )
    assert wrapped_prior.status == "failed"


def test_cross_reference_single_segment_and_confidentiality_are_not_none():
    mda = (
        para("（注）主な相手先別の販売実績及び当該販売実績の総販売実績に対する割合は次のとおりであります。")
        + table(["相手先", "金額（百万円）", "割合（％）"], ["株式会社マツキヨココカラ＆カンパニー", "133,361", "10.8"])
    )
    for note in (
        para("３．主要な顧客ごとの情報", "「第２ 事業の状況 ４ 販売実績」に同様の情報を開示しているため、記載を省略しております。"),
        para("３．主要な顧客ごとの情報", "なお、当社は「卸売事業」の単一セグメントであるため、関連するセグメント名の記載を省略しております。"),
    ):
        got = read_customers(customers_zip(
            [(JP_CUSTOMERS, note, CURRENT),
             ("jpcrp_cor:ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock", mda, CURRENT)],
            [("NetSales", 1_200_000 * MILLION, CURRENT)],
        ))
        assert (got.status, _rows(got)) == ("parsed", [("株式会社マツキヨココカラ＆カンパニー", None, 133_361 * MILLION)])

    nda = _read(
        para("３．主要な顧客ごとの情報", "主要な販売先に該当する社数は2社ありますが、販売先と秘密保持契約を締結しているため、顧客の名称、売上高の公表は控えさせていただきます。"),
        1_000 * MILLION,
    )
    assert nda.status == "failed"
