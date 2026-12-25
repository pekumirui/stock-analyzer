CREATE TABLE pt_accounts (
    account_id VARCHAR(64) NOT NULL,
    name TEXT NOT NULL,
    token_hash VARCHAR(64) NOT NULL,
    status VARCHAR(9) NOT NULL,
    initial_cash INTEGER NOT NULL,
    slippage_bps FLOAT NOT NULL,
    participation_rate FLOAT NOT NULL,
    opened_date DATE NOT NULL,
    benchmark_date DATE NOT NULL,
    benchmark_close FLOAT NOT NULL,
    created_at DATETIME NOT NULL,
    token_issued_at DATETIME NOT NULL,
    PRIMARY KEY (account_id),
    CONSTRAINT token_is_sha256 CHECK (length(token_hash) = 64),
    CONSTRAINT initial_cash_positive CHECK (initial_cash > 0),
    CONSTRAINT slippage_not_negative CHECK (slippage_bps >= 0),
    CONSTRAINT participation_in_range CHECK (participation_rate > 0 AND participation_rate <= 1),
    CONSTRAINT benchmark_positive CHECK (benchmark_close > 0),
    CONSTRAINT benchmark_not_after_opening CHECK (benchmark_date <= opened_date),
    UNIQUE (token_hash),
    CHECK (status IN ('active', 'suspended'))
);

CREATE TABLE pt_orders (
    order_id INTEGER NOT NULL,
    account_id VARCHAR(64) NOT NULL,
    code VARCHAR(5) NOT NULL,
    trade_type VARCHAR(12) NOT NULL,
    side VARCHAR(4) NOT NULL,
    order_type VARCHAR(6) NOT NULL,
    qty INTEGER NOT NULL,
    limit_price FLOAT,
    reason TEXT NOT NULL,
    received_at DATETIME NOT NULL,
    session_date DATE NOT NULL,
    start_at DATETIME NOT NULL,
    cancel_until DATETIME,
    reserved_cash INTEGER NOT NULL,
    status VARCHAR(12) NOT NULL,
    filled_qty INTEGER NOT NULL,
    avg_fill_price FLOAT,
    closed_at DATETIME,
    reserved_margin INTEGER DEFAULT '0' NOT NULL,
    reserved_margin_cash INTEGER DEFAULT '0' NOT NULL,
    margin_rate FLOAT,
    origin VARCHAR(11) DEFAULT 'agent' NOT NULL,
    closed_reason TEXT,
    PRIMARY KEY (order_id),
    CONSTRAINT code_5 CHECK (length(code) = 5),
    CONSTRAINT qty_positive CHECK (qty > 0),
    CONSTRAINT limit_price_iff_limit CHECK ((order_type = 'limit') = (limit_price IS NOT NULL)),
    CONSTRAINT limit_price_positive CHECK (limit_price IS NULL OR limit_price > 0),
    CONSTRAINT reason_required CHECK (length(trim(reason)) > 0),
    CONSTRAINT starts_after_receipt CHECK (start_at >= received_at),
    CONSTRAINT cancel_before_start CHECK (cancel_until IS NULL OR cancel_until < start_at),
    CONSTRAINT reserve_only_buys CHECK (reserved_cash >= 0 AND ((trade_type = 'cash' AND side = 'buy') OR reserved_cash = 0)),
    CONSTRAINT margin_rate_iff_opening CHECK (((trade_type = 'margin_long' AND side = 'buy') OR (trade_type = 'margin_short' AND side = 'sell')) = (margin_rate IS NOT NULL)),
    CONSTRAINT margin_only_for_opening CHECK (reserved_margin >= 0 AND (((trade_type = 'margin_long' AND side = 'buy') OR (trade_type = 'margin_short' AND side = 'sell')) OR reserved_margin = 0)),
    CONSTRAINT margin_cash_within_margin CHECK (reserved_margin_cash >= 0 AND reserved_margin_cash <= reserved_margin),
    CONSTRAINT forced_is_market_close CHECK (origin = 'agent' OR (((trade_type = 'margin_long' AND side = 'sell') OR (trade_type = 'margin_short' AND side = 'buy')) AND order_type = 'market' AND cancel_until IS NULL)),
    CONSTRAINT reason_only_when_closed CHECK (closed_reason IS NULL OR closed_at IS NOT NULL),
    CONSTRAINT filled_within_qty CHECK (filled_qty >= 0 AND filled_qty <= qty),
    CONSTRAINT avg_price_iff_filled CHECK ((filled_qty = 0) = (avg_fill_price IS NULL)),
    CONSTRAINT closed_iff_final CHECK ((status IN ('open', 'pending_data')) = (closed_at IS NULL)),
    CONSTRAINT filled_is_whole CHECK (status != 'filled' OR filled_qty = qty),
    CONSTRAINT expired_is_short CHECK (status != 'expired' OR filled_qty < qty),
    CONSTRAINT unfilled_until_settled CHECK (NOT (status IN ('open', 'pending_data', 'cancelled')) OR filled_qty = 0),
    FOREIGN KEY(account_id) REFERENCES pt_accounts (account_id),
    CHECK (trade_type IN ('cash', 'margin_long', 'margin_short')),
    CHECK (side IN ('buy', 'sell')),
    CHECK (order_type IN ('market', 'limit')),
    CHECK (status IN ('open', 'pending_data', 'filled', 'expired', 'cancelled')),
    CHECK (origin IN ('agent', 'margin_call', 'due'))
);

