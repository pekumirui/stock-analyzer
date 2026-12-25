from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlencode

from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response, StreamingResponse

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import oauth
from earnings_tools import _str_list
from model_tools import reject_unknown_args

from app.bulk.datasets import DATASETS
from app.bulk.files import UNDATED, BulkFile, Period, built_at, list_files, parse_key, parse_span
from app.paper_trade import accounts

DOWNLOAD_PATH = "/analyst/bulk"
DOWNLOAD_READ = "bulk_download"
SIGNING_KEY = "bulk"
URL_TTL = 300
MAX_KEYS = 50
CHUNK = 1 << 20
_EXPIRES_RE = re.compile(r"[0-9]{1,12}")
REFUSED = "この URL は使えない（期限切れ・書き換え・ファイルの作り直しのどれか）。bulk_get で取り直す\n"
NO_STORE = {"Cache-Control": "private, no-store, no-transform", "Cloudflare-CDN-Cache-Control": "no-store"}


@dataclass(frozen=True)
class Files:
    root: Path
    ledger: Path
    grants: Path


@dataclass(frozen=True)
class Context:
    files: Files
    base: str
    account_id: str


def _dataset(raw: Any) -> str:
    name = str(raw).strip().strip("/")
    if name not in DATASETS:
        raise ValueError(f"dataset は {'、'.join(DATASETS)} のどれか: {raw!r}")
    return name


def _shown(file: BulkFile) -> dict[str, Any]:
    return {"Key": file.key, "LastModified": file.last_modified, "Size": file.size}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def tool_bulk_list(ctx: Context, args: dict[str, Any]) -> str:
    if not args.get("dataset") and not args.get("date"):
        raise ValueError("dataset か date のどちらかを渡す")
    if args.get("date") and (args.get("from") or args.get("to")):
        raise ValueError("date と from・to は一緒に使えない")
    if not args.get("dataset") and (args.get("from") or args.get("to")):
        raise ValueError("from・to は dataset と一緒に使う")
    names = [_dataset(args["dataset"])] if args.get("dataset") else list(DATASETS)
    if args.get("date"):
        span = parse_span(args["date"], "date")
    else:
        span = Period(
            parse_span(args["from"], "from").first if args.get("from") else None,
            parse_span(args["to"], "to").last if args.get("to") else None,
        )
    root = ctx.files.root
    return _json({
        "data": [_shown(f) for f in list_files(root, names, *span)],
        "datasets": {
            name: {"about": DATASETS[name].about, "CheckedAt": built_at(root, name), "columns": DATASETS[name].columns}
            for name in names
        },
    })


def _wanted(ctx: Context, args: dict[str, Any]) -> BulkFile:
    key, dataset, day = (args.get(k) for k in ("key", "dataset", "date"))
    if bool(key) == bool(dataset and day) or (key and (dataset or day)):
        raise ValueError("key か、dataset と date の組のどちらかを渡す")
    if key:
        parsed = parse_key(str(key))
        found = [f for f in list_files(ctx.files.root, [parsed.dataset], *parsed.period) if f.key == key] if parsed else []
    else:
        span = parse_span(day, "date")
        found = [f for f in list_files(ctx.files.root, [_dataset(dataset)], *span) if f.period != UNDATED]
    if not found:
        raise ValueError("そのファイルは無い。bulk_list で Key を確かめる")
    if len(found) > 1:
        raise ValueError(f"当てはまるファイルが {len(found)} 個ある。今月は日ごとのファイルなので、日付まで渡すか key で選ぶ")
    return found[0]


def _signature(files: Files, key: str, account_id: str, expires: int, size: int, mtime_ns: int) -> str:
    message = json.dumps([DOWNLOAD_PATH, key, account_id, expires, size, mtime_ns]).encode()
    return hmac.new(oauth.OAuthStore(files.grants).signing_key(SIGNING_KEY), message, hashlib.sha256).hexdigest()


