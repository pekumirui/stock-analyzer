from __future__ import annotations

import ast
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import reduce
from math import isfinite, nan
from typing import Any, Literal

import numpy as np

from app.research.lookahead import DATES
from app.research.panel import BASE_SHARE, KNOWN, Known
from app.research.portfolio import centred_ranks, filled
from app.research.spec import UNIVERSE_NAMES

MAX_LENGTH = 4000
MAX_DEPTH = 20
MAX_OPERATORS = 40
MAX_RANKINGS = 8
MAX_DAYS = 252
MIN_SEEN = 0.5
CODES_AT_ONCE = 64

MEMBERSHIPS = frozenset(f"in_{name}" for name in UNIVERSE_NAMES)
ITEMS = {i.name: i for i in KNOWN if i.name not in MEMBERSHIPS and i.name not in DATES}
JOINED_OVER_SPLITS = {name: f"index_{name}" for name in ITEMS if f"index_{name}" in ITEMS}

Reach = Literal["same_day", "past", "members"]
Result = Literal["number", "condition"]
REACHES: Mapping[Reach, str] = {
    "same_day": "その日の値だけを使う", "past": "その日と、それより前の日を使う",
    "members": "その日に銘柄群に入っている銘柄の中で比べる",
}


class Unreadable(ValueError):
    pass


@dataclass(frozen=True)
class Number:
    value: float


@dataclass(frozen=True)
class Name:
    name: str


@dataclass(frozen=True)
class Call:
    operator: Operator
    args: tuple[Node, ...]


Node = Number | Name | Call


@dataclass(frozen=True, eq=False)
class Operator:
    name: str
    takes: tuple[str, ...]
    meaning: str
    run: Callable[..., np.ndarray]
    reach: Reach = "same_day"
    gives: Result = "number"
    reads: tuple[str, ...] = ()
    form: str = ""
    binds: int = 0

    def written(self, args: Sequence[str]) -> str:
        return self.form.format(*args) if self.form else f"{self.name}({', '.join(args)})"

    @property
    def signature(self) -> str:
        return self.written(self.takes)


@dataclass(frozen=True)
class Parameter:
    meaning: str
    fits: Callable[[Node], bool]


def _is_condition(node: Node) -> bool:
    return isinstance(node, Call) and node.operator.gives == "condition"


def _is_days(node: Node) -> bool:
    return isinstance(node, Number) and node.value.is_integer() and 1 <= node.value <= MAX_DAYS


SERIES = Parameter("項目の入った数の式。条件は where(cond, 1, 0) で数にする",
                   lambda node: not isinstance(node, Number) and not _is_condition(node))
SERIES_OR_NUMBER = Parameter("数の式か、ただの数。条件は where(cond, 1, 0) で数にする", lambda node: not _is_condition(node))
CONSTANT = Parameter("ただの数", lambda node: isinstance(node, Number))
PARAMETERS: Mapping[str, Parameter] = {
    "x": SERIES, "a": SERIES_OR_NUMBER, "b": SERIES_OR_NUMBER,
    "cond": Parameter("条件。比べる式か、条件を返す演算", _is_condition),
    "n": Parameter(f"営業日の数。1〜{MAX_DAYS} の整数", _is_days),
    "lower": CONSTANT, "upper": CONSTANT,
}


def _ago(days: np.ndarray, sessions: int, empty: float) -> np.ndarray:
    out = np.full_like(days, empty)
    out[..., sessions:, :] = days[..., :-sessions, :]
    return out


def _over_window(days: np.ndarray, sessions: int, join: Callable[[np.ndarray, np.ndarray], np.ndarray],
                 empty: float = 0) -> np.ndarray:
    out, taken, block, size = None, 0, days, 1
    while True:
        if sessions & size:
            out = block if out is None else join(out, _ago(block, taken, empty))
            taken += size
        if taken == sessions:
            return out
        block = join(block, _ago(block, size, empty))
        size *= 2


def _if_seen(values: np.ndarray, x: np.ndarray, n: float) -> np.ndarray:
    seen = _over_window(np.isfinite(x).astype(float), int(n), np.add)
    return np.where(seen >= MIN_SEEN * n, values, nan)


def _sum(x: np.ndarray, n: float) -> np.ndarray:
    return _if_seen(_over_window(np.nan_to_num(x), int(n), np.add), x, n)


def _min(x: np.ndarray, n: float) -> np.ndarray:
    return _if_seen(_over_window(x, int(n), np.fmin, nan), x, n)


