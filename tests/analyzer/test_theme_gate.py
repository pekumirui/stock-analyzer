from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from itertools import product
from pathlib import Path

import pytest
from sqlalchemy import insert

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analyzer" / "theme_gate"))

import events
import gate
import outcomes
import report
import verdict

from app.db import SessionLocal, engine
from app.models import DailyPrice, EdinetTenderOffer, IndexBar, ShortPosition, Statement, Stock, StockClassInterval, TdnetDisclosure, Topix
from app.paper_trade.calendar import is_session
from app.paper_trade.market import Market

CODE = "91230"
M = 1_000_000
R = date(2026, 8, 7)
WINDOW = events.Window(date(2026, 8, 1), date(2026, 8, 31))
SESSIONS = [d for d in (date(2025, 1, 6) + timedelta(days=i) for i in range(720)) if is_session(d) and d <= date(2026, 12, 25)]


def _price(day: date, close: float, turnover: float = 200 * M, **cols) -> dict:
    base = {"code": CODE, "date": day, "open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 1000.0,
            "turnover": turnover, "adj_factor": 1.0, "upper_limit": 0, "market_cap": 50_000.0}
    return base | cols


def _statement(no: str, day: str, clock: str, period: str, fye: str, document: str, **cols) -> dict:
    return {"disclosure_no": no, "code": CODE, "disclosed_date": date.fromisoformat(day), "disclosed_time": clock,
            "type_of_period": period, "type_of_document": document, "fiscal_year_end": date.fromisoformat(fye),
            "raw_json": "{}", "is_revision": document == "EarnForecastRevision", **cols}


def _quarter(no: str, day: str, year: int, op: float, forecast: float | None) -> dict:
    return _statement(no, day, "15:30:00", "1Q", f"{year + 1}-03-31", "1QFinancialStatements_Consolidated_JP",
                      period_start=date(year, 4, 1), period_end=date(year, 6, 30), fiscal_year_start=date(year, 4, 1),
                      net_sales=op * 10, operating_profit=op, fy_operating_profit=forecast, fy_profit=forecast, fy_eps=100.0)


@pytest.fixture
def seeded():
    with engine.begin() as conn:
        for t in (DailyPrice, Topix, IndexBar, Statement, Stock, StockClassInterval, ShortPosition, TdnetDisclosure, EdinetTenderOffer):
            conn.execute(t.__table__.delete())
        conn.execute(insert(Stock), [{"code": CODE, "name": "試験電機"}])
        conn.execute(insert(StockClassInterval), [{"code": CODE, "valid_from": date.min, "valid_to": date.max, "sector33": "電気機器",
                                                   "market": "プライム", "product_category": "011", "margin_type": "貸借"}])
        conn.execute(insert(Topix), [{"date": d, "open": 1000.0, "high": 1000.0, "low": 1000.0, "close": 1000.0} for d in SESSIONS])
        conn.execute(insert(IndexBar), [{"code": "6000", "date": d, "close": 2000.0} for d in SESSIONS])
        conn.execute(insert(DailyPrice), [_price(d, 100.0 + (d >= R) * 15, 600 * M if d == R else 200 * M) for d in SESSIONS])
        conn.execute(insert(Statement), [_quarter("20250806000001", "2025-08-06", 2025, 400 * M, 2000 * M),
                                         _quarter("20260806000001", "2026-08-06", 2026, 900 * M, 2400 * M)])
    with SessionLocal() as db:
        yield db


def _add(db, model, *rows: dict) -> None:
    db.execute(insert(model), list(rows))
    db.commit()


def _set_price(db, day: date, **cols) -> None:
    db.execute(DailyPrice.__table__.update().where(DailyPrice.code == CODE, DailyPrice.date == day).values(**cols))
    db.commit()


def _found(db) -> list[events.Event]:
    return list(events.find_events(db, WINDOW))


def test_quarter_ahead_makes_one_event_with_facts_of_the_day(seeded) -> None:
    (e,) = _found(seeded)
    assert (e.code, e.d0, e.r, e.as_of) == (CODE, "2026-08-06", "2026-08-07", "2026-08-07T19:00")
    assert [h.rule for h in e.hits] == ["quarter_ahead"]
    assert e.hits[0].values["progress_pct"] == 37.5
    assert (e.reaction, e.turnover_ratio, e.run_up_1y) == (pytest.approx(0.15), pytest.approx(3.0), pytest.approx(1.0))
    assert e.forward_per == pytest.approx(1.15)


