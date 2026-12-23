from __future__ import annotations

from jobs.monthly.html_issuers import parse_issuer


def _fail(msg: object) -> None:
    raise SystemExit(str(msg))


def _row(got: dict, element: str) -> dict:
    for row in got.get("rows") or []:
        if row.get("element") == element:
            return row
    _fail(f"missing {element}: {[r.get('element') for r in got.get('rows') or []]}")
    raise AssertionError(element)


def _month_cells(values: list[str]) -> str:
    return "".join(f"<td>{v}</td>" for v in values)


_MONTHS_MAR_NOV = ["3月", "4月", "5月", "6月", "7月", "8月", "9月", "10月", "11月"]
_TSURUHA_SALES = ["3.3", "5.0", "4.6", "▲ 1.1", "1.7", "1.5", "1.0", "5.0", "1.0"]
_TSURUHA_STORES = ["5663", "5665", "5665", "5663", "5660", "5652", "5644", "5652", "5650"]
_TSURUHA_CLOSE = ["30", "12", "5", "5", "11", "14", "22", "8", "16"]
_WELCIA_SALES = ["3.7", "5.8", "5.6", "▲ 0.4", "3.2", "2.1", "1.4", "6.6", "1.9"]
_WELCIA_STORES = ["2975", "2974", "2972", "2972", "2967", "2958", "2947", "2950", "2948"]
_WELCIA_CLOSE = ["10", "9", "4", "1", "9", "12", "14", "5", "10"]
_PRE_TSURUHA_STORES = ["2688", "2691", "2693", "2691", "2693", "2694", "2697", "2702", "2702"]


def _tsuruha_table(scope: str, sales: list[str], stores: list[str], close: list[str], months: list[str]) -> str:
    return (
        "<table>"
        f"<tr><th>{scope}</th><th></th>{''.join(f'<th>{m}</th>' for m in months)}</tr>"
        f"<tr><td>既存店</td><td>単月売上</td>{_month_cells(sales)}</tr>"
        f"<tr><td>店舗状況</td><td>店舗数</td>{_month_cells(stores)}</tr>"
        f"<tr><td>店舗状況</td><td>（内 閉店）</td>{_month_cells(close)}</tr>"
        "</table>"
    )


def _tsuruha_page(*, note: bool, welcia_through_dec: bool = False) -> str:
    months = list(_MONTHS_MAR_NOV)
    welcia_sales = list(_WELCIA_SALES)
    welcia_stores = list(_WELCIA_STORES)
    welcia_close = list(_WELCIA_CLOSE)
    if welcia_through_dec:
        months = months + ["12月"]
        welcia_sales = welcia_sales + ["9.9"]
        welcia_stores = welcia_stores + ["2940"]
        welcia_close = welcia_close + ["8"]
    note_html = (
        "<p>※11月度ウエルシアG店舗数に関して一部修正をしております。"
        "なお、修正部分には下線を付しております。（2026.12.23）</p>"
        if note
        else ""
    )
    return f"""
<html><body>
<p>12月月次営業速報に関しては2027年1月14日の公表を予定しております。</p>
{note_html}
<p>1. ツルハグループの既存店売上は「ドラッグ(物販)・調剤」の内訳を記載。</p>
<p>2. 開店、閉店の状況、グループ店舗数内訳は割愛。</p>
<h2>連結月次前年対比伸び率</h2>
<p>2027年２月期 (2026年3月1日～2027年2月28日)</p>
<p>単位:%</p>
{_tsuruha_table("ツルハグループ", _TSURUHA_SALES, _TSURUHA_STORES, _TSURUHA_CLOSE, _MONTHS_MAR_NOV)}
<p>（注）既存店は開店後またはグループ加入後13ヶ月を経過した店舗を対象。</p>
<h2>参考：経営統合前月次営業速報（各社従来ベース）</h2>
<p>月次前年対比伸び率 2027年２月期 (2026年3月1日～2027年2月28日)</p>
<p>単位:%</p>
{_tsuruha_table("統合前ツルハグループ", ["2.9"] * 9, _PRE_TSURUHA_STORES, ["20"] * 9, _MONTHS_MAR_NOV)}
{_tsuruha_table("統合前ウエルシアグループ", welcia_sales, welcia_stores, welcia_close, months)}
</body></html>
"""


