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
from app.models import Base, ScreenMetric, Stock

DAY = date(2026, 12, 22)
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
    Base.metadata.create_all(engine, tables=[Stock.__table__, ScreenMetric.__table__])
    with Session(engine) as db:
        for code, name, sector, market, values in ROWS:
            db.add(Stock(code=code, name=name, sector33=sector, market=market, product_category="011"))
            db.add(ScreenMetric(code=code, price_date=DAY, computed_at=datetime(2026, 12, 22, 19, 45), **values))
        db.commit()
    engine.dispose()
    monkeypatch.setattr(m, "db_file", lambda: path)
    return path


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
        "code\t銘柄\t業種\t市場\t貸借区分\tper\top_growth_min_3y\n"
        "2222\t乙\t情報･通信業\tグロース\t信用\t15\t30\n"
        "1111\t甲\t電気機器\tプライム\t貸借\t8.5\t12"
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


def test_missing_values_are_counted_inside_the_scope(db_path) -> None:
    text = _find(filters=[{"field": "op_growth_min_3y", "min": 0}], markets=["プライム"])
    assert "調べた 2 社" in text and "値が無くて外れた会社 0 社\n" in text


def test_unrecorded_margin_types_are_counted_not_hidden(db_path) -> None:
    line = "貸借区分がまだ入っていなくて外れた会社 {} 社"
    assert line.format(2) in _find(margin_types=["貸借"])
    assert line.format(1) in _find(margin_types=["貸借"], sectors=["電気機器"])
    assert "まだ入っていなくて" not in _find(margin_types=["貸借"], markets=["グロース"])
    assert "まだ入っていなくて" not in _find()


def test_open_ended_dividend_streak_is_marked(db_path) -> None:
    text = _find(filters=[{"field": "div_up_years", "min": 1}])
    assert "1111\t甲\t電気機器\tプライム\t貸借\t4+\n2222\t乙\t情報･通信業\tグロース\t信用\t1\n" in text
    assert "データの始まりまで増配が続いている" in text


@pytest.mark.parametrize("args,message", [
    ({"filters": [{"field": "stage", "min": 2}]}, "無い項目: stage"),
    ({"filters": [{"field": "per; DROP TABLE stocks", "min": 2}]}, "無い項目"),
    ({"filters": [{"field": "per"}]}, "min か max"),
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
