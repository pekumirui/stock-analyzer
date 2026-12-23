from __future__ import annotations

import os
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import log_mcp as m
from app.models import Base

D = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(30)]
ASK, FUTURE = D[28], D[29]
SECTORS = ["電気機器", "情報･通信業", "銀行業", "化学", "機械", "小売業", "卸売業", "医薬品", "建設業", "食料品", "鉄鋼", "海運業"]
RET = {s: (k - 5) * 0.001 for k, s in enumerate(SECTORS)}
SCALE_RET = {"Core30": 0.004, "Large70": 0.003, "Mid400": 0.002, "Small": 0.001}
MARKET_RET = {"プライム": 0.003, "スタンダード": 0.002, "グロース": 0.001}
ELEC = [f"{1000 + i}0" for i in range(25)]


def _prime_down(i: int) -> int:
    return 2 if i >= 23 else 1


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = tmp_path / "stock.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine, tables=[Base.metadata.tables[t] for t in (
        "topix", "index_bars", "stocks", "daily_prices", "market_index_daily", "market_breadth_daily", "sector_short_selling")])
    engine.dispose()
    conn = sqlite3.connect(path)
    conn.executemany("INSERT INTO topix (date, close, high) VALUES (?, ?, ?)",
                     [(d, 100.0 + i, 101.0 + i) for i, d in enumerate(D[:29])] + [(FUTURE, 9999.0, 9999.0)])
    conn.executemany("INSERT INTO index_bars (code, date, close) VALUES (?, ?, ?)",
                     [("6000", d, 200.0 + 3 * i) for i, d in enumerate(D[:29])] + [("6000", FUTURE, 9999.0), ("0000", ASK, 1.0)])
    breadth = []
    for i, d in enumerate(D[:29]):
        breadth += [(d, "プライム", 2, _prime_down(i), 0, 5, 1), (d, "スタンダード", 1, 1, 0, 0, 0), (d, "グロース", 1, 2, 0, 0, 0)]
    breadth.append((FUTURE, "プライム", 999, 1, 0, 0, 0))
    conn.executemany("INSERT INTO market_breadth_daily VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0)", breadth)
    index = [("sector33", s, d, r) for s, r in RET.items() for d in D[:29]]
    index += [("scale", k, d, r) for k, r in SCALE_RET.items() for d in D[:29]]
    index += [("market", k, d, r) for k, r in MARKET_RET.items() for d in D[:29]]
    index.append(("sector33", SECTORS[0], FUTURE, 0.5))
    conn.executemany("INSERT INTO market_index_daily VALUES (?, ?, ?, ?, 1)", index)
    stocks = [(c, f"電機{i}", "電気機器", "プライム", "011") for i, c in enumerate(ELEC)]
    stocks += [("99991", "電機優先株", "電気機器", "プライム", "011"), ("99980", "電機ETF", "電気機器", "プライム", "014"),
               ("88880", "通信A", "情報･通信業", "プライム", "011")]
    conn.executemany("INSERT INTO stocks (code, name, sector33, market, product_category) VALUES (?, ?, ?, ?, ?)", stocks)
    prices = [(c, D[27], 100.0, 1e9, 5000.0) for c, *_ in stocks]
    prices += [(c, ASK, 100.0 + i, 2e9, 6000.0) for i, c in enumerate(ELEC)]
    prices += [("99991", ASK, 150.0, 1e9, 1.0), ("99980", ASK, 160.0, 1e9, 1.0), ("88880", ASK, 101.0, 1e9, 1.0),
               (ELEC[0], FUTURE, 1.0, 1e9, 1.0)]
    conn.executemany("INSERT INTO daily_prices (code, date, close, adj_close, turnover, market_cap) VALUES (?, ?, ?, ?, ?, ?)",
                     [(c, d, px, px, t, cap) for c, d, px, t, cap in prices])
    shorts = [(d, f"{k:04}", s, 60.0, 30.0 + k, 10.0) for k, s in enumerate(SECTORS) for d in D[27:29] if s != "海運業"]
    shorts += [(ASK, "9999", "その他", 1.0, 1.0, 1.0), (FUTURE, "0000", SECTORS[0], 0.0, 9.0, 0.0)]
    conn.executemany("INSERT INTO sector_short_selling VALUES (?, ?, ?, ?, ?, ?)", shorts)
    conn.commit()
    conn.close()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")


def _call(args):
    text, err = m.call_tool("market_context", args)
    assert not err, text
    return text


def _table(text: str, title: str) -> list[dict[str, str]]:
    block = next(b for b in text.split("\n\n") if b.startswith(f"## {title}")).splitlines()[1:]
    head = block[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in block[1:]]


def _pct(daily: float, span: int) -> str:
    return f"{((1 + daily) ** span - 1) * 100:+.1f}"