CREATE TABLE pt_positions (
    account_id VARCHAR(64) NOT NULL,
    code VARCHAR(5) NOT NULL,
    trade_type VARCHAR(4) NOT NULL,
    qty INTEGER NOT NULL,
    avg_cost INTEGER NOT NULL,
    opened_date DATE NOT NULL,
    PRIMARY KEY (account_id, code, trade_type),
    CONSTRAINT code_5 CHECK (length(code) = 5),
    CONSTRAINT qty_positive CHECK (qty > 0),
    CONSTRAINT avg_cost_not_negative CHECK (avg_cost >= 0),
    FOREIGN KEY(account_id) REFERENCES pt_accounts (account_id),
    CHECK (trade_type IN ('cash'))
);

CREATE TABLE pt_tax_years (
    account_id VARCHAR(64) NOT NULL,
    year INTEGER NOT NULL,
    realized INTEGER NOT NULL,
    dividends INTEGER NOT NULL,
    withheld INTEGER NOT NULL,
    PRIMARY KEY (account_id, year),
    CONSTRAINT not_negative CHECK (dividends >= 0 AND withheld >= 0),
    FOREIGN KEY(account_id) REFERENCES pt_accounts (account_id)
);

CREATE TABLE pt_dividend_rights (
    account_id VARCHAR(64) NOT NULL,
    code VARCHAR(5) NOT NULL,
    trade_type VARCHAR(12) NOT NULL,
    period_end DATE NOT NULL,
    last_cum_date DATE NOT NULL,
    qty INTEGER NOT NULL,
    per_share FLOAT,
    amount INTEGER,
    paid_on DATE,
    PRIMARY KEY (account_id, code, trade_type, period_end),
    CONSTRAINT qty_positive CHECK (qty > 0),
    CONSTRAINT cum_before_record CHECK (last_cum_date <= period_end),
    CONSTRAINT paid_all_or_nothing CHECK ((per_share IS NULL) = (amount IS NULL) AND (amount IS NULL) = (paid_on IS NULL)),
    CONSTRAINT paid_not_negative CHECK (per_share IS NULL OR (per_share >= 0 AND amount >= 0)),
    FOREIGN KEY(account_id) REFERENCES pt_accounts (account_id),
    CHECK (trade_type IN ('cash', 'margin_long', 'margin_short'))
);

