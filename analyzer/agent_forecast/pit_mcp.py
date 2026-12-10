from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import parse_qsl, urlparse

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT, ROOT / "mcp"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from app.point_in_time import JST, parse_as_of  # noqa: E402

import forecast_db  # noqa: E402

SERVER_NAME = "stock-analyzer-pit"


@dataclass(frozen=True)
class ArgPolicy:
    kind: str
    ref: tuple[str, ...] = ()
    sub: tuple[str, ...] = ()
    dates: tuple[str, ...] = ()


POLICIES: dict[str, ArgPolicy] = {
    "corpus_search": ArgPolicy("corpus", ("code",), ("section", "query")),
    "corpus_read": ArgPolicy("corpus", ("doc_id",), ("section", "offset")),
    "briefing_search": ArgPolicy("briefing", ("document_id", "code"), ("query",)),
    "briefing_toc": ArgPolicy("briefing", ("document_id", "code")),
    "briefing_page": ArgPolicy("briefing", ("document_id",), ("page",)),
    "financial_statements": ArgPolicy("financials", ("code",), ("statement", "periods", "consolidated")),
    "segments": ArgPolicy("financials", ("code",), ("period_end", "years")),
    "earnings_detail": ArgPolicy("financials", ("code",), ("disclosure_no", "years")),
    "share_actions": ArgPolicy("financials", ("code",)),
    "earnings_docs": ArgPolicy("corpus", ("code",)),
    "earnings_doc_read": ArgPolicy("corpus", ("id",), ("kind", "seq", "offset")),
    "monthly_list": ArgPolicy("monthly"),
    "monthly_get": ArgPolicy("monthly", ("code",), ("year",)),
    "fx_rate": ArgPolicy("other", ("pair", "base"), ("date",), dates=("date",)),
    "fx_rates": ArgPolicy("other", ("pair", "base"), ("from", "to"), dates=("from", "to")),
    "macro_list": ArgPolicy("other"),
    "macro_series": ArgPolicy("other", ("series_id",), ("from", "to", "interval"), dates=("from", "to")),
    "macro_value": ArgPolicy("other", ("series_id",), ("date",), dates=("date",)),
}


# KAB-771（マージしない検証）: 条件 mcp_price だけに出す、締切までの株価
PRICE_TOOL = "stock_prices"
PRICE_CONDITION = "mcp_price"
MARKET_CLOSE = time(15, 30)
PRICE_SPEC = {
    "name": PRICE_TOOL,
    "description": ("締切までに確定した日々の終値（株式分割・併合は締切までに効いたものだけで調整）と、"
                    "同じ日の TOPIX の終値を、古い順に返す。"),
    "inputSchema": {"type": "object", "properties": {
        "code": {"type": "string", "description": "証券コード（4 桁か 5 桁）"},
        "days": {"type": "integer", "description": "営業日の数（既定 60、最大 250）"},
    }, "required": ["code"]},
}


def last_close_day(as_of: datetime) -> date:
    """締切より前に終値が確定した最後の日。引け（15:30）より前の締切なら前日まで。"""
    return as_of.date() if as_of.time() >= MARKET_CLOSE else as_of.date() - timedelta(days=1)


def stock_prices(con: sqlite3.Connection, code: str, as_of: datetime, days: int = 60) -> dict[str, Any]:
    code = code if len(code) == 5 else f"{code}0"
    days = max(1, min(int(days), 250))
    last = last_close_day(as_of).isoformat()
    rows = con.execute(
        "SELECT p.date, p.close, p.volume, COALESCE(p.adj_factor, 1.0), t.close FROM daily_prices p "
        "LEFT JOIN topix t ON t.date = p.date WHERE p.code = ? AND p.date <= ? AND p.close IS NOT NULL "
        "ORDER BY p.date DESC LIMIT ?", (code, last, days)).fetchall()
    out, factor = [], 1.0
    for day, close, volume, adj, topix in rows:
        out.append({"date": day, "close": round(close * factor, 2), "volume": round(volume / factor) if volume else volume,
                    "topix": topix})
        factor *= adj
    return {"code": code, "count": len(out), "prices": out[::-1]}


def _description(text: str) -> str:
    return "".join(s + "。" for s in text.split("。") if s.strip() and "as_of" not in s)


