from __future__ import annotations

from math import e, nan, sqrt

import numpy as np
import pytest

from app.research import baseline, expression, lookahead
from app.research.expression import (ITEMS, MAX_DAYS, MAX_DEPTH, MAX_LENGTH, MAX_OPERATORS, MAX_RANKINGS, OPERATORS, Operator, Unreadable,
                                     parse, reference)
from app.research.panel import KNOWN, Known

UNIVERSE = "OUTSIDE500"
DAYS, CODES = 330, 24
LATE_DAY, LATE = 120, slice(18, 21)


def _known(**items) -> Known:
    return Known({name: np.array(values, dtype=np.float32) for name, values in items.items()})


def _one_stock(formula: str, **items: list[float]) -> list[float]:
    return parse(formula)(_known(**{name: [[v] for v in values] for name, values in items.items()}))[:, 0].tolist()


def _one_day(formula: str, member: list[float], **items: list[float]) -> list[float]:
    known = _known(**{f"in_{UNIVERSE}": [member], **{name: [values] for name, values in items.items()}})
    return parse(formula).for_universe(UNIVERSE)(known)[0].tolist()


A, B = [1, 2, nan, 4], [2, 2, 2, 2]


@pytest.mark.parametrize(("formula", "expected"), [
    ("equity + shares", [3, 4, nan, 6]),
    ("equity - shares", [-1, 0, nan, 2]),
    ("equity * shares", [2, 4, nan, 8]),
    ("equity / shares", [0.5, 1, nan, 2]),
    ("shares / (equity - 1)", [nan, 2, nan, 2 / 3]),
    ("-equity", [-1, -2, nan, -4]),
    ("where(equity < shares, 1, 0)", [1, 0, 0, 0]),
    ("where(equity <= shares, 1, 0)", [1, 1, 0, 0]),
    ("where(equity > shares, 1, 0)", [0, 0, 0, 1]),
    ("where(equity >= shares, 1, 0)", [0, 1, 0, 1]),
    ("where(equity == shares, 1, 0)", [0, 1, 0, 0]),
    ("where(equity != shares, 1, 0)", [1, 0, 0, 1]),
    ("where(equity > 1 and equity < 4, 1, 0)", [0, 1, 0, 0]),
    ("where((equity > 1) & (equity < 4), 1, 0)", [0, 1, 0, 0]),
    ("where(equity < 2 or equity > 2, 1, 0)", [1, 0, 0, 1]),
    ("where((equity < 2) | (equity > 2), 1, 0)", [1, 0, 0, 1]),
    ("where(not equity > 1, 1, 0)", [1, 0, 1, 0]),
    ("where(~(equity > 1), 1, 0)", [1, 0, 1, 0]),
    ("where(has(equity) and not equity > 1, 1, 0)", [1, 0, 0, 0]),
    ("where(has(equity), equity, shares)", [1, 2, 2, 4]),
    (f"log(equity * {e!r})", [1, 1 + np.log(2), nan, 1 + np.log(4)]),
    ("log(equity - 2)", [nan, nan, nan, np.log(2)]),
    ("abs(equity - 2)", [1, 0, nan, 2]),
    ("sign(equity - 2)", [-1, 0, nan, 1]),
    ("clip(equity - 2, -0.5, 1)", [-0.5, 0, nan, 1]),
    ("event(equity > 1) * shares", [nan, 2, nan, 2]),
    ("ago(equity, 1)", [nan, 1, 2, nan]),
    ("ago(equity, 200)", [nan, nan, nan, nan]),
    ("change(equity, 1)", [nan, 1, nan, nan]),
    ("change(equity - 2, 3)", [nan, nan, nan, nan]),
    ("mean(equity, 2)", [1, 1.5, 2, 4]),
    ("mean(equity, 3)", [nan, 1.5, 1.5, 3]),
    ("sum(equity, 2)", [1, 3, 2, 4]),
    ("std(equity, 4)", [nan, sqrt(0.5), sqrt(0.5), sqrt(7 / 3)]),
    ("min(equity, 3)", [nan, 1, 1, 2]),
    ("max(equity, 3)", [nan, 2, 2, 4]),
    ("last(equity)", [1, 2, 2, 4]),
    ("days_since(equity == 2)", [nan, 0, 1, 2]),
    ("where(any_past(equity == 2, 2), 1, 0)", [0, 1, 1, 0]),
    ("where(starts(equity > 1), 1, 0)", [0, 1, 0, 1]),
    ("where(starts(last(equity) > 1), 1, 0)", [0, 1, 0, 0]),
    ("where(starts(shares > 1), 1, 0)", [1, 0, 0, 0]),
])
def test_operator_on_one_stock(formula: str, expected: list[float]) -> None:
    assert _one_stock(formula, equity=A, shares=B) == pytest.approx(expected, nan_ok=True)


