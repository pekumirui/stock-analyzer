from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request

_MCP_DIR = Path(__file__).resolve().parent
_ROOT = _MCP_DIR.parent
for _path in (_MCP_DIR, _ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import log_mcp
import oauth
from sqlalchemy.engine import Engine

from app.db import sqlite_readonly_engine
from app.paper_trade import accounts, orders, views
from app.paper_trade import db as paper_db
from app.paper_trade.market import Market
from app.paper_trade.schedule import JST
from app.share_paths import share_path

SERVER_NAME = "stock-analyzer-paper"
AUDIENCE = "paper"
HOST = "127.0.0.1"
PORT = int(os.environ.get("PAPER_MCP_PORT", "8012"))
INSTRUCTIONS = (
    "日本株のペーパートレード口座（現物と制度信用。特定口座の源泉徴収あり）。株価や決算は分析用 MCP で読み、ここでは注文と口座の照会だけをする。\n"
    "注文は対象営業日の当日限り。前営業日 15:25〜当日 8:59:59 と昼休み 11:30〜12:29:59 に受けた注文は、その寄り（9:00 / 12:30）の"
    "1 分足から約定を始め、それまで取り消せる。場中（9:00〜11:29:59、12:30〜15:24:59）に受けた注文は次の分の足から約定を始め、取り消せない。"
    "15:25 以降は翌営業日の注文になる。\n"
    "約定は夜間精算が 1 分足の出来高の一部（口座の参加率）を順に割り当てて決め、スリッページを足す。約定・受渡・税・配当は夜間精算で口座に入る。"
    "当日の買いの株は夜間精算のあとに売れ、売りの代金は夜間精算のあとに使える（差金決済の禁止）。"
    "信用も同じで、当日の建玉の返済も、返済で空く保証金も、夜間精算のあと。\n"
    "約定に要る株価か規制のデータが欠けると、口座の精算はその日で止まり、データがそろった夜にその日からやり直す。"
    "待つ間はその日のどの注文も約定せず、拘束も外れない。\n"
    "買いと売りは 100 株単位。分割・併合でできた 100 株未満の端株は、その株数を含めて売れる（信用の返済も同じ）。\n"
    "分割・併合は権利落ち日の夜間精算で株数に反映する。前日までに受けた権利落ち日の注文は失効する。保有か建玉のある銘柄は、その精算より前に受けた"
    "後の営業日の注文も失効する（理由は list_orders の closed_reason）。併合の権利落ち日に受けた注文は、拘束も株数も併合の前のまま数えるので、"
    "約定が減るか 0 株になることがある。\n"
    "\n"
    "## 制度信用\n"
    "- 買建（margin_long）は貸借区分が 貸借 か 信用 の銘柄、空売り（margin_short）は 貸借 だけ。空売りの候補は、分析用 MCP の stock_find に "
    "shortable: true を渡して探す（規制と逆日歩も出る）\n"
    "- 保証金率は 30%。増担は 1 次 50%（うち現金 20%）・2 次 70%（うち現金 40%）・3 次 90%（うち現金 60%）で、4 次は新規が不可。"
    "売り禁は空売りの新規だけが不可。返済は規制中でも出せる\n"
    "- 規制は夜間精算でもう一度見るので、発注が通っても約定しないか減ることがある。理由は list_orders の closed_reason\n"
    "- 受入保証金は 現金−約定待ちの現物買い＋現物の時価の 80%−建玉の評価損−経過した費用。評価益は足さない。30 万円に届かないか、現金の余力が負なら新規は不可\n"
    "- 同じ日・同じ銘柄の空売りの新規が合計 51 単元（5,100 株）以上になると、その全部に価格規制がかかる。成行は不可。指値は、前日の終値の 90% "
    "以下なら約定しない。株価がそこまで下げた後は翌営業日の大引けまで、代わりに、直近の値段より高い指値（上昇局面なら同じ値段も）だけが約定する\n"
    "- 費用は、買建が金利 年 2.8%、空売りが貸株料 年 1.15%。逆日歩は空売りが払い買建が受け取る。額は前もって分からない\n"
    "- 権利付最終日の引けに建玉があると、配当の 84.685% を買建は受け取り、空売りは払う（配当落調整金）\n"
    "- 大引けの維持率が 20% を割ると追証。翌営業日の寄付きから全部の建玉を成行で返済し、注文では止められない。"
    "建玉が無くなるまで、現物の買いと信用の新規は不可\n"
    "- 建玉の期日は建日の 6 か月後。残っていれば、その日の寄付きから成行で返済する"
)

ORDER_STATUS = ("open", "pending_data", "filled", "expired", "cancelled")


@dataclass(frozen=True)
class Context:
    paper: Engine
    market: Market
    account_id: str
    now: Callable[[], datetime]


def _since(raw: Any) -> date | None:
    if raw in (None, ""):
        return None
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        raise ValueError(f"since は YYYY-MM-DD: {raw!r}") from None


def _limit(raw: Any, default: int, top: int) -> int:
    if raw in (None, ""):
        return default
    if type(raw) is not int or not 1 <= raw <= top:
        raise ValueError(f"limit は 1〜{top} の整数: {raw!r}")
    return raw


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1)


