from __future__ import annotations

import os
import tempfile
from contextlib import suppress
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
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import declarative_base
from sqlalchemy.schema import CreateIndex, CreateTable

from app.db import apply_sqlite_pragmas, sqlite_engine_kwargs, sqlite_readonly_engine
from app.models import JstDateTime

DEFAULT_DB = Path("data") / "paper_trade" / "paper_trade.db"
SCHEMA_VERSION = 2
MARGIN_TRADES = ("margin_long", "margin_short")
TRADE_TYPES = ("cash", *MARGIN_TRADES)
SIDES = ("buy", "sell")
TRADED_ORDER_TYPES = ("market", "limit")
DELIVER = "deliver"
ORDER_TYPES = (*TRADED_ORDER_TYPES, DELIVER)
ACCOUNT_STATES = ("active", "suspended")
OPEN_ORDER_STATES = ("open", "pending_data")
ORDER_STATES = (*OPEN_ORDER_STATES, "filled", "expired", "cancelled")
CASH_IN = ("deposit", "sell", "dividend", "tax_refund", "liquidation", "cash_in_lieu")
CASH_OUT = ("withdrawal", "buy", "tax_withheld", "margin_interest", "stock_loan")
CASH_EITHER = ("margin_settlement", "lending_premium", "dividend_adjustment", "take_delivery", "make_delivery")
ORDER_ORIGINS = ("agent", "margin_call", "due")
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
                  comment="cash 現物、margin_long 信用買建、margin_short 信用売建")


OPENS_MARGIN = "((trade_type = 'margin_long' AND side = 'buy') OR (trade_type = 'margin_short' AND side = 'sell'))"
CLOSES_MARGIN = "((trade_type = 'margin_long' AND side = 'sell') OR (trade_type = 'margin_short' AND side = 'buy'))"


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
        CheckConstraint(f"(order_type = '{DELIVER}') = (lot_id IS NOT NULL)", name="lot_iff_deliver"),
        CheckConstraint(f"order_type != '{DELIVER}' OR {CLOSES_MARGIN}", name="deliver_only_closes_margin"),
        CheckConstraint(f"reserved_cash >= 0 AND ((trade_type = 'cash' AND side = 'buy') "
                        f"OR (order_type = '{DELIVER}' AND trade_type = 'margin_long') OR reserved_cash = 0)", name="reserve_only_buys"),
        CheckConstraint(f"{OPENS_MARGIN} = (margin_rate IS NOT NULL)", name="margin_rate_iff_opening"),
        CheckConstraint(f"reserved_margin >= 0 AND ({OPENS_MARGIN} OR reserved_margin = 0)", name="margin_only_for_opening"),
        CheckConstraint("reserved_margin_cash >= 0 AND reserved_margin_cash <= reserved_margin", name="margin_cash_within_margin"),
        CheckConstraint(f"origin = 'agent' OR ({CLOSES_MARGIN} AND order_type = 'market' AND cancel_until IS NULL)",
                        name="forced_is_market_close"),
        CheckConstraint("closed_reason IS NULL OR closed_at IS NOT NULL", name="reason_only_when_closed"),
        CheckConstraint("filled_qty >= 0 AND filled_qty <= qty", name="filled_within_qty"),
        CheckConstraint("(filled_qty = 0) = (avg_fill_price IS NULL)", name="avg_price_iff_filled"),
        CheckConstraint(f"({_in('status', OPEN_ORDER_STATES)}) = (closed_at IS NULL)", name="closed_iff_final"),
        CheckConstraint("status != 'filled' OR filled_qty = qty", name="filled_is_whole"),
        CheckConstraint("status != 'expired' OR filled_qty < qty", name="expired_is_short"),
        CheckConstraint(f"NOT ({_in('status', (*OPEN_ORDER_STATES, 'cancelled'))}) OR filled_qty = 0",
                        name="unfilled_until_settled"),
        Index("ix_pt_orders_account_status", "account_id", "status"),
        Index("ix_pt_orders_session_status", "session_date", "status"),
        {"comment": "注文。対象営業日の当日限り。約定は夜間精算が pt_fills に書く。現引き・現渡しは市場を通らないので pt_deliveries に書く"},
    )
    order_id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = _account()
    code = _code()
    trade_type = _trade_type()
    side = Column(_choice(*SIDES), nullable=False)
    order_type = Column(_choice(*ORDER_TYPES), nullable=False,
                        comment="market 成行、limit 指値、deliver 現引き（買建）か現渡し（売建）")
    qty = Column(Integer, nullable=False)
    limit_price = Column(Float)
    reason = Column(Text, nullable=False, comment="売買の根拠")
    received_at = Column(JstDateTime, nullable=False)
    session_date = Column(Date, nullable=False, comment="対象営業日（app/paper_trade/schedule.py の Window.session_date）")
    start_at = Column(JstDateTime, nullable=False, comment="消化を始める 1 分足（Window.start_at）")
    cancel_until = Column(JstDateTime, comment="取消できる最後の時刻（Window.cancel_until）。NULL は取消できない")
    reserved_cash = Column(Integer, nullable=False, default=0, comment="現物の買いと現引きで拘束した金額（円）。ほかは 0")
    status = Column(_choice(*ORDER_STATES), nullable=False, default="open",
                    comment="open 受付済み、pending_data 約定に要るデータ（1 分足か信用規制の一覧）が無く保留、filled 全量約定、expired 引けで失効（一部約定を含む）、cancelled 取消")
    filled_qty = Column(Integer, nullable=False, default=0)
    avg_fill_price = Column(Float, comment="約定の受渡単価の加重平均。現引き・現渡しは建単価")
    closed_at = Column(JstDateTime, comment="filled・expired・cancelled になった時刻")
    reserved_margin = Column(Integer, nullable=False, default=0, server_default="0",
                             comment="信用の新規で拘束した委託保証金（円）。ほかは 0")
    reserved_margin_cash = Column(Integer, nullable=False, default=0, server_default="0",
                                  comment="reserved_margin のうち現金で要る額（増し担保）")
    margin_rate = Column(Float, comment="発注したときの委託保証金率。信用の新規だけ")
    origin = Column(_choice(*ORDER_ORIGINS), nullable=False, default="agent", server_default="agent",
                    comment="agent 口座の発注、margin_call 追証の強制決済、due 弁済期限の強制決済")
    closed_reason = Column(Text, comment="規制・強制決済・分割や併合で、約定させない・減らす・取り消すとした理由")
    lot_id = Column(Integer, comment="現引き・現渡しで指定した建玉（pt_margin_lots.lot_id）。建玉の行は 0 株で消えるので外部キーにしない")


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
    trade_type = Column(_choice("cash"), nullable=False, default="cash", primary_key=True,
                        comment="現物だけ。信用の建玉は pt_margin_lots")
    qty = Column(Integer, nullable=False)
    avg_cost = Column(Integer, nullable=False, comment="総平均法に準ずる取得単価（円、切り上げ）")
    opened_date = Column(Date, nullable=False, comment="建日")


