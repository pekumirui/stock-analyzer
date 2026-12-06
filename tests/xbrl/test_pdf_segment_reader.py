from __future__ import annotations

import html
import unicodedata
from datetime import date
from decimal import Decimal

from app.xbrl.pdf.segment_reader import read_segments
from app.xbrl.pdf.segment_gate import check

M = Decimal(1_000_000)
Q1 = (date(2025, 4, 1), date(2025, 6, 30))
COLS = (250, 320, 390, 460, 540)
CURRENT = "当第1四半期連結累計期間（自 2025年4月1日 至 2025年6月30日）"


def _width(text: str) -> float:
    return sum(5.0 if unicodedata.east_asian_width(ch) in "NaH" else 10.0 for ch in text)


def _t(x: float, y: float, text: str) -> str:
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="10.0" textLength="{_width(text):.1f}" '
            f'lengthAdjust="spacingAndGlyphs">{html.escape(text, quote=False)}</text>')


def _over(x1: float, y: float, text: str) -> str:
    return _t(x1 - 12 - _width(text) / 2, y, text)


def _row(y: float, label: str, values: list[str], cols=COLS) -> list[str]:
    return [_t(55, y, label)] + [_t(x - _width(v), y, v) for x, v in zip(cols, values) if v]


def _page(*parts: list[str]) -> str:
    body = "".join(p for part in parts for p in part)
    return f'<html><body><svg xmlns="http://www.w3.org/2000/svg">{body}</svg></body></html>'


def _labels(html_text: str) -> tuple[str, ...]:
    reading = read_segments(html_text, *Q1)
    assert reading.status == "parsed", reading.reason
    return reading.labels


def _values(html_text: str, item: str) -> dict[str, Decimal]:
    return {r.label: r.value / M for r in read_segments(html_text, *Q1).rows if r.item == item}


def test_period_headings_that_name_the_fiscal_year_pick_the_current_table():
    def table(y: float, year: int, sales: str) -> list[str]:
        return ([_t(55, y, f"Ⅰ {year}年度第1四半期連結累計期間（自 {year}年4月1日 至 {year}年6月30日）"),
                 _t(470, y + 15, "（単位：百万円）"), _over(250, y + 30, "食品"), _over(320, y + 30, "外食"),
                 _over(390, y + 30, "計")]
                + _row(y + 45, "売上高", [sales, "100", f"{int(sales) + 100}"])
                + _row(y + 60, "セグメント利益", ["10", "5", "15"]))
    doc = _page([_t(55, 40, "（セグメント情報）")], table(60, 2024, "300"), table(160, 2025, "400"))
    assert _values(doc, "sales") == {"食品": 400, "外食": 100, "計": 500}


def test_table_split_into_upper_and_lower_halves_is_joined():
    upper = ([_t(55, 40, "（セグメント情報）"), _t(55, 55, CURRENT), _t(470, 70, "（単位：百万円）"),
              _over(250, 85, "食品事業"), _over(320, 85, "外食事業"), _over(390, 85, "計")]
             + _row(100, "売上高", []) + _row(115, "外部顧客への売上高", ["700", "300", "1,000"])
             + _row(130, "セグメント間の内部売上高又は振替高", ["20", "－", "20"])
             + _row(145, "計", ["720", "300", "1,020"]) + _row(160, "セグメント利益", ["70", "40", "110"]))
    lower = ([_over(250, 185, "その他"), _over(320, 185, "合計"), _over(390, 185, "調整額"),
              _over(460, 180, "四半期連結"), _over(460, 192, "計上額")]
             + _row(210, "売上高", []) + _row(225, "外部顧客への売上高", ["50", "1,050", "－", "1,050"])
             + _row(240, "セグメント間の内部売上高又は振替高", ["5", "25", "△25", "－"])
             + _row(255, "計", ["55", "1,075", "△25", "1,050"]) + _row(270, "セグメント利益", ["5", "115", "△15", "100"]))
    doc = _page(upper, lower)
    assert _labels(doc) == ("食品事業", "外食事業", "計", "その他", "合計", "調整額", "四半期連結計上額")
    verdict = check(read_segments(doc, *Q1), {"net_sales": 1050 * M, "operating_income": 100 * M}, {})
    assert verdict.ok, verdict