def tool_get_account_summary(ctx: Context, _args: dict[str, Any]) -> str:
    return _json(views.summary(ctx.paper, ctx.market, ctx.account_id, ctx.now()))


def tool_get_positions(ctx: Context, _args: dict[str, Any]) -> str:
    account = ctx.paper, ctx.market, ctx.account_id, ctx.now()
    return _json(views.positions(*account) + views.lots(*account))


def tool_place_order(ctx: Context, args: dict[str, Any]) -> str:
    limit = args.get("limit_price")
    request = orders.OrderRequest(
        code=str(args.get("code") or ""), side=str(args.get("side") or ""), qty=args.get("qty"),
        order_type=str(args.get("order_type") or ""), limit_price=limit if limit not in (None, "") else None,
        reason=str(args.get("reason") or ""), trade_type=str(args.get("trade_type") or "cash"),
    )
    return _json(orders.place(ctx.paper, ctx.market, ctx.account_id, request, ctx.now()))


def tool_cancel_order(ctx: Context, args: dict[str, Any]) -> str:
    order_id = args.get("order_id")
    if type(order_id) is not int:
        raise ValueError(f"order_id は整数: {order_id!r}")
    return _json(orders.cancel(ctx.paper, ctx.account_id, order_id, ctx.now()))


def tool_list_orders(ctx: Context, args: dict[str, Any]) -> str:
    status = args.get("status") or None
    return _json(views.orders(ctx.paper, ctx.account_id, status, _since(args.get("since")), _limit(args.get("limit"), 50, 500)))


def tool_list_cash_ledger(ctx: Context, args: dict[str, Any]) -> str:
    return _json(views.ledger(ctx.paper, ctx.account_id, _since(args.get("since")), _limit(args.get("limit"), 100, 1000)))


def tool_get_nav_history(ctx: Context, args: dict[str, Any]) -> str:
    return _json(views.nav_history(ctx.paper, ctx.market, ctx.account_id, _since(args.get("since")), _limit(args.get("limit"), 250, 2000)))


_SINCE = {"type": "string", "description": "YYYY-MM-DD。この日以降だけ"}
NO_ARGS: dict[str, Any] = {"type": "object", "properties": {}}