class MarginLot(Base):
    __tablename__ = "pt_margin_lots"
    __table_args__ = (
        CheckConstraint("length(code) = 5", name="code_5"),
        CheckConstraint("qty > 0", name="qty_positive"),
        CheckConstraint("due_date > opened_date", name="due_after_opening"),
        CheckConstraint("required_cash >= 0 AND required_cash <= required_margin", name="cash_within_required"),
        CheckConstraint("premium = 0 OR (trade_type = 'margin_long') = (premium > 0)", name="shorts_pay_longs"),
        CheckConstraint("premium_through IS NULL OR premium_through >= opened_date", name="premium_after_opening"),
        Index("ix_pt_margin_lots_account", "account_id", "code", "trade_type"),
        {"comment": "信用の建玉。1 注文の約定で 1 行、返済は古い順、0 株になったら行を消す（app/paper_trade/margin.py の Lot）"},
    )
    lot_id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = _account()
    code = _code()
    trade_type = Column(_choice(*MARGIN_TRADES), nullable=False)
    order_id = Column(Integer, ForeignKey("pt_orders.order_id"), nullable=False, unique=True)
    opened_date = Column(Date, nullable=False, comment="建日")
    due_date = Column(Date, nullable=False, comment="弁済期限")
    qty = Column(Integer, nullable=False)
    entry_value = Column(Integer, nullable=False,
                         comment="約定代金（円）。単価は qty で割る。整数倍でない分割の権利処理で減り、負にもなる")
    required_margin = Column(Integer, nullable=False, comment="建てたときの率で決めた必要保証金（円）")
    required_cash = Column(Integer, nullable=False, comment="required_margin のうち現金で要る額（円）")
    premium = Column(Integer, nullable=False, default=0, server_default="0",
                     comment="積んだ品貸料（逆日歩、円）。買建の受取は正、売建の支払は負")
    premium_through = Column(Date, comment="品貸料をどの申込日まで積んだか。NULL はまだ")


