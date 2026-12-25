from __future__ import annotations

import itertools
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import log_mcp as m
import screen_tools
from app.models import Base, DailyPrice, LendingFee, MarginAlert, ScreenMetric, Stock, StockClassInterval

DAY = date(2026, 12, 22)
APP = date(2026, 12, 21)
FLAGS = ("restricted", "daily_publication", "monitoring", "restricted_by_jsf", "precaution_by_jsf", "unclear_or_sec_on_alert")
TABLES = (Stock, ScreenMetric, DailyPrice, StockClassInterval, MarginAlert, LendingFee)
ROWS = [
    ("11110", "甲", "電気機器", "プライム", {"per": 8.5, "op_growth_min_3y": 12.0, "market_cap": 900.0, "div_up_years": 4,
                                    "div_up_from_start": True, "op_turned_profit": False, "last_earnings_date": date(2026, 11, 5),
                                    "margin_type": "貸借", "margin_ratio": 2.5}),
    ("22220", "乙", "情報･通信業", "グロース", {"per": 15.0, "op_growth_min_3y": 30.0, "market_cap": 80.0, "div_up_years": 1,
                                       "div_up_from_start": False, "op_turned_profit": True, "last_earnings_date": date(2026, 12, 10),
                                       "margin_type": "信用"}),
    ("33330", "丙", "電気機器", "プライム", {"per": 22.8, "op_growth_min_3y": 5.0, "market_cap": 5000.0}),
    ("262A0", "丁", "銀行業", "スタンダード", {"per": 6.0, "market_cap": 300.0}),
]


@pytest.fixture()
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "stock.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine, tables=[t.__table__ for t in TABLES])
    with Session(engine) as db:
        for code, name, sector, market, values in ROWS:
            db.add(Stock(code=code, name=name, sector33=sector, market=market, product_category="011"))
            db.add(ScreenMetric(code=code, price_date=DAY, computed_at=datetime(2026, 12, 22, 19, 45), **values))
        db.commit()
    engine.dispose()
    monkeypatch.setattr(m, "db_file", lambda: path)
    return path


def _add(path: Path, *rows) -> None:
    engine = create_engine(f"sqlite:///{path}")
    with Session(engine) as db:
        db.add_all(rows)
        db.commit()
    engine.dispose()


def _alert(code: str, reg: str, *on: str) -> MarginAlert:
    return MarginAlert(code=code, app_date=APP, pub_date=DAY, reg_class=reg, **{f: int(f in on) for f in FLAGS})


def _fee(code: str, fee: float | None, days: int | None = 1) -> LendingFee:
    return LendingFee(code=code, app_date=APP, settle_date=APP, over_lent=0, max_fee=9.0, fee=fee, days=days)


def _kind(code: str, kind: str, start: date = date.min) -> StockClassInterval:
    return StockClassInterval(code=code, valid_from=start, valid_to=date.max, margin_type=kind)


def _find(**args) -> str:
    text, err = m.call_tool("stock_find", args)
    assert not err, text
    return text


def _codes(text: str) -> list[str]:
    lines = text.split("\n")
    start = next((i for i, x in enumerate(lines) if x.startswith("code\t")), None)
    return [] if start is None else [x.split("\t")[0] for x in lines[start + 1:] if "\t" in x]


def test_all_filters_must_hold_and_bounds_are_inclusive(db_path) -> None:
    text = _find(filters=[{"field": "per", "max": 15}, {"field": "op_growth_min_3y", "min": 12}])
    assert text == (
        "該当 2 社（調べた 4 社）。2 社を per の大きい順に表示。株価は 2026-12-22、計算は 2026-12-22 19:45\n"
        "値が無くて外れた会社 1 社（op_growth_min_3y 1）\n"
        "\n"
        "code\t銘柄\t業種\t市場\t貸借区分\t規制（記録なし）\tper\top_growth_min_3y\n"
        "2222\t乙\t情報･通信業\tグロース\t信用\t\t15\t30\n"
        "1111\t甲\t電気機器\tプライム\t貸借\t\t8.5\t12"
    )


