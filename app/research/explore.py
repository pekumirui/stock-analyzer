from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from itertools import takewhile
from math import isfinite
from typing import Any, Literal

from app.research.baseline import B0
from app.research.events import HOLDS, MAX_HELD_SHARE, MIN_HELD
from app.research.expression import ITEMS, Unreadable, parse, reference
from app.research.referee import DesignReport, Proposal
from app.research.spec import EvaluationSpec

NEAR_T = 1.5
FORMULA_PREFIX = "式: "
SYSTEM = "あなたは日本株の銘柄選びの研究者。株価や決算の項目から銘柄の点数を作る式を、1 回に 1 つだけ考える。"
STYLES = {
    "value": "自己資本 ÷ 時価総額", "size": "時価総額", "sector33": "業種33", "volatility": "60 営業日の値動きの荒さ",
    "momentum": "252 営業日前から 21 営業日前までの値動き", "liquidity": "60 営業日の平均売買代金",
}
UNIVERSES = {
    "TOPIX500": "TOPIX500 の銘柄", "TOPIX1000": "TOPIX1000 の銘柄",
    "OUTSIDE500": "TOPIX500 に入っていない銘柄のうち、60 営業日の平均売買代金が 5,000 万円以上のもの",
    "OUTSIDE1000": "TOPIX1000 に入っていない銘柄のうち、60 営業日の平均売買代金が 5,000 万円以上のもの",
}
ADVICE: Mapping[str, str | None] = {
    "look_ahead": None, "fixed_positions": None, "look_ahead_every_day": None,
    "coverage": "値のある銘柄か、出来事の数が足りない。成績は計算していない。条件をゆるめるか、値の無い日を last で埋める",
    "similarity": "もう採点した案と、銘柄の並びが似すぎている。成績は計算していない。使う項目か見方を変える",
    "ic": "t が合格線に届かない",
    "same_sign": "主と 2 つ目の銘柄群のどちらかで、平均が正にならない",
    "increment": "いまの点数に足しても、売買の費用を引くと成績が増えない。並びの入れ替わりを遅くするか、既にある系統と違う動きにする",
}
TEXTS = ("name", "family", "reason", "source", "formula")
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": [*TEXTS, "direction", "hold"],
    "properties": {
        "name": {"type": "string", "description": "案の短い名前"},
        "family": {"type": "string", "description": "案の系統の名前"},
        "reason": {"type": "string", "description": "なぜ効くはずか。誰がなぜ見誤るのかを 2〜4 文で"},
        "source": {"type": "string", "description": "もとにした研究や考え方。無ければ「自分の推論」"},
        "direction": {"type": "integer", "enum": [1, -1], "description": "1 か -1"},
        "hold": {"type": ["integer", "null"], "enum": [*HOLDS, None], "description": "出来事型なら保有する営業日の数。順位型なら null"},
        "formula": {"type": "string", "description": "点数の式。1 つだけ"},
    },
}


@dataclass(frozen=True)
class Angle:
    key: str
    name: str
    hint: str
    needs: tuple[str, ...] = ()

    def ready(self, items: Collection[str]) -> bool:
        return all(any(item.startswith(prefix) for item in items) for prefix in self.needs)