def _max(x: np.ndarray, n: float) -> np.ndarray:
    return _if_seen(_over_window(x, int(n), np.fmax, nan), x, n)


def _pooled(recent: np.ndarray, older: np.ndarray) -> np.ndarray:
    (days, mean, spread), (older_days, older_mean, older_spread) = recent, older
    total, gap = days + older_days, older_mean - mean
    share = older_days / np.maximum(total, 1)
    return np.stack([total, mean + gap * share, spread + older_spread + gap * gap * days * share])


def _moments(x: np.ndarray, n: float) -> np.ndarray:
    return _over_window(np.stack([np.isfinite(x).astype(float), np.nan_to_num(x), np.zeros_like(x)]), int(n), _pooled)


def _mean(x: np.ndarray, n: float) -> np.ndarray:
    return _if_seen(_moments(x, n)[1], x, n)


def _std(x: np.ndarray, n: float) -> np.ndarray:
    days, _, spread = _moments(x, n)
    return _if_seen(np.sqrt(spread / (days - 1)), x, n)


def _change(x: np.ndarray, n: float) -> np.ndarray:
    before = _ago(x, int(n), nan)
    return np.where(before > 0, x / before - 1, nan)


def _days_since(cond: np.ndarray) -> np.ndarray:
    today = np.arange(float(len(cond)))[:, None]
    return today - filled(np.where(cond, today, nan))


def _rank(x: np.ndarray, member: np.ndarray) -> np.ndarray:
    return np.stack([centred_ranks(*day) for day in zip(x, member)])


def _ranks_within(group: np.ndarray, values: np.ndarray, among: np.ndarray) -> np.ndarray:
    out, known = np.full(len(values), nan), np.isfinite(values) & np.isfinite(group)
    place = np.unique(values[known], return_inverse=True)[1]
    width = len(place) + 1
    first = group[known].astype(np.int64) * width
    placed = np.sort((first + place)[among[known]])
    start, stop, below, upto = (np.searchsorted(placed, key, side) for key, side in (
        (first, "left"), (first + width, "left"), (first + place, "left"), (first + place, "right")))
    out[known] = ((below + upto) / 2 - start) / (stop - start) - 0.5
    return out


def _sector_rank(x: np.ndarray, member: np.ndarray, sector: np.ndarray) -> np.ndarray:
    return np.stack([_ranks_within(*day) for day in zip(sector, x, member)])


def _infix(symbol: str, binds: int, meaning: str, run: Callable[..., np.ndarray],
           takes: tuple[str, str] = ("a", "b"), gives: Result = "number") -> Operator:
    return Operator(symbol, takes, meaning, run, gives=gives, form=f"{{}} {symbol} {{}}", binds=binds)


def _comparison(symbol: str, meaning: str, run: Callable[..., np.ndarray]) -> Operator:
    return _infix(symbol, 4, meaning, run, gives="condition")


