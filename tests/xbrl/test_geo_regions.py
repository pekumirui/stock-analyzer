from __future__ import annotations

from datetime import date

from app.xbrl.geo_regions import read_geo
from tests.xbrl.geo_fixture import IFRS_GEO, JP_PPE, JP_REV, geo_zip, para, table

MILLION = 1_000_000


def _tables(content: bytes) -> dict:
    return {t.metric: t for t in read_geo(content).tables}


def _regions(t) -> list[tuple]:
    return [(r.region_label, r.value, r.is_domestic, r.is_total, r.in_sum) for r in t.regions]


def test_vertical_table_in_millions_is_parsed_and_checked_against_sales():
    html = para("(1) 売上高", "(単位：百万円)") + table(
        ["日本", "1,200"], ["北米", "500"], ["アジア", "300"], ["合計", "2,000"],
    )
    got = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 2_000 * MILLION}))
    rev = got["revenue"]
    assert (rev.status, rev.reason, rev.unit_yen, rev.total_yen, rev.sales_yen) == (
        "parsed", None, MILLION, 2_000 * MILLION, 2_000 * MILLION)
    assert (rev.period_start, rev.period_end, rev.is_consolidated) == (date(2025, 4, 1), date(2026, 3, 31), True)
    assert _regions(rev) == [
        ("日本", 1_200 * MILLION, True, False, True),
        ("北米", 500 * MILLION, False, False, True),
        ("アジア", 300 * MILLION, False, False, True),
        ("合計", 2_000 * MILLION, None, True, False),
    ]
    assert (got["ppe"].status, got["ppe"].regions) == ("no_table", ())


def test_horizontal_table_in_thousands_with_triangle_and_paren_negatives():
    tri = table(["", "日本", "米国", "調整額", "合計"], ["(単位：千円)", "", "", "", ""],
                ["売上高", "900", "150", "△50", "1,000"])
    paren = table(["", "日本", "米国", "調整額", "合計"], ["(単位：千円)", "", "", "", ""],
                  ["売上高", "900", "150", "(50)", "1,000"])
    for html in (tri, paren):
        rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 1_000_000}))["revenue"]
        assert rev.status == "parsed"
        assert rev.unit_yen == 1_000
        assert [(r.region_label, r.value, r.in_sum) for r in rev.regions] == [
            ("日本", 900_000, True), ("米国", 150_000, True), ("調整額", -50_000, True), ("合計", 1_000_000, False),
        ]


def test_domestic_over_90_percent_sentence_is_recorded_as_omitted():
    rev_text = para("(1) 売上高", "本邦の外部顧客への売上高が連結損益計算書の売上高の90%を超えるため、記載を省略しております。")
    ppe_text = para("(2) 有形固定資産", "本邦以外に所在している有形固定資産がないため、該当事項はありません。")
    got = _tables(geo_zip([(JP_REV, rev_text), (JP_PPE, ppe_text)], facts={"NetSales": 10}))
    assert got["revenue"].status == "omitted_domestic_90"
    assert "90%を超える" in got["revenue"].reason
    assert got["ppe"].status == "omitted_domestic_90"
    assert got["revenue"].regions == () and got["ppe"].regions == ()


def test_regions_given_as_the_segments_are_in_segments():
    rev_text = para("(1) 売上高", "セグメント情報に同様の情報を開示しているため、記載を省略しております。")
    ppe_text = para("(2) 有形固定資産", "地域の区分が報告セグメントの区分と同一のため、記載を省略しております。")
    got = _tables(geo_zip([(JP_REV, rev_text), (JP_PPE, ppe_text)], facts={"NetSales": 10}))
    assert (got["revenue"].status, got["ppe"].status) == ("in_segments", "in_segments")
    assert "セグメント情報に同様" in got["revenue"].reason
    ifrs = para("(4) 地域別に関する情報", "1 外部顧客への収益", "地域別の外部顧客への売上収益は、区分が報告セグメントと同一であるため、記載を省略しております。",
                "2 非流動資産", "本邦に所在している非流動資産の金額が90%を超えるため、記載を省略しております。")
    got = _tables(geo_zip([(IFRS_GEO, ifrs)], standard="IFRS", facts={"RevenueIFRS": 10}))
    assert (got["revenue"].status, got["ppe"].status) == ("in_segments", "omitted_domestic_90")