ANGLES = (
    Angle("quarter", "四半期の業績の変化", "直近 3 か月の増益・増収の大きさ、加速、続き方。規模でそろえてから比べる。"),
    Angle("guidance", "会社予想の修正", "会社予想の修正の大きさ、回数、向きの続き方、修正からの日数。"),
    Angle("payout", "増配と株主還元", "予想配当の引き上げ、実績からの増え方、自社株買いによる株数の減少。"),
    Angle("issuance", "株数と発行", "増資や自社株買いによる株数の変化と、その時期や速さ。"),
    Angle("short", "機関の空売り残高", "報告された空売り残高の水準、増減、売買代金に対する重さ、買い戻しの始まり。", ("short_",)),
    Angle("margin", "信用買い残と個人の売買", "信用買い残と売り残の水準、増減、売買代金に対する重さ、投げ売りの後。", ("margin_",)),
    Angle("turnover", "売買代金と流動性", "売買代金の増減、値動きに対する売買の少なさ、注目の集まり方と離れ方。"),
    Angle("overshoot", "値動きの行き過ぎ", "短い期間の上げすぎ・下げすぎの戻り。業績の材料がある動きと無い動きの違い。"),
    Angle("drift", "決算後の反応の遅れ", f"決算や予想の修正が出た日を出来事として、株価が材料を織り込みきるまでの遅れ。出来事型（hold は {HOLDS[0]} か {HOLDS[1]}）で書く。"),
    Angle("avoid", "悪材料の回避", f"このあと下がりやすい出来事を見つけて避ける。出来事型（hold は {HOLDS[0]} か {HOLDS[1]}）で、direction を -1 にして書く。"),
    Angle("sector", "業種の中での相対", "同じ業種の銘柄と比べた業績や値動きのずれ。sector_rank を使う。"),
    Angle("combine", "材料の組み合わせ", "2 つか 3 つの違う種類の材料が、同じ銘柄でそろったとき、または食い違ったとき。"),
    Angle("trend", "値動きの直線らしさ", "注意に限りのある投資家は、まっすぐ進む値動きほどトレンドと見て、先へ延ばして売買する。"
          "過去 1 年ほど（直近 1 か月を除く）の上げ下げが、株価を時間に当てはめた直線に近い銘柄ほど、その向きが続く。"),
    Angle("gradual", "小刻みな値動きの続き", "投資家は、小さく続けて届く情報には反応が足りず、一度に届く大きな情報にはすぐ反応する。"
          "過去 1 年ほど（直近 1 か月を除く）の上げ下げが、同じ向きの小さな日の積み重ねでできた銘柄ほど、その向きが続く。"),
    Angle("assets", "総資産の伸ばしすぎ", "資産を急に増やした会社は、投資家が過去の成長を先へ延ばして見て割高になりやすく、投資の見返りも後で下がりやすい。"
          "1 年の総資産の伸びで比べる。"),
    Angle("accruals", "現金の裏付けの無い利益", "投資家は利益の額だけを見て、現金の入っていない利益が続きにくいことを見落とす。"
          "本決算の純利益と営業キャッシュフローの差を、会社の大きさでそろえて比べる。"),
    Angle("high", "52 週高値からの近さ", "投資家は 52 週高値を物差しにし、高値に近い株には良い材料が出ても買い上がるのをためらうので、織り込みが遅れる。"),
    Angle("lottery", "宝くじのような値上がりへの好み", "個人は、まれな大当たりを好んで、最近 1 日で大きく上がった株を高く買いすぎる。"
          "空売りしにくい銘柄ほど、割高が残る。値動きの荒さそのものは型として除かれるので、上への極端な動きだけを見る。"),
)


def available_angles(items: Collection[str] = tuple(ITEMS)) -> tuple[Angle, ...]:
    return tuple(a for a in ANGLES if a.ready(items))


@dataclass(frozen=True)
class Idea:
    name: str
    family: str
    reason: str
    source: str
    direction: Literal[1, -1]
    hold: Literal[20, 60] | None
    formula: str


@dataclass(frozen=True)
class Unread:
    said: str
    problem: str


@dataclass(frozen=True)
class Measured:
    mean: float | None
    t: float | None
    days: int
    by_year: tuple[float | None, ...]


@dataclass(frozen=True)
class Verdict:
    trial: int | None
    passed: bool
    failures: tuple[tuple[str, str], ...]
    line: float | None
    nearest_trial: int | None
    similarity: float | None
    primary: Measured | None
    others: tuple[Measured, ...]


Entry = Idea | Unread | Verdict


@dataclass(frozen=True)
class Scored:
    idea: Idea
    verdict: Verdict


@dataclass(frozen=True)
class Limits:
    revisions: int = 2
    retries: int = 2


class Outcome(Enum):
    PASSED = "design を通った"
    FAR = "惜しくないので止めた"
    USED_UP = "直す回数を使い切った"
    UNREADABLE = "読める式が出なかった"
    CAPPED = "試行の上限で止めた"


@dataclass(frozen=True)
class Ask:
    history: tuple[Scored, ...]
    unread: tuple[Unread, ...]


@dataclass(frozen=True)
class Judge:
    idea: Idea


@dataclass(frozen=True)
class Done:
    outcome: Outcome


Step = Ask | Judge | Done


def read_answer(answer: Mapping[str, Any]) -> Idea | Unread:
    said = str(answer.get("formula", ""))
    try:
        if missing := sorted({*TEXTS, "direction", "hold"} - set(answer)):
            raise Unreadable(f"答えに無い項目がある: {', '.join(missing)}")
        texts = {k: " ".join(str(answer[k]).split()) for k in TEXTS}
        idea = Idea(**{**texts, "formula": str(parse(said))}, direction=answer["direction"], hold=answer["hold"])
        _proposal(idea, idea.name, None, None)
    except ValueError as error:
        return Unread(said, str(error))
    return idea


