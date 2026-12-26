from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from ipaddress import IPv4Address

import httpx

URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
MODEL = "gemini-decision-1"
TIMEOUT = 120.0
ANY_IPV4 = str(IPv4Address(0))


@dataclass(frozen=True)
class Question:
    key: str
    instructions: str
    criteria: tuple[str, ...]


@dataclass(frozen=True)
class YesNo:
    key: str
    instructions: str


@dataclass(frozen=True)
class Choice:
    key: str
    instructions: str
    criteria: tuple[tuple[str, str], ...]


AnyQuestion = Question | YesNo | Choice


@dataclass(frozen=True)
class Score:
    value: float
    confidence: float | None
    probabilities: tuple[float, ...]


@dataclass(frozen=True)
class Probability:
    value: float
    confidence: float


@dataclass(frozen=True)
class Pick:
    value: str
    confidence: float


Answer = Score | Probability | Pick


@dataclass(frozen=True)
class Reply:
    answers: dict[str, Answer]
    tokens: int


class Rejected(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def ipv4_client() -> httpx.Client:
    return httpx.Client(transport=httpx.HTTPTransport(local_address=ANY_IPV4))


def question_set(questions: tuple[AnyQuestion, ...]) -> str:
    body = json.dumps([asdict(q) for q in questions], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]


def _asked(q: AnyQuestion) -> dict:
    match q:
        case Question():
            return {"type": "score", "instructions": q.instructions, "criteria": list(q.criteria)}
        case YesNo():
            return {"type": "noul", "instructions": q.instructions}
        case Choice():
            return {"type": "choice", "instructions": q.instructions, "criteria": dict(q.criteria)}


def _answered(q: AnyQuestion, a: dict) -> Answer:
    match q:
        case Question():
            conf = a.get("confidence")
            probs = a["probabilities"]
            return Score(float(a["score"]), None if conf is None else float(conf),
                         tuple(float(probs[str(i)]) for i in range(len(q.criteria))))
        case YesNo():
            return Probability(float(a["noul"]), float(a["confidence"]))
        case Choice():
            return Pick(str(a["choice"]), float(a["confidence"]))


def request_body(text: str, questions: tuple[AnyQuestion, ...], model: str = MODEL) -> dict:
    return {"model": model, "input": text, "questions": {q.key: _asked(q) for q in questions}}


def _rejection(response: httpx.Response) -> Rejected:
    try:
        err = response.json().get("error") or {}
    except ValueError:
        err = {}
    return Rejected(str(err.get("code") or err.get("status") or "400"), str(err.get("message") or response.text[:200]))


def send(client: httpx.Client, api_key: str, text: str, questions: tuple[AnyQuestion, ...], model: str) -> Reply:
    response = client.post(URL, headers={"x-goog-api-key": api_key}, json=request_body(text, questions, model),
                           timeout=TIMEOUT)
    if response.status_code == 400:
        raise _rejection(response)
    response.raise_for_status()
    body = response.json()
    return Reply({q.key: _answered(q, body["answers"][q.key]) for q in questions},
                 int((body.get("usage") or {}).get("total_tokens") or 0))


def ask(client: httpx.Client, api_key: str, text: str, questions: tuple[Question, ...]) -> dict[str, Score]:
    return send(client, api_key, text, questions, MODEL).answers
