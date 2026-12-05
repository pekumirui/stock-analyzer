from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

import httpx

URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
MODEL = "gemini-decision-1"
TIMEOUT = 120.0


@dataclass(frozen=True)
class Question:
    key: str
    instructions: str
    criteria: tuple[str, ...]


@dataclass(frozen=True)
class Score:
    value: float
    confidence: float | None
    probabilities: tuple[float, ...]


class Rejected(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def question_set(questions: tuple[Question, ...]) -> str:
    body = json.dumps([asdict(q) for q in questions], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]


def request_body(text: str, questions: tuple[Question, ...]) -> dict:
    return {
        "model": MODEL,
        "input": text,
        "questions": {
            q.key: {"type": "score", "instructions": q.instructions, "criteria": list(q.criteria)}
            for q in questions
        },
    }


def _rejection(response: httpx.Response) -> Rejected:
    try:
        err = response.json().get("error") or {}
    except ValueError:
        err = {}
    return Rejected(str(err.get("code") or err.get("status") or "400"), str(err.get("message") or response.text[:200]))


def ask(client: httpx.Client, api_key: str, text: str, questions: tuple[Question, ...]) -> dict[str, Score]:
    response = client.post(URL, headers={"x-goog-api-key": api_key}, json=request_body(text, questions), timeout=TIMEOUT)
    if response.status_code == 400:
        raise _rejection(response)
    response.raise_for_status()
    answers = response.json()["answers"]
    out = {}
    for q in questions:
        a = answers[q.key]
        conf = a.get("confidence")
        probs = a["probabilities"]
        out[q.key] = Score(
            float(a["score"]), None if conf is None else float(conf),
            tuple(float(probs[str(i)]) for i in range(len(q.criteria))),
        )
    return out