def test_all_assets_in_japan_is_omitted_with_an_all_domestic_reason():
    ppe_text = para("(2) 有形固定資産", "連結貸借対照表の有形固定資産は、すべて本邦に所在しております。")
    ppe = _tables(geo_zip([(JP_PPE, ppe_text)], facts={"NetSales": 10}))["ppe"]
    assert ppe.status == "omitted_domestic_90"
    assert ppe.reason == "all_domestic:(2)有形固定資産連結貸借対照表の有形固定資産は、すべて本邦に所在しております。"
    every = _tables(geo_zip([(JP_PPE, para("(2) 有形固定資産", "全ての有形固定資産は本邦に所在しております。"))], facts={"NetSales": 10}))["ppe"]
    assert (every.status, every.reason[:13]) == ("omitted_domestic_90", "all_domestic:")
    none = _tables(geo_zip([(JP_PPE, para("(2) 有形固定資産", "該当事項はありません。"))], facts={"NetSales": 10}))["ppe"]
    assert none.status == "no_table"


def test_header_path_prefix_is_removed_from_the_region_name_but_kept_raw():
    html = para("(単位：百万円)") + ('<table><tr><td rowspan="3">(1)売上高</td><td>日本</td><td>70</td></tr>'
                                    "<tr><td>欧州</td><td>30</td></tr><tr><td>合計</td><td>100</td></tr></table>")
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 100 * MILLION}))["revenue"]
    assert rev.status == "parsed"
    assert [(r.region_label, r.raw_label) for r in rev.regions] == [
        ("日本", "(1)売上高/日本"), ("欧州", "(1)売上高/欧州"), ("合計", "(1)売上高/合計"),
    ]


def test_segment_by_region_matrix_takes_the_total_series():
    html = para("① 売上収益", "(単位：百万円)") + table(
        ["", "日本", "アジア", "欧州", "合計"],
        ["化学品", "60", "20", "10", "90"],
        ["触媒", "5", "3", "2", "10"],
        ["合計", "65", "23", "12", "100"],
    )
    rev = _tables(geo_zip([(IFRS_GEO, html)], standard="IFRS", facts={"RevenueIFRS": 100 * MILLION}))["revenue"]
    assert rev.status == "parsed"
    assert [(r.region_label, r.value) for r in rev.regions] == [
        ("日本", 65 * MILLION), ("アジア", 23 * MILLION), ("欧州", 12 * MILLION), ("合計", 100 * MILLION),
    ]


def test_stacked_revenue_and_non_current_assets_in_one_table_are_split():
    html = table(
        ["", "前連結会計年度 （百万円）", "当連結会計年度 （百万円）"],
        ["収益", "", ""],
        ["日本", "70", "80"], ["米国", "20", "40"], ["合計", "90", "120"],
        ["非流動資産", "", ""],
        ["日本", "30", "33"], ["オランダ", "10", "11"], ["合計", "40", "44"],
    )
    got = _tables(geo_zip([(IFRS_GEO, html)], standard="IFRS", facts={"RevenueIFRS": 120 * MILLION}))
    assert got["revenue"].status == "parsed"
    assert [(r.region_label, r.value) for r in got["revenue"].regions] == [
        ("日本", 80 * MILLION), ("米国", 40 * MILLION), ("合計", 120 * MILLION),
    ]
    assert got["ppe"].status == "parsed"
    assert [(r.region_label, r.value) for r in got["ppe"].regions] == [
        ("日本", 33 * MILLION), ("オランダ", 11 * MILLION), ("合計", 44 * MILLION),
    ]