def test_raised_forecast_shares_the_event_of_the_same_reaction_day(seeded) -> None:
    _add(seeded, Statement, _statement("20260806000002", "2026-08-06", "16:00:00", "FY", "2027-03-31", "EarnForecastRevision",
                                       fy_operating_profit=3000 * M))
    (e,) = _found(seeded)
    assert {h.rule for h in e.hits} == {"quarter_ahead", "forecast_raised"}
    assert [d.no for d in e.disclosures] == ["20260806000001", "20260806000002"]
    assert next(h for h in e.hits if h.rule == "forecast_raised").values["raise_pct"] == 25.0


@pytest.mark.parametrize("change", [
    {"operating_profit": 500 * M}, {"operating_profit": 900 * M, "fy_operating_profit": 3000 * M}])
def test_weak_numbers_make_no_event(seeded, change) -> None:
    seeded.execute(Statement.__table__.update().where(Statement.disclosure_no == "20260806000001").values(**change))
    seeded.commit()
    assert _found(seeded) == []


def test_second_quarter_is_measured_alone(seeded) -> None:
    seeded.execute(Statement.__table__.update().where(Statement.disclosure_no == "20260806000001").values(
        disclosed_date=date(2026, 5, 11), operating_profit=1300 * M))
    half = {"type_of_period": "2Q", "type_of_document": "2QFinancialStatements_Consolidated_JP"}
    _add(seeded, Statement, _quarter("20251106000001", "2025-11-06", 2025, 900 * M, 2000 * M) | half | {"period_end": date(2025, 9, 30)},
         _quarter("20260806000002", "2026-08-06", 2026, 2200 * M, 3000 * M) | half | {"period_end": date(2026, 9, 30)})
    (e,) = _found(seeded)
    hit = next(h for h in e.hits if h.rule == "quarter_ahead")
    assert (hit.values["quarter_operating_profit"], hit.values["year_ago_operating_profit"]) == (900 * M, 500 * M)


def test_nothing_after_as_of_changes_the_event(seeded) -> None:
    before = _found(seeded)
    seeded.execute(DailyPrice.__table__.update().where(DailyPrice.date > R).values(
        open=1.0, high=1.0, low=1.0, close=1.0, turnover=1.0, adj_factor=0.5, market_cap=1.0))
    seeded.execute(Topix.__table__.update().where(Topix.date > R).values(open=1.0, close=1.0))
    _add(seeded, Statement, _statement("20260807000009", "2026-08-07", "19:01:00", "FY", "2027-03-31", "EarnForecastRevision",
                                       fy_operating_profit=1 * M, fy_eps=1.0),
         _statement("20260806000009", "2026-08-10", "15:30:00", "1Q", "2027-03-31", "1QFinancialStatements_Consolidated_JP",
                    period_start=date(2026, 4, 1), period_end=date(2026, 6, 30), operating_profit=1 * M, fy_operating_profit=1 * M))
    _add(seeded, ShortPosition, {"disc_date": date(2026, 8, 10), "seq": 1, "code": CODE, "calc_date": date(2026, 8, 6), "seller": "甲", "ratio": 0.2})
    _add(seeded, TdnetDisclosure, {"disclosure_no": "20260810000001", "code": CODE, "disclosed_at": datetime(2026, 8, 10, 15), "origin": "tdnet_list",
                                   "title": "乙による当社株式に対する公開買付けに関する意見表明のお知らせ"})
    after = [e for e in _found(seeded) if e.r == str(R)]
    assert after == before


def test_heavy_short_reports_and_tender_offers_are_left_out(seeded) -> None:
    _add(seeded, ShortPosition, {"disc_date": date(2026, 8, 5), "seq": 1, "code": CODE, "calc_date": date(2026, 8, 3), "seller": "甲", "ratio": 0.03})
    assert _found(seeded) == []
    seeded.execute(ShortPosition.__table__.delete())
    _add(seeded, TdnetDisclosure, {"disclosure_no": "20260805000001", "code": CODE, "disclosed_at": datetime(2026, 8, 5, 15), "origin": "tdnet_list",
                                   "title": "乙による当社株式に対する公開買付けに関する意見表明のお知らせ"})
    assert _found(seeded) == []
    _add(seeded, TdnetDisclosure, {"disclosure_no": "20260806000003", "code": CODE, "disclosed_at": datetime(2026, 8, 6, 15), "origin": "tdnet_list",
                                   "title": "乙による当社株式に対する公開買付けの結果に関するお知らせ"})
    assert len(_found(seeded)) == 1