class Delivery(Base):
    __tablename__ = "pt_deliveries"
    __table_args__ = (
        CheckConstraint("length(code) = 5", name="code_5"),
        CheckConstraint("qty > 0", name="qty_positive"),
        CheckConstraint("required_cash >= 0 AND required_cash <= required_margin", name="cash_within_required"),
        CheckConstraint("settles_on > delivered_on", name="settles_after_delivery"),
        Index("ix_pt_deliveries_account", "account_id", "settles_on"),
        {"comment": "現引き・現渡しで替えた建玉。足すだけで直さない。settles_on の前日まで、必要保証金と評価損を数え続ける"},
    )
    order_id = Column(Integer, ForeignKey("pt_orders.order_id"), primary_key=True)
    account_id = _account()
    code = _code()
    trade_type = Column(_choice(*MARGIN_TRADES), nullable=False, comment="margin_long 現引き、margin_short 現渡し")
    qty = Column(Integer, nullable=False, comment="delivered_on の単位の株数")
    entry_value = Column(Integer, nullable=False, comment="替えた分の約定代金（円）")
    required_margin = Column(Integer, nullable=False, comment="替えた分の必要保証金（円）")
    required_cash = Column(Integer, nullable=False, comment="required_margin のうち現金で要る額（円）")
    delivered_on = Column(Date, nullable=False, comment="替えた営業日")
    settles_on = Column(Date, nullable=False, comment="受渡日。この日から保証金が空く")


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
        {"comment": "権利付最終日の保有・建玉の株数と、その期の配当か配当落調整金。主キーで同じ期の二重計上を防ぐ"},
    )
    account_id = Column(String(64), ForeignKey("pt_accounts.account_id"), primary_key=True)
    code = Column(String(5), primary_key=True)
    trade_type = _trade_type(primary_key=True)
    period_end = Column(Date, primary_key=True, comment="期末・四半期末")
    last_cum_date = Column(Date, nullable=False, comment="権利付最終日（app/paper_trade/corporate.py の last_cum_date）")
    qty = Column(Integer, nullable=False, comment="権利付最終日の大引けの株数")
    per_share = Column(Float, comment="決算短信の実績配当（円/株）")
    amount = Column(Integer, comment="現物は入金した配当（円、税引前）、信用は配当落調整金の額（買建は受取、売建は支払）")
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
        {"comment": "分割・併合（daily_prices.adj_factor）と強制清算を保有・建玉に当てた記録"},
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
        CheckConstraint(f"({_in('kind', CASH_IN)} AND amount > 0) OR ({_in('kind', CASH_OUT)} AND amount < 0) "
                        f"OR ({_in('kind', CASH_EITHER)} AND amount != 0)", name="sign_follows_kind"),
        CheckConstraint("kind NOT IN ('buy', 'sell') OR (order_id IS NOT NULL AND code IS NOT NULL)", name="trade_has_order"),
        Index("ix_pt_cash_ledger_account", "account_id", "entry_id"),
        {"comment": "現金の増減。足すだけで直さない。残高はこの合計"},
    )
    entry_id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = _account()
    booked_at = Column(JstDateTime, nullable=False)
    kind = Column(_choice(*CASH_IN, *CASH_OUT, *CASH_EITHER), nullable=False)
    amount = Column(Integer, nullable=False, comment="円。入金は正、出金は負")
    code = Column(String(5))
    trade_type = Column(_choice(*TRADE_TYPES))
    order_id = Column(Integer, ForeignKey("pt_orders.order_id"))
    note = Column(Text)


