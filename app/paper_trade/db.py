from __future__ import annotations

import os
from functools import cache
from pathlib import Path

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import declarative_base

from app.db import apply_sqlite_pragmas, sqlite_engine_kwargs, sqlite_readonly_engine
from app.models import JstDateTime

DEFAULT_DB = Path("data") / "paper_trade" / "paper_trade.db"
TRADE_TYPES = ("cash",)
SIDES = ("buy", "sell")
ORDER_TYPES = ("market", "limit")
ACCOUNT_STATES = ("active", "suspended")
OPEN_ORDER_STATES = ("open", "pending_data")
ORDER_STATES = (*OPEN_ORDER_STATES, "filled", "expired", "cancelled")
CASH_IN = ("deposit", "sell", "dividend", "tax_refund", "liquidation", "cash_in_lieu")
CASH_OUT = ("withdrawal", "buy", "tax_withheld")
ACTION_KINDS = ("split", "consolidation", "liquidation")

Base = declarative_base()


def _choice(*values: str) -> Enum:
    return Enum(*values, native_enum=False, create_constraint=True, validate_strings=True, length=max(map(len, values)))


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _account() -> Column:
    return Column(String(64), ForeignKey("pt_accounts.account_id"), nullable=False)


def _code() -> Column:
    return Column(String(5), nullable=False, comment="5 字の銘柄コード")


def _trade_type(primary_key: bool = False) -> Column:
    return Column(_choice(*TRADE_TYPES), nullable=False, default="cash", primary_key=primary_key,
                  comment="cash は現物。信用を足すときに値を増やす")


class Account(Base):
    __tablename__ = "pt_accounts"
    __table_args__ = (
        CheckConstraint("length(token_hash) = 64", name="token_is_sha256"),
        CheckConstraint("initial_cash > 0", name="initial_cash_positive"),
        CheckConstraint("slippage_bps >= 0", name="slippage_not_negative"),
        CheckConstraint("participation_rate > 0 AND participation_rate <= 1", name="participation_in_range"),
        CheckConstraint("benchmark_close > 0", name="benchmark_positive"),
        CheckConstraint("benchmark_date <= opened_date", name="benchmark_not_after_opening"),
        {"comment": "ペーパートレードの口座。現金残高は pt_cash_ledger の合計"},
    )
    account_id = Column(String(64), primary_key=True)
    name = Column(Text, nullable=False)
    token_hash = Column(String(64), nullable=False, unique=True, comment="口座トークンの SHA-256。トークンそのものは持たない")
    status = Column(_choice(*ACCOUNT_STATES), nullable=False, default="active")
    initial_cash = Column(Integer, nullable=False, comment="初期資金（円）")
    slippage_bps = Column(Float, nullable=False, default=5.0)
    participation_rate = Column(Float, nullable=False, default=0.10, comment="1 分足の出来高のうち約定に使える割合")
    opened_date = Column(Date, nullable=False, comment="開設日")
    benchmark_date = Column(Date, nullable=False, comment="基準にした TOPIX 終値の日。開設日以前で最新の営業日")
    benchmark_close = Column(Float, nullable=False, comment="基準の TOPIX 終値")
    created_at = Column(JstDateTime, nullable=False)
    token_issued_at = Column(JstDateTime, nullable=False)