def test_total_that_differs_from_sales_is_a_mismatch_without_regions():
    html = para("(単位：百万円)") + table(["日本", "60"], ["米国", "40"], ["合計", "100"])
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 130 * MILLION}))["revenue"]
    assert rev.status == "mismatch"
    assert "gap=-30000000" in rev.reason
    assert rev.regions == () and rev.total_yen is None


def test_regions_that_do_not_add_up_to_the_total_row_are_a_mismatch():
    html = para("(単位：千円)") + table(["", "日本", "その他", "合計"], ["", "1,763", "130", "1,943"])
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 1_943_000}))["revenue"]
    assert rev.status == "mismatch"
    assert "gap=-50000" in rev.reason


def test_ppe_total_is_checked_against_the_balance_sheet_for_japan_gaap():
    html = para("(単位：百万円)") + table(["日本", "8"], ["英国", "2"], ["合計", "10"])
    ok = _tables(geo_zip([(JP_PPE, html)], facts={"PropertyPlantAndEquipment": 10 * MILLION}))["ppe"]
    bad = _tables(geo_zip([(JP_PPE, html)], facts={"PropertyPlantAndEquipment": 15 * MILLION}))["ppe"]
    assert (ok.status, ok.total_yen, ok.sales_yen) == ("parsed", 10 * MILLION, None)
    assert bad.status == "mismatch"


def test_per_business_region_tables_are_summed_when_they_match_sales():
    html = (para("① 小売事業", "(単位：百万円)") + table(["", "日本", "海外", "合計"], ["", "50", "10", "60"])
            + para("② 卸売事業", "(単位：百万円)") + table(["", "日本", "海外", "合計"], ["", "30", "10", "40"]))
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 100 * MILLION}))["revenue"]
    assert rev.status == "parsed"
    assert [(r.region_label, r.value) for r in rev.regions] == [
        ("日本", 80 * MILLION), ("海外", 20 * MILLION), ("合計", 100 * MILLION),
    ]
    short = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 150 * MILLION}))["revenue"]
    assert short.status == "mismatch"


def test_box_drawing_dash_is_zero():
    html = table(["", "", "", "(単位：千円)"], ["日本", "米国", "その他アジア", "合計"], ["─", "31,384", "─", "31,384"])
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 31_384_000}))["revenue"]
    assert rev.status == "parsed"
    assert [(r.region_label, r.value) for r in rev.regions] == [
        ("日本", 0), ("米国", 31_384_000), ("その他アジア", 0), ("合計", 31_384_000),
    ]


def test_instance_text_without_html_is_read_from_the_inline_xbrl_document():
    flat = "(2) 有形固定資産 (単位：百万円) 日本 英国 合計 8,215 1,240 9,455"
    body = para("(2) 有形固定資産", "(単位：百万円)") + table(["日本", "英国", "合計"], ["8,215", "1,240", "9,455"])
    htm = ('<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"><body>'
           f'<ix:nonNumeric name="jpcrp_cor:{JP_PPE}" contextRef="CurrentYearDuration" escape="true">{body}'
           "</ix:nonNumeric></body></html>")
    content = geo_zip([(JP_PPE, flat)], facts={"PropertyPlantAndEquipment": 9_455 * MILLION},
                      extra={"XBRL/PublicDoc/0105000_honbun_ixbrl.htm": htm})
    ppe = _tables(content)["ppe"]
    assert ppe.status == "parsed"
    assert [(r.region_label, r.value) for r in ppe.regions] == [
        ("日本", 8_215 * MILLION), ("英国", 1_240 * MILLION), ("合計", 9_455 * MILLION),
    ]


def test_insurance_premiums_stay_failed():
    html = para("(単位：百万円)") + table(
        ["", "日本", "海外", "合計"], ["正味収入保険料", "260", "83", "343"], ["生命保険料", "105", "1", "106"],
    )
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 1}))["revenue"]
    assert (rev.status, rev.reason, rev.regions) == ("failed", "insurance_premiums", ())


