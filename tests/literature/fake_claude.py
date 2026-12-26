from __future__ import annotations

import fcntl
import json
import os
import re
import sys
import time
from pathlib import Path


def pages_of(prompt: str) -> tuple[dict[int, str], range]:
    parts = re.split(r"^===== p\.(\d+) =====$", prompt, flags=re.M)[1:]
    pages = {int(n): text.strip() for n, text in zip(parts[::2], parts[1::2], strict=True)}
    mine = re.search(r"担当は p\.(\d+) から p\.(\d+)", prompt)
    return pages, range(int(mine[1]), int(mine[2]) + 1) if mine else range(min(pages), max(pages) + 1)


def transcript(prompt: str) -> str:
    pages, mine = pages_of(prompt)
    return "\n\n".join(pages[n].replace("\n", "\n\n") for n in mine)


def say(**event: object) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


def limits(status: str, used: float, resets_at: float) -> None:
    say(type="rate_limit_event", rate_limit_info={
        "status": status, "resetsAt": resets_at, "rateLimitType": "five_hour", "isUsingOverage": False,
        "unifiedWindows": {"five_hour": {"utilization": used, "resetsAt": resets_at, "status": status}}})


def main() -> None:
    desk = Path(sys.argv[1])
    prompt = sys.stdin.read()
    assert Path("paper.pdf").read_bytes().startswith(b"%PDF-") and os.listdir() == ["paper.pdf"]
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert sys.argv[sys.argv.index("--tools") + 1] == "Read" and sys.argv[sys.argv.index("--setting-sources") + 1] == ""
    _, mine = pages_of(prompt)
    with open(desk / "asked", "a") as asked:
        fcntl.flock(asked, fcntl.LOCK_EX)
        asked.write(f"{mine[0]}-{mine[-1]}\n")
        asked.flush()
        orders = desk / "orders.json"
        queue = json.loads(orders.read_text()) if orders.is_file() else []
        order = queue.pop(0) if queue else {}
        orders.write_text(json.dumps(queue))
    until = time.monotonic() + 20
    while len((desk / "asked").read_text().split()) < order.get("beside", 0):
        if time.monotonic() > until:
            order = {"error": 500, "text": "nobody else is writing"}
        time.sleep(0.02)

    say(type="system", subtype="init", apiKeySource=order.get("key", "none"), tools=["Read"])
    if "limited_until" in order:
        limits("rejected", 1.0, order["limited_until"])
        time.sleep(30)
    limits("allowed", order.get("used", 0.2), time.time() + 3600)
    if order.get("hang"):
        time.sleep(30)
    if "error" in order:
        say(type="result", subtype="success", is_error=True, api_error_status=order["error"], result=order.get("text", "API Error"))
        return
    say(type="result", subtype="success", is_error=False, stop_reason=order.get("stop", "end_turn"),
        result=order.get("text", transcript(prompt)), total_cost_usd=0.1, usage={"input_tokens": 100, "output_tokens": 50})


if __name__ == "__main__":
    main()