@pytest.mark.parametrize("args,codes", [
    ({}, ["3333", "1111", "262A", "2222"]),
    ({"sort": "per", "order": "asc"}, ["262A", "1111", "2222", "3333"]),
    ({"sort": "op_growth_min_3y"}, ["2222", "1111", "3333", "262A"]),
    ({"sort": "op_growth_min_3y", "order": "asc"}, ["3333", "1111", "2222", "262A"]),
    ({"limit": 1}, ["3333"]),
    ({"sectors": ["情報・通信業", "銀行業"]}, ["262A", "2222"]),
    ({"markets": ["プライム"]}, ["3333", "1111"]),
    ({"filters": [{"field": "op_turned_profit", "min": 1}]}, ["2222"]),
    ({"filters": [{"field": "op_turned_profit", "min": True}]}, ["2222"]),
    ({"filters": [{"field": "last_earnings_date", "min": "2026-12-01"}]}, ["2222"]),
    ({"filters": [{"field": "last_earnings_date", "max": "2026-11-05"}]}, ["1111"]),
    ({"filters": [{"field": "per", "min": 100}]}, []),
    ({"margin_types": ["貸借"]}, ["1111"]),
    ({"margin_types": ["貸借", "信用"]}, ["1111", "2222"]),
    ({"margin_types": ["貸借", "信用"], "markets": ["グロース"]}, ["2222"]),
    ({"margin_types": ["貸借"], "filters": [{"field": "margin_ratio", "max": 3}]}, ["1111"]),
])
def test_scope_and_order(db_path, args, codes) -> None:
    assert _codes(_find(**args)) == codes


def test_an_item_without_bounds_is_shown_but_does_not_filter(db_path) -> None:
    growth = {"field": "op_growth_min_3y"}
    text = _find(filters=[growth, {"field": "per", "max": 15}])
    assert text == (
        "該当 3 社（調べた 4 社）。3 社を per の大きい順に表示。株価は 2026-12-22、計算は 2026-12-22 19:45\n"
        "値が無くて外れた会社 0 社\n"
        "min も max も無いので絞り込まずに値だけ出した項目: op_growth_min_3y\n"
        "\n"
        "code\t銘柄\t業種\t市場\t貸借区分\t規制（記録なし）\top_growth_min_3y\tper\n"
        "2222\t乙\t情報･通信業\tグロース\t信用\t\t30\t15\n"
        "1111\t甲\t電気機器\tプライム\t貸借\t\t12\t8.5\n"
        "262A\t丁\t銀行業\tスタンダード\t\t\t\t6"
    )
    bounded = _find(filters=[{**growth, "min": 0}, {"field": "per", "max": 15}])
    assert _codes(bounded) == ["2222", "1111"]
    assert "値が無くて外れた会社 1 社（op_growth_min_3y 1）" in bounded and "絞り込まずに" not in bounded


def test_only_items_without_bounds_lists_everyone_by_market_cap(db_path) -> None:
    text = _find(filters=[{"field": "per"}, {"field": "roe", "min": None, "max": None}])
    assert _codes(text) == ["3333", "1111", "262A", "2222"]
    assert "を market_cap の大きい順に表示" in text and "\tper\troe\tmarket_cap\n" in text
    assert "値だけ出した項目: per, roe\n" in text and "値が無くて外れた会社" not in text


@pytest.mark.parametrize("filters", [
    [{"field": "op_growth_min_3y"}, {"field": "op_growth_min_3y", "min": 10}],
    [{"field": "op_growth_min_3y", "min": 10}, {"field": "op_growth_min_3y"}],
])
def test_a_field_given_with_and_without_bounds_is_a_condition(db_path, filters) -> None:
    text = _find(filters=filters)
    assert _codes(text) == ["2222", "1111"]
    assert "値が無くて外れた会社 1 社（op_growth_min_3y 1）" in text and "絞り込まずに" not in text
    assert "\t規制（記録なし）\top_growth_min_3y\n" in text