def _signed(ctx: Context, file: BulkFile) -> dict[str, Any]:
    expires = int(time.time()) + URL_TTL
    query = urlencode({
        "key": file.key, "account": ctx.account_id, "expires": expires,
        "signature": _signature(ctx.files, file.key, ctx.account_id, expires, file.size, file.mtime_ns),
    })
    return {"url": f"{ctx.base}{DOWNLOAD_PATH}?{query}", **_shown(file)}


def tool_bulk_get(ctx: Context, args: dict[str, Any]) -> str:
    keys = list(dict.fromkeys(_str_list(args.get("keys"), "keys")))
    if not keys:
        return _json(_signed(ctx, _wanted(ctx, args)))
    if any(args.get(k) for k in ("key", "dataset", "date")):
        raise ValueError("keys は key・dataset・date と一緒に使えない")
    if len(keys) > MAX_KEYS:
        raise ValueError(f"keys は {MAX_KEYS} 個まで（{len(keys)} 個渡された）")
    found, missing = [], []
    for key in keys:
        try:
            found.append(_wanted(ctx, {"key": key}))
        except ValueError:
            missing.append(key)
    if missing:
        raise ValueError(f"無いファイルがある: {'、'.join(missing)}。bulk_list で Key を確かめる")
    return _json({"data": [_signed(ctx, file) for file in found]})


_DATASET = {"type": "string", "enum": list(DATASETS), "description": "データの種類。bulk_list の応答に列の説明が付く"}
_SPAN = "YYYY-MM, YYYYMM, YYYY-MM-DD, YYYYMMDD のどれか"

TOOLS: dict[str, tuple[str, dict[str, Any], Callable[[Context, dict[str, Any]], str]]] = {
    "bulk_list": (
        (
            "全銘柄の過去のデータを、まとめて取れるファイルの一覧と、列の説明を返す。J-Quants の一括ファイル（/bulk/list）と同じ形で、J-Quants に無いデータだけを置く。\n"
            "fins/financials 財務 3 表の標準科目、fins/segments セグメント、fins/forecast-ranges レンジで出た会社予想、monthly/values 月次、"
            "td/list 適時開示の一覧、edinet/major-shareholders 大株主、edinet/large-volume-shareholders 大量保有報告書、edinet/buybacks 自己株券買付状況報告書。\n"
            "dataset（と from・to）か date を渡す。返す data は Key・LastModified・Size、datasets は種類ごとの説明（about）と列（columns）。"
            "過去の月は 1 か月 1 ファイル、今月は 1 日 1 ファイルで、月と日は「読めるようになった日」で切る。その日が分からない行は undated のファイルに入り、期間によらず一覧に出る。\n"
            "中身は毎日 0 時台に、過去の月も含めて作り直す。その日の開示は翌日に入る。訂正などで中身が変わったファイルは LastModified が新しくなる。"
            "CheckedAt は、中身が最新か最後に確かめた時刻。\n"
            "株価・決算サマリー・銘柄一覧・信用残高・空売りなど、J-Quants の一括ファイルにあるものは J-Quants から取り、日付と Code でつなぐ。"
        ),
        {
            "type": "object",
            "properties": {
                "dataset": _DATASET,
                "date": {"type": "string", "description": f"その日か月のファイル。dataset を省くと全部の種類。{_SPAN}"},
                "from": {"type": "string", "description": f"期間の初め。dataset と一緒に使う。{_SPAN}"},
                "to": {"type": "string", "description": f"期間の終わり。dataset と一緒に使う。{_SPAN}"},
            },
        },
        tool_bulk_list,
    ),
    "bulk_get": (
        (
            "bulk_list のファイルを取る URL を返す。key か、dataset と date の組を渡す。"
            f"2 つ以上は keys に Key を並べると 1 回で取れる（{MAX_KEYS} 個まで。data に url が並ぶ）。期限は 5 分で、期限の中に取り始める。切れたら呼び直す。\n"
            "URL は認証なしで取れるので、人に渡さない。中身は csv.gz（UTF-8、カンマ区切り、1 行目が見出し）。"
            "取り方: curl -o x.csv.gz '<url>'。Python の urllib は 403 で止められる（pandas.read_csv に URL を直接渡すのも同じ）ので、curl か requests で保存してから読む。\n"
            "読み方: pandas.read_csv(\"x.csv.gz\", dtype={\"Code\": str, \"DiscNo\": str, \"DocTypeCode\": str})。"
            "Code と DiscNo は文字として読む（英字入りの銘柄がある）。"
        ),
        {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "bulk_list の Key"},
                "keys": {"type": "array", "items": {"type": "string"}, "description": f"bulk_list の Key を {MAX_KEYS} 個まで"},
                "dataset": {"type": "string", "enum": list(DATASETS), "description": "データの種類。date と一緒に使う"},
                "date": {"type": "string", "description": f"dataset と一緒に使う。{_SPAN}"},
            },
        },
        tool_bulk_get,
    ),
}
ANALYST_TOOLS: frozenset[str] = frozenset({"bulk_list", "bulk_get"})
INSTRUCTIONS = (
    "## 一括ファイル\n"
    "bulk_list, bulk_get\n"
    "全銘柄の過去でルールを試すときは、1 銘柄ずつ呼ばずに bulk_list でファイルを探し、bulk_get の URL から取って手元で計算する。"
    "株価など J-Quants の一括ファイルにあるものは置いていない。"
)