def test_filing_without_any_geographic_element_and_broken_zip():
    got = _tables(geo_zip([], facts={"NetSales": 1}))
    assert {t: (v.status, v.reason) for t, v in got.items()} == {
        "revenue": ("no_table", "no_geo_element"), "ppe": ("no_table", "no_geo_element"),
    }
    broken = _tables(b"not a zip")
    assert {v.status for v in broken.values()} == {"failed"}


def test_table_without_a_unit_takes_the_unit_that_makes_the_total_equal_sales():
    html = para("(1) 売上高") + table(["日本", "アジア", "合計"], ["17,431", "3,259", "20,690"])
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 20_690_000}))["revenue"]
    assert (rev.status, rev.unit_yen, rev.total_yen) == ("parsed", 1_000, 20_690_000)
    off = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 25_000_000_000}))["revenue"]
    assert (off.status, off.reason, off.regions) == ("failed", "unit=None", ())
    ppe = para("(2) 非流動資産") + table(["日本", "米国", "合計"], ["10", "5", "15"])
    ifrs = _tables(geo_zip([(IFRS_GEO, ppe)], standard="IFRS", facts={"RevenueIFRS": 1}))["ppe"]
    assert (ifrs.status, ifrs.reason) == ("failed", "unit=None")


def test_amounts_with_the_unit_in_each_cell_are_read():
    html = para("(1) 売上高") + table(["日本", "台湾", "合計"], ["1,363,225千円", "342,285千円", "1,705,510千円"])
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 1_705_510_000}))["revenue"]
    assert rev.status == "parsed"
    assert [(r.region_label, r.value) for r in rev.regions] == [
        ("日本", 1_363_225_000), ("台湾", 342_285_000), ("合計", 1_705_510_000),
    ]


def test_the_series_whose_total_equals_sales_is_taken_from_a_location_segment_table():
    html = para("(単位：百万円)") + table(
        ["", "日本", "北米", "消去又は全社", "連結"],
        ["営業収益", "", "", "", ""],
        ["外部顧客への営業収益", "80", "20", "―", "100"],
        ["所在地間の営業収益", "30", "5", "△35", "―"],
        ["計", "110", "25", "△35", "100"],
        ["営業利益", "8", "2", "0", "10"],
    )
    rev = _tables(geo_zip([(IFRS_GEO, html)], standard="IFRS", facts={"RevenueIFRS": 100 * MILLION}))["revenue"]
    assert rev.status == "parsed"
    assert [(r.region_label, r.value // MILLION, r.is_total) for r in rev.regions] == [
        ("日本", 80, False), ("北米", 20, False), ("消去又は全社", 0, False), ("連結", 100, True),
    ]


def test_a_column_under_a_blank_header_is_a_breakdown_of_the_column_to_its_left():
    html = para("(単位：百万円)") + table(
        ["日本", "北米", "", "アジア", "合計"],
        ["", "", "米国", "", ""],
        ["60", "30", "25", "10", "100"],
    )
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 100 * MILLION}))["revenue"]
    assert rev.status == "parsed"
    assert [(r.region_label, r.value // MILLION, r.in_sum) for r in rev.regions] == [
        ("日本", 60, True), ("北米", 30, True), ("北米/米国", 25, False), ("アジア", 10, True), ("合計", 100, False),
    ]


def test_whole_column_named_zentai_is_the_total():
    html = para("(単位：千円)") + table(["日本", "アジア", "全体"], ["9,067", "12,706", "21,773"])
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 21_773_000}))["revenue"]
    assert (rev.status, rev.total_yen) == ("parsed", 21_773_000)
    assert [r.region_label for r in rev.regions if r.is_total] == ["全体"]


def test_a_business_table_matching_a_business_revenue_fact_stays_a_mismatch():
    html = (para("① 小売事業", "(単位：千円)") + table(["日本", "海外", "合計"], ["300", "10", "310"])
            + para("② 電力事業", "(単位：千円)") + table(["日本", "海外", "合計"], ["790", "1", "791"]))
    facts = {"OperatingRevenue1": 1_500_000, "OperatingRevenueElectricityRevOA": 791_000}
    rev = _tables(geo_zip([(JP_REV, html)], facts=facts))["revenue"]
    assert rev.status == "mismatch"
    assert rev.regions == ()