def test_named_codes_are_compared_and_unknown_ones_are_named(db_path) -> None:
    assert _find(codes=["22220", "1111", "2222", "262a", "9999", "13060"], filters=[{"field": "per"}]) == (
        "該当 3 社（調べた 3 社）。3 社を market_cap の大きい順に表示。株価は 2026-12-22、計算は 2026-12-22 19:45\n"
        "指標の表に無い銘柄（上場中の普通株でないか、日足が無い）: 9999, 1306\n"
        "min も max も無いので絞り込まずに値だけ出した項目: per\n"
        "\n"
        "code\t銘柄\t業種\t市場\t貸借区分\t規制（記録なし）\tper\tmarket_cap\n"
        "1111\t甲\t電気機器\tプライム\t貸借\t\t8.5\t900\n"
        "262A\t丁\t銀行業\tスタンダード\t\t\t6\t300\n"
        "2222\t乙\t情報･通信業\tグロース\t信用\t\t15\t80"
    )


@pytest.mark.parametrize("args,codes,unknown", [
    ({"codes": ["1111", "3333"], "filters": [{"field": "per", "max": 10}]}, ["1111"], False),
    ({"codes": ["1111", "262A"], "sectors": ["銀行業"]}, ["262A"], False),
    ({"codes": ["9999"]}, [], True),
    ({"codes": []}, ["3333", "1111", "262A", "2222"], False),
])
def test_codes_narrow_the_scope(db_path, args, codes, unknown) -> None:
    text = _find(**args)
    assert _codes(text) == codes
    assert ("指標の表に無い銘柄" in text) is unknown


def test_every_named_code_is_shown_without_a_limit(db_path) -> None:
    names = [f"5{i:03d}" for i in range(40)]
    _add(db_path, *(Stock(code=f"{c}0", name=c, sector33="小売業", market="プライム", product_category="011") for c in names),
         *(ScreenMetric(code=f"{c}0", price_date=DAY, computed_at=datetime(2026, 12, 22, 19, 45)) for c in names))
    assert sorted(_codes(_find(codes=names))) == names
    assert len(_codes(_find(codes=names, limit=5))) == 5
    assert len(_codes(_find())) == 30


def test_sector_medians_cover_everyone_who_matched(db_path) -> None:
    _add(db_path, Stock(code="44440", name="戊", sector33="電気機器", market="プライム", product_category="011"),
         ScreenMetric(code="44440", price_date=DAY, computed_at=datetime(2026, 12, 22, 19, 45), per=10.0, market_cap=100.0,
                      last_earnings_date=date(2026, 11, 5)))
    args = {"filters": [{"field": "per", "max": 30}, {"field": "op_growth_min_3y"}, {"field": "last_earnings_date"}], "limit": 1}
    assert _find(**args, sector_medians=True) == _find(**args) + (
        "\n\n## 業種ごとの中央値（該当 5 社の全部から。項目の社数は、値のある会社の数）\n"
        "数でないので中央値を出さない項目: last_earnings_date\n"
        "業種\t社数\tper\tper の社数\top_growth_min_3y\top_growth_min_3y の社数\n"
        "電気機器\t3\t10\t3\t8.5\t2\n"
        "情報･通信業\t1\t15\t1\t30\t1\n"
        "銀行業\t1\t6\t1\t\t0"
    )


def test_sector_medians_leave_out_companies_that_did_not_match(db_path) -> None:
    tail = _find(filters=[{"field": "per", "max": 10}], sector_medians=True).split("## ")[1]
    assert tail.split("\n")[2:] == ["銀行業\t1\t6\t1", "電気機器\t1\t8.5\t1"]
    assert "業種ごとの中央値" not in _find(filters=[{"field": "per", "min": 100}], sector_medians=True)
    assert "業種ごとの中央値" not in _find(sector_medians=False)


def test_missing_values_are_counted_inside_the_scope(db_path) -> None:
    text = _find(filters=[{"field": "op_growth_min_3y", "min": 0}], markets=["プライム"])
    assert "調べた 2 社" in text and "値が無くて外れた会社 0 社\n" in text