def tools(m: ModuleType, prices: bool = False) -> list[dict[str, Any]]:
    out = [PRICE_SPEC] if prices else []
    for name in POLICIES:
        desc, schema, _ = m.TOOLS[name]
        props = {k: v for k, v in schema.get("properties", {}).items() if k != "as_of"}
        out.append({"name": name, "description": _description(desc), "inputSchema": {**schema, "properties": props}})
    return out


def instructions(m: ModuleType) -> str:
    lines = m.instructions(set(POLICIES)).splitlines()
    return "\n".join(line for line in lines if "as_of" not in line)


def _clamp_day(raw: Any, last: date) -> Any:
    try:
        day = date.fromisoformat(str(raw).strip())
    except ValueError:
        return raw
    return min(day, last).isoformat()


def locked_args(name: str, args: dict[str, Any], as_of: datetime) -> dict[str, Any]:
    policy = POLICIES[name]
    out = {**args, "as_of": as_of.replace(tzinfo=JST).isoformat(timespec="seconds")}
    for key in policy.dates:
        if out.get(key) not in (None, ""):
            out[key] = _clamp_day(out[key], as_of.date())
    return out


def read_row(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == PRICE_TOOL:
        return {"kind": "other", "ref_id": str(args.get("code") or "") or None, "sub_ref": f"days={args.get('days') or 60}"}
    policy = POLICIES.get(name)
    if policy is None:
        return {"kind": "other", "ref_id": None, "sub_ref": None}
    ref = next((str(args[k]) for k in policy.ref if args.get(k) not in (None, "")), None)
    sub = " ".join(f"{k}={args[k]}" for k in policy.sub if args.get(k) not in (None, ""))
    return {"kind": policy.kind, "ref_id": ref, "sub_ref": sub or None}


class Locked:
    def __init__(self, m: ModuleType, as_of: datetime, ledger: sqlite3.Connection | None = None,
                 run_id: str | None = None, prices: sqlite3.Connection | None = None) -> None:
        self.m = m
        self.as_of = as_of
        self.ledger = ledger
        self.run_id = run_id
        self.prices = prices

    def call_content(self, name: str, args: dict[str, Any] | None) -> tuple[list[dict[str, Any]], bool]:
        args = args if isinstance(args, dict) else {}
        if name == PRICE_TOOL and self.prices is not None:
            try:
                text, is_error = json.dumps(stock_prices(self.prices, str(args.get("code") or ""), self.as_of,
                                                         args.get("days") or 60), ensure_ascii=False), False
            except (TypeError, ValueError) as e:
                text, is_error = f"tool failed: {e}", True
            blocks = [{"type": "text", "text": text}]
        elif name in POLICIES:
            blocks, is_error = self.m.call_tool_content(name, locked_args(name, args, self.as_of))
        else:
            blocks, is_error = [{"type": "text", "text": f"unknown tool: {name}"}], True
        if self.ledger is not None and self.run_id is not None:
            chars = sum(len(str(b.get("text") or "")) for b in blocks if b.get("type") == "text")
            forecast_db.add_read(self.ledger, self.run_id, tool=name, args=args, result_chars=chars,
                                 is_error=is_error, **read_row(name, args))
        return blocks, is_error

    def call(self, name: str, args: dict[str, Any] | None) -> tuple[str, bool]:
        blocks, is_error = self.call_content(name, args)
        return "\n".join(str(b.get("text") or "") for b in blocks if b.get("type") == "text"), is_error

    def handle(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        method, req_id = payload.get("method"), payload.get("id")
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
        if not isinstance(method, str) or method.startswith("notifications/"):
            return None
        if method == "initialize":
            wanted = str(params.get("protocolVersion") or "")
            version = wanted if wanted in self.m.PROTOCOL_VERSIONS else self.m.PROTOCOL_VERSIONS[1]
            result: Any = {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
                           "serverInfo": {"name": SERVER_NAME, "version": self.m.SERVER_VERSION},
                           "instructions": instructions(self.m)}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": tools(self.m, self.prices is not None)}
        elif method == "tools/call":
            blocks, is_error = self.call_content(str(params.get("name") or ""), params.get("arguments"))
            result = {"content": blocks, "isError": is_error}
        else:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"unknown method: {method}"}}
        return {"jsonrpc": "2.0", "id": req_id, "result": result}