class Order(Base):
    __tablename__ = "pt_orders"
    __table_args__ = (
        CheckConstraint("length(code) = 5", name="code_5"),
        CheckConstraint("qty > 0", name="qty_positive"),
        CheckConstraint("(order_type = 'limit') = (limit_price IS NOT NULL)", name="limit_price_iff_limit"),
        CheckConstraint("limit_price IS NULL OR limit_price > 0", name="limit_price_positive"),
        CheckConstraint("length(trim(reason)) > 0", name="reason_required"),
        CheckConstraint("start_at >= received_at", name="starts_after_receipt"),
        CheckConstraint("cancel_until IS NULL OR cancel_until < start_at", name="cancel_before_start"),
        CheckConstraint("reserved_cash >= 0 AND (side = 'buy' OR reserved_cash = 0)", name="reserve_only_buys"),
        CheckConstraint("filled_qty >= 0 AND filled_qty <= qty", name="filled_within_qty"),
        CheckConstraint("(filled_qty = 0) = (avg_fill_price IS NULL)", name="avg_price_iff_filled"),
        CheckConstraint(f"({_in('status', OPEN_ORDER_STATES)}) = (closed_at IS NULL)", name="closed_iff_final"),
        CheckConstraint("status != 'filled' OR filled_qty = qty", name="filled_is_whole"),
        CheckConstraint("status != 'expired' OR filled_qty < qty", name="expired_is_short"),
        CheckConstraint(f"NOT ({_in('status', (*OPEN_ORDER_STATES, 'cancelled'))}) OR filled_qty = 0",
                        name="unfilled_until_settled"),
        Index("ix_pt_orders_account_status", "account_id", "status"),
        Index("ix_pt_orders_session_status", "session_date", "status"),
        {"comment": "注文。対象営業日の当日限り。約定は夜間精算が pt_fills に書く"},
    )
    order_id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = _account()
    code = _code()
    trade_type = _trade_type()
    side = Column(_choice(*SIDES), nullable=False)
    order_type = Column(_choice(*ORDER_TYPES), nullable=False)
    qty = Column(Integer, nullable=False)
    limit_price = Column(Float)
    reason = Column(Text, nullable=False, comment="売買の根拠")
    received_at = Column(JstDateTime, nullable=False)
    session_date = Column(Date, nullable=False, comment="対象営業日（app/paper_trade/schedule.py の Window.session_date）")
    start_at = Column(JstDateTime, nullable=False, comment="消化を始める 1 分足（Window.start_at）")
    cancel_until = Column(JstDateTime, comment="取消できる最後の時刻（Window.cancel_until）。NULL は取消できない")
    reserved_cash = Column(Integer, nullable=False, default=0, comment="買いで拘束した金額（円）。売りは 0")
    status = Column(_choice(*ORDER_STATES), nullable=False, default="open",
                    comment="open 受付済み、pending_data 1 分足が無く保留、filled 全量約定、expired 引けで失効（一部約定を含む）、cancelled 取消")
    filled_qty = Column(Integer, nullable=False, default=0)
    avg_fill_price = Column(Float, comment="約定の受渡単価の加重平均")
    closed_at = Column(JstDateTime, comment="filled・expired・cancelled になった時刻")


class Fill(Base):
    __tablename__ = "pt_fills"
    __table_args__ = (
        UniqueConstraint("order_id", "bar_time", name="one_fill_per_bar"),
        CheckConstraint("qty > 0", name="qty_positive"),
        CheckConstraint("base_price > 0 AND price > 0", name="prices_positive"),
        {"comment": "1 分足ごとの約定（app/paper_trade/fill.py の Fill）"},
    )
    fill_id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(Integer, ForeignKey("pt_orders.order_id"), nullable=False)
    bar_time = Column(JstDateTime, nullable=False)
    qty = Column(Integer, nullable=False)
    base_price = Column(Float, nullable=False, comment="スリッページを当てる前の約定価格")
    price = Column(Float, nullable=False, comment="スリッページを当てた受渡単価")


class Position(Base):
    __tablename__ = "pt_positions"
    __table_args__ = (
        CheckConstraint("length(code) = 5", name="code_5"),
        CheckConstraint("qty > 0", name="qty_positive"),
        CheckConstraint("avg_cost >= 0", name="avg_cost_not_negative"),
        {"comment": "保有。0 株になったら行を消す（app/paper_trade/tax.py の Lot）"},
    )
    account_id = Column(String(64), ForeignKey("pt_accounts.account_id"), primary_key=True)
    code = Column(String(5), primary_key=True)
    trade_type = _trade_type(primary_key=True)
    qty = Column(Integer, nullable=False)
    avg_cost = Column(Integer, nullable=False, comment="総平均法に準ずる取得単価（円、切り上げ）")
    opened_date = Column(Date, nullable=False, comment="建日")