CREATE TABLE pt_corporate_actions (
    action_id INTEGER NOT NULL,
    account_id VARCHAR(64) NOT NULL,
    code VARCHAR(5) NOT NULL,
    trade_type VARCHAR(12) NOT NULL,
    kind VARCHAR(13) NOT NULL,
    effective_date DATE NOT NULL,
    adj_factor FLOAT,
    price FLOAT,
    qty_before INTEGER NOT NULL,
    qty_after INTEGER NOT NULL,
    avg_cost_before INTEGER NOT NULL,
    avg_cost_after INTEGER NOT NULL,
    note TEXT,
    applied_at DATETIME NOT NULL,
    PRIMARY KEY (action_id),
    CONSTRAINT once_per_day UNIQUE (account_id, code, trade_type, effective_date, kind),
    CONSTRAINT price_iff_liquidation CHECK ((kind = 'liquidation') = (price IS NOT NULL)),
    CONSTRAINT factor_iff_split CHECK ((kind = 'liquidation') = (adj_factor IS NULL)),
    CONSTRAINT factor_positive CHECK (adj_factor IS NULL OR adj_factor > 0),
    CONSTRAINT liquidation_empties CHECK (kind != 'liquidation' OR qty_after = 0),
    CONSTRAINT qty_range CHECK (qty_before > 0 AND qty_after >= 0),
    FOREIGN KEY(account_id) REFERENCES pt_accounts (account_id),
    CHECK (trade_type IN ('cash', 'margin_long', 'margin_short')),
    CHECK (kind IN ('split', 'consolidation', 'liquidation'))
);

CREATE TABLE pt_daily_nav (
    account_id VARCHAR(64) NOT NULL,
    date DATE NOT NULL,
    cash INTEGER NOT NULL,
    market_value INTEGER NOT NULL,
    nav INTEGER NOT NULL,
    topix_close FLOAT NOT NULL,
    cum_return FLOAT NOT NULL,
    topix_return FLOAT NOT NULL,
    alpha_annualized FLOAT NOT NULL,
    max_drawdown FLOAT NOT NULL,
    margin_pnl INTEGER DEFAULT '0' NOT NULL,
    margin_long_value INTEGER DEFAULT '0' NOT NULL,
    margin_short_value INTEGER DEFAULT '0' NOT NULL,
    maintenance_ratio FLOAT,
    margin_call BOOLEAN DEFAULT '0' NOT NULL,
    PRIMARY KEY (account_id, date),
    CONSTRAINT nav_is_cash_plus_holdings CHECK (nav = cash + market_value + margin_pnl),
    CONSTRAINT market_value_not_negative CHECK (market_value >= 0 AND margin_long_value >= 0 AND margin_short_value >= 0),
    CONSTRAINT drawdown_not_negative CHECK (max_drawdown >= 0),
    FOREIGN KEY(account_id) REFERENCES pt_accounts (account_id)
);

CREATE TABLE pt_reads (
    read_id INTEGER NOT NULL,
    account_id VARCHAR(64) NOT NULL,
    called_at DATETIME NOT NULL,
    tool VARCHAR(64) NOT NULL,
    args TEXT NOT NULL,
    is_error BOOLEAN NOT NULL,
    result_chars INTEGER NOT NULL,
    PRIMARY KEY (read_id),
    CONSTRAINT chars_not_negative CHECK (result_chars >= 0),
    FOREIGN KEY(account_id) REFERENCES pt_accounts (account_id)
);

CREATE TABLE pt_fills (
    fill_id INTEGER NOT NULL,
    order_id INTEGER NOT NULL,
    bar_time DATETIME NOT NULL,
    qty INTEGER NOT NULL,
    base_price FLOAT NOT NULL,
    price FLOAT NOT NULL,
    PRIMARY KEY (fill_id),
    CONSTRAINT one_fill_per_bar UNIQUE (order_id, bar_time),
    CONSTRAINT qty_positive CHECK (qty > 0),
    CONSTRAINT prices_positive CHECK (base_price > 0 AND price > 0),
    FOREIGN KEY(order_id) REFERENCES pt_orders (order_id)
);