def test_rank_is_set_by_the_members_of_the_day() -> None:
    member = [1, 1, 1, 1, 0, nan]
    assert _one_day("rank(equity)", member, equity=[3, 1, 3, 9, 2, -99]) == pytest.approx([0, -0.375, 0, 0.375, -0.25, -0.5])
    assert _one_day("rank(equity)", member, equity=[3, 1, 3, 9, 1e9, 1e9])[:4] == pytest.approx([0, -0.375, 0, 0.375])
    assert _one_day("rank(equity)", member, equity=[3, nan, 3, 9, 2, 2])[:4] == pytest.approx([-1 / 6, nan, -1 / 6, 1 / 3], nan_ok=True)
    assert np.isnan(_one_day("rank(equity)", [0, 0], equity=[1, 2])).all()


def test_sector_rank_is_set_by_the_members_of_the_same_sector() -> None:
    found = _one_day("sector_rank(equity)", [1, 1, 0, 1, 1, 0, 1], equity=[1, 5, 3, 70, 70, 2, 4], sector33=[1, 1, 1, 9, 9, 33, nan])
    assert found == pytest.approx([-0.25, 0.25, 0, 0, 0, nan, nan], nan_ok=True)


def test_rank_needs_a_universe_that_exists() -> None:
    known = _known(equity=[[1, 2]], in_TOPIX500=[[1, 1]])
    with pytest.raises(ValueError, match="for_universe"):
        parse("rank(equity)")(known)
    with pytest.raises(ValueError, match="TOPIX100"):
        parse("rank(equity)").for_universe("TOPIX100")
    assert parse("rank(equity)").for_universe("TOPIX500")(known).tolist() == [[-0.25, 0.25]]


@pytest.mark.parametrize(("written", "canonical"), [
    (" equity/ ( shares*2.0 ) ", "equity / (shares * 2)"),
    ("equity-(shares-1)-1e0", "equity - (shares - 1) - 1"),
    ("(equity+shares)*0.50", "(equity + shares) * 0.5"),
    ("-(equity*shares)*-3", "-(equity * shares) * -3"),
    ("--equity", "--equity"),
    ("equity * (1/4)", "equity * 0.25"),
    ("where((equity>1)&((shares>2)|~(shares>3)),1,0)", "where(equity > 1 and (shares > 2 or not shares > 3), 1, 0)"),
    ("where(not (equity>1 and shares>2 and shares<3), 1, 0)", "where(not (equity > 1 and shares > 2 and shares < 3), 1, 0)"),
    ("mean(\n  index_close,\n  20.0)", "mean(index_close, 20)"),
    ("equity * 1e20 + 1e-9", "equity * 1e+20 + 1e-09"),
])
def test_text_is_canonical_and_reads_back_as_the_same_formula(written: str, canonical: str) -> None:
    found = parse(written)
    assert str(found) == canonical
    assert parse(canonical) == found and str(parse(canonical)) == canonical


def test_items_are_the_ones_the_formula_reads() -> None:
    assert parse("sector_rank(equity / last(market_cap)) + equity").items == ("equity", "market_cap", "sector33")