class TaxYear(Base):
    __tablename__ = "pt_tax_years"
    __table_args__ = (
        CheckConstraint("dividends >= 0 AND withheld >= 0", name="not_negative"),
        {"comment": "特定口座（源泉徴収あり）の暦年ごとの損益通算（app/paper_trade/tax.py の TaxYear）"},
    )
    account_id = Column(String(64), ForeignKey("pt_accounts.account_id"), primary_key=True)
    year = Column(Integer, primary_key=True)
    realized = Column(Integer, nullable=False, default=0, comment="実現譲渡損益（円）")
    dividends = Column(Integer, nullable=False, default=0, comment="配当所得（円、税引前）")
    withheld = Column(Integer, nullable=False, default=0, comment="源泉徴収済みの税額（円）")


class DividendRight(Base):
    __tablename__ = "pt_dividend_rights"
    __table_args__ = (
        CheckConstraint("qty > 0", name="qty_positive"),
        CheckConstraint("last_cum_date <= period_end", name="cum_before_record"),
        CheckConstraint("(per_share IS NULL) = (amount IS NULL) AND (amount IS NULL) = (paid_on IS NULL)",
                        name="paid_all_or_nothing"),
        CheckConstraint("per_share IS NULL OR (per_share >= 0 AND amount >= 0)", name="paid_not_negative"),
        {"comment": "権利付最終日の保有株数と、その期の配当の入金。主キーで同じ期の二重入金を防ぐ"},
    )
    account_id = Column(String(64), ForeignKey("pt_accounts.account_id"), primary_key=True)
    code = Column(String(5), primary_key=True)
    trade_type = _trade_type(primary_key=True)
    period_end = Column(Date, primary_key=True, comment="期末・四半期末")
    last_cum_date = Column(Date, nullable=False, comment="権利付最終日（app/paper_trade/corporate.py の last_cum_date）")
    qty = Column(Integer, nullable=False, comment="権利付最終日の大引けの保有株数")
    per_share = Column(Float, comment="決算短信の実績配当（円/株）")
    amount = Column(Integer, comment="入金した配当（円、税引前）")
    paid_on = Column(Date)


class CorporateAction(Base):
    __tablename__ = "pt_corporate_actions"
    __table_args__ = (
        UniqueConstraint("account_id", "code", "trade_type", "effective_date", "kind", name="once_per_day"),
        CheckConstraint("(kind = 'liquidation') = (price IS NOT NULL)", name="price_iff_liquidation"),
        CheckConstraint("(kind = 'liquidation') = (adj_factor IS NULL)", name="factor_iff_split"),
        CheckConstraint("adj_factor IS NULL OR adj_factor > 0", name="factor_positive"),
        CheckConstraint("kind != 'liquidation' OR qty_after = 0", name="liquidation_empties"),
        CheckConstraint("qty_before > 0 AND qty_after >= 0", name="qty_range"),
        {"comment": "分割・併合（daily_prices.adj_factor）と強制清算を保有に当てた記録"},
    )
    action_id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = _account()
    code = _code()
    trade_type = _trade_type()
    kind = Column(_choice(*ACTION_KINDS), nullable=False)
    effective_date = Column(Date, nullable=False, comment="権利落ち日か清算日")
    adj_factor = Column(Float)
    price = Column(Float, comment="強制清算の確定価格")
    qty_before = Column(Integer, nullable=False)
    qty_after = Column(Integer, nullable=False)
    avg_cost_before = Column(Integer, nullable=False)
    avg_cost_after = Column(Integer, nullable=False)
    note = Column(Text)
    applied_at = Column(JstDateTime, nullable=False)


