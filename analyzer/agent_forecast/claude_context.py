from __future__ import annotations

import json
import os
import subprocess  # nosec B404
import tempfile
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

HIDDEN = ("CURRENT_DATE", "ENVIRONMENT_INFO")
PROBE_SECONDS = 120
JST = timezone(timedelta(hours=9))


def hiding_env() -> dict[str, str]:
    return {**os.environ, **{f"CLAUDE_CODE_DISABLE_{name}": "1" for name in HIDDEN}}


def _date_forms(day: date) -> tuple[str, ...]:
    y, m, d = day.year, day.month, day.day
    return (day.isoformat(), f"{y}/{m:02}/{d:02}", f"{y}/{m}/{d}", f"{y}年{m}月{d}日", f"{y} 年 {m} 月 {d} 日",
            f"{day:%B} {d}, {y}", f"{day:%b} {d}, {y}", f"{d} {day:%B} {y}", f"{d} {day:%b} {y}")


def shown(bodies: Sequence[str], days: Iterable[date], work: str) -> list[str]:
    forms = [*(form for day in days for form in _date_forms(day)), work]
    return sorted({form for body in bodies for form in forms if form in body})


def refuse_if_today_is_sent(argv: Callable[[str], list[str]]) -> None:
    sent: list[str] = []

    class Listener(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            if "/messages" in self.path:
                sent.append(json.dumps(json.loads(body), ensure_ascii=False))
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'{"type":"error","error":{"type":"invalid_request_error","message":"stop"}}')

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Listener)
    Thread(target=server.serve_forever, daemon=True).start()
    env = hiding_env() | {"ANTHROPIC_API_KEY": "dummy", "ANTHROPIC_AUTH_TOKEN": "", "CLAUDE_CODE_OAUTH_TOKEN": "",
                          "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}"}
    try:
        with tempfile.TemporaryDirectory(prefix="pit-probe-") as home:
            work = Path(home) / "work"
            work.mkdir()
            days = {datetime.now(zone).date() for zone in (timezone.utc, JST)}
            subprocess.run(argv("確かめ"), cwd=work, env=env | {"HOME": home, "CLAUDE_CONFIG_DIR": str(Path(home) / ".claude")},  # nosec B603
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=PROBE_SECONDS, check=False)
            days |= {datetime.now(zone).date() for zone in (timezone.utc, JST)}
            found = shown(sent, days, str(work))
    finally:
        server.shutdown()
        server.server_close()
    if not sent:
        raise SystemExit("claude がモデルに何を送るか確かめられないので回さない")
    if found:
        raise SystemExit(f"claude がモデルに今日の日付か作業フォルダを送っているので回さない: {', '.join(found)}。"
                         "CLI の更新で claude_context.HIDDEN の環境変数が効かなくなったおそれがある")