@pytest.mark.parametrize(("text", "named", "fix"), [
    ("", "", "1 つの式だけ"),
    ("x = equity", "x = equity", "1 つの式だけ"),
    ("equity\nshares", "equity", "1 つの式だけ"),
    ("(" * 2000, "((((", "1 つの式だけ"),
    ("equity.T", "equity.T", "項目の名前"),
    ("__import__('os').getcwd()", "__import__('os').getcwd()", "項目の名前"),
    ("equity[-1]", "equity[-1]", "項目の名前"),
    ("(lambda: equity)()", "(lambda: equity)()", "項目の名前"),
    ("equity + 'a'", "'a'", "項目の名前"),
    ("equity if shares > 1 else 0", "equity if shares > 1 else 0", "項目の名前"),
    ("[equity for _ in (1,)]", "[equity for _ in (1,)]", "項目の名前"),
    ("equity + True", "True", "項目の名前"),
    ("rank(*equity)", "*equity", "項目の名前"),
    ("equity ** 2", "equity ** 2", "+ - * /"),
    ("equity % 2", "equity % 2", "+ - * /"),
    ("+equity", "+equity", "+ - * /"),
    ("where(equity in shares, 1, 0)", "equity in shares", "+ - * /"),
    ("where(1 < equity < 2, 1, 0)", "1 < equity < 2", "2 つずつ"),
    ("where(equity > 1 & shares > 2, 1, 0)", "equity > 1 & shares > 2", "括弧で囲む"),
    ("eval(equity)", "eval", "sector_rank(x)"),
    ("mean(x=equity, n=3)", "mean(x=equity, n=3)", "mean(x, n)"),
    ("mean(equity)", "mean(equity)", "mean(x, n)"),
    ("mean + equity", "mean", "mean(x, n)"),
    ("profits / equity", "profits", "forecast_profit"),
    ("return_open", "return_open", "forecast_profit"),
    ("in_TOPIX500 * equity", "in_TOPIX500", "rank"),
    ("forecast_year_end", "forecast_year_end", "日付"),
    ("ago(equity, -1)", "-1", f"1〜{MAX_DAYS}"),
    ("ago(equity, 0)", "「0」", f"1〜{MAX_DAYS}"),
    ("ago(equity, 253)", "253", f"1〜{MAX_DAYS}"),
    ("ago(equity, 1.5)", "1.5", f"1〜{MAX_DAYS}"),
    ("ago(equity, shares)", "「shares」", f"1〜{MAX_DAYS}"),
    ("mean(3, 5)", "「3」", "項目の入った"),
    ("mean(equity > 1, 5)", "equity > 1", "where(cond, 1, 0)"),
    ("event(equity)", "「equity」", "比べる式"),
    ("clip(equity, shares, 1)", "「shares」", "ただの数"),
    ("where(1 < 2, equity, 0)", "1 < 2", "項目を入れる"),
    ("equity > shares", "equity > shares", "event(cond)"),
    ("1 + 2", "1 + 2", "forecast_profit"),
    ("equity * (1 / 0)", "1 / 0", "0 で割らず"),
    ("equity * 1e999", "1e999", "大きすぎない"),
    ("equity * 1" + "0" * 400, "1000", "大きすぎない"),
])
def test_refusal_names_the_part_and_the_fix(text: str, named: str, fix: str) -> None:
    with pytest.raises(Unreadable) as refused:
        parse(text)
    assert named in str(refused.value) and fix in str(refused.value)


@pytest.mark.parametrize("raw", ["open", "high", "low", "close", "volume"])
def test_days_are_not_compared_on_items_that_jump_at_splits(raw: str) -> None:
    for text in (f"mean({raw}, 20)", f"change(rank({raw} * equity), 5)", f"event(starts({raw} > 100))"):
        with pytest.raises(Unreadable, match=f"{raw} の代わりに index_{raw} を使う"):
            parse(text)
        parse(text.replace(raw, f"index_{raw}"))
    parse(f"rank({raw} / equity)")


@pytest.mark.parametrize(("allowed", "refused", "what"), [
    ("-" * (MAX_DEPTH - 1) + "equity", "-" * MAX_DEPTH + "equity", "入れ子"),
    (*("equity +" + " " * spaces + "1" for spaces in (MAX_LENGTH - 9, MAX_LENGTH - 8)), "文字"),
    ("+".join(["rank(equity)"] * MAX_RANKINGS), "+".join(["rank(equity)"] * (MAX_RANKINGS + 1)), "rank"),
    (*("-" * more + "+".join(["---equity"] * 10) for more in (MAX_OPERATORS - 39, MAX_OPERATORS - 38)), "記号と演算"),
])
def test_size_is_limited(allowed: str, refused: str, what: str) -> None:
    parse(allowed)
    with pytest.raises(Unreadable, match=what):
        parse(refused)


def _noisy() -> Known:
    rng, shape = np.random.default_rng(5), (DAYS, CODES)
    known = {name: rng.normal(1, 1, shape) for name in ("equity", "turnover", "forecast_dividend", "forecast_profit")}
    known |= {name: 1000 * np.cumprod(1 + rng.normal(0, 0.01, shape), axis=0) for name in ("market_cap", "index_close")}
    known |= {"shares": np.cumprod(1 + rng.normal(0, 1e-3, shape), axis=0), "forecast_operating_profit": np.ones(shape),
              **{name: np.where(rng.random(shape) < 0.02, rng.normal(0, 100, shape), 0) for name in ("revision_profit", "revision_operating_profit")}}
    for name in ("equity", "turnover", "market_cap", "index_close"):
        known[name][rng.random(shape) < 0.05] = nan
    known["forecast_operating_profit"][:, :4] = nan
    known["revision_operating_profit"][200, 5] = nan
    member = np.ones(shape)
    member[:LATE_DAY, LATE], member[:, 21:] = 0, 0
    everyone = np.ones(shape)
    everyone[:LATE_DAY, LATE] = 0
    return Known({name: values.astype(np.float32) for name, values in {
        **known, "sector33": np.tile(np.arange(CODES) % 3 + 1, (DAYS, 1)), f"in_{UNIVERSE}": member, "in_TOPIX1000": everyone}.items()})


