from __future__ import annotations

from datetime import date
from typing import Any

from app.fin_model.authors import parse_author

LIST_PATH = "/api/ranking/limit-reasons"
TOOL_NAMES = ("limit_reason_list", "limit_reason_put", "limit_reason_delete")
SIDES = ("upper", "lower")
SIDE_LABELS = {"upper": "S高", "lower": "S安"}


def _iso_date(raw: object, field: str = "date") -> str:
    if not isinstance(raw, str) or len(raw) != 10:
        raise ValueError(f"引数 {field} は YYYY-MM-DD で書く")
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError as exc:
        raise ValueError(f"引数 {field} は YYYY-MM-DD で書く") from exc


def list_params(args: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if args.get("date") is not None:
        params["date"] = _iso_date(args["date"])
    if "missing_only" in args:
        if not isinstance(args["missing_only"], bool):
            raise ValueError("引数 missing_only は true か false で書く")
        params["missing_only"] = str(args["missing_only"]).lower()
    return params


def put_body(code5: str, args: dict[str, Any]) -> dict[str, Any]:
    day = _iso_date(args.get("date"))
    reason = args.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("limit_reason_put の引数 reason に、理由の要約（200 字までの文字列）を渡す")
    parse_author(args)
    out: dict[str, Any] = {
        "code": code5,
        "date": day,
        "reason": reason,
        "author_ai": args["author_ai"],
    }
    if "author_version" in args:
        out["author_version"] = args["author_version"]
    if "sources" in args:
        if not isinstance(args["sources"], list):
            raise ValueError("引数 sources は [{title, url, date?, note?}] の配列で渡す")
        out["sources"] = args["sources"]
    if "side" in args:
        if args["side"] not in SIDES:
            raise ValueError("引数 side は upper か lower で書く")
        out["side"] = args["side"]
    if "dry_run" in args:
        if not isinstance(args["dry_run"], bool):
            raise ValueError("引数 dry_run は true か false で書く")
        out["dry_run"] = args["dry_run"]
    return out


def delete_path(raw_id: object) -> str:
    if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id < 1:
        raise ValueError("引数 id は limit_reason_list の reason_id（1 以上の整数）で書く")
    return f"{LIST_PATH}/{raw_id}"


def _clean(text: object) -> str:
    return " ".join(str(text or "").split())


def list_text(payload: dict[str, Any]) -> str:
    day = payload.get("date")
    if not day:
        return "日足のデータがまだ無い"
    rows = payload.get("rows") or []
    if not rows:
        return f"{day} の対象銘柄は無い"
    head = "side\tcode\tname\tmarket\tsector\tclose\tchg_pct\treason_id\tauthor_ai\treason\tdisclosures"
    lines = [f"{day} ストップ高・ストップ安（{len(rows)} 件）", head]
    for r in rows:
        discs = " / ".join(
            f"{d['disclosure_no']}({d.get('disclosed_at') or ''}) {_clean(d.get('title'))}"
            for d in (r.get("disclosures") or [])[:5]
        )
        pct = "" if r.get("chg_pct") is None else f"{r['chg_pct']:+.2f}%"
        close = "" if r.get("close") is None else f"{r['close']:g}"
        lines.append("\t".join([
            SIDE_LABELS.get(r["side"], r["side"]),
            r["code"],
            _clean(r.get("name")),
            _clean(r.get("market")),
            _clean(r.get("sector33")),
            close,
            pct,
            "" if r.get("reason_id") is None else str(r["reason_id"]),
            _clean(r.get("reason_author")),
            _clean(r.get("reason")),
            discs,
        ]))
    return "\n".join(lines)
