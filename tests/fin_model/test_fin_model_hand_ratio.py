from __future__ import annotations

from app.fin_model import check_model
from tests.fin_model.sample_model import retarget, row, tiny_doc

ACTUAL = {"2027-1Q": 120, "2027-2Q": 130}
VISITS = row("na_visits", values={"2027-1Q": 100, "2027-2Q": 100, "2027-3Q": 100, "2027-4Q": 100})


def _codes(rows):
    doc = tiny_doc(rows)
    doc["horizon"]["actualThrough"] = "2027-2Q"
    retarget(doc, "2027-3Q")
    result = check_model(doc)
    return result, [(i.code, i.row_id) for i in result.issues]


def _genda(sales_agg="sum", price_agg="formula"):
    return [
        VISITS,
        row("na_sales", "na_visits * na_rev_per_visit", agg=sales_agg, values=ACTUAL),
        row("na_rev_per_visit", "na_sales / na_visits", agg=price_agg, values={"2027-3Q": 1.4, "2027-4Q": 1.5}),
    ]


def test_内訳行どうしで実績は逆算_予想は積み上げが書ける():
    result, codes = _codes(_genda())
    assert result.saveable and codes == []
    quarters = result.computed["quarters"]
    assert list(quarters["na_rev_per_visit"].values()) == [1.2, 1.3, 1.4, 1.5]
    assert list(quarters["na_sales"].values()) == [120, 130, 140, 150]


def test_手で割った実績の単価を_HAND_RATIO_で知らせ直し方の式を書く():
    price = row("na_rev_per_visit", values={"2027-1Q": 1.2, "2027-2Q": 1.3, "2027-3Q": 1.4, "2027-4Q": 1.5}, agg="avg")
    result, codes = _codes([VISITS, row("na_sales", "na_visits * na_rev_per_visit", values=ACTUAL), price])
    assert result.saveable and codes == [("HAND_RATIO", "na_rev_per_visit")]
    assert "na_rev_per_visit の実績 2027-1Q, 2027-2Q は na_sales / na_visits と一致する" in result.issues[0].message


def test_丸めた手計算の値も拾い_一致しない値と_1_期だけの値は拾わない():
    def price(values):
        return row("na_rev_per_visit", values=values, agg="avg")
    sales = row("na_sales", values={"2027-1Q": 123.4, "2027-2Q": 130})
    rounded = {"2027-1Q": 1.23, "2027-2Q": 1.3, "2027-3Q": 1.4, "2027-4Q": 1.5}
    assert _codes([VISITS, sales, price(rounded)])[1] == [("HAND_RATIO", "na_rev_per_visit")]
    assumed = {"2027-1Q": 1.1, "2027-2Q": 1.3, "2027-3Q": 1.4, "2027-4Q": 1.5}
    assert _codes([VISITS, sales, price(assumed)])[1] == []
    one = {"2027-2Q": 1.3, "2027-3Q": 1.4, "2027-4Q": 1.5}
    assert _codes([VISITS, sales, price(one)])[1] == []


def test_3_行がどの向きで結び付いても_1_回だけ出し_単価の行を名指す():
    sales = row("na_sales", values={"2027-1Q": 120, "2027-2Q": 130, "2027-3Q": 140, "2027-4Q": 150})
    price = row("na_rev_per_visit", values={"2027-1Q": 1.2, "2027-2Q": 1.3, "2027-3Q": 1.4, "2027-4Q": 1.5}, agg="avg")
    visits = row("na_visits", values={"2027-1Q": 100, "2027-2Q": 100})
    assert _codes([visits, sales, price])[1] == [("HAND_RATIO", "na_rev_per_visit")]


def test_CYCLE_のメッセージに切り方を書く():
    result, _ = _codes([row("a", "b"), row("b", "a")])
    assert "values を書けば" in result.issues[0].message
    result, _ = _codes(_genda(sales_agg="formula"))
    assert result.issues[0].code == "CYCLE" and "片方の agg を sum・end・avg" in result.issues[0].message


def test_GENDA_の月次巡回から割った単価も_3_倍の定数ごと拾う():
    visits = row("na_monthly_visits", agg="avg", values={"2027-1Q": 9.73, "2027-2Q": 12.33, "2027-3Q": 13.77, "2027-4Q": 16})
    sales = row("na_sales", "na_monthly_visits * na_rev_per_visit * 3", values={"2027-2Q": 10220, "2027-3Q": 10850})
    price = row("na_rev_per_visit", agg="avg", values={"2027-2Q": 276.3, "2027-3Q": 262.7, "2027-4Q": 190})
    doc = tiny_doc([visits, sales, price])
    doc["horizon"]["actualThrough"] = "2027-3Q"
    retarget(doc, "2027-4Q")
    result = check_model(doc)
    assert [(i.code, i.row_id) for i in result.issues] == [("HAND_RATIO", "na_rev_per_visit")]
    assert "na_sales / na_monthly_visits / 3 と一致する" in result.issues[0].message


def test_未開示の実績期は両方に_null_を書けば空欄になり循環しない():
    doc = tiny_doc([
        row("na_visits", values={"2027-1Q": 90, "2027-2Q": 100, "2027-3Q": 100, "2027-4Q": 100}),
        row("na_sales", "na_visits * na_rev_per_visit", values={"2027-1Q": None, "2027-2Q": 130}),
        row("na_rev_per_visit", "na_sales / na_visits", agg="avg",
            values={"2027-1Q": None, "2027-3Q": 1.4, "2027-4Q": 1.5}),
    ])
    doc["horizon"]["actualThrough"] = "2027-2Q"
    retarget(doc, "2027-3Q")
    result = check_model(doc)
    assert result.saveable and result.issues == ()
    quarters = result.computed["quarters"]
    assert list(quarters["na_sales"].values()) == [None, 130, 140, 150]
    assert list(quarters["na_rev_per_visit"].values()) == [None, 1.3, 1.4, 1.5]


def test_null_を書かなければ未開示の期は循環し_メッセージが_null_を勧める():
    doc = tiny_doc([
        row("na_visits", values={"2027-1Q": 90, "2027-2Q": 100, "2027-3Q": 100, "2027-4Q": 100}),
        row("na_sales", "na_visits * na_rev_per_visit", values={"2027-2Q": 130}),
        row("na_rev_per_visit", "na_sales / na_visits", agg="avg", values={"2027-3Q": 1.4, "2027-4Q": 1.5}),
    ])
    doc["horizon"]["actualThrough"] = "2027-2Q"
    retarget(doc, "2027-3Q")
    result = check_model(doc)
    assert result.issues[0].code == "CYCLE" and "未開示の実績期なら null" in result.issues[0].message
