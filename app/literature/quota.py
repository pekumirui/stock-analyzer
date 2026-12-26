from __future__ import annotations

from collections import deque
from collections.abc import Callable

WINDOW_SEC = 60.0


class DailyLimit(Exception):
    pass


class Pace:
    def __init__(self, sleep: Callable[[float], None], clock: Callable[[], float], per_minute: int) -> None:
        self.sleep = sleep
        self.clock = clock
        self.per_minute = per_minute
        self.sent: deque[tuple[float, int]] = deque()

    def wait_for(self, amount: int) -> None:
        while self.sent:
            while self.sent and self.sent[0][0] <= self.clock() - WINDOW_SEC:
                self.sent.popleft()
            if not self.sent or sum(n for _, n in self.sent) + amount <= self.per_minute:
                return
            self.sleep(max(0.05, self.sent[0][0] + WINDOW_SEC - self.clock()))

    def add(self, amount: int) -> None:
        self.sent.append((self.clock(), amount))