def test_default_is_a_short_summary(db):
    text = _call({"date": ASK})
    lines = text.splitlines()
    assert len(lines) == 16
    assert lines[0].startswith(f"TOPIX {ASK} 終値 128.0 騰落% 1日 {(128 / 127 - 1) * 100:+.1f} / 5日 ")
    assert lines[0].endswith(f" 52週高値 129.0（{(128 / 129 - 1) * 100:+.1f}%）")
    assert lines[1] == f"TOPIX配当込 {ASK} 終値 284.0 騰落% 1日 +1.1 / 5日 +5.6 / 20日 +26.8 / 60日  / 240日 "
    assert lines[2] == (f"プライム {ASK} 値上がり 2 / 値下がり 2 / 変わらず 0 "
                        f"騰落レシオ 25日 {50 / 31 * 100:.1f} / 6日 100.0 新高値 5 / 新安値 1")
    rows = _table(text, "業種 上位5・下位5")
    assert [r["業種"] for r in rows] == SECTORS[:6:-1] + SECTORS[4::-1]
    assert rows[0] == {"業種": "海運業", "1日%": _pct(0.006, 1), "5日%": _pct(0.006, 5), "20日%": _pct(0.006, 20),
                       "空売り比率%": ""}
    assert rows[-1]["業種"] == "電気機器" and rows[-1]["空売り比率%"] == "40.0"
    assert "日足" not in text


def test_days_adds_topix_daily_rows(db):
    rows = _table(_call({"date": ASK, "days": 3}), "TOPIX 日足")
    assert [r["日付"] for r in rows] == D[26:29]
    assert rows[-1]["終値"] == "128.0"
    assert [r["配当込終値"] for r in rows] == ["278.0", "281.0", "284.0"]


def test_total_return_topix_that_lags_a_day_keeps_its_own_date(db, tmp_path):
    with sqlite3.connect(tmp_path / "stock.db") as conn:
        conn.execute("DELETE FROM index_bars WHERE date = ?", (ASK,))
    text = _call({"date": ASK, "days": 2})
    lines = text.splitlines()
    assert lines[0].startswith(f"TOPIX {ASK} 終値 128.0 ")
    assert lines[1].startswith(f"TOPIX配当込 {D[27]} 終値 281.0 騰落% 1日 +1.1 / ")
    assert [(r["日付"], r["配当込終値"]) for r in _table(text, "TOPIX 日足")] == [(D[27], "281.0"), (ASK, "")]


def test_without_total_return_topix_only_its_line_is_missing(db, tmp_path):
    with sqlite3.connect(tmp_path / "stock.db") as conn:
        conn.execute("DELETE FROM index_bars")
    lines = _call({"date": ASK}).splitlines()
    assert len(lines) == 15
    assert lines[0].startswith("TOPIX ") and lines[1].startswith("プライム ")


def test_sectors_section_lists_every_sector_and_replaces_the_summary(db):
    text = _call({"date": ASK, "sections": ["sectors"]})
    rows = _table(text, "33業種")
    assert [r["業種"] for r in rows] == SECTORS[::-1]
    assert rows[0]["20日%"] == _pct(0.006, 20)
    assert "空売り比率は" not in text and rows[-1]["空売り比率%"] == "40.0"
    assert rows[0]["60日%"] == "" and rows[0]["240日%"] == ""
    assert "上位5" not in text


def test_short_ratio_of_an_earlier_day_says_its_date(db, tmp_path):
    with sqlite3.connect(tmp_path / "stock.db") as conn:
        conn.execute("DELETE FROM sector_short_selling WHERE date >= ?", (ASK,))
        conn.execute("UPDATE sector_short_selling SET short_restricted_value = 0, short_unrestricted_value = 0 WHERE s33 = '0001'")
        conn.execute("UPDATE sector_short_selling SET sell_ex_short_value = 0, short_restricted_value = 0, "
                     "short_unrestricted_value = 0 WHERE s33 = '0002'")
    text = _call({"date": ASK, "sections": ["sectors"]})
    assert f"。空売り比率は {D[27]} の値）" in text
    ratios = {r["業種"]: r["空売り比率%"] for r in _table(text, "33業種")}
    assert (ratios["電気機器"], ratios["情報･通信業"], ratios["銀行業"], ratios["海運業"]) == ("40.0", "0.0", "", "")


def test_breadth_section_has_ratios_per_market(db):
    rows = _table(_call({"date": ASK, "sections": ["breadth"]}), "騰落数・騰落レシオ")
    assert [r["日付"] for r in rows] == D[19:29]
    assert rows[-1]["プライム騰落25"] == f"{50 / 31 * 100:.1f}"
    assert rows[-1]["プライム騰落6"] == "100.0"
    assert rows[-1]["スタンダード騰落25"] == "100.0"
    assert rows[-1]["グロース騰落6"] == "50.0"
    assert rows[-1]["プライム新高"] == "5" and rows[-1]["グロース新高"] == "0"
    assert [r["プライム騰落25"] for r in rows[:5]] == [""] * 5
    assert len(_table(_call({"date": ASK, "sections": ["breadth"], "days": 3}), "騰落数・騰落レシオ")) == 3


def test_scale_section_lists_scales_then_markets(db):
    rows = _table(_call({"date": ASK, "sections": ["scale"]}), "規模別・市場区分別")
    assert [r["区分"] for r in rows] == [*SCALE_RET, *MARKET_RET]
    assert rows[0]["5日%"] == _pct(0.004, 5)