CREATE TABLE pt_margin_lots (
    lot_id INTEGER NOT NULL,
    account_id VARCHAR(64) NOT NULL,
    code VARCHAR(5) NOT NULL,
    trade_type VARCHAR(12) NOT NULL,
    order_id INTEGER NOT NULL,
    opened_date DATE NOT NULL,
    due_date DATE NOT NULL,
    qty INTEGER NOT NULL,
    entry_value INTEGER NOT NULL,
    required_margin INTEGER NOT NULL,
    required_cash INTEGER NOT NULL,
    premium INTEGER DEFAULT '0' NOT NULL,
    premium_through DATE,
    PRIMARY KEY (lot_id),
    CONSTRAINT code_5 CHECK (length(code) = 5),
    CONSTRAINT qty_positive CHECK (qty > 0),
    CONSTRAINT due_after_opening CHECK (due_date > opened_date),
    CONSTRAINT cash_within_required CHECK (required_cash >= 0 AND required_cash <= required_margin),
    CONSTRAINT shorts_pay_longs CHECK (premium = 0 OR (trade_type = 'margin_long') = (premium > 0)),
    CONSTRAINT premium_after_opening CHECK (premium_through IS NULL OR premium_through >= opened_date),
    FOREIGN KEY(account_id) REFERENCES pt_accounts (account_id),
    CHECK (trade_type IN ('margin_long', 'margin_short')),
    UNIQUE (order_id),
    FOREIGN KEY(order_id) REFERENCES pt_orders (order_id)
);

CREATE TABLE pt_cash_ledger (
    entry_id INTEGER NOT NULL,
    account_id VARCHAR(64) NOT NULL,
    booked_at DATETIME NOT NULL,
    kind VARCHAR(19) NOT NULL,
    amount INTEGER NOT NULL,
    code VARCHAR(5),
    trade_type VARCHAR(12),
    order_id INTEGER,
    note TEXT,
    PRIMARY KEY (entry_id),
    CONSTRAINT sign_follows_kind CHECK ((kind IN ('deposit', 'sell', 'dividend', 'tax_refund', 'liquidation', 'cash_in_lieu') AND amount > 0) OR (kind IN ('withdrawal', 'buy', 'tax_withheld', 'margin_interest', 'stock_loan') AND amount < 0) OR (kind IN ('margin_settlement', 'lending_premium', 'dividend_adjustment') AND amount != 0)),
    CONSTRAINT trade_has_order CHECK (kind NOT IN ('buy', 'sell') OR (order_id IS NOT NULL AND code IS NOT NULL)),
    FOREIGN KEY(account_id) REFERENCES pt_accounts (account_id),
    CHECK (kind IN ('deposit', 'sell', 'dividend', 'tax_refund', 'liquidation', 'cash_in_lieu', 'withdrawal', 'buy', 'tax_withheld', 'margin_interest', 'stock_loan', 'margin_settlement', 'lending_premium', 'dividend_adjustment')),
    CHECK (trade_type IN ('cash', 'margin_long', 'margin_short')),
    FOREIGN KEY(order_id) REFERENCES pt_orders (order_id)
);

CREATE INDEX ix_pt_orders_account_status ON pt_orders (account_id, status);

CREATE INDEX ix_pt_orders_session_status ON pt_orders (session_date, status);

CREATE INDEX ix_pt_reads_account_time ON pt_reads (account_id, called_at);

CREATE INDEX ix_pt_margin_lots_account ON pt_margin_lots (account_id, code, trade_type);

CREATE INDEX ix_pt_cash_ledger_account ON pt_cash_ledger (account_id, entry_id);

CREATE TRIGGER pt_cash_ledger_no_update BEFORE UPDATE ON pt_cash_ledger BEGIN SELECT RAISE(ABORT, 'pt_cash_ledger は足すだけ'); END;

CREATE TRIGGER pt_cash_ledger_no_delete BEFORE DELETE ON pt_cash_ledger BEGIN SELECT RAISE(ABORT, 'pt_cash_ledger は足すだけ'); END;

PRAGMA user_version = 1;
