from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, NoReturn

from app.fin_model.issues import SCALAR_CONTEXT, SYNTAX, UNKNOWN_PERIOD, UNKNOWN_ROW

USAGE = {
    "prev": "prev(row)",
    "lag": "lag(row, n)",
    "val": 'val(row, "期 id")',
    "sum": "sum(e1, e2, ...)",
    "min": "min(e1, e2, ...)",
    "max": "max(e1, e2, ...)",
    "abs": "abs(e)",
    "round": "round(e) か round(e, digits)",
    "if": "if(cond, a, b)",
    "and": "and(e1, e2, ...)",
    "or": "or(e1, e2, ...)",
    "not": "not(e)",
    "coalesce": "coalesce(a, b)",
    "npv": "npv(rate, row)",
    "last": "last(row)",
    "total": "total(row)",
    "nforecast": "nforecast()",
    "meta": 'meta("currentPrice") か meta("sharesIssued") か meta("treasuryShares")',
}
FUNCTIONS = frozenset(USAGE)
RESERVED = FUNCTIONS - {"meta"}
COMPARISONS = frozenset({"<", "<=", ">", ">=", "==", "!="})
BINARY = frozenset({"+", "-", "*", "/", "^"}) | COMPARISONS
VARIADIC = frozenset({"sum", "min", "max", "and", "or"})
UNARY = frozenset({"neg", "abs", "not", "round"})
MAX_NESTING = 40
MAX_DEPTH = 200
MAX_ROUND_DIGITS = 15

Node = list[Any]

_TOKEN = re.compile(
    r"(?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)"
    r"|(?P<id>[A-Za-z_][A-Za-z0-9_]*)"
    r'|(?P<str>"[^"]*")'
    r"|(?P<op><=|>=|==|!=|[-+*/^<>(),])"
)
_INTEGER = re.compile(r"\d+")


@dataclass(frozen=True)
class Scope:
    scalar_rows: frozenset[str]
    period_rows: frozenset[str]
    period_ids: frozenset[str]
    last_forecast: str
    forecast_count: int
    in_scalar_row: bool
    meta: dict[str, float]


@dataclass(frozen=True)
class Problem:
    code: str
    message: str
    period_id: str | None = None


@dataclass(frozen=True)
class _Token:
    kind: str
    text: str
    pos: int


class _SyntaxProblem(Exception):
    pass


def compile_formula(text: str, scope: Scope) -> tuple[Node | None, list[Problem]]:
    parser = _Parser(scope)
    try:
        parser.tokens = _tokenize(text)
        node = parser.formula()
        if _depth(node) > MAX_DEPTH:
            raise _SyntaxProblem(f"式が深すぎる（{MAX_DEPTH} 段まで）。sum(...) にまとめるか、途中の計算を別の行に分ける")
    except _SyntaxProblem as exc:
        return None, [*parser.problems, Problem(SYNTAX, str(exc))]
    if parser.problems:
        return None, parser.problems
    return node, []


def children(node: Node) -> list[Node]:
    op = node[0]
    if op in BINARY or op == "coalesce":
        return [node[1], node[2]]
    if op in UNARY or op == "npv":
        return [node[1]]
    if op in VARIADIC:
        return node[1]
    if op == "if":
        return [node[1], node[2], node[3]]
    return []


def _depth(node: Node) -> int:
    deepest = 0
    stack = [(node, 1)]
    while stack:
        current, depth = stack.pop()
        deepest = max(deepest, depth)
        stack += [(child, depth + 1) for child in children(current)]
    return deepest


def _tokenize(text: str) -> list[_Token]:
    tokens = []
    pos = 0
    while pos < len(text):
        if text[pos].isspace():
            pos += 1
            continue
        match = _TOKEN.match(text, pos)
        if match is None:
            raise _SyntaxProblem(f"{pos + 1} 文字目 `{text[pos]}`: 数式に使えない文字")
        tokens.append(_Token(match.lastgroup or "", match.group(), pos))
        pos = match.end()
    tokens.append(_Token("end", "", len(text)))
    return tokens