def _proposal(idea: Idea, name: str, parent: str | None, universe: str | None) -> Proposal:
    score = parse(idea.formula)
    return Proposal(name, idea.family, idea.reason, f"{FORMULA_PREFIX}{idea.formula}\n出典: {idea.source}", idea.direction,
                    score.for_universe(universe) if universe else score, parent, idea.hold)


def proposals_of(angle: Angle, ideas: Sequence[Idea], spec: EvaluationSpec) -> list[Proposal]:
    names = [f"{angle.key}-{n} {idea.name}" for n, idea in enumerate(ideas, 1)]
    return [_proposal(idea, name, parent, spec.primary_universe) for idea, name, parent in zip(ideas, names, [None, *names])]


def _seen(value: float | None) -> float | None:
    return value if value is not None and isfinite(value) else None


def _by_year(daily: Mapping[str, float], spec: EvaluationSpec) -> tuple[float | None, ...]:
    stage, found = spec.stage("design"), {}
    for day, value in daily.items():
        if isfinite(value):
            found.setdefault(int(day[:4]), []).append(value)
    return tuple(sum(found[y]) / len(found[y]) if y in found else None for y in range(stage.first.year, stage.last.year + 1))


def verdict_of(report: DesignReport, spec: EvaluationSpec) -> Verdict:
    measured = {name: Measured(_seen(s.mean), _seen(s.t), s.days, _by_year((report.daily_ic or {}).get(name, {}), spec))
                for name, s in (report.strengths or {}).items()}
    return Verdict(report.trial, report.passed, report.failures, _seen(report.line), report.nearest_trial, _seen(report.similarity),
                   measured.pop(spec.primary_universe, None), tuple(measured.values()))


def verdict_from(saved: Mapping[str, Any]) -> Verdict:
    def measured(found: Mapping[str, Any]) -> Measured:
        return Measured(**{**found, "by_year": tuple(found["by_year"])})

    return Verdict(**{**saved, "failures": tuple((gate, why) for gate, why in saved["failures"]),
                      "primary": saved["primary"] and measured(saved["primary"]), "others": tuple(map(measured, saved["others"]))})


def near(verdict: Verdict) -> bool:
    if verdict.passed or any(ADVICE[gate] is None for gate, _ in verdict.failures):
        return False
    return verdict.trial is None or bool(verdict.primary and (verdict.primary.t or 0) >= NEAR_T)


def next_step(log: Sequence[Entry], limits: Limits, room: int) -> Step:
    ideas = [e for e in log if isinstance(e, Idea)]
    verdicts = [e for e in log if isinstance(e, Verdict)]
    if len(ideas) > len(verdicts):
        return Judge(ideas[-1]) if room > 0 else Done(Outcome.CAPPED)
    if verdicts and verdicts[-1].passed:
        return Done(Outcome.PASSED)
    if verdicts and not near(verdicts[-1]):
        return Done(Outcome.FAR)
    if len(verdicts) > limits.revisions:
        return Done(Outcome.USED_UP)
    unread = [*takewhile(lambda e: isinstance(e, Unread), reversed(log))][::-1]
    if len(unread) > limits.retries:
        return Done(Outcome.UNREADABLE)
    return Ask(tuple(map(Scored, ideas, verdicts)), tuple(unread)) if room > 0 else Done(Outcome.CAPPED)