OPERATORS: Mapping[str, Operator] = {o.name: o for o in (
    _infix("+", 5, "足す", np.add),
    _infix("-", 5, "引く", np.subtract),
    _infix("*", 6, "掛ける", np.multiply),
    _infix("/", 6, "割る。0 で割ると値なし", np.divide),
    Operator("neg", ("a",), "符号を変える", np.negative, form="-{}", binds=7),
    _comparison("<", "a が b より小さい", np.less),
    _comparison("<=", "a が b 以下", np.less_equal),
    _comparison(">", "a が b より大きい", np.greater),
    _comparison(">=", "a が b 以上", np.greater_equal),
    _comparison("==", "a と b が等しい", np.equal),
    _comparison("!=", "a と b の両方に値があり、等しくない", lambda a, b: (a < b) | (a > b)),
    _infix("and", 2, "両方が成り立つ。& でもよい", np.logical_and, ("cond", "cond"), "condition"),
    _infix("or", 1, "どちらかが成り立つ。| でもよい", np.logical_or, ("cond", "cond"), "condition"),
    Operator("not", ("cond",), "cond が成り立たない。~ でもよい", np.logical_not, gives="condition", form="not {}", binds=3),
    Operator("has", ("x",), "x に値がある", np.isfinite, gives="condition"),
    Operator("log", ("x",), "自然対数。0 以下は値なし", np.log),
    Operator("abs", ("x",), "絶対値", np.abs),
    Operator("sign", ("x",), "正なら 1、負なら -1、0 なら 0", np.sign),
    Operator("clip", ("x", "lower", "upper"), "lower より小さい値を lower に、upper より大きい値を upper にする", np.clip),
    Operator("where", ("cond", "a", "b"), "cond が成り立てば a、成り立たなければ b", np.where),
    Operator("event", ("cond",), "cond が成り立つ日は 1、ほかの日は値なし。掛けると、その日だけの点数になる",
             lambda cond: np.where(cond, 1.0, nan)),
    Operator("ago", ("x", "n"), "n 営業日前の値", lambda x, n: _ago(x, int(n), nan), "past"),
    Operator("change", ("x", "n"), "x / ago(x, n) - 1。前の値が 0 以下なら値なし。差がほしいときは x - ago(x, n)", _change, "past"),
    Operator("mean", ("x", "n"), "今日までの n 営業日の平均", _mean, "past"),
    Operator("sum", ("x", "n"), "今日までの n 営業日の合計", _sum, "past"),
    Operator("std", ("x", "n"), "今日までの n 営業日の標準偏差。値のある日数 - 1 で割る", _std, "past"),
    Operator("min", ("x", "n"), "今日までの n 営業日の最小。2 つの値の小さいほうは where(a < b, a, b)", _min, "past"),
    Operator("max", ("x", "n"), "今日までの n 営業日の最大。2 つの値の大きいほうは where(a > b, a, b)", _max, "past"),
    Operator("last", ("x",), "最後にあった値。値の無い日を、その前の値で埋める", filled, "past"),
    Operator("days_since", ("cond",), "cond が最後に成り立った日からの営業日の数。今日なら 0、一度も無ければ値なし", _days_since, "past"),
    Operator("any_past", ("cond", "n"), "今日までの n 営業日に、cond の成り立った日がある",
             lambda cond, n: _over_window(cond, int(n), np.logical_or), "past", "condition"),
    Operator("starts", ("cond",), "前の営業日は成り立たず、今日 cond が成り立った。値の無い日が挟まると、次の日もまた始まりになる。先に last で埋める",
             lambda cond: cond & ~_ago(cond, 1, False), "past", "condition"),
    Operator("rank", ("x",), "銘柄群の中の順位。小さい端が -0.5、真ん中が 0、大きい端が 0.5", _rank, "members"),
    Operator("sector_rank", ("x",), "銘柄群の、同じ業種33 の中の順位。値の範囲は rank と同じ", _sector_rank, "members",
             reads=("sector33",)),
)}

SYMBOLS: Mapping[type[ast.AST], str] = {
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.USub: "neg",
    ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!=",
    ast.And: "and", ast.BitAnd: "and", ast.Or: "or", ast.BitOr: "or", ast.Not: "not", ast.Invert: "not",
}
WRITABLE = "+ - * / < <= > >= == != and or not"
FUNCTIONS = {name: o for name, o in OPERATORS.items() if not o.form}


def _nodes(node: Node) -> Iterator[Node]:
    yield node
    if isinstance(node, Call):
        for arg in node.args:
            yield from _nodes(arg)


def _names(node: Node) -> set[str]:
    return {n.name for n in _nodes(node) if isinstance(n, Name)}


def _text(node: Node) -> str:
    if isinstance(node, Name):
        return node.name
    if isinstance(node, Number):
        return repr(int(node.value) if node.value.is_integer() and abs(node.value) < 1e15 else node.value)
    binds, texts = node.operator.binds, []
    for i, arg in enumerate(node.args):
        inner = arg.operator.binds if isinstance(arg, Call) else 0
        texts.append(f"({_text(arg)})" if inner and inner < binds + (i > 0) else _text(arg))
    return node.operator.written(texts)


def _shortened(text: str) -> str:
    return text if len(text) <= 80 else f"{text[:80]}…"


def _number(value: float, shown: str) -> Number:
    if not isfinite(value):
        raise Unreadable(f"「{shown}」は数にならない。0 で割らず、大きすぎない数を書く")
    return Number(value + 0.0)


def _item(name: str) -> Name:
    if name in MEMBERSHIPS:
        raise Unreadable(f"「{name}」は式に書けない。銘柄群は採点する側が決める。その中で比べるには rank か sector_rank を使う")
    if name in DATES:
        raise Unreadable(f"「{name}」は式に書けない。日付の値で、時期を当てられるため")
    if name in OPERATORS:
        raise Unreadable(f"「{name}」は演算。{OPERATORS[name].signature} の形で書く")
    if name not in ITEMS:
        raise Unreadable(f"「{name}」という項目は無い。使える項目: {', '.join(ITEMS)}")
    return Name(name)