@pytest.mark.parametrize("stuck", [
    {"open": 115.0, "high": 115.0, "low": 115.0, "close": 115.0, "upper_limit": 1},
    {"open": None, "high": None, "low": None, "close": None, "turnover": None}])
def test_locked_or_untraded_day_moves_the_reaction_day(seeded, stuck) -> None:
    _set_price(seeded, R, **stuck)
    _set_price(seeded, date(2026, 8, 10), turnover=800 * M)
    (e,) = _found(seeded)
    assert (e.d0, e.r) == ("2026-08-06", "2026-08-10")


def test_limit_up_that_traded_below_the_limit_is_not_locked(seeded) -> None:
    _set_price(seeded, R, open=115.0, high=115.0, low=110.0, close=115.0, upper_limit=1)
    assert [e.r for e in _found(seeded)] == [str(R)]


def test_later_split_does_not_move_past_levels(seeded) -> None:
    _set_price(seeded, date(2026, 7, 1), adj_factor=0.5)
    seeded.execute(DailyPrice.__table__.update().where(DailyPrice.date < date(2026, 7, 1)).values(open=200.0, high=202.0, low=198.0, close=200.0))
    seeded.commit()
    (e,) = _found(seeded)
    assert e.run_up_1y == pytest.approx(1.0)
    assert e.close_vs_ma75 == pytest.approx(115 / ((74 * 100 + 115) / 75) - 1)


GOOD = {"theme_kind": "data_center", "checks": dict.fromkeys(verdict.CHECKS, "yes"), "transient": dict.fromkeys(verdict.TRANSIENT, "no"),
        "quotes": dict.fromkeys(verdict.CHECKS, 1), "run_up_1y": 1.2, "per_position": 0.5}


def test_grade_over_every_combination() -> None:
    seen: Counter = Counter()
    for checks, quotes, flag, kind, run_up, per in product(
            product(verdict.ANSWERS, repeat=3), product((0, 1), repeat=3), (None, *product(verdict.TRANSIENT, ("yes", "unclear"))),
            ("data_center", verdict.NO_THEME), (None, 1.99, 2.0), (None, 0.89, 0.9)):
        case = verdict.Case(kind, dict(zip(verdict.CHECKS, checks)), GOOD["transient"] | (dict([flag]) if flag else {}),
                            dict(zip(verdict.CHECKS, quotes)), run_up, per)
        rejected = (flag is not None and flag[1] == "yes") or "no" in checks[:2] or run_up == 2.0
        clean = checks == ("yes",) * 3 and quotes == (1,) * 3 and kind != verdict.NO_THEME and per == 0.89
        got = verdict.grade(case)
        assert got.grade == ("C" if rejected else "A" if clean else "B"), case
        assert bool(got.reasons) == (got.grade != "A")
        seen[got.grade] += 1
    assert set(seen) == {"A", "B", "C"}


def test_grade_names_the_rules_that_decided() -> None:
    assert verdict.grade(verdict.Case(**GOOD)) == verdict.Grade("A", ())
    assert verdict.grade(verdict.Case(**GOOD | {"per_position": None})).reasons == ("PER の位置が分からない",)
    late = verdict.grade(verdict.Case(**GOOD | {"run_up_1y": 3.0, "transient": GOOD["transient"] | {"fx_only": "yes"}}))
    assert late.grade == "C" and len(late.reasons) == 2


TEXT = "データセンター向けの電源装置の受注が\n前年同期の２倍に増加し、増益の主因となりました。"


@pytest.mark.parametrize(("doc_id", "quote", "ok"), [
    ("D1", "データセンター向けの電源装置の受注が前年同期の2倍に増加し", True),
    ("D2", "データセンター向けの電源装置の受注が前年同期の2倍に増加し", False),
    ("D9", "データセンター向けの電源装置の受注が前年同期の2倍に増加し", False),
    ("D1", "データセンター向けの電源装置の受注が前年同期の3倍に増加し", False),
    ("D1", "増益の主因となりました", False)])