def test_sector_lists_top_and_bottom_ten_without_preferred_or_etf(db):
    text = _call({"date": ASK, "sector": "電気機器"})
    rows = _table(text, "電気機器")
    assert [r["銘柄"] for r in rows] == [f"電機{i}" for i in range(24, 14, -1)] + [f"電機{i}" for i in range(9, -1, -1)]
    assert rows[0] == {"code": "1024", "銘柄": "電機24", "1日%": "+24.0", "終値": "124", "売買代金百万": "2,000", "時価総額億": "60"}
    assert "25 社中" in text
    assert "上位5" not in text


def test_sector_name_accepts_either_middle_dot(db):
    rows = _table(_call({"date": ASK, "sector": "情報・通信業"}), "情報･通信業")
    assert [r["銘柄"] for r in rows] == ["通信A"]


def test_nothing_after_date_leaks_in(db):
    text = _call({"date": ASK, "days": 30, "sections": list(m.market_tools.SECTIONS), "sector": "電気機器"})
    assert FUTURE not in text
    assert "9999" not in text and "999" not in text
    assert f"騰落% 1日 {(128 / 127 - 1) * 100:+.1f}" in text
    assert "電機0\t+0.0" in text


@pytest.mark.parametrize("args", [{"sections": ["nope"]}, {"sector": "宇宙業"}, {"days": 0}, {"ranking": "up_2d"},
                                  {"ranking": "up_1d", "ranking_limit": 0}])
def test_bad_arguments_are_errors(db, args):
    assert m.call_tool("market_context", {"date": ASK, **args})[1]


def _ranked(**more):
    return {"rank": 1, "code": "99840", "name": "通信B", "market": "プライム", "sector33": "情報･通信業", "close": 1234.5,
            "base_close": 1000.0, "base_date": D[27], "chg": 234.5, "chg_pct": 23.45, "volume": 1e6, "turnover": 1.234e10,
            "market_cap": 1_234_500.0, **more}


@pytest.fixture()
def ranking_api(monkeypatch):
    seen, answer = [], {"kind": "up_1d", "dates": [], "date": ASK, "latest_date": ASK, "base_date": D[27], "total": 57, "rows": [_ranked()]}

    def get_json(path, params, _timeout):
        seen.append((path, params))
        return answer

    monkeypatch.setattr(m, "_earnings_get", lambda: get_json)
    return seen, answer


def test_ranking_replaces_the_sector_summary(db, ranking_api):
    seen, _ = ranking_api
    text = _call({"date": ASK, "ranking": "up_1d", "ranking_limit": 5})
    assert seen == [("/api/ranking/price", {"kind": "up_1d", "date": ASK, "limit": 5})]
    assert "上位5" not in text and text.startswith("TOPIX")
    assert text.endswith(
        f"## ランキング up_1d（{ASK}、比べた日 {D[27]}、該当 57 社中 1 社）\n"
        "順位\tcode\t銘柄\t業種\t市場\t騰落%\t終値\t売買代金億\t時価総額億\n"
        "1\t9984\t通信B\t情報･通信業\tプライム\t+23.4\t1234.5\t123.4\t12,345")


def test_ranking_of_new_highs_shows_the_old_high(db, ranking_api):
    ranking_api[1]["rows"] = [_ranked(extremum=1300.0, prev_extremum=1250.5)]
    row = _table(_call({"date": ASK, "ranking": "high_52w"}), "ランキング high_52w")[0]
    assert (row["更新した値"], row["それまでの値"]) == ("1300", "1250.5")


def test_limit_ranking_shows_the_ai_research_with_its_sources(db, ranking_api):
    sources = [{"title": "業績予想の修正", "url": "/api/stock/pdf/20261215597198", "date": "2026-12-18"},
               {"title": "S高銘柄", "url": "https://example.test/a?b=1"}]
    ranking_api[1]["rows"] = [_ranked(reason_id=3, reason="増配を好感", reason_saved_at="2026-12-22", reason_sources=sources),
                              _ranked(rank=2, code="72030")]
    text = _call({"date": ASK, "ranking": "stop_high"})
    lines = text.split("## ランキング")[1].split("\n")
    assert "AI が開示と報道から書いた要約" in lines[1]
    assert lines[2].endswith("\tAI 調査の理由\t出典")
    assert lines[3].endswith("\t増配を好感\t業績予想の修正 https://kabukpi.com/api/stock/pdf/20261215597198"
                             " / S高銘柄 https://example.test/a?b=1")
    assert lines[4].endswith("\t未調査\t")


def test_other_rankings_have_no_research_columns(db, ranking_api):
    assert "AI 調査" not in _call({"date": ASK, "ranking": "up_1d"})


def test_empty_ranking_says_so(db, ranking_api):
    ranking_api[1].update(rows=[], total=0, base_date=None)
    assert _call({"date": ASK, "ranking": "stop_low"}).endswith(f"## ランキング stop_low（{ASK}、該当 0 社中 0 社）\n該当なし")


def test_without_ranking_the_api_is_not_called(db, ranking_api):
    _call({"date": ASK})
    assert ranking_api[0] == []