NOISY = _noisy()
SAMPLES = {"x": "turnover", "a": "equity", "b": "turnover", "cond": "equity > turnover", "n": "7", "lower": "-1", "upper": "1"}


def _sample(operator: Operator) -> str:
    text = operator.written([SAMPLES[name] for name in operator.takes])
    return f"where({text}, equity, -equity)" if operator.gives == "condition" else text


def _pass_the_gates(score: lookahead.Score) -> None:
    rows, rng = range(30, DAYS, 37), np.random.default_rng(1)
    values = lookahead.scores_without_future(score, NOISY, rows, rng)
    assert np.isfinite(values[rows]).any()
    lookahead.refuse_fixed_positions(score, NOISY, values, rows, rng)
    lookahead.refuse_future_on_any_day(score, NOISY, values, rows)


@pytest.mark.parametrize("name", OPERATORS)
def test_no_operator_sees_the_future(name: str) -> None:
    _pass_the_gates(parse(_sample(OPERATORS[name])).for_universe(UNIVERSE))


def test_an_operator_that_sees_the_future_would_be_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    ahead = Operator("ahead", ("x",), "翌日の値", lambda x: np.roll(x, -1, axis=0), "past")
    monkeypatch.setattr(expression, "FUNCTIONS", {**expression.FUNCTIONS, "ahead": ahead})
    with pytest.raises(lookahead.Unusable):
        _pass_the_gates(parse(_sample(ahead)))


@pytest.mark.parametrize("name", [name for name, o in OPERATORS.items() if "n" in o.takes])
@pytest.mark.parametrize("sessions", [1, 2, 7, 60, 245, 252])
def test_a_window_depends_on_nothing_before_it(name: str, sessions: int) -> None:
    score = parse(_sample(OPERATORS[name]).replace("7", str(sessions)))
    before = {k: np.vstack([np.full((3, CODES), 1e30, np.float32), v]) for k, v in NOISY.items()}
    first = sessions if name in ("ago", "change") else sessions - 1
    np.testing.assert_array_equal(score(Known(before))[3 + first:], score(NOISY)[first:])


@pytest.mark.parametrize("sessions", [2, 3, 60, 245])
def test_an_unchanged_value_has_exactly_no_spread_and_no_distance_from_its_mean(sessions: int) -> None:
    known = _known(equity=np.full((300, 2), 1234567.8))
    for text in (f"std(equity, {sessions})", f"equity - mean(equity, {sessions})"):
        assert (parse(text)(known)[sessions:] == 0).all()


def test_windows_match_a_plain_loop() -> None:
    x = NOISY["turnover"].astype(float)
    for name, plain in {"sum": np.nansum, "mean": np.nanmean, "min": np.nanmin, "max": np.nanmax,
                        "std": lambda days, axis: np.nanstd(days, axis=axis, ddof=1)}.items():
        found = parse(f"{name}(turnover, 45)")(NOISY)
        np.testing.assert_allclose(found[44:], [plain(x[d - 44:d + 1], axis=0) for d in range(44, DAYS)], rtol=1e-9)


VALUE = """rank((rank(equity / last(market_cap)) + rank(forecast_profit / last(market_cap))
                 + rank(forecast_dividend / last(index_close))) / 3)"""
REVISION = """rank(where(has(forecast_operating_profit),
                         sum(revision_operating_profit, 60) * event(not any_past(not has(revision_operating_profit), 60)),
                         sum(revision_profit, 60) * event(not any_past(not has(revision_profit), 60))) / last(market_cap))"""


@pytest.mark.parametrize(("family", "formula", "first"), [
    (baseline.SHARES, "rank(-change(shares, 245))", 0), (baseline.VALUE, VALUE, 20), (baseline.REVISION, REVISION, 59),
], ids=["shares", "value", "revision"])
def test_the_baseline_can_be_written_as_formulas(family: baseline.Family, formula: str, first: int) -> None:
    known = Known({**NOISY, "equity": np.abs(np.nan_to_num(NOISY["equity"]))})
    expected = baseline.score(known, (family,), UNIVERSE)
    assert np.isfinite(expected[first:]).any()
    np.testing.assert_allclose(parse(formula).for_universe(UNIVERSE)(known)[first:], expected[first:], atol=1e-12)


def test_reference_lists_every_operator_and_every_item_that_can_be_written() -> None:
    lines = reference().splitlines()
    for operator in OPERATORS.values():
        assert sum(line.startswith(f"- {operator.signature}: ") for line in lines) == 1
    for item in KNOWN:
        assert sum(line.startswith(f"- {item.name}: ") for line in lines) == (item.name in ITEMS)
    assert {i.name for i in KNOWN} - set(ITEMS) == {i.name for i in KNOWN if i.name.startswith("in_")} | {"forecast_year_end"}