def test_quote_needs_the_same_words_in_the_same_document(doc_id, quote, ok) -> None:
    assert verdict.verified({"doc_id": doc_id, "quote": quote}, {"D1": [TEXT], "D2": ["別の書類の文章。" * 5]}) is ok


def _finding(answer: str, *quotes: dict) -> dict:
    return {"answer": answer, "reason": "理由", "quotes": list(quotes)}


def _stream(*, tools=(gate.ANSWER_TOOL, "mcp__pit__corpus_read"), called="mcp__pit__corpus_read", doc_id="D1", served="claude-sonnet-5-5") -> str:
    quote = {"doc_id": doc_id, "quote": "データセンター向けの電源装置の受注が前年同期の2倍に増加し"}
    answer = {"theme": {"name": "電源", "kind": "data_center"}, **{c: _finding("yes", quote) for c in verdict.CHECKS},
              "transient": {t: _finding("no") for t in verdict.TRANSIENT}}
    result = json.dumps({"doc_id": "D1", "section": "results", "text": TEXT}, ensure_ascii=False, indent=2)
    return "\n".join(json.dumps(e, ensure_ascii=False) for e in (
        {"type": "system", "subtype": "init", "tools": list(tools)},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": called, "input": {"doc_id": "D1"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": result}]}]}},
        {"type": "result", "subtype": "success", "is_error": False, "structured_output": answer, "total_cost_usd": 0.2, "num_turns": 3,
         "modelUsage": {served: {}}, "usage": {"input_tokens": 10}}))


FACTS = {"run_up_1y": 1.1, "per_position": 0.4}


def _outcome(raw: str) -> dict:
    return gate.outcome_of(FACTS, gate.read_log(raw), None, "claude-sonnet-5-5")


def test_run_is_graded_from_quotes_found_in_what_the_tools_returned() -> None:
    assert _outcome(_stream())["grade"] == "A"
    other = _outcome(_stream(doc_id="D2"))
    assert other["grade"] == "B" and other["quotes"]["core_demand"] == 0


@pytest.mark.parametrize("kwargs", [
    {"tools": (gate.ANSWER_TOOL, "mcp__pit__corpus_read", "WebSearch")}, {"called": "Bash"}, {"served": "claude-opus-5-6"}])
def test_run_with_another_tool_or_model_is_a_failure(kwargs) -> None:
    got = _outcome(_stream(**kwargs))
    assert got["problem"] and got["grade"] is None


def test_search_hits_belong_to_the_document_they_came_from() -> None:
    hits = json.dumps({"count": 1, "hits": [{"doc_id": "S1", "snippet": TEXT}]})
    decks = "該当 1 ページ\n# document_id\tcode\tpubdate\ttitle\npage\tpage_kind\theading\tsnippet\n# hp1\t91230\t2026-08-06\t資料\n4\ttext\t概要\t" + "電源装置"
    toc = "document_id\ttitle\nhp2\t資料\n\npage\theading\texcerpt\n9\t概要\t" + TEXT.replace("\n", " ")
    calls = [gate.ToolCall("mcp__pit__corpus_search", {}, hits), gate.ToolCall("mcp__pit__briefing_search", {}, decks),
             gate.ToolCall("mcp__pit__briefing_toc", {"document_id": "hp2"}, toc), gate.ToolCall("mcp__pit__briefing_toc", {"code": CODE}, toc)]
    got = gate.sources(calls)
    assert got["S1"] == [TEXT] and got["hp1"] == ["電源装置"]
    assert verdict.verified({"doc_id": "hp2", "quote": TEXT}, got) and CODE not in got


QUESTION = gate.Question("規則です", "質問です", "claude-sonnet-5-5", "2026-08-07T19:00", CODE)
TODAY = date(2026, 12, 29)