def _judging(spec: EvaluationSpec) -> Iterator[str]:
    gates, (cheap, *_, dear) = spec.gates, sorted(tier.half_spread_bps / 100 for tier in spec.cost_tiers)
    primary, other = UNIVERSES[spec.primary_universe], "、".join(UNIVERSES[u.name] for u in spec.universes if u.name != spec.primary_universe)
    yield from (
        "# 目的", "",
        "配当込みTOPIX に、売買の費用を引いたあとで勝てる銘柄選びの点数を見つける。", "",
        "# 案の判定", "",
        f"- 主の銘柄群は、{primary}。2 つ目の銘柄群は、{other}",
        (f"- 点数は、その日の夜までに読めた値で計算する。翌営業日の始値で買い、{spec.horizon_sessions} 営業日持つ。"
         "先の日を見る書き方は、式には無い"),
        (f"- 次の型で説明できる分は、点数からも成績からも除いてから測る: {'、'.join(STYLES[n] for n in gates.neutralizers)}。"
         "これらを言い換えただけの案は、除くと何も残らない"),
        (f"- {gates.ic_step_sessions} 営業日ごとに 1 回測り、平均 ÷ 標準誤差を t とする。主の銘柄群の t が合格線を超え、"
         "2 つ目の銘柄群でも平均が正なら次へ進む"),
        f"- 合格線は {gates.min_t:.0f} 以上で、試した案の数が増えるほど上がる。筋の通った案を 1 つだけ出す",
        f"- もう採点した案と、型を除いた後の順位の相関の絶対値が {gates.max_similarity} 以上の案は、測らずに断る。向きを逆にしただけの案も同じ",
        (f"- 費用は片道で、よく売買される銘柄の {cheap:.2f}% から、売買の少ない銘柄の {dear:.2f}% まで。注文が大きいと、これに値段を動かす分が乗る。"
         "並びがゆっくり変わる点数ほど有利で、数日で入れ替わる点数は費用で負ける"),
        "- 成績の年は伏せてある。特定の時期を思い浮かべて合わせた案は、別の期間では効かない", "",
        "# 2 つの型", "",
        ("- 順位型（hold は null）: 毎日、ほとんどの銘柄に点数を付ける。型を除いた点数の順位と、その後の成績の順位の相関（IC）で測る。"
         "値のある銘柄が半分に満たないと断られる"),
        (f"- 出来事型（hold は {' か '.join(map(str, HOLDS))}）: 一部の銘柄だけに、たまに起きる出来事に使う。式に値のある日を出来事の日とし、"
         "値の大きさは使わない。0 も出来事になるので、where(cond, 1, 0) ではなく event(cond) で書き、出来事でない日は値なしにする。"
         "出来事の翌営業日の始値から hold 営業日持ち、似た型の銘柄と比べた超過リターンで測る。"
         f"持っている銘柄が 1 日平均 {MIN_HELD} に届かないか、全体の {MAX_HELD_SHARE:.0%} を超えると測れない"),
        "- 一部の銘柄にしか無い材料を 1 と 0 の順位型にしない。残りの銘柄が、型の癖で並んでしまう",
        "- direction は、点数の高い銘柄（出来事型なら、起きた銘柄）が上がるなら 1、下がるなら -1", "",
        "# もうある系統", "",
        "次の系統はもうある。同じものや、組み替えただけのものは出さない。", "",
        *(f"- {f.name}（direction {f.direction}）: {f.formula}" for f in B0), "",
    )


def _number(value: float | None, form: str) -> str:
    return "計算できない" if value is None else format(value, form)


def _measured(label: str, m: Measured) -> str:
    years = "、".join(f"{n} 年目 {_number(v, '+.4f')}" for n, v in enumerate(m.by_year, 1))
    return f"- {label}: 平均 {_number(m.mean, '+.4f')}、t {_number(m.t, '.2f')}（{m.days} 回）。年ごとの平均: {years}"


def _feedback(nth: int, scored: Scored, earlier: Collection[int | None]) -> Iterator[str]:
    idea, verdict = scored.idea, scored.verdict
    yield from (f"## 案 {nth}: {idea.name}", "", f"- 式: {idea.formula}", f"- direction: {idea.direction}、hold: {idea.hold or 'null'}",
                f"- 理由: {idea.reason}")
    for gate, why in verdict.failures:
        yield f"- 落ちた理由: {ADVICE[gate]}{f'（{why}）' if gate == 'coverage' else ''}"
        if gate == "similarity":
            own = "あなたの前の案" if verdict.nearest_trial in earlier else "ほかの案"
            yield f"- 似ている相手は{own}で、順位の相関は {_number(verdict.similarity, '.2f')}"
    if verdict.primary:
        yield f"- 測ったもの: {f'{idea.hold} 営業日の保有の超過リターン' if idea.hold else 'IC'}。合格線は t {_number(verdict.line, '.2f')}"
        yield _measured("主の銘柄群", verdict.primary)
        yield from (_measured("2 つ目の銘柄群", m) for m in verdict.others)
    yield ""


def prompt_for(spec: EvaluationSpec, angle: Angle, ask: Ask) -> str:
    lines = [*_judging(spec), reference(), "", "# あなたの担当", "", f"{angle.name}。{angle.hint}", ""]
    if ask.history:
        earlier = [s.verdict.trial for s in ask.history if s.verdict.trial is not None]
        lines += ["# あなたの前の案と結果", "", *(line for n, s in enumerate(ask.history, 1) for line in _feedback(n, s, earlier))]
        lines += [("直した案を 1 つ出す。定数を少し変えただけの案は、前の案と似すぎて断られる。"
                   "結果に合わせて数字を選ばず、理由のほうを見直す。")]
    else:
        lines += ["この担当の中で、いちばん筋の通った案を 1 つ出す。"]
    for unread in ask.unread:
        lines += ["", "直前に出した次の答えは読めなかった。考えは変えずに、読める形に直す。", "",
                  f"- 式: {' '.join(unread.said.split())}", f"- 読めない理由: {unread.problem}"]
    return "\n".join(lines) + "\n"