class DailyNav(Base):
    __tablename__ = "pt_daily_nav"
    __table_args__ = (
        CheckConstraint("nav = cash + market_value + margin_pnl", name="nav_is_cash_plus_holdings"),
        CheckConstraint("market_value >= 0 AND margin_long_value >= 0 AND margin_short_value >= 0",
                        name="market_value_not_negative"),
        CheckConstraint("max_drawdown >= 0", name="drawdown_not_negative"),
        {"comment": "口座 × 営業日の総資産（現金＋保有株の終値評価＋建玉の評価損益。含み益の税は引かない）と対 TOPIX"},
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
    max_drawdown = Column(Float, nullable=False,
                          comment="開設来の最大ドローダウン（比率、正の値）。信用の損で総資産が負になると 1 を超える")
    margin_pnl = Column(Integer, nullable=False, default=0, server_default="0",
                        comment="建玉の評価損益（円）。経過した金利・貸株料・品貸料を入れたあと")
    margin_long_value = Column(Integer, nullable=False, default=0, server_default="0", comment="買建の時価（円）")
    margin_short_value = Column(Integer, nullable=False, default=0, server_default="0", comment="売建の時価（円、正の値）")
    maintenance_ratio = Column(Float, comment="委託保証金維持率（受入保証金 ÷ 建玉の約定代金）。建玉が無ければ NULL")
    margin_call = Column(Boolean, nullable=False, default=False, server_default="0",
                         comment="追証。口座の今の状態は最新の行が持つ。建玉が無くなるまで続く")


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
    f"CREATE TRIGGER IF NOT EXISTS {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
    f"BEGIN SELECT RAISE(ABORT, '{table} は足すだけ'); END"
    for table in (CashEntry.__tablename__, Delivery.__tablename__) for verb in ("UPDATE", "DELETE")
)


REBUILT_IN = {Order: 2, CashEntry: 2, DividendRight: 1, CorporateAction: 1, DailyNav: 1}


def _rebuild(conn: Connection, table: Table) -> None:
    old, new = table.name, f"{table.name}_v{SCHEMA_VERSION}"
    run = conn.exec_driver_sql
    run(str(CreateTable(table).compile(conn)).replace(f"CREATE TABLE {old} ", f"CREATE TABLE {new} ", 1))
    columns = ", ".join(row[1] for row in run(f"PRAGMA table_info({old})"))
    run(f"INSERT INTO {new} ({columns}) SELECT {columns} FROM {old} ORDER BY rowid")
    before, after = (f"SELECT {columns} FROM {name}" for name in (old, new))
    counts = [run(f"SELECT COUNT(*) FROM ({query})").scalar_one()
              for query in (before, after, f"{before} EXCEPT {after}", f"{after} EXCEPT {before}")]
    if counts[0] != counts[1] or any(counts[2:]):
        raise RuntimeError(f"{old} の移行で行が元と合わない: {counts}")
    run(f"DROP TABLE {old}")
    run(f"ALTER TABLE {new} RENAME TO {old}")
    for index in table.indexes:
        conn.execute(CreateIndex(index))


def _upgrade(engine: Engine) -> None:
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        run = conn.exec_driver_sql
        if run("PRAGMA user_version").scalar_one() >= SCHEMA_VERSION:
            return
        run("PRAGMA foreign_keys=OFF")
        run("BEGIN IMMEDIATE")
        try:
            if (current := run("PRAGMA user_version").scalar_one()) < SCHEMA_VERSION:
                existing = set(run("SELECT name FROM sqlite_master WHERE type = 'table'").scalars())
                for model, version in REBUILT_IN.items():
                    if current < version and model.__tablename__ in existing:
                        _rebuild(conn, model.__table__)
                Base.metadata.create_all(conn)
                for ddl in APPEND_ONLY:
                    run(ddl)
                if broken := run("PRAGMA foreign_key_check").all():
                    raise RuntimeError(f"移行で外部キーが切れた: {broken}")
                run(f"PRAGMA user_version = {SCHEMA_VERSION}")
            run("COMMIT")
        except BaseException:
            run("ROLLBACK")
            raise


def db_path(app_dir: Path) -> Path:
    raw = (os.environ.get("PAPER_TRADE_DB") or "").strip()
    return Path(raw) if raw else app_dir / DEFAULT_DB


def _foreign_keys(dbapi_connection, connection_record=None) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def _engine(path: Path) -> Engine:
    url = f"sqlite:///{path}"
    engine = create_engine(url, future=True, **sqlite_engine_kwargs(url))
    event.listen(engine, "connect", apply_sqlite_pragmas)
    event.listen(engine, "connect", _foreign_keys)
    return engine


def _create_in_wal(path: Path) -> None:
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    os.close(fd)
    try:
        _engine(Path(name)).connect().close()
        with suppress(FileExistsError):
            os.link(name, path)
    finally:
        os.unlink(name)


@cache
def open_engine(path: Path) -> Engine:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        _create_in_wal(path)
    path.chmod(0o600)
    engine = _engine(path)
    _upgrade(engine)
    return engine


@cache
def read_engine(path: Path) -> Engine:
    return sqlite_readonly_engine(path)