def _requests() -> list[dict]:
    first = {"system": [{"type": "text", "text": gate.CLI_PREAMBLE[0] + " x"}, {"type": "text", "text": "規則です"}],
             "messages": [{"role": "user", "content": "質問です"}], "tools": [{"name": gate.ANSWER_TOOL}, {"name": "mcp__pit__corpus_read"}]}
    reply = [{"role": "assistant", "content": [{"type": "tool_use", "id": gate.PROBE_ID, "name": gate.PROBE_TOOL, "input": {}}]},
             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": gate.PROBE_ID, "content": [{"type": "text", "text": "書類の一覧 2026-08-06"}]}]}]
    return [first, {**first, "messages": first["messages"] + reply}]


def test_isolation_check_accepts_only_what_we_sent() -> None:
    assert gate.leaks(_requests(), QUESTION, [TODAY]) == []


def _date_line(sent: list[dict]) -> None:
    sent[1]["messages"][-1]["content"].append({"type": "text", "text": "Today's date is 2026-12-29."})


def _date_in_result(sent: list[dict]) -> None:
    sent[1]["messages"][-1]["content"][0]["content"][0]["text"] += "2026年12月29日"


def _reminder_line(sent: list[dict]) -> None:
    sent[0]["system"].append({"type": "text", "text": "作業フォルダは /tmp です"})


def _stray_tool(sent: list[dict]) -> None:
    sent[1]["tools"] = [*sent[1]["tools"], {"name": "Read"}]


def _no_pit(sent: list[dict]) -> None:
    sent[0]["tools"] = [{"name": gate.ANSWER_TOOL}]


def _no_second(sent: list[dict]) -> None:
    del sent[1]


@pytest.mark.parametrize("spoil", [_date_line, _date_in_result, _reminder_line, _stray_tool, _no_pit, _no_second, list.clear])
def test_isolation_check_fails_closed(spoil) -> None:
    sent = _requests()
    spoil(sent)
    assert gate.leaks(sent, QUESTION, [TODAY])


def test_events_known_to_the_model_are_refused() -> None:
    event = {"code": CODE, "r": "2026-07-01", "disclosures": [{"no": "1", "at": "2026-06-30T15:30:00"}]}
    assert gate.refusal(event, "claude-sonnet-5-5", pilot=False)
    assert gate.refusal(event, "claude-sonnet-5-5", pilot=True)
    assert gate.refusal(event | {"r": "2026-06-30"}, "claude-sonnet-5-5", pilot=True) is None
    fresh = event | {"disclosures": [{"no": "1", "at": "2026-07-01T09:00:00"}]}
    assert gate.refusal(fresh, "claude-sonnet-5-5", pilot=False) is None
    assert gate.refusal(fresh, "claude-opus-5-6", pilot=False)


def test_question_carries_the_facts_and_no_advice_words(seeded) -> None:
    from dataclasses import asdict

    (e,) = _found(seeded)
    q = gate.question_for(json.loads(json.dumps(asdict(e))), "claude-sonnet-5-5")
    assert "2026-08-07 19:00" in q.system and "$" not in q.system + q.prompt
    assert "20260806000001" in q.prompt and "900 百万円（前年同期 400 百万円）" in q.prompt
    assert not [w for w in ("買い", "有望", "銘柄を選ぶ") if w in q.system + q.prompt]


def test_later_dates_are_listed_with_context() -> None:
    text = "受付 2026-08-07 公表 2026年9月1日 予定 2027/03/31 令和8年10月2日 20261101"
    assert [d for d, _ in gate.later_dates(text, date(2026, 8, 7), TODAY)] == [date(2026, 9, 1), date(2026, 11, 1), date(2026, 10, 2)]


def _outcome_of(db, r: date = R) -> outcomes.Outcome:
    bench = outcomes.load_benchmark(db)
    bars = outcomes.load_bars(db, CODE, r, bench.sessions[-1])
    dividends = outcomes.load_dividends(db, Market(engine, Path("intraday")), CODE, r, bench.sessions)
    return outcomes.outcome(CODE, r, False, bars, bench, dividends)


def test_outcome_counts_split_and_confirmed_dividend(seeded) -> None:
    entry = date(2026, 8, 10)
    _set_price(seeded, entry, open=100.0)
    split = date(2026, 9, 1)
    seeded.execute(DailyPrice.__table__.update().where(DailyPrice.date >= split).values(close=60.0))
    seeded.execute(Topix.__table__.update().where(Topix.date == entry).values(open=990.0, close=1000.0))
    seeded.execute(IndexBar.__table__.update().where(IndexBar.date >= date(2026, 9, 1)).values(close=2200.0))
    _set_price(seeded, split, adj_factor=0.5)
    _add(seeded, Statement, _statement("20251105000001", "2025-11-05", "15:30:00", "2Q", "2026-03-31", "2QFinancialStatements_Consolidated_JP",
                                       period_end=date(2025, 9, 30)))
    waiting = _outcome_of(seeded).exits["60"]
    assert waiting.unconfirmed_dividends == ["2026-09-30"]
    assert waiting.stock == pytest.approx(0.2)
    _add(seeded, Statement, _statement("20261105000001", "2026-11-05", "15:30:00", "2Q", "2027-03-31", "2QFinancialStatements_Consolidated_JP",
                                       period_end=date(2026, 9, 30), ) | {"raw_json": json.dumps({"Div2Q": "3"})})
    got = _outcome_of(seeded)
    at = SESSIONS.index(entry)
    assert (got.entry_day, got.entry_delay, got.entry_open) == (str(entry), 0, 100.0)
    assert (got.exits["20"].day, got.exits["60"].day) == (str(SESSIONS[at + 19]), str(SESSIONS[at + 59]))
    assert got.exits["20"].stock == pytest.approx(0.2)
    assert got.exits["60"].stock == pytest.approx(0.26)
    assert got.exits["60"].topix == pytest.approx(1000 / 990 * 1.1 - 1)
    assert got.exits["60"].excess == pytest.approx(got.exits["60"].stock - got.exits["60"].topix)
    assert got.exits["60"].unconfirmed_dividends == []


def test_entry_waits_for_an_unlocked_open_and_short_horizon_is_null(seeded) -> None:
    _set_price(seeded, date(2026, 8, 10), open=130.0, high=130.0, low=130.0, close=130.0, upper_limit=1)
    got = _outcome_of(seeded)
    assert (got.entry_day, got.entry_delay) == ("2026-08-12", 1)
    late = _outcome_of(seeded, date(2026, 11, 20))
    assert late.exits["20"] is not None and late.exits["60"] is None and late.exits["last"].day == str(SESSIONS[-1])


def test_printed_outcomes_and_events_join_in_the_report(seeded, tmp_path, capsys) -> None:
    events.print_events(WINDOW)
    (tmp_path / "events.jsonl").write_text(capsys.readouterr().out, encoding="utf-8")
    outcomes.print_outcomes(WINDOW)
    (tmp_path / "outcomes.jsonl").write_text(capsys.readouterr().out, encoding="utf-8")
    record = {"code": CODE, "r": str(R), "repeat": 1, "problem": None, "grade": "A"}
    (tmp_path / "x.json").write_text(json.dumps(record), encoding="utf-8")
    rows, records = report.load(tmp_path / "events.jsonl", tmp_path, tmp_path / "outcomes.jsonl", 1)
    assert [(r.code, r.r, r.grade) for r in rows] == [(CODE, R, "A")] and len(records) == 1
    assert rows[0].excess["20"] == pytest.approx(0.0)


def _rows(grade: str, codes: int, excess: float) -> list[report.Row]:
    return [report.Row(f"{grade}{i}", R, False, grade, {"20": excess + i / 100, "60": None, "last": None}) for i in range(codes)]


def test_report_shows_groups_and_hides_thin_intervals() -> None:
    rows = _rows("A", 6, 0.10) + _rows("C", 4, -0.10)
    text = report.table(rows, "20")
    assert "| A | 6 | 6 | +12.5% | +12.5% | 100% |" in text
    assert "| C | 4 | 4 | -8.5% | -8.5% | 0% | 出さない（5 社未満） |" in text
    assert "| A − C | +21.0% | 出さない（5 社未満） |" in text
    low, high = report.bootstrap([(r.code, r.excess["20"]) for r in rows if r.grade == "A"])
    assert 0.10 <= low < 0.125 < high <= 0.15


def test_report_counts_failed_runs() -> None:
    base = {"repeat": 1, "cost_usd": 0.5}
    records = [base | {"key": "a", "problem": None}, base | {"key": "b", "problem": "途中で止まった"}]
    text = report.summary([*_rows("A", 1, 0.1), report.Row("X", R, False, None, {})], records, 1)
    assert "失敗した実行 1 回" in text and "b: 途中で止まった" in text and "判定なし 1 件" in text and "$1.00" in text