def _assert_tsuruha_consolidated(got: dict) -> None:
    if got.get("as_of") != "2026-11-30":
        _fail(f"as_of {got.get('as_of')}")
    if got.get("months") != [3, 4, 5, 6, 7, 8, 9, 10, 11]:
        _fail(f"months {got.get('months')}")
    if len(got.get("rows") or []) != 3:
        _fail(f"row count {got.get('rows')}")
    sales = _row(got, "既存店 単月売上")
    want_sales = {"3": 3.3, "4": 5.0, "5": 4.6, "6": -1.1, "7": 1.7, "8": 1.5, "9": 1.0, "10": 5.0, "11": 1.0}
    if sales.get("values") != want_sales:
        _fail(f"consolidated sales {sales}")
    stores = _row(got, "店舗数")
    if stores.get("values", {}).get("11") != 5650:
        _fail(f"consolidated stores {stores}")
    if stores.get("values", {}).get("11") in (2948, 2702):
        _fail(f"picked pre-merger stores {stores}")
    closed = _row(got, "退店")
    if closed.get("values", {}).get("11") != 16:
        _fail(f"consolidated close {closed}")
    if sales.get("values", {}).get("11") == 1.9:
        _fail(f"picked welcia sales {sales}")


def test_tsuruha_20261223_note_keeps_consolidated_table() -> None:
    got = parse_issuer(_tsuruha_page(note=True), "3391")
    _assert_tsuruha_consolidated(got)


def test_tsuruha_20261217_without_note_keeps_consolidated_table() -> None:
    got = parse_issuer(_tsuruha_page(note=False), "3391")
    _assert_tsuruha_consolidated(got)


def test_tsuruha_unheaded_welcia_reference_is_not_picked_even_if_later_month() -> None:
    for note in (True, False):
        got = parse_issuer(_tsuruha_page(note=note, welcia_through_dec=True), "3391")
        _assert_tsuruha_consolidated(got)
        sales = _row(got, "既存店 単月売上")
        if "12" in (sales.get("values") or {}):
            _fail(f"welcia december leaked note={note} {sales}")


def test_star_note_with_store_count_does_not_demote_main_table() -> None:
    html = """
<html><body>
<p>※拠点数と店舗数の訂正です。</p>
<h2>連結月次前年対比伸び率</h2>
<p>2027年2月期</p>
<table>
<tr><th></th><th>4月</th><th>5月</th><th>6月</th></tr>
<tr><td>既存店 単月売上</td><td>3.3</td><td>5.0</td><td>1.0</td></tr>
</table>
<h2>別掲の月次売上</h2>
<table>
<tr><th></th><th>4月</th><th>5月</th><th>6月</th></tr>
<tr><td>既存店 単月売上</td><td>9.9</td><td>9.8</td><td>9.7</td></tr>
</table>
</body></html>
"""
    got = parse_issuer(html, "3391")
    sales = _row(got, "既存店 単月売上")
    if sales.get("values") != {"4": 3.3, "5": 5.0, "6": 1.0}:
        _fail(f"note demoted main table {sales}")


def test_pre_merger_header_without_reference_heading_is_not_picked() -> None:
    html = """
<html><body>
<h2>連結月次前年対比伸び率</h2>
<p>2027年2月期</p>
<table>
<tr><th>ツルハグループ</th><th>4月</th><th>5月</th><th>6月</th></tr>
<tr><td>既存店 単月売上</td><td>3.3</td><td>5.0</td><td>1.0</td></tr>
</table>
<table>
<tr><th>統合前ウエルシアグループ</th><th>4月</th><th>5月</th><th>6月</th><th>7月</th></tr>
<tr><td>既存店 単月売上</td><td>3.7</td><td>5.8</td><td>1.9</td><td>8.8</td></tr>
</table>
</body></html>
"""
    got = parse_issuer(html, "3391")
    sales = _row(got, "既存店 単月売上")
    if sales.get("values") != {"4": 3.3, "5": 5.0, "6": 1.0}:
        _fail(f"pre-merger header table picked {sales}")
    if got.get("as_of") != "2026-06-30":
        _fail(f"as_of followed later pre-merger month {got.get('as_of')}")