class _Parser:
    def __init__(self, scope: Scope) -> None:
        self.scope = scope
        self.tokens: list[_Token] = []
        self.i = 0
        self.nesting = 0
        self.problems: list[Problem] = []

    def formula(self) -> Node:
        if self.tokens[0].kind == "end":
            raise _SyntaxProblem("式が空")
        node = self.comparison()
        if self.peek().kind != "end":
            self.fail(self.peek(), "ここに演算子が要る")
        return node

    def peek(self) -> _Token:
        return self.tokens[self.i]

    def take(self) -> _Token:
        token = self.tokens[self.i]
        self.i += 1
        return token

    def at(self, *ops: str) -> bool:
        token = self.peek()
        return token.kind == "op" and token.text in ops

    def fail(self, token: _Token, message: str) -> NoReturn:
        shown = f"`{token.text}`" if token.kind != "end" else "式の終わり"
        raise _SyntaxProblem(f"{token.pos + 1} 文字目 {shown}: {message}")

    def note(self, code: str, message: str, period_id: str | None = None) -> None:
        self.problems.append(Problem(code, message, period_id))

    def enter(self) -> None:
        self.nesting += 1
        if self.nesting > MAX_NESTING:
            self.fail(self.peek(), f"括弧・関数・単項マイナス・^ の入れ子が深すぎる（{MAX_NESTING} 段まで）")

    def comparison(self) -> Node:
        left = self.additive()
        if not self.at(*COMPARISONS):
            return left
        node = [self.take().text, left, self.additive()]
        if self.at(*COMPARISONS):
            self.fail(self.peek(), "比較は続けて書けない。and(a < b, b < c) のように分ける")
        return node

    def additive(self) -> Node:
        node = self.multiplicative()
        while self.at("+", "-"):
            node = [self.take().text, node, self.multiplicative()]
        return node

    def multiplicative(self) -> Node:
        node = self.unary()
        while self.at("*", "/"):
            node = [self.take().text, node, self.unary()]
        return node

    def unary(self) -> Node:
        if self.at("-"):
            self.take()
            self.enter()
            node = ["neg", self.unary()]
            self.nesting -= 1
            return node
        return self.power()

    def power(self) -> Node:
        base = self.primary()
        if not self.at("^"):
            return base
        self.take()
        self.enter()
        node = ["^", base, self.unary()]
        self.nesting -= 1
        return node

    def primary(self) -> Node:
        token = self.take()
        if token.kind == "num":
            value = float(token.text)
            if not math.isfinite(value):
                self.fail(token, "数値が大きすぎる")
            return ["num", value]
        if token.kind == "op" and token.text == "(":
            self.enter()
            node = self.comparison()
            if not self.at(")"):
                self.fail(self.peek(), "閉じ括弧 ) が要る")
            self.take()
            self.nesting -= 1
            return node
        if token.kind == "id":
            if self.at("("):
                return self.call(token)
            if token.text in RESERVED:
                self.fail(token, f"関数は {USAGE[token.text]} の形で書く")
            return self.row_value(token.text)
        if token.kind == "str":
            self.fail(token, '文字列は val(row, "期 id") の第 2 引数か meta("currentPrice") の引数に書く')
        self.fail(token, "ここに数値・行 id・( のどれかが要る")

    def row_value(self, name: str) -> Node:
        if name in self.scope.scalar_rows:
            return ["scalar", name]
        if name in self.scope.period_rows:
            if self.scope.in_scalar_row:
                self.note(SCALAR_CONTEXT, f'scalar 行の数式は期間行 {name} をそのまま参照できない。'
                                          f'val({name}, "期 id")・last({name})・total({name})・npv(rate, {name}) のどれかで期を決める')
            return ["cell", name]
        self.note(UNKNOWN_ROW, f"参照している行 {name} は無い")
        return ["num", 0.0]

    def call(self, token: _Token) -> Node:
        name = token.text
        if name not in FUNCTIONS:
            self.fail(token, f"関数 {name} は無い。使える関数: {', '.join(sorted(FUNCTIONS))}")
        self.take()
        self.enter()
        node = self.arguments(name)
        if not self.at(")"):
            self.fail(self.peek(), f"{name} は {USAGE[name]} の形で書く")
        self.take()
        self.nesting -= 1
        return node

    def comma(self, name: str) -> None:
        if not self.at(","):
            self.fail(self.peek(), f"{name} は {USAGE[name]} の形で書く")
        self.take()

    def arguments(self, name: str) -> Node:
        if name in ("prev", "lag"):
            row = self.period_row(name)
            steps = 1
            if name == "lag":
                self.comma(name)
                steps = self.integer(name, "n は 1 以上の整数で書く")
                if steps < 1:
                    self.fail(self.tokens[self.i - 1], "lag の n は 1 以上の整数で書く")
            if self.scope.in_scalar_row:
                self.note(SCALAR_CONTEXT, f"scalar 行の数式では {name} を使えない（scalar 行は期を持たない）")
            return ["lag", row, steps]
        if name == "val":
            row = self.period_row(name)
            self.comma(name)
            token = self.take()
            if token.kind != "str":
                self.fail(token, 'val の第 2 引数は "FY26" のように期 id を引用符で囲む')
            period_id = token.text[1:-1]
            if period_id not in self.scope.period_ids:
                self.note(UNKNOWN_PERIOD, f'val({row}, "{period_id}") の期 {period_id} は無い', period_id)
            return ["val", row, period_id]
        if name == "last":
            return ["val", self.period_row(name), self.scope.last_forecast]
        if name == "total":
            return ["total", self.period_row(name)]
        if name == "meta":
            token = self.take()
            key = token.text[1:-1]
            if token.kind != "str" or key not in self.scope.meta:
                self.fail(token, f"meta は {USAGE[name]} の形で書く")
            return ["num", self.scope.meta[key]]
        if name == "nforecast":
            return ["num", float(self.scope.forecast_count)]
        if name == "npv":
            rate = self.comparison()
            self.comma(name)
            return ["npv", rate, self.period_row(name)]
        if name in VARIADIC:
            args = [self.comparison()]
            while self.at(","):
                self.take()
                args.append(self.comparison())
            return [name, args]
        if name in ("abs", "not"):
            return [name, self.comparison()]
        if name == "round":
            value = self.comparison()
            digits = 0
            if self.at(","):
                self.take()
                sign = -1 if self.at("-") else 1
                if sign < 0:
                    self.take()
                digits = sign * self.integer(name, "digits は整数で書く")
                if abs(digits) > MAX_ROUND_DIGITS:
                    self.fail(self.tokens[self.i - 1], f"round の digits は -{MAX_ROUND_DIGITS} から {MAX_ROUND_DIGITS} まで")
            return ["round", value, digits]
        if name == "if":
            cond = self.comparison()
            self.comma(name)
            chosen = self.comparison()
            self.comma(name)
            return ["if", cond, chosen, self.comparison()]
        first = self.comparison()
        self.comma(name)
        return ["coalesce", first, self.comparison()]

    def integer(self, name: str, message: str) -> int:
        token = self.take()
        if token.kind != "num" or not _INTEGER.fullmatch(token.text):
            self.fail(token, f"{name} の {message}")
        return int(token.text)

    def period_row(self, name: str) -> str:
        token = self.take()
        if token.kind != "id" or self.at("(") or token.text in RESERVED:
            self.fail(token, f"{name} は {USAGE[name]} の形で書く。row には行 id をそのまま書く")
        if token.text in self.scope.scalar_rows:
            self.note(SCALAR_CONTEXT, f"{name}(...) に渡した {token.text} は scalar 行で、期を持たない")
        elif token.text not in self.scope.period_rows:
            self.note(UNKNOWN_ROW, f"{name}(...) に渡した行 {token.text} は無い")
        return token.text