def test_bank_ordinary_revenue_reaches_the_consolidated_figure_through_the_reconciliation():
    table = ([_t(55, 40, "（セグメント情報）"), _t(55, 55, CURRENT), _t(470, 70, "（単位：百万円）"),
              _over(250, 85, "銀行業"), _over(320, 85, "リース業"), _over(390, 85, "計"), _over(460, 85, "その他"),
              _over(540, 85, "合計")]
             + _row(100, "経常収益", [])
             + _row(115, "外部顧客に対する経常収益", ["300", "50", "350", "40", "390"])
             + _row(130, "セグメント間の内部経常収益", ["5", "3", "8", "2", "10"])
             + _row(145, "計", ["305", "53", "358", "42", "400"])
             + _row(160, "セグメント利益", ["90", "10", "100", "8", "108"]))
    bridge_x = (540,)
    bridge = ([_t(55, 190, "2.報告セグメントの利益の合計額と四半期連結損益計算書計上額との差額（差異調整に関する事項）"),
               _t(55, 205, "（1）報告セグメントの経常収益の合計額と四半期連結損益計算書の経常収益計上額"),
               _t(470, 220, "（単位：百万円）"), _t(55, 235, "経常収益"), _over(540, 235, "金額")]
              + _row(250, "報告セグメント計", ["358"], bridge_x) + _row(265, "「その他」の区分の経常収益", ["42"], bridge_x)
              + _row(280, "パーチェス法による調整", ["△5"], bridge_x) + _row(295, "セグメント間取引消去", ["△10"], bridge_x)
              + _row(310, "四半期連結損益計算書の経常収益", ["385"], bridge_x)
              + [_t(55, 330, "（注）一般企業の売上高に代えて、経常収益を記載しております。"),
                 _t(55, 345, "（2）報告セグメントの利益の合計額と四半期連結損益計算書の経常利益計上額"),
                 _t(470, 360, "（単位：百万円）"), _t(55, 375, "利益"), _over(540, 375, "金額")]
              + _row(390, "報告セグメント計", ["100"], bridge_x) + _row(405, "「その他」の区分の利益", ["8"], bridge_x)
              + _row(420, "パーチェス法による調整", ["△1"], bridge_x) + _row(435, "セグメント間取引消去", ["△2"], bridge_x)
              + _row(450, "四半期連結損益計算書の経常利益", ["105"], bridge_x))
    verdict = check(read_segments(_page(table, bridge), *Q1), {"net_sales": 385 * M, "ordinary_income": 105 * M}, {})
    assert verdict.ok and verdict.profit_measure == "bridged:ordinary_income", verdict


def test_group_heading_over_columns_is_left_out_of_the_names():
    doc = _page([_t(55, 40, "（セグメント情報）"), _t(55, 55, CURRENT), _t(470, 70, "（単位：百万円）"),
                 _t(235, 85, "国内電気事業"), _over(250, 100, "発電"), _over(320, 100, "送配電"),
                 _over(390, 100, "海外"), _over(460, 100, "計"),
                 _over(250, 112, "事業"), _over(320, 112, "事業"), _over(390, 112, "事業")],
                _row(130, "売上高", ["30,000", "20,000", "10,000", "60,000"]),
                _row(145, "セグメント利益", ["3,000", "2,000", "1,000", "6,000"]))
    assert _labels(doc)[:4] == ("発電事業", "送配電事業", "海外事業", "計")


def test_header_word_glued_across_two_columns_splits_at_the_space():
    doc = _page([_t(55, 40, "（セグメント情報）"), _t(55, 55, CURRENT), _t(470, 70, "（単位：百万円）"),
                 _t(215, 85, "Casting Field・環境"), _over(390, 85, "計"), _over(320, 97, "エンジニアリング")],
                _row(115, "売上高", ["300", "200", "500"]), _row(130, "セグメント利益", ["30", "20", "50"]))
    assert _labels(doc) == ("Casting", "Field・環境エンジニアリング", "計")


def test_box_drawing_dash_reads_as_an_empty_cell():
    doc = _page([_t(55, 40, "（セグメント情報）"), _t(55, 55, CURRENT), _t(470, 70, "（単位：百万円）"),
                 _over(250, 85, "食品"), _over(320, 85, "外食"), _over(390, 85, "計")],
                _row(100, "外部顧客への売上高", ["300", "100", "400"]),
                _row(115, "セグメント間の内部売上高又は振替高", ["─", "─", "─"]),
                _row(130, "計", ["300", "100", "400"]), _row(145, "セグメント利益", ["30", "10", "40"]))
    assert _values(doc, "sales") == {"食品": 300, "外食": 100, "計": 400}