TOOLS: dict[str, tuple[str, dict[str, Any], Callable[[Context, dict[str, Any]], str]]] = {
    "get_account_summary": (
        (
            "口座の現金残高・拘束中の買付代金・買付余力・保有の時価（直近の終値）・総資産（NAV）、今年の実現損益・配当・源泉徴収税額、"
            "最後に精算した日の開設来リターンと TOPIX（配当なし）・年率の超過リターン・最大ドローダウン。"
            "年率は開設から 1 年までは年率にせず期間の差をそのまま出す。"
            "名前に _tr の付く項目は配当込みTOPIX との比較で、NAV は受け取った配当を含むので対等な比較はこちら。配当込みの終値がまだ無い日は null。\n"
            "attribution は、最後に精算した日の excess_return_tr（配当込みTOPIX との差）を原因で分けた内訳で、exposure + selection は excess_return_tr に等しい。"
            "exposure は市場への投資量による分（余った現金・レバレッジ・空売り）で、前の日の大引けの持ち高（現物＋買建−空売り）と、初期資金を全額指数に置いた場合との差に、指数の騰落を掛けて数える。"
            "selection は残りの、銘柄選択による分。その日に買った株のその日の値動き、売買のスリッページ・費用・税、指数より大きく動く株や動かない株を持った効果も入る。"
            "配当は決算短信のあとに入金されるので、権利落ちから入金までは、その配当の分だけ selection が低く出る。"
            "短い期間の selection はほとんどが偶然のぶれ。"
            "days は精算した日数、average_net_ratio は大引けの net ÷ NAV の平均（NAV が 0 以下の日があれば null）、"
            "selection_volatility は日々の selection のぶれの年率（20 日分たまるまでと、NAV が 0 以下の日があれば null）。"
            "配当込みの終値が基準日か最後に精算した日に無ければ、attribution は null。\n"
            "margin は信用の状態。margin_call は追証中か、maintenance_ratio は維持率（deposit ÷ contract_value。建玉が無ければ null）、"
            "deposit は受入保証金、substitute は代用の評価額（掛目を掛けたあと）、required_margin は建玉の必要保証金、reserved_margin は約定待ちの新規の拘束、"
            "margin_power は委託保証金余力、required_cash・reserved_margin_cash はそのうち現金の分、cash_power は現金の余力、"
            "opening_capacity は増担でない銘柄を新規に建てられる代金の目安（空売りと成行はストップ高で数える。追証中・受入保証金が 30 万円未満・現金の余力が負なら 0）。"
            "difference は建玉の評価損益、costs は経過した金利・貸株料・逆日歩、margin_pnl はその差引。"
            "long_value（現物＋買建）・short_value（空売り）・gross・net は時価の円、gross_ratio・net_ratio は NAV に対する比。"
            "追証は、約定待ちの注文を引かずに大引けで数えた維持率（last_settled の maintenance_ratio）で決まる。"
        ),
        NO_ARGS,
        tool_get_account_summary,
    ),
    "get_positions": (
        (
            "現物の保有（trade_type が cash。コード・銘柄名・株数・売却可能株数（未約定の売りを引いた数）・平均取得単価・直近の終値・評価額・含み損益と率）と、"
            "信用の建玉（margin_long・margin_short。1 行が 1 回の新規）。"
            "建玉の closable は未約定の返済を引いた返済可能株数、due_date は期日、entry_price は建単価、difference は評価損益、carry は経過した金利か貸株料、"
            "premium は逆日歩（受取が正）、unrealized は difference − carry + premium。返済は建日の古い順に当たる。"
            "分割・併合の権利落ち日は、夜間精算まで株数も終値も反映の前の単位で出す。"
        ),
        NO_ARGS,
        tool_get_positions,
    ),
    "place_order": (
        (
            "新規の注文。内国株の普通株だけ。100 株単位（端株の売りと返済はその株数を含めて）。\n"
            "trade_type と side の組: cash は buy=現物買・sell=現物売、margin_long は buy=信用の新規買い・sell=その返済、"
            "margin_short は sell=空売りの新規・buy=その買い戻し。\n"
            "現物の買いは発注のときに代金を拘束する（指値は 指値×株数、成行は 直近の終値のストップ高×株数、どちらもスリッページ分を足す）。"
            "現物の売りは保有から未約定の売りを引いた株数まで。当日の買いの株と売りの代金は夜間精算のあとに使える（差金決済の禁止）。\n"
            "信用の新規は 想定代金×保証金率 を拘束する。想定代金は、買いの指値が 指値×株数、買いの成行と空売りがストップ高×株数"
            "（空売りの指値がストップ高より高ければ指値）に、スリッページ分を足したもの。返す margin_rate が適用した保証金率、reserved_margin が拘束額、"
            "reserved_margin_cash がそのうち現金の分。返済は建玉から未約定の返済を引いた株数まで（get_positions の closable）。"
            "建玉か約定待ちの新規がある間、現物の買いは委託保証金余力と現金の余力の小さいほうの範囲で、委託保証金余力が負になる現物の売りは受けない。\n"
            "reason に売買の根拠を書く。返す session_date が対象営業日、start_at が約定を始める 1 分足、cancel_until が取消の期限（null は取り消せない）。"
        ),
        {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "4 字か 5 字の銘柄コード（7203・72030・262A0）"},
                "trade_type": {"type": "string", "enum": list(paper_db.TRADE_TYPES), "default": "cash",
                               "description": "cash 現物（省略時）、margin_long 信用買い、margin_short 空売り"},
                "side": {"type": "string", "enum": ["buy", "sell"]},
                "qty": {"type": "integer", "description": "株数"},
                "order_type": {"type": "string", "enum": ["market", "limit"]},
                "limit_price": {"type": "number", "description": "指値（円）。limit のときだけ"},
                "reason": {"type": "string", "description": "売買の根拠"},
            },
            "required": ["code", "side", "qty", "order_type", "reason"],
        },
        tool_place_order,
    ),
    "cancel_order": (
        "未約定の注文を取り消す。取消の期限（cancel_until）を過ぎた注文と、場中に受けた注文、強制決済の注文（origin が margin_call・due）は取り消せない。",
        {"type": "object", "properties": {"order_id": {"type": "integer"}}, "required": ["order_id"]},
        tool_cancel_order,
    ),
    "list_orders": (
        (
            "注文の一覧と約定の明細（新しい順）。status は open（約定待ち）・pending_data（株価か規制のデータが無く精算待ち。"
            "同じ日のほかの注文も、open のまま一緒に待つ）・filled・expired（失効。一部約定を含む）・cancelled。origin は agent（自分の発注）・margin_call（追証の強制決済）・due（期日の強制決済）。"
            "closed_reason は、規制・信用の拘束の不足・追証・期日・分割や併合で、失効した・減った・取り消された理由。"
            "引けの失効と、前日までに受けた権利落ち日の注文の失効では null。reserved_ の額は発注のときの値で、効くのは約定待ちの間だけ。"
        ),
        {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": list(ORDER_STATUS)},
                "since": {"type": "string", "description": "YYYY-MM-DD。対象営業日がこの日以降"},
                "limit": {"type": "integer", "description": "1-500、既定 50"},
            },
        },
        tool_list_orders,
    ),
    "list_cash_ledger": (
        (
            "現金の台帳（新しい順）。kind は deposit・buy・sell・dividend・tax_withheld・tax_refund・liquidation・cash_in_lieu など。"
            "信用は margin_settlement（返済の差金）・margin_interest（買建の金利）・stock_loan（空売りの貸株料）・lending_premium（逆日歩）・"
            "dividend_adjustment（配当落調整金）。信用の新規は現金を動かさない。"
        ),
        {"type": "object", "properties": {"since": _SINCE, "limit": {"type": "integer", "description": "1-1000、既定 100"}}},
        tool_list_cash_ledger,
    ),
    "get_nav_history": (
        (
            "精算した営業日ごとの総資産（NAV）・現金・時価・TOPIX 終値・開設来リターン・TOPIX のリターン・年率の超過リターン・最大ドローダウン（古い順）。"
            "nav は cash + market_value（現物）+ margin_pnl（建玉の評価損益。費用を引いたあと）。"
            "margin_long_value・margin_short_value は建玉の時価、maintenance_ratio は大引けの維持率、margin_call は追証。"
            "名前に _tr の付く項目は配当込みTOPIX、付かない項目は配当なしの TOPIX との比較。NAV は受け取った配当を含むので、対等な比較は _tr のほう。"
        ),
        {"type": "object", "properties": {"since": _SINCE, "limit": {"type": "integer", "description": "1-2000、既定 250"}}},
        tool_get_nav_history,
    ),
}
WRITES = {"place_order": {"destructiveHint": False, "idempotentHint": False},
          "cancel_order": {"destructiveHint": True, "idempotentHint": True}}


