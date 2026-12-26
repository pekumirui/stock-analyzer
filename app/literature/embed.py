from __future__ import annotations

import time
from collections.abc import Callable, Sequence

import httpx
import numpy as np

from app.literature.quota import WINDOW_SEC, DailyLimit, Pace

MODEL = "gemini-embedding-2"
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:batchEmbedContents"
DIMENSIONS = 768
TASK = "task: sentence similarity | query: "
TEXTS_PER_REQUEST = 45
TEXTS_PER_MINUTE = 90
TOKENS_PER_MINUTE = 27_000
MAX_WAITS = 5
TIMEOUT_SEC = 120.0


def _retry_after(details: Sequence[dict]) -> float:
    raw = next((d["retryDelay"] for d in details if "retryDelay" in d), "").removesuffix("s")
    return float(raw) if raw.replace(".", "", 1).isdigit() else WINDOW_SEC


class Embedder:
    def __init__(self, client: httpx.Client, api_key: str, *, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.client = client
        self.api_key = api_key
        self.sleep = sleep
        self.texts = Pace(sleep, clock, TEXTS_PER_MINUTE)
        self.tokens = Pace(sleep, clock, TOKENS_PER_MINUTE)

    def _send(self, texts: Sequence[str]) -> httpx.Response:
        return self.client.post(URL, headers={"x-goog-api-key": self.api_key}, timeout=TIMEOUT_SEC, json={"requests": [
            {"model": f"models/{MODEL}", "content": {"parts": [{"text": TASK + t}]}, "outputDimensionality": DIMENSIONS} for t in texts]})

    def vectors(self, texts: Sequence[str]) -> np.ndarray:
        guess = sum(len(t.encode("utf-8")) for t in texts) // 4
        for _ in range(MAX_WAITS):
            self.texts.wait_for(len(texts))
            self.tokens.wait_for(guess)
            response = self._send(texts)
            if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
                details = (response.json().get("error") or {}).get("details") or []
                if any("PerDay" in v.get("quotaId", "") for d in details for v in d.get("violations", ())):
                    raise DailyLimit
                self.sleep(_retry_after(details) + 1)
                continue
            response.raise_for_status()
            body = response.json()
            self.texts.add(len(texts))
            self.tokens.add(int((body.get("usageMetadata") or {}).get("promptTokenCount") or guess))
            found = np.array([e["values"] for e in body["embeddings"]], dtype=np.float32)
            if found.shape != (len(texts), DIMENSIONS):
                raise ValueError(f"埋め込みの形が違う {found.shape}")
            return found / np.linalg.norm(found, axis=1, keepdims=True)
        raise DailyLimit