def test_unrecorded_margin_types_are_counted_not_hidden(db_path) -> None:
    line = "貸借区分の記録が無くて外れた会社 {} 社"
    assert line.format(2) in _find(margin_types=["貸借"])
    assert line.format(1) in _find(margin_types=["貸借"], sectors=["電気機器"])
    assert "貸借区分の記録が無くて" not in _find(margin_types=["貸借"], markets=["グロース"])
    assert "貸借区分の記録が無くて" not in _find()


def test_open_ended_dividend_streak_is_marked(db_path) -> None:
    text = _find(filters=[{"field": "div_up_years", "min": 1}])
    assert "1111\t甲\t電気機器\tプライム\t貸借\t\t4+\n2222\t乙\t情報･通信業\tグロース\t信用\t\t1\n" in text
    assert "データの始まりまで増配が続いている" in text


def test_restrictions_are_always_shown(db_path) -> None:
    _add(db_path, _alert("11110", "002", "daily_publication", "restricted_by_jsf"), _alert("33330", "003", "restricted"),
         _alert("262A0", "102"))
    text = _find()
    assert "\t規制（2026-12-22 公表）\tmarket_cap\n" in text and "逆日歩" not in text and "shortable" not in text
    cells = {x.split("\t")[0]: x.split("\t")[5] for x in text.split("\n") if "\t" in x}
    assert {code: cells[code] for code in _codes(text)} == {"1111": "売り禁・日々公表", "2222": "", "3333": "増担1次", "262A": "監理"}


@pytest.fixture()
def shorts(db_path) -> Path:
    kinds = {"11110": "貸借", "22220": "信用", "33330": "貸借"}
    _add(db_path, *(_kind(code, kind) for code, kind in kinds.items()),
         *(DailyPrice(code=code, date=DAY, close=1500.0) for code in kinds))
    return db_path


def test_shortable_lists_only_what_can_be_sold_short_now(shorts) -> None:
    _add(shorts, _alert("11110", "001", "precaution_by_jsf"), _fee("11110", 0.45, 3), _fee("33330", None, None), _fee("22220", 9.0))
    assert _find(shortable=True) == (
        "該当 2 社（調べた 2 社。shortable で外れた会社は、貸借区分で 2 社、規制で 0 社）。2 社を market_cap の大きい順に表示。"
        "株価は 2026-12-22、計算は 2026-12-22 19:45\n"
        "\n"
        "code\t銘柄\t業種\t市場\t貸借区分\t規制（2026-12-22 公表）\t逆日歩/日（申込日 2026-12-21）\tmarket_cap\n"
        "3333\t丙\t電気機器\tプライム\t\t\t0\t5000\n"
        "1111\t甲\t電気機器\tプライム\t貸借\t注意喚起\t0.15円 0.01%\t900"
    )


@pytest.mark.parametrize("fee,cell", [
    (None, "プライム\t\t\t\t5000"),
    (_fee("33330", 0.0), "プライム\t\t\t0\t5000"),
    (_fee("33330", 0.05), "プライム\t\t\t0.05円 0.0033%\t5000"),
    (_fee("33330", 45.0, 3), "プライム\t\t\t15円 1%\t5000"),
], ids=["一覧に無い", "入札で0円", "小さい%を0にしない", "日数で割る"])
def test_fee_is_per_share_and_day(shorts, fee, cell) -> None:
    _add(shorts, *([fee] if fee else []))
    assert _find(shortable=True, limit=1).endswith(cell)


@pytest.mark.parametrize("args,alerts,codes,by_type,by_alert", [
    ({}, [_alert("33330", "001", "restricted_by_jsf")], ["1111"], 2, 1),
    ({}, [_alert("33330", "006", "restricted")], ["1111"], 2, 1),
    ({}, [_alert("33330", "005", "restricted")], ["3333", "1111"], 2, 0),
    ({"sectors": ["電気機器"]}, [_alert("33330", "001", "restricted_by_jsf")], ["1111"], 0, 1),
    ({"margin_types": ["貸借"]}, [], ["1111"], 0, 0),
    ({"margin_types": ["信用"]}, [], [], 1, 0),
    ({"filters": [{"field": "per", "max": 10}]}, [], ["1111"], 2, 0),
], ids=["売り禁", "4次", "3次は出せる", "業種の中で数える", "貸借と一緒", "信用と一緒", "条件と一緒"])
def test_shortable_counts_what_it_dropped(shorts, args, alerts, codes, by_type, by_alert) -> None:
    _add(shorts, *alerts)
    text = _find(shortable=True, **args)
    assert _codes(text) == codes
    assert f"貸借区分で {by_type} 社、規制で {by_alert} 社" in text


