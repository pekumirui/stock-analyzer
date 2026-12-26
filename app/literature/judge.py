from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

import httpx
from sqlalchemy.engine import Engine

from app.lake.decisions import Choice, Pick, Probability, Rejected, Reply, YesNo, question_set, send
from app.literature import store
from app.literature.db import State
from app.literature.store import Pending, Tag

MODEL = "gemini-decision-2"
QUESTIONS = (
    YesNo("relevant", "Is this paper mainly useful to someone who forecasts stock returns or company earnings, or who trades and builds stock portfolios? Count studies of stock return predictability, factors and anomalies, reactions to earnings or disclosures, earnings and analyst forecasts, volatility forecasting, portfolio construction, trading costs and execution, and machine learning or LLM trading. Do not count papers only about currencies, bonds, commodities, electricity, crypto assets, derivative pricing theory, banking regulation, corporate policy, or general economics."),
    Choice("target", "What does the paper mainly try to predict or decide?", (
        ("stock_return", "Returns of individual stocks or the cross-section of stocks"),
        ("market_index", "Returns of an index, sector or the whole market"),
        ("earnings", "Company earnings, sales or analyst forecasts"),
        ("volatility", "Volatility or risk of stocks"),
        ("portfolio", "Portfolio weights or asset allocation"),
        ("execution", "Order execution, trading costs or market microstructure"),
        ("other", "Anything else"),
    )),
    Choice("material", "What is the main input data?", (
        ("price", "Prices, volume or technical indicators"),
        ("fundamentals", "Financial statements or firm characteristics"),
        ("text", "News, filings, earnings calls or social media"),
        ("orderflow", "Order books, trades, short selling or holdings"),
        ("alternative", "Images, satellite or other alternative data"),
        ("mixed", "Several of these"),
        ("none", "No data, theory only"),
    )),
    Choice("method", "What is the main method?", (
        ("llm", "Large language models or LLM agents"),
        ("ml", "Other machine learning or deep learning"),
        ("stat", "Regression, portfolio sorts or econometrics"),
        ("theory", "Mathematical or economic theory"),
        ("survey", "Survey or review"),
        ("other", "Anything else"),
    )),
    Choice("country", "Which market does the data cover?", (
        ("us", "United States"),
        ("japan", "Japan"),
        ("china", "China"),
        ("other", "Another single market"),
        ("global", "Several countries"),
        ("unknown", "Not stated or no data"),
    )),
)
QUESTION_SET = question_set(QUESTIONS)

TOKENS_PER_MINUTE = 45_000
REQUESTS_PER_DAY = 10_000
QUESTION_TOKENS = 600
WINDOW_SEC = 60.0
MAX_WAITS = 5
LONG_WAIT_SEC = 900.0
MAX_ERRORS = 3


class DailyLimit(Exception):
    pass


@dataclass
class Tally:
    judged: int = 0
    rejected: int = 0
    errors: int = 0
    stopped: str = ""


class Pace:
    def __init__(self, sleep: Callable[[float], None], clock: Callable[[], float]) -> None:
        self.sleep = sleep
        self.clock = clock
        self.sent: deque[tuple[float, int]] = deque()

    def wait_for(self, tokens: int) -> None:
        while self.sent:
            while self.sent and self.sent[0][0] <= self.clock() - WINDOW_SEC:
                self.sent.popleft()
            if not self.sent or sum(n for _, n in self.sent) + tokens <= TOKENS_PER_MINUTE:
                return
            self.sleep(max(0.05, self.sent[0][0] + WINDOW_SEC - self.clock()))

    def add(self, tokens: int) -> None:
        self.sent.append((self.clock(), tokens))


def _retry_after(response: httpx.Response) -> float:
    raw = response.headers.get("retry-after", "")
    return float(raw) if raw.replace(".", "", 1).isdigit() else WINDOW_SEC


class Judge:
    def __init__(self, client: httpx.Client, api_key: str, *, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.client = client
        self.api_key = api_key
        self.sleep = sleep
        self.pace = Pace(sleep, clock)

    def ask(self, text: str) -> Reply:
        guess = QUESTION_TOKENS + len(text.encode("utf-8")) // 3
        for _ in range(MAX_WAITS):
            self.pace.wait_for(guess)
            try:
                reply = send(self.client, self.api_key, text, QUESTIONS, MODEL)
            except httpx.HTTPStatusError as e:
                if e.response.status_code != httpx.codes.TOO_MANY_REQUESTS:
                    raise
                wait = _retry_after(e.response)
                if "per day" in e.response.text.lower() or wait > LONG_WAIT_SEC:
                    raise DailyLimit from e
                self.sleep(wait + 1)
                continue
            self.pace.add(reply.tokens or guess)
            return reply
        raise DailyLimit

    def run(self, engine: Engine, limit: int = 0) -> Tally:
        tally = Tally()
        room = REQUESTS_PER_DAY - store.judgements_since(engine)
        waiting = store.awaiting_judgement(engine, QUESTION_SET, MODEL, limit)
        in_a_row = 0
        refused: dict[int, str] = {}
        for work in waiting:
            if room <= 0:
                tally.stopped = "daily_limit"
                break
            room -= 1
            try:
                self._judge(engine, work)
            except DailyLimit:
                tally.stopped = "daily_limit"
                break
            except Rejected as e:
                refused[work.work_id] = str(e)
                print(f"judge rejected work_id={work.work_id} {e}", flush=True)
                tally.rejected += 1
                if e.code == "safety":
                    in_a_row = 0
                    self._blame(engine, refused)
                else:
                    in_a_row += 1
            except (httpx.HTTPError, KeyError, ValueError) as e:
                print(f"judge error work_id={work.work_id} {type(e).__name__} {str(e)[:200]}", flush=True)
                tally.errors += 1
                in_a_row += 1
            else:
                tally.judged += 1
                in_a_row = 0
                self._blame(engine, refused)
            if in_a_row >= MAX_ERRORS:
                tally.stopped = "errors"
                tally.errors += tally.errors == 0
                break
        else:
            if tally.judged:
                self._blame(engine, refused)
        return tally

    def _blame(self, engine: Engine, refused: dict[int, str]) -> None:
        for work_id, reason in refused.items():
            store.record_failure(engine, work_id, reason, give_up=State.BORDERLINE)
        refused.clear()

    def _judge(self, engine: Engine, work: Pending) -> None:
        answers = self.ask(f"{work.title}\n\n{work.abstract}".strip()).answers
        relevant = answers["relevant"]
        if not isinstance(relevant, Probability):
            raise ValueError("relevant の答えが確率ではない")
        tags = {key: Tag(a.value, a.confidence) for key, a in answers.items() if isinstance(a, Pick)}
        store.save_judgement(engine, work.work_id, relevant.value, tags, question_set=QUESTION_SET, model=MODEL)