def _call(operator: Operator, args: Sequence[Node], shown: str) -> Node:
    if len(args) != len(operator.takes):
        raise Unreadable(f"「{shown}」の引数は {len(args)} 個ある。{operator.signature} の形で書く")
    for name, arg in zip(operator.takes, args):
        if not PARAMETERS[name].fits(arg):
            raise Unreadable(f"「{shown}」の {name} に「{_shortened(_text(arg))}」は渡せない。"
                             f"{operator.signature} の {name} は、{PARAMETERS[name].meaning}")
    jumping = sorted({name for arg in args for name in _names(arg)} & set(JOINED_OVER_SPLITS))
    if operator.reach == "past" and jumping:
        instead = "、".join(f"{name} の代わりに {JOINED_OVER_SPLITS[name]}" for name in jumping)
        raise Unreadable(f"「{shown}」は、株式分割の日に跳ぶ項目を、日をまたいで使っている。{instead} を使う")
    if all(isinstance(arg, Number) for arg in args):
        if operator.gives == "condition":
            raise Unreadable(f"「{shown}」は数どうしを比べている。どちらかに項目を入れる")
        with np.errstate(all="ignore"):
            return _number(float(operator.run(*(np.float64(arg.value) for arg in args))), shown)
    return Call(operator, tuple(args))


def _translated(node: ast.AST, text: str, depth: int = 1) -> Node:
    if depth > MAX_DEPTH:
        raise Unreadable(f"式の入れ子が {MAX_DEPTH} 段を超える。項を減らして浅くする")
    shown = _shortened(ast.get_source_segment(text, node) or text)

    def operated(symbol: ast.AST, *operands: ast.AST) -> Node:
        if type(symbol) not in SYMBOLS:
            raise Unreadable(f"「{shown}」の記号は使えない。使える記号: {WRITABLE}")
        operator, args = OPERATORS[SYMBOLS[type(symbol)]], [_translated(o, text, depth + 1) for o in operands]
        if len(operator.takes) == 1:
            return _call(operator, args, shown)
        return reduce(lambda a, b: _call(operator, (a, b), shown), args)

    match node:
        case ast.Constant(value=int() | float() as value) if not isinstance(value, bool):
            return _number(float(value) if abs(value) < 1e300 else nan, shown)
        case ast.Name(id=name):
            return _item(name)
        case ast.UnaryOp(op=symbol, operand=operand):
            return operated(symbol, operand)
        case ast.BinOp(left=left, op=symbol, right=right) | ast.Compare(left=left, ops=[symbol], comparators=[right]):
            return operated(symbol, left, right)
        case ast.BoolOp(op=symbol, values=values):
            return operated(symbol, *values)
        case ast.Compare():
            raise Unreadable(f"「{shown}」は続けて比べている。(a < b) and (b < c) のように、2 つずつ比べて括弧で囲む")
        case ast.Call(func=ast.Name(id=name), args=args, keywords=keywords):
            if name not in FUNCTIONS:
                raise Unreadable(f"「{name}」という演算は無い。使える演算: {', '.join(o.signature for o in FUNCTIONS.values())}")
            if keywords:
                raise Unreadable(f"「{shown}」のように、名前を付けて渡せない。{FUNCTIONS[name].signature} の順に並べる")
            return _call(FUNCTIONS[name], [_translated(arg, text, depth + 1) for arg in args], shown)
    raise Unreadable(f"「{shown}」は書けない。書けるのは、項目の名前、数、括弧、記号（{WRITABLE}）、演算の呼び出しだけ")


def _refuse_too_many(root: Node) -> None:
    used = [n.operator for n in _nodes(root) if isinstance(n, Call)]
    for what, found, limit in (("記号と演算", len(used), MAX_OPERATORS),
                               ("rank と sector_rank", sum(o.reach == "members" for o in used), MAX_RANKINGS)):
        if found > limit:
            raise Unreadable(f"{what}が合わせて {found} 個ある。{limit} 個までにする")


