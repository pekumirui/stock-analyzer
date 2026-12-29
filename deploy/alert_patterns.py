from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass(frozen=True)
class AlertPattern:
    source: str
    kind: str
    regex: str


ALERT_PATTERNS: tuple[AlertPattern, ...] = (
    AlertPattern("app", "asgi", r"ERROR:\s+Exception in ASGI application"),
    AlertPattern("app", "access_5xx", r" 5[0-9][0-9] "),
    AlertPattern("app", "startup", r"ERROR:\s+Error loading ASGI app"),
    AlertPattern("app", "fail", r"SchemaMismatch"),
    AlertPattern(
        "batch",
        "cron_exit",
        r"^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2} fail cron ",
    ),
    AlertPattern("batch", "prices", r"gap daily_prices "),
    AlertPattern("batch", "monthly", r"gap monthly "),
    AlertPattern("batch", "xbrl", r"gap xbrl "),
    AlertPattern("batch", "summary", r"failed=0*[1-9][0-9]*"),
    AlertPattern("batch", "summary", r"errors=0*[1-9][0-9]*"),
    AlertPattern("batch", "summary", r"stale_new=0*[1-9][0-9]*"),
    AlertPattern("batch", "summary", r"far_floor=0*[1-9][0-9]*"),
    AlertPattern("batch", "summary", r"logmi\S* done .*truncated=0*[1-9][0-9]*"),
    AlertPattern("batch", "jquants", r"リトライ上限"),
    AlertPattern("batch", "jquants", r"JQUANTS_API_KEY が未設定"),
    AlertPattern("batch", "xbrl", r"list truncated"),
    AlertPattern("batch", "xbrl", r"error missing-zip"),
    AlertPattern("batch", "xbrl", r"(^|[^-])failed doc_id="),
    AlertPattern("batch", "xbrl", r"normalize failed"),
    AlertPattern("batch", "customers", r"edinet xbrl parsed doc_id=.* customers=failed"),
    AlertPattern("batch", "edinet", r"WARNING edinet lvh obligation-date"),
    AlertPattern("batch", "edinet", r"WARNING edinet code-reused"),
    AlertPattern("batch", "jquants", r"WARNING jquants statements period-"),
    AlertPattern("batch", "jquants", r"WARNING jquants statements raw-"),
    AlertPattern("batch", "xbrl", r"WARNING xbrl revenue-tag-"),
    AlertPattern("batch", "paper_trade", r"WARNING paper_trade "),
    AlertPattern("batch", "lending_fees", r"WARNING lending_fees "),
    AlertPattern("batch", "lending_stops", r"WARNING lending_stops "),
    AlertPattern("mcp", "fail", r"ERROR"),
    AlertPattern("mcp", "traceback", r"Traceback"),
    AlertPattern("mcp", "fail", r"MCP_TOKEN is unset"),
    AlertPattern("systemd", "unit", r"Failed with result"),
    AlertPattern("systemd", "unit", r"Main process exited"),
)

SECRET_LINE_MARKERS: tuple[str, ...] = (
    "hooks.slack.com",
    "?token=",
    "JQUANTS_API_KEY=",
    "MCP_TOKEN=",
    "LOGMI_PASSWORD=",
    "SLACK_WEBHOOK",
)

GREP_FIELD: dict[str, str] = {
    "app": "log",
    "batch": "log",
    "mcp": "log",
    "systemd": "MESSAGE",
}

JST = timezone(timedelta(hours=9), name="JST")
SLACK_COLOR_DANGER = "#E01E5A"
SLACK_HEADER_MAX = 150
SLACK_SECTION_MAX = 2900
SLACK_FALLBACK_MAX = 2000


def format_jst(epoch: float) -> str:
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).astimezone(JST).strftime(
        "%Y-%m-%d %H:%M:%S JST"
    )


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def slack_payload(source: str, line: str, epoch: float) -> dict[str, object]:
    src = (source or "log").strip() or "log"
    text = (line or "").replace("\r\n", "\n").rstrip("\n")
    jst = format_jst(epoch)
    header = _clip(f"error · {src}", SLACK_HEADER_MAX)
    fenced = text.replace("```", "'''")
    body = _clip(f"*{jst}*\n```\n{fenced}\n```", SLACK_SECTION_MAX)
    fallback = _clip(f"[{src}] {jst}: {text}", SLACK_FALLBACK_MAX)
    return {
        "text": fallback,
        "attachments": [
            {
                "color": SLACK_COLOR_DANGER,
                "blocks": [
                    {
                        "type": "header",
                        "text": {"type": "plain_text", "text": header, "emoji": True},
                    },
                    {
                        "type": "section",
                        "text": {"type": "mrkdwn", "text": body},
                    },
                ],
            }
        ],
    }


def slack_payload_json(source: str, line: str, epoch: float) -> str:
    return json.dumps(slack_payload(source, line, epoch), ensure_ascii=False, separators=(",", ":"))


def should_page(source: str, line: str) -> bool:
    if any(marker in line for marker in SECRET_LINE_MARKERS):
        return False
    for pattern in ALERT_PATTERNS:
        if pattern.source != source:
            continue
        if re.search(pattern.regex, line):
            return True
    return False