def test_shortable_uses_the_class_of_the_next_session(db_path) -> None:
    _add(db_path, _kind("22220", "信用"), _kind("33330", "貸借", date(2026, 12, 28)))

    def on(day: date) -> list[str]:
        return _codes(screen_tools.tool_stock_find({"shortable": True}, m.open_db, m._stock_session, day))

    assert on(date(2026, 12, 24)) == []
    assert on(date(2026, 12, 26)) == ["3333"]


@pytest.mark.parametrize("args,message", [
    ({"filters": [{"field": "stage", "min": 2}]}, "無い項目: stage"),
    ({"filters": [{"field": "per; DROP TABLE stocks", "min": 2}]}, "無い項目"),
    ({"filters": [{"field": "per", "min": 5, "max": 1}]}, "min が max より大きい"),
    ({"filters": [{"field": "per", "min": "5"}]}, "数で書く"),
    ({"filters": [{"field": "per", "gte": 5}]}, "無いキー: gte"),
    ({"filters": [{"field": "last_earnings_date", "min": 5}]}, "YYYY-MM-DD"),
    ({"filters": {"field": "per"}}, "配列"),
    ({"sort": "price_date"}, "無い項目: price_date"),
    ({"order": "up"}, "order は"),
    ({"sectors": ["半導体"]}, "無い名前: 半導体"),
    ({"markets": ["東証一部"]}, "無い名前: 東証一部"),
    ({"margin_types": ["一般"]}, "無い名前: 一般。使える名前: その他, 信用, 貸借"),
    ({"filters": [{"field": "margin_type", "min": 1}]}, "無い項目: margin_type"),
    ({"sort": "margin_type"}, "無い項目: margin_type"),
    ({"shortable": "yes"}, "shortable は true か false"),
    ({"sector_medians": "yes"}, "sector_medians は true か false"),
    ({"codes": ["トヨタ"]}, "code"),
    ({"codes": [f"{i}" for i in range(1000, 1101)]}, "codes は 100 銘柄まで"),
])
def test_bad_arguments_say_what_to_fix(db_path, args, message) -> None:
    text, err = m.call_tool("stock_find", args)
    assert err and message in text


def test_unknown_field_lists_every_field(db_path) -> None:
    text, _ = m.call_tool("stock_find", {"sort": "x"})
    assert all(f"\n{name}\t" in text for name in screen_tools.FIELDS)


def test_before_the_first_run(db_path) -> None:
    engine = create_engine(f"sqlite:///{db_path}")
    with Session(engine) as db:
        db.query(ScreenMetric).delete()
        db.commit()
    engine.dispose()
    assert "まだ計算されていない" in _find()


def _expand(pattern: str) -> set[str]:
    parts = re.split(r"\(([^)]*)\)", pattern)
    return {"".join(p) for p in itertools.product(*(x.split("|") if i % 2 else [x] for i, x in enumerate(parts)))}


def test_description_names_every_field() -> None:
    body = m.TOOLS["stock_find"][0].split("項目（")[1]
    named = set().union(*(_expand(p) for p in re.findall(r"[a-z][a-z0-9_]*_\([a-z0-9|]+\)[a-z0-9_]*(?:\([0-9|]+\)[a-z]*)?|"
                                                        r"\([a-z|]+\)_[a-z0-9_]+(?:\([0-9|]+\)[a-z]*)?|[a-z][a-z0-9_]+", body)))
    assert screen_tools.FIELDS.keys() <= named
    assert named - screen_tools.FIELDS.keys() <= {"min"}


def test_analyst_can_use_it() -> None:
    assert "stock_find" in m.ANALYST_TOOLS