class Evaluation:
    def __init__(self, known: Known, universe: str | None) -> None:
        self.known = known
        self.universe = universe
        self.shape = next(iter(known.values())).shape
        self.rankings: dict[Call, np.ndarray] = {}

    def whole(self, node: Node) -> np.ndarray:
        out = np.empty(self.shape)
        for start in range(0, self.shape[1], CODES_AT_ONCE):
            columns = slice(start, start + CODES_AT_ONCE)
            out[:, columns] = self._part(node, columns)
        return out

    def _part(self, node: Node, columns: slice) -> Any:
        if isinstance(node, Number):
            return node.value
        if isinstance(node, Name):
            return self.known[node.name][:, columns].astype(float)
        if node.operator.reach == "members":
            return self._ranking(node)[:, columns]
        out = node.operator.run(*(self._part(arg, columns) for arg in node.args))
        return out if node.operator.gives == "condition" else np.where(np.isfinite(out), out, nan)

    def _ranking(self, node: Call) -> np.ndarray:
        if node not in self.rankings:
            if self.universe is None:
                raise ValueError("rank か sector_rank のある式は、for_universe で銘柄群を決めてから計算する")
            member = self.known[f"in_{self.universe}"] == 1
            self.rankings[node] = node.operator.run(
                self.whole(node.args[0]), member, *(self.known[name] for name in node.operator.reads))
        return self.rankings[node]


@dataclass(frozen=True)
class Expression:
    root: Node
    universe: str | None = None

    def __post_init__(self) -> None:
        if self.universe is not None and self.universe not in UNIVERSE_NAMES:
            raise ValueError(f"「{self.universe}」という銘柄群は無い: {', '.join(UNIVERSE_NAMES)}")

    def __str__(self) -> str:
        return _text(self.root)

    def __call__(self, known: Known) -> np.ndarray:
        with np.errstate(all="ignore"):
            return Evaluation(known, self.universe).whole(self.root)

    def for_universe(self, universe: str) -> Expression:
        return replace(self, universe=universe)

    @property
    def items(self) -> tuple[str, ...]:
        implied = {name for n in _nodes(self.root) if isinstance(n, Call) for name in n.operator.reads}
        return tuple(sorted(_names(self.root) | implied))


def parse(text: str) -> Expression:
    text = text.strip()
    shown = _shortened(text)
    if len(text) > MAX_LENGTH:
        raise Unreadable(f"「{shown}」は {len(text)} 文字ある。{MAX_LENGTH} 文字までにする")
    try:
        tree = ast.parse(text, mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
        raise Unreadable(f"「{shown}」は式として読めない（{getattr(error, 'msg', error)}）。代入や改行の無い、1 つの式だけを書く") from None
    root = _translated(tree, text)
    if isinstance(root, Number):
        raise Unreadable(f"「{shown}」には項目が無い。使える項目: {', '.join(ITEMS)}")
    if _is_condition(root):
        raise Unreadable(f"「{shown}」は条件なので、点数にならない。where(cond, 1, 0) か event(cond) で数にする")
    _refuse_too_many(root)
    return Expression(root)


def _item_line(name: str) -> str:
    item, notes = ITEMS[name], []
    if name in JOINED_OVER_SPLITS:
        notes.append(f"分割の日に跳ぶので、過去の日を使う演算には渡せない。代わりに {JOINED_OVER_SPLITS[name]} を使う")
    if BASE_SHARE in item.unit:
        notes.append("分割をまたいで比べられる。水準は銘柄どうしで比べない")
    return "。".join([f"- {name}: {item.meaning}（{item.unit}）", *notes])


def reference() -> str:
    lines = [
        "# 式の書き方",
        "銘柄の点数を、項目・数・記号・演算だけの 1 つの式で書く。式は、営業日と銘柄の組ごとに 1 つの数を返す。",
        "## 項目", *map(_item_line, ITEMS),
        "## 引数", *(f"- {name}: {p.meaning}" for name, p in PARAMETERS.items()),
    ]
    for reach, heading in REACHES.items():
        lines += [f"## 演算: {heading}", *(f"- {o.signature}: {o.meaning}" for o in OPERATORS.values() if o.reach == reach)]
    return "\n".join([
        *lines,
        "## 値の無い日（NaN）",
        "- 値の無い日を計算に使うと、結果も値なしになる",
        "- 値の無い日の比較は、どれも成り立たない。not を付けると逆に成り立つ。値のある日に限るなら has(x) and not (x > 0) と書く",
        f"- mean, sum, std, min, max は、値のある日だけを使う。値のある日が n の {MIN_SEEN:.0%} に満たなければ値なし",
        "- 順位を決めるのは、その日に銘柄群に入っている銘柄だけ。外の銘柄には、その並びのどこに入るかで順位が付く",
        "## 長さの上限",
        f"- {MAX_LENGTH} 文字、入れ子 {MAX_DEPTH} 段、記号と演算を合わせて {MAX_OPERATORS} 個、rank と sector_rank を合わせて {MAX_RANKINGS} 個",
    ])