class CashEntry(Base):
    __tablename__ = "pt_cash_ledger"
    __table_args__ = (
        CheckConstraint(f"({_in('kind', CASH_IN)} AND amount > 0) OR ({_in('kind', CASH_OUT)} AND amount < 0)",
                        name="sign_follows_kind"),
        CheckConstraint("kind NOT IN ('buy', 'sell') OR (order_id IS NOT NULL AND code IS NOT NULL)", name="trade_has_order"),
        Index("ix_pt_cash_ledger_account", "account_id", "entry_id"),
        {"comment": "現金の増減。足すだけで直さない。残高はこの合計"},
    )
    entry_id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = _account()
    booked_at = Column(JstDateTime, nullable=False)
    kind = Column(_choice(*CASH_IN, *CASH_OUT), nullable=False)
    amount = Column(Integer, nullable=False, comment="円。入金は正、出金は負")
    code = Column(String(5))
    trade_type = Column(_choice(*TRADE_TYPES))
    order_id = Column(Integer, ForeignKey("pt_orders.order_id"))
    note = Column(Text)


class DailyNav(Base):
    __tablename__ = "pt_daily_nav"
    __table_args__ = (
        CheckConstraint("nav = cash + market_value", name="nav_is_cash_plus_holdings"),
        CheckConstraint("market_value >= 0", name="market_value_not_negative"),
        CheckConstraint("max_drawdown >= 0 AND max_drawdown <= 1", name="drawdown_is_fraction"),
        {"comment": "口座 × 営業日の総資産（現金＋保有株の終値評価。含み益の税は引かない）と対 TOPIX"},
    )
    account_id = Column(String(64), ForeignKey("pt_accounts.account_id"), primary_key=True)
    date = Column(Date, primary_key=True)
    cash = Column(Integer, nullable=False)
    market_value = Column(Integer, nullable=False)
    nav = Column(Integer, nullable=False)
    topix_close = Column(Float, nullable=False)
    cum_return = Column(Float, nullable=False, comment="開設来リターン（比率）")
    topix_return = Column(Float, nullable=False, comment="基準の TOPIX 終値からのリターン（比率）")
    alpha_annualized = Column(Float, nullable=False, comment="年率換算の超過リターン（比率）")
    max_drawdown = Column(Float, nullable=False, comment="開設来の最大ドローダウン（比率、正の値）")


class ReadLog(Base):
    __tablename__ = "pt_reads"
    __table_args__ = (
        CheckConstraint("result_chars >= 0", name="chars_not_negative"),
        Index("ix_pt_reads_account_time", "account_id", "called_at"),
        {"comment": "分析用 MCP で口座が呼んだツール"},
    )
    read_id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = _account()
    called_at = Column(JstDateTime, nullable=False)
    tool = Column(String(64), nullable=False)
    args = Column(Text, nullable=False, comment="引数の JSON")
    is_error = Column(Boolean, nullable=False)
    result_chars = Column(Integer, nullable=False)


APPEND_ONLY = tuple(
    f"CREATE TRIGGER IF NOT EXISTS {CashEntry.__tablename__}_no_{verb.lower()} BEFORE {verb} ON {CashEntry.__tablename__} "
    f"BEGIN SELECT RAISE(ABORT, '{CashEntry.__tablename__} は足すだけ'); END"
    for verb in ("UPDATE", "DELETE")
)


def db_path(app_dir: Path) -> Path:
    raw = (os.environ.get("PAPER_TRADE_DB") or "").strip()
    return Path(raw) if raw else app_dir / DEFAULT_DB


def _foreign_keys(dbapi_connection, connection_record=None) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


@cache
def open_engine(path: Path) -> Engine:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)
    path.chmod(0o600)
    url = f"sqlite:///{path}"
    engine = create_engine(url, future=True, **sqlite_engine_kwargs(url))
    event.listen(engine, "connect", apply_sqlite_pragmas)
    event.listen(engine, "connect", _foreign_keys)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for ddl in APPEND_ONLY:
            conn.exec_driver_sql(ddl)
    return engine


@cache
def read_engine(path: Path) -> Engine:
    return sqlite_readonly_engine(path)