def tools() -> list[dict[str, Any]]:
    return [
        {"name": name, "description": desc, "inputSchema": schema,
         "annotations": {"readOnlyHint": name not in WRITES, **WRITES.get(name, {}), "openWorldHint": False}}
        for name, (desc, schema, _) in TOOLS.items()
    ]


def call(ctx: Context, name: str, args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    spec = TOOLS.get(name)
    if spec is None:
        return [{"type": "text", "text": f"unknown tool: {name}"}], True
    try:
        return [{"type": "text", "text": spec[2](ctx, args)}], False
    except ValueError as exc:
        return [{"type": "text", "text": str(exc)}], True


def server(ctx: Context) -> log_mcp.Server:
    return log_mcp.Server(SERVER_NAME, log_mcp.SERVER_VERSION, tools,
                          lambda name, args: call(ctx, name, args if isinstance(args, dict) else {}),
                          lambda: INSTRUCTIONS)


def _now() -> datetime:
    return datetime.now(JST)


def create_app(app_dir: Path, market: Market | None = None, now: Callable[[], datetime] = _now) -> Starlette:
    ledger = paper_db.db_path(app_dir)
    grants = oauth.db_path(app_dir)
    market = market or Market(sqlite_readonly_engine(log_mcp.db_file()), share_path("intraday") / "1m")

    def account_of(token: str) -> str | None:
        direct = accounts.account_for_token(ledger, token)
        if direct is not None:
            return direct
        granted = oauth.verify(token, AUDIENCE, grants) if token else None
        return granted if granted is not None and accounts.is_active(ledger, granted) else None

    def server_for(request: Request) -> log_mcp.Server | None:
        account_id = account_of(oauth.extract_token(request))
        return None if account_id is None else server(Context(paper_db.open_engine(ledger), market, account_id, now))

    endpoint = log_mcp.mcp_endpoint(server_for, AUDIENCE)
    return Starlette(routes=log_mcp.mcp_routes(oauth.RESOURCE_PATHS[AUDIENCE], endpoint))


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(log_mcp.app_dir()), host=HOST, port=PORT, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