def route_in_process(m: ModuleType) -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)

    def fetch(path: str, params: dict[str, Any] | None) -> tuple[int, str]:
        r = client.get(path, params={k: v for k, v in (params or {}).items() if v is not None})
        return r.status_code, r.text

    def get_json(path: str, params: dict[str, Any] | None, timeout: int) -> Any:
        status, text = fetch(path, params)
        if status >= 400:
            raise ValueError(f"HTTP {status} {path}\n{text[:500]}")
        return json.loads(text)

    def get_text(path: str, params: dict[str, Any] | None, timeout: int) -> str:
        status, text = fetch(path, params)
        if status >= 400:
            raise ValueError(f"HTTP {status} {path}\n{text[:500]}")
        return text

    def monthly(method: str, url: str, body: dict[str, Any] | None = None) -> str:
        if method != "GET":
            raise ValueError("monthly API is read-only here")
        parsed = urlparse(url)
        status, text = fetch(parsed.path, dict(parse_qsl(parsed.query)))
        return f"HTTP {status}\n{text}"

    m._earnings_get = lambda: (get_json, get_text)
    m.call_monthly_api = monthly


def _immutable_engine(path: Path | str, timeout: float = 8.0):
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    url = f"sqlite:///file:{Path(path).resolve().as_posix()}?mode=ro&immutable=1&uri=true"
    return create_engine(url, future=True, poolclass=NullPool, connect_args={"timeout": timeout})


def open_production(db: Path, share: Path, *, immutable: bool) -> ModuleType:
    db = db.resolve()
    flag = "&immutable=1" if immutable else ""
    os.environ["DATABASE_URL"] = f"sqlite:///file:{db.as_posix()}?mode=ro{flag}&uri=true"
    os.environ["SHARE_ROOT"] = str(share.resolve())
    os.environ.setdefault("MCP_TOKEN", "pit-mcp-local")
    import log_mcp

    from app import corpus
    from app.market import briefing_index

    log_mcp.db_file = lambda: db
    if immutable:
        corpus.sqlite_readonly_engine = _immutable_engine
        briefing_index.sqlite_readonly_engine = _immutable_engine
    route_in_process(log_mcp)
    return log_mcp


def serve(locked: Locked, stdin=sys.stdin, stdout=sys.stdout) -> None:
    for line in stdin:
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            reply: dict[str, Any] | None = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            reply = locked.handle(payload) if isinstance(payload, dict) else None
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()


def main() -> None:
    ap = argparse.ArgumentParser(description="as_of より後を返さない、本番 kabukpi MCP と同じ形の読み取り専用 MCP（stdio）")
    ap.add_argument("--as-of", default=None, help="締切（JST。例 2026-08-13T15:29）。省略すると --run-id の実行の締切")
    ap.add_argument("--db", type=Path, required=True, help="stock.db（読み取り専用で開く）")
    ap.add_argument("--share", type=Path, required=True, help="共有データ（corpus/corpus.db・corpus/briefings.db・briefing/）")
    ap.add_argument("--immutable", action="store_true", help="読み取り専用の共有フォルダ（sshfs）の SQLite を immutable で開く")
    ap.add_argument("--forecast-db", type=Path, default=None, help="呼んだツールを forecast_reads に書く forecasts.db")
    ap.add_argument("--run-id", default=None)
    args = ap.parse_args()
    ledger = forecast_db.open_db(args.forecast_db) if args.forecast_db and args.run_id else None
    if args.as_of is None and ledger is None:
        ap.error("--as-of か、--forecast-db と --run-id が要る")
    as_of = args.as_of or forecast_db.running_as_of(ledger, args.run_id)
    m = open_production(args.db, args.share, immutable=args.immutable)
    prices = None
    if ledger is not None and forecast_db.run_condition(ledger, args.run_id) == PRICE_CONDITION:
        prices = sqlite3.connect(f"file:{args.db.resolve().as_posix()}?mode=ro", uri=True)
    serve(Locked(m, parse_as_of(as_of), ledger, args.run_id, prices))


if __name__ == "__main__":
    main()