def test_a_region_given_as_a_small_table_inside_a_cell_is_read_from_its_first_figure():
    inner_head = "<table><tr><td colspan='2'><p>北米</p></td></tr><tr><td></td><td><p>うち米国</p></td></tr></table>"
    inner_value = "<table><tr><td colspan='2'><p>16</p></td></tr><tr><td></td><td><p>14</p></td></tr></table>"
    html = para("(1) 売上高", "(単位：百万円)") + (
        f"<table><tr><td><p>日本</p></td><td><p>アジア</p></td><td>{inner_head}</td><td><p>合計</p></td></tr>"
        f"<tr><td><p>46</p></td><td><p>9</p></td><td>{inner_value}</td><td><p>71</p></td></tr></table>"
    )
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 71 * MILLION}))["revenue"]
    assert rev.status == "parsed"
    assert [(r.region_label, r.value // MILLION) for r in rev.regions] == [("日本", 46), ("アジア", 9), ("北米", 16), ("合計", 71)]


def test_sub_region_names_written_in_the_figures_row_are_read_as_headers():
    html = para("(1) 売上高 (単位：千円)") + (
        "<table><tr><td><p>日本</p></td><td colspan='2'><p>アジア</p></td><td><p>合計</p></td></tr>"
        "<tr><td rowspan='2'><p>500</p></td><td><p>中国</p></td><td><p>その他</p></td><td rowspan='2'><p>800</p></td></tr>"
        "<tr><td><p>200</p></td><td><p>100</p></td></tr></table>"
    )
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 800_000}))["revenue"]
    assert rev.status == "parsed"
    assert [(r.region_label, r.value // 1_000) for r in rev.regions] == [
        ("日本", 500), ("アジア/中国", 200), ("アジア/その他", 100), ("合計", 800),
    ]


def test_a_revenue_element_that_only_holds_the_ppe_table_reads_its_revenue_sentence():
    html = para("(1) 売上高", "本邦における売上高の金額が、連結損益計算書の売上高の金額の90％を超えるため、記載を省略しております。",
                "(2) 有形固定資産", "(単位：千円)") + table(["日本", "ベトナム", "合計"], ["12,660", "11,703", "24,363"])
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 1}))["revenue"]
    assert rev.status == "omitted_domestic_90"


def test_numbered_note_heading_keeps_its_parenthesised_sub_sections():
    html = para("5 セグメント収益", "6 地域に関する情報", "(1)外部顧客からの収益",
                "本邦の外部顧客からの収益が当社グループの収益のほとんどを占めるため、記載を省略しております。",
                "(2)非流動資産", "本邦に所在している非流動資産の金額が非流動資産の金額のほとんどを占めるため、記載を省略しております。",
                "7 主要顧客", "外部顧客からの収益のうち、10%以上を占める顧客が存在しないため、記載を省略しております。")
    note = "NotesSegmentInformationConsolidatedFinancialStatementsIFRSTextBlock"
    got = _tables(geo_zip([(note, html)], standard="IFRS", facts={"RevenueIFRS": 1}))
    assert (got["revenue"].status, got["ppe"].status) == ("omitted_domestic_90", "omitted_domestic_90")


def test_a_table_wrapped_onto_a_second_table_is_read_as_one_row():
    html = para("(1) 売上高", "(単位：千円)") + table(
        ["日本", "東南アジア", "東南アジア"], ["", "タイ", "その他"], ["500", "120", "80"],
    ) + table(["その他", "合計"], ["300", "1,000"])
    rev = _tables(geo_zip([(JP_REV, html)], facts={"NetSales": 1_000_000}))["revenue"]
    assert rev.status == "parsed"
    assert [(r.region_label, r.value // 1_000) for r in rev.regions] == [
        ("日本", 500), ("東南アジア/タイ", 120), ("東南アジア/その他", 80), ("その他", 300), ("合計", 1_000),
    ]