def tools() -> list[dict[str, Any]]:
    return [
        {"name": name, "description": about, "inputSchema": schema,
         "annotations": {"readOnlyHint": True, "openWorldHint": False}}
        for name, (about, schema, _) in TOOLS.items()
    ]


def call(ctx: Context, name: str, args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    _, schema, run = TOOLS[name]
    try:
        reject_unknown_args(name, schema, args)
        return [{"type": "text", "text": run(ctx, args)}], False
    except ValueError as exc:
        return [{"type": "text", "text": str(exc)}], True


def _chunks(fh: IO[bytes]) -> Iterator[bytes]:
    with fh:
        while chunk := fh.read(CHUNK):
            yield chunk


def _open_signed(files: Files, request: Request) -> tuple[str, str, IO[bytes]] | None:
    q = request.query_params
    key, account_id, expires = q.get("key", ""), q.get("account", ""), q.get("expires", "")
    if parse_key(key) is None or not _EXPIRES_RE.fullmatch(expires) or int(expires) < time.time():
        return None
    try:
        fh = (files.root / key).open("rb")
    except FileNotFoundError:
        return None
    st = os.fstat(fh.fileno())
    want = _signature(files, key, account_id, int(expires), st.st_size, st.st_mtime_ns)
    if hmac.compare_digest(want.encode(), q.get("signature", "").encode()) and accounts.is_active(files.ledger, account_id):
        return key, account_id, fh
    fh.close()
    return None


def download(files: Files) -> Callable[[Request], Response]:
    def endpoint(request: Request) -> Response:
        opened = _open_signed(files, request)
        if opened is None:
            return PlainTextResponse(REFUSED, status_code=403, headers=NO_STORE)
        key, account_id, fh = opened
        size = os.fstat(fh.fileno()).st_size
        headers = {
            **NO_STORE, "Content-Length": str(size),
            "Content-Disposition": f'attachment; filename="{key.rpartition("/")[2]}"',
        }
        if request.method == "HEAD":
            fh.close()
            return Response(headers=headers, media_type="application/gzip")
        accounts.log_read(files.ledger, account_id, DOWNLOAD_READ, {"key": key, "size": size}, False, 0)
        return StreamingResponse(_chunks(fh), headers=headers, media_type="application/gzip")

    return endpoint
