from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    literal_column,
)
from sqlalchemy.orm import declarative_base
from sqlalchemy.types import TypeDecorator

Base = declarative_base()


class JstDateTime(DateTime):
    pass


class UtcDateTime(DateTime):
    pass


def _one_of(*values: str | dict[str, str], length: int | None = None) -> Enum:
    meanings = {k: v for d in values if isinstance(d, dict) for k, v in d.items()}
    names = [k for d in values for k in ([d] if isinstance(d, str) else d)]
    out = Enum(*names, native_enum=False, validate_strings=True, create_constraint=False, length=length)
    out.meanings = meanings
    return out


class ItemSet(TypeDecorator):
    impl = String
    cache_ok = True

    def __init__(self, *items: str, length: int | None = None):
        super().__init__(length=length)
        self.items = items

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        given = set(value.split(",") if isinstance(value, str) else value) - {""}
        unknown = given - set(self.items)
        if unknown:
            raise ValueError(f"unknown items {sorted(unknown)}; allowed {list(self.items)}")
        return ",".join(i for i in self.items if i in given) or None

    def process_result_value(self, value, dialect):
        return tuple(value.split(",")) if value else None


FORECAST_ITEMS = ("net_sales", "operating_profit", "ordinary_profit", "profit", "eps")
DIVIDEND_ITEM = "div_annual"
WITHDRAWABLE_ITEMS = (*FORECAST_ITEMS, DIVIDEND_ITEM)


class Stock(Base):
    __tablename__ = "stocks"
    __table_args__ = ({"comment": "銘柄マスタ"},)
    code = Column(String(5), primary_key=True, comment='5桁コード (例 "72030", "262A0")。先頭・末尾は数字、途中は 0-9A-Z')
    name = Column(String)
    sector17 = Column(String)
    sector33 = Column(String)
    market = Column(String)
    scale_category = Column(String)
    margin_type = Column(String)
    product_category = Column(String, comment="J-Quants ProdCat。011=内国株券, 013=REIT, 014=ETF 等")
    edinet_code = Column(
        String(6), info={"ref": "edinet_filers.edinet_code"},
        comment="EDINET コードリストの証券コードで付ける。無い銘柄は NULL",
    )


class StockClassInterval(Base):
    __tablename__ = "stock_class_intervals"
    __table_args__ = ({"sqlite_with_rowid": False,
                       "comment": "J-Quants の銘柄一覧の業種・市場区分・規模区分・商品区分・貸借区分が続いた区間 [valid_from, valid_to)。"
                                  "廃止銘柄も残す。市況の指数がその日の区分で数えるのに使う（app/market/stock_classes.py）"},)
    code = Column(String(5), primary_key=True, info={"ref": "stocks.code"})
    valid_from = Column(Date, primary_key=True,
                        comment="一覧の Date。表に最初に入れた一覧に載っていた区間は 0001-01-01（それより前もこの区分で数える）")
    valid_to = Column(Date, nullable=False,
                      comment="区分が変わった日か一覧から消えた日。開いている区間は 9999-12-31")
    sector33 = Column(String)
    market = Column(String, comment="J-Quants の MktNm のまま（再編前の東証一部・マザーズなども）")
    scale_category = Column(String)
    product_category = Column(String)
    margin_type = Column(String, comment="貸借 / 信用 / その他。NULL は記録を始める前（KAB-891）")


class Homepage(Base):
    __tablename__ = "homepages"
    __table_args__ = ({"comment": "上場会社のホームページ URL"},)
    code = Column(String(5), primary_key=True, info={"ref": "stocks.code"}, comment="普通株（末尾 0）")
    url = Column(Text, nullable=False, comment="選んだ 1 本（会社ホームページ）")
    host = Column(String(255), nullable=False, comment="小文字。先頭 www. を除く")
    source = Column(_one_of("manual", "xbrl_url", "tanshin_html", length=32), nullable=False)
    origin = Column(Text, nullable=False, comment="manual / xbrl:{doc_id} / tanshin:{disclosure_no}")
    changed_at = Column(JstDateTime, nullable=False, comment="url / source / origin / host が変わった時刻")
    checked_at = Column(JstDateTime, nullable=False, comment="最後に確認した時刻。値が同じでも進む")


class BriefingDocument(Base):
    __tablename__ = "briefing_documents"
    source = Column(_one_of("tdnet", "irbank", "homepage", length=16), primary_key=True)
    document_id = Column(String(80), primary_key=True)
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"}, comment="普通株の 5 桁")
    company_name = Column(String)
    pubdate = Column(String(32), nullable=False, comment="開示日時 YYYY-MM-DD HH:MM:SS")
    title = Column(Text, nullable=False)
    rel_path = Column(Text, nullable=False, comment="data/briefing からの相対パス")
    url = Column(Text)
    sha256 = Column(String(64))
    size = Column(Integer)
    status = Column(String(16), nullable=False, comment="saved")
    storage = Column(_one_of("local", "onedrive", length=16), nullable=False, default="local", server_default="local")
    saved_at = Column(JstDateTime, nullable=False)
    visible_at = Column(String(19), comment="as_of と比べる時刻 YYYY-MM-DD HH:MM:SS。null は pubdate を使う")
    __table_args__ = (
        Index("ix_briefing_documents_code_pubdate", "code", "pubdate"),
        {"comment": "決算説明資料 PDF の索引"},
    )


class TanshinCover(Base):
    __tablename__ = "tanshin_covers"
    __table_args__ = (Index("ix_tanshin_covers_code", "code"), {"comment": "決算短信の表紙。短信ごとに1行"})
    disclosure_no = Column(String(32), primary_key=True, comment="TDnet の書類 ID（PDF/ZIP の stem）")
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"}, comment="普通株の 5 桁")
    disclosed_at = Column(JstDateTime)
    title = Column(Text)
    source = Column(_one_of("xbrl_summary", "tdnet_pdf", length=16), nullable=False)
    has_material = Column(Boolean, comment="決算補足説明資料作成の有無。表紙から読めなければ NULL")
    material_note = Column(String(80))
    has_briefing = Column(Boolean, comment="決算説明会開催の有無。表紙から読めなければ NULL")
    briefing_note = Column(String(80))
    checked_at = Column(JstDateTime, nullable=False)


class DailyPrice(Base):
    __tablename__ = "daily_prices"
    code = Column(String(5), primary_key=True, info={"ref": "stocks.code"})
    date = Column(Date, primary_key=True)
    open = Column(Float, comment="調整前")
    high = Column(Float, comment="調整前")
    low = Column(Float, comment="調整前")
    close = Column(Float, comment="調整前")
    volume = Column(Float, comment="調整前")
    turnover = Column(Float, comment="調整前")
    adj_factor = Column(Float, default=1.0)
    adj_open = Column(Float, comment="調整済")
    adj_high = Column(Float, comment="調整済")
    adj_low = Column(Float, comment="調整済")
    adj_close = Column(Float, comment="調整済")
    adj_volume = Column(Float, comment="調整済")
    market_cap = Column(Float, comment="時価総額(百万円)。自己株を除く。最初の短信の前の新規上場などは自己株を含む")
    upper_limit = Column(Integer, comment="J-Quants UL。その日にストップ高を付けたら 1。取込前の行は NULL")
    lower_limit = Column(Integer, comment="J-Quants LL。ストップ安")
    ex_rt = Column(
        String,
        comment="J-Quants ExRT。権利落ち日だけ 1=分割（無償割当を含む）/ 2=併合 / 3=ライツイシュー",
    )
    __table_args__ = (Index("ix_prices_date", "date"), {"sqlite_with_rowid": False, "comment": "日足"})


class Topix(Base):
    __tablename__ = "topix"
    __table_args__ = ({"comment": "TOPIX日足"},)
    date = Column(Date, primary_key=True)
    open = Column(Float)
    high = Column(Float)
    low = Column(Float)
    close = Column(Float)


class MarginAlert(Base):
    __tablename__ = "margin_alerts"
    __table_args__ = (
        Index("ix_margin_alerts_app_date", "app_date", "pub_date"),
        {"sqlite_with_rowid": False,
         "comment": "日々公表信用取引残高と信用規制（J-Quants margin-alert）。訂正は同じ (code, app_date) に"
                    "新しい pub_date の行が足され、訂正前の行も残る。その日に有効な行は app/market/margin.py の alerts_on で引く"},
    )
    code = Column(String(5), primary_key=True, info={"ref": "stocks.code"})
    app_date = Column(Date, primary_key=True, comment="申込日。残高の時点")
    pub_date = Column(Date, primary_key=True, comment="公表日")
    reg_class = Column(String(3), nullable=False,
                       comment="東証信用貸借規制区分。001=日証金の注意喚起・申込制限, 002=日々公表, 003〜006=東証の規制（1〜4次）, "
                               "101=規制解除, 102=監理")
    restricted = Column(Integer, nullable=False, comment="1=東証の信用取引の規制措置")
    daily_publication = Column(Integer, nullable=False, comment="1=東証の日々公表銘柄")
    monitoring = Column(Integer, nullable=False, comment="1=東証の特別注意銘柄")
    restricted_by_jsf = Column(Integer, nullable=False, comment="1=日証金の貸株申込制限（売り禁）")
    precaution_by_jsf = Column(Integer, nullable=False, comment="1=日証金の貸株注意喚起")
    unclear_or_sec_on_alert = Column(Integer, nullable=False, comment="1=不明確情報等の注意喚起")
    short_out = Column(Float, comment="売残の合計（株）。一般と制度の和")
    short_out_chg = Column(Float, comment="前日比（株）。前日に公表されていない銘柄は NULL")
    short_out_ratio = Column(Float, comment="上場比（%）。ETF は NULL")
    long_out = Column(Float, comment="買残の合計（株）。一般と制度の和")
    long_out_chg = Column(Float, comment="前日比（株）")
    long_out_ratio = Column(Float, comment="上場比（%）。ETF は NULL")
    sl_ratio = Column(Float, comment="取組比率（%）。売残 ÷ 買残 × 100")
    short_neg_out = Column(Float, comment="一般信用の売残（株）")
    short_neg_out_chg = Column(Float, comment="前日比（株）")
    short_std_out = Column(Float, comment="制度信用の売残（株）")
    short_std_out_chg = Column(Float, comment="前日比（株）")
    long_neg_out = Column(Float, comment="一般信用の買残（株）")
    long_neg_out_chg = Column(Float, comment="前日比（株）")
    long_std_out = Column(Float, comment="制度信用の買残（株）")
    long_std_out_chg = Column(Float, comment="前日比（株）")


class MarginBalance(Base):
    __tablename__ = "margin_balances"
    __table_args__ = (
        Index("ix_margin_balances_date", "date"),
        {"sqlite_with_rowid": False,
         "comment": "全銘柄の信用取引残高（J-Quants margin-interest）。申込日 2026-09-25 からは毎営業日、それより前は週末の分だけ"},
    )
    code = Column(String(5), primary_key=True, info={"ref": "stocks.code"})
    date = Column(Date, primary_key=True, comment="申込日。残高の時点")
    pub_date = Column(Date, comment="公表日。申込日 2026-09-24 以前は NULL（見え始めは app/market/margin.py の balances_on）")
    iss_type = Column(String(1), nullable=False, comment="1=信用銘柄, 2=貸借銘柄, 3=その他")
    short_vol = Column(Float, comment="売残の合計（株）")
    long_vol = Column(Float, comment="買残の合計（株）")
    short_neg_vol = Column(Float, comment="一般信用の売残（株）")
    long_neg_vol = Column(Float, comment="一般信用の買残（株）")
    short_std_vol = Column(Float, comment="制度信用の売残（株）")
    long_std_vol = Column(Float, comment="制度信用の買残（株）")
    short_val = Column(Float, comment="売残の合計（円）。金額は申込日 2026-09-24 以前は NULL")
    long_val = Column(Float, comment="買残の合計（円）")
    short_neg_val = Column(Float, comment="一般信用の売残（円）")
    long_neg_val = Column(Float, comment="一般信用の買残（円）")
    short_std_val = Column(Float, comment="制度信用の売残（円）")
    long_std_val = Column(Float, comment="制度信用の買残（円）")


class LendingFee(Base):
    __tablename__ = "lending_fees"
    __table_args__ = (
        Index("ix_lending_fees_app_date", "app_date"),
        {"sqlite_with_rowid": False,
         "comment": "日証金の品貸料（逆日歩。東証。1 株あたりの円）。制度信用の売り方が払い、買い方が受け取る。"
                    "配布は直近の申込日だけなので、取り損ねた日は後から埋まらない。"
                    "申込日の料率は app/market/margin.py の lending_fees_for で引く"},
    )
    code = Column(String(5), primary_key=True, info={"ref": "stocks.code"})
    app_date = Column(Date, primary_key=True, comment="貸借申込日。料率が出るのは翌営業日の午前")
    settle_date = Column(Date, nullable=False, comment="決済日")
    over_lent = Column(Integer, nullable=False, comment="貸株超過株数。東証と PTS の合算")
    max_fee = Column(Float, nullable=False, comment="最高料率（円）。1 日 1 株")
    fee = Column(Float, comment="当日品貸料率（円）。1 株・品貸日数の合計で、days を掛けた後の値。"
                                "NULL=満額（株不足が無く料率の決定が無い）, 0=入札の結果 0 円")
    days = Column(Integer, comment="当日品貸日数。満額は NULL")
    restriction = Column(String, comment="日証金の制限。注意 / 停止。無ければ NULL")


class LendingStop(Base):
    __tablename__ = "lending_stops"
    __table_args__ = (
        {"sqlite_with_rowid": False,
         "comment": "日証金が貸借取引の申込を止めている銘柄。取った日ごとに一覧を丸ごと持つ。"
                    "配布は今の一覧だけなので、取り損ねた日は後から埋まらない。"
                    "現引きが止まる銘柄は app/market/margin.py の genbiki_stops_for で引く"},
    )
    taken_on = Column(Date, primary_key=True, comment="一覧を取った日（JST）")
    code = Column(String(5), primary_key=True, info={"ref": "stocks.code"})
    effective_on = Column(Date, nullable=False, comment="当初実施日。停止の範囲が後から現引きまで広がっても変わらない")
    blocks_genbiki = Column(Boolean, nullable=False, comment="1=新規売りと現引きの停止, 0=新規売りだけの停止")
    afternoon = Column(Boolean, nullable=False, comment="1=実施日は午後立会分から停止")


class IndexBar(Base):
    __tablename__ = "index_bars"
    __table_args__ = (
        Index("ix_index_bars_date", "date"),
        {"sqlite_with_rowid": False,
         "comment": "東証などが公表する指数の日足（J-Quants）。自前で計算する業種別の指数は market_index_daily。日経平均は無い"},
    )
    code = Column(String(4), primary_key=True, comment="J-Quants の指数コード。0000=TOPIX, 0070=グロース 250, 0075=REIT")
    date = Column(Date, primary_key=True)
    name = Column(String, comment="指数の名前。app/market/jquants_names.py に無いコードは NULL")
    open = Column(Float, comment="終値だけの指数（配当込み）は NULL。高値・安値も同じ")
    high = Column(Float)
    low = Column(Float)
    close = Column(Float)


class SectorShortSelling(Base):
    __tablename__ = "sector_short_selling"
    __table_args__ = ({"comment": "業種別の空売り代金（J-Quants short-ratio。円）。"
                                  "空売り比率は (short_restricted_value + short_unrestricted_value) ÷ 3 つの和"},)
    date = Column(Date, primary_key=True)
    s33 = Column(String(4), primary_key=True, comment="33 業種コード。9999=その他")
    sector33 = Column(String, comment="業種名。stocks.sector33 と同じ表記")
    sell_ex_short_value = Column(Float, comment="空売りを除く売り（実注文）の代金")
    short_restricted_value = Column(Float, comment="価格規制ありの空売りの代金")
    short_unrestricted_value = Column(Float, comment="価格規制なしの空売りの代金")


class ShortPosition(Base):
    __tablename__ = "short_positions"
    __table_args__ = (
        Index("ix_short_positions_code", "code", "calc_date"),
        {"sqlite_with_rowid": False,
         "comment": "空売り残高の報告（J-Quants short-sale-report。残高割合 0.5% 以上と、下回ったときの報告）。"
                    "行が無いことは残高 0 を意味しない"},
    )
    disc_date = Column(Date, primary_key=True, comment="公表日")
    seq = Column(Integer, primary_key=True, comment="その公表日の応答の中の順番。報告に一意なキーが無いため")
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"})
    calc_date = Column(Date, comment="計算日。残高の時点")
    seller = Column(String, comment="空売りをした者の名前。報告のまま（日本語と英語が混じる）")
    client = Column(String, comment="委託者・投資一任契約の相手方")
    fund = Column(String, comment="信託財産・運用財産の名前")
    ratio = Column(Float, comment="残高割合。0.0054 は 0.54%")
    shares = Column(Float, comment="残高（株）")
    units = Column(Float, comment="残高（売買単位）")
    prev_calc_date = Column(Date, comment="直近の計算日")
    prev_ratio = Column(Float, comment="直近の残高割合")
    notes = Column(Text, comment="備考。重複した報告の取り消しもここに書かれる")


MARKET_INDEX_KINDS = {"sector33": "33 業種（key は業種名）",
                      "scale": "規模区分（key は Core30 / Large70 / Mid400 / Small）",
                      "market": "市場区分（key はプライム / スタンダード / グロース）"}


class MarketIndexDaily(Base):
    __tablename__ = "market_index_daily"
    __table_args__ = ({"sqlite_with_rowid": False,
                       "comment": "業種・規模・市場区分ごとの日次騰落率。日次バッチが全期間を作り直す（app/market/market_index.py）。"
                                  "主キーを系列・日付の順にして、API が系列ごとに日付順で読む"},)
    kind = Column(_one_of(MARKET_INDEX_KINDS), primary_key=True)
    key = Column(String, primary_key=True)
    date = Column(Date, primary_key=True)
    ret = Column(Float, nullable=False, comment="前日の market_cap で加重した adj_close の前日比（0.01 が +1%）")
    n = Column(Integer, nullable=False, comment="数えた銘柄数")


class MarketBreadthDaily(Base):
    __tablename__ = "market_breadth_daily"
    __table_args__ = ({"sqlite_with_rowid": False,
                       "comment": "市場区分ごとの騰落数・新高値・新安値・出来高・売買代金。日次バッチが全期間を作り直す"},)
    date = Column(Date, primary_key=True)
    market = Column(String, primary_key=True, comment="プライム / スタンダード / グロース")
    up = Column(Integer, nullable=False, comment="adj_close が前日より高い銘柄数")
    down = Column(Integer, nullable=False)
    flat = Column(Integer, nullable=False)
    new_high = Column(Integer, comment="adj_high が前日までの 52 週高値（date − 364 日 以降の adj_high の最大）を上回った銘柄数。indicators の最初の日より前は NULL")
    new_low = Column(Integer, comment="adj_low が前日までの 52 週安値（同じ期間の adj_low の最小）を下回った銘柄数。indicators の最初の日より前は NULL")
    volume = Column(Float, nullable=False, comment="調整前の出来高の合計")
    turnover = Column(Float, nullable=False, comment="売買代金の合計（円）")


class Statement(Base):
    __tablename__ = "statements"
    disclosure_no = Column(String, primary_key=True)
    code = Column(String(5), index=True, info={"ref": "stocks.code"})
    disclosed_date = Column(Date, index=True)
    disclosed_time = Column(String)
    type_of_period = Column(String, comment="1Q/2Q/3Q/4Q/5Q/FY")
    type_of_document = Column(String)
    period_start = Column(Date)
    period_end = Column(Date)
    fiscal_year_start = Column(Date)
    fiscal_year_end = Column(Date)
    net_sales = Column(Float, comment="累計実績")
    operating_profit = Column(Float, comment="累計実績")
    ordinary_profit = Column(Float, comment="累計実績")
    profit = Column(Float, comment="累計実績")
    eps = Column(Float, comment="累計実績")
    f2_net_sales = Column(Float, comment="半期(2Q)会社予想")
    f2_operating_profit = Column(Float, comment="半期(2Q)会社予想")
    f2_ordinary_profit = Column(Float, comment="半期(2Q)会社予想")
    f2_profit = Column(Float, comment="半期(2Q)会社予想")
    f2_eps = Column(Float, comment="半期(2Q)会社予想")
    fy_net_sales = Column(Float, comment="通期会社予想")
    fy_operating_profit = Column(Float, comment="通期会社予想")
    fy_ordinary_profit = Column(Float, comment="通期会社予想")
    fy_profit = Column(Float, comment="通期会社予想")
    fy_eps = Column(Float, comment="通期会社予想")
    is_revision = Column(Boolean, default=False, comment="予想修正開示フラグ")
    raw_json = Column(Text, comment="元データ全項目")
    source = Column(_one_of("jquants", "xbrl", length=16), comment="NULL は J-Quants")
    withdrawn_forecasts = Column(
        ItemSet(*WITHDRAWABLE_ITEMS, length=80),
        comment="この開示で取り下げた（未定にした）予想。業績は通期、div_annual は年間配当。"
                "短信 XBRL で修正前の行だけある項目から付ける。NULL は印なし",
    )
    forecast_ranges = Column(
        JSON(none_as_null=True),
        comment="レンジで出た予想。raw_json のキー（FSales・NxFNp2Q・FDivAnn など）→ [下限, 上限]。"
                "数値列には中央値を入れ、raw_json が空のキーは parse_raw が中央値で埋める。短信 XBRL だけが書く。NULL はレンジなし",
    )
    __table_args__ = (
        Index(
            "ix_statements_earnings_cover",
            "code",
            "disclosed_date",
            "disclosure_no",
            "disclosed_time",
            "type_of_period",
            "type_of_document",
            "period_start",
            "period_end",
            "fiscal_year_start",
            "fiscal_year_end",
            "net_sales",
            "operating_profit",
            "ordinary_profit",
            "profit",
            "eps",
            "f2_net_sales",
            "f2_operating_profit",
            "f2_ordinary_profit",
            "f2_profit",
            "f2_eps",
            "fy_net_sales",
            "fy_operating_profit",
            "fy_ordinary_profit",
            "fy_profit",
            "fy_eps",
            "is_revision",
        ),
        {"comment": "決算短信 (J-Quants /fins/summary ほぼ生保存。短信 XBRL から作った行も入る)"},
    )


class Indicator(Base):
    __tablename__ = "indicators"
    code = Column(String(5), primary_key=True)
    date = Column(Date, primary_key=True)
    close = Column(Float)
    ma50 = Column(Float)
    ma150 = Column(Float)
    ma200 = Column(Float)
    ma200_slope_1m = Column(Float, comment="200日線の1ヶ月変化率")
    high_52w = Column(Float, comment="52 週高値。当日を含む date − 364 日 以降の adj_high の最大")
    low_52w = Column(Float, comment="52 週安値。同じ期間の adj_low の最小")
    rs_raw = Column(Float, comment="RS生値")
    rs_rank = Column(Integer, comment="1-99ランク")
    stage = Column(Integer, comment="1/2/3/4 (判定不能はNULL)")
    avg_volume_50 = Column(Float)
    __table_args__ = (
        Index("ix_ind_date_stage", "date", "stage"),
        {"info": {"ref": {"code, date": "daily_prices.code, date"}}, "comment": "日次算出テクニカル"},
    )


class ScreenMetric(Base):
    __tablename__ = "screen_metrics"
    __table_args__ = ({"comment": "銘柄を条件で探すための指標。上場中の普通株を 1 銘柄 1 行で持ち、日次バッチ（夕方と夜）が全部を入れ替える。"
                                  "値を出せないところは NULL（app/market/screen_metrics.py）"},)
    code = Column(String(5), primary_key=True, info={"ref": "stocks.code"})
    price_date = Column(Date, nullable=False, comment="株価の項目に使った最後の日足の日")
    computed_at = Column(JstDateTime, nullable=False)
    sales_growth_1y = Column(Float, comment="売上の増加率%。直近の本決算")
    sales_growth_min_2y = Column(Float, comment="売上の 2 年の毎年の増加率の最低値%")
    sales_growth_avg_2y = Column(Float, comment="売上の 2 年の年平均の増加率%")
    sales_growth_min_3y = Column(Float, comment="売上の 3 年の毎年の増加率の最低値%")
    sales_growth_avg_3y = Column(Float, comment="売上の 3 年の年平均の増加率%")
    sales_growth_min_5y = Column(Float, comment="売上の 5 年の毎年の増加率の最低値%")
    sales_growth_avg_5y = Column(Float, comment="売上の 5 年の年平均の増加率%")
    gp_growth_1y = Column(Float, comment="粗利益の増加率%。直近の本決算")
    gp_growth_min_2y = Column(Float, comment="粗利益の 2 年の毎年の増加率の最低値%")
    gp_growth_avg_2y = Column(Float, comment="粗利益の 2 年の年平均の増加率%")
    gp_growth_min_3y = Column(Float, comment="粗利益の 3 年の毎年の増加率の最低値%")
    gp_growth_avg_3y = Column(Float, comment="粗利益の 3 年の年平均の増加率%")
    gp_growth_min_5y = Column(Float, comment="粗利益の 5 年の毎年の増加率の最低値%")
    gp_growth_avg_5y = Column(Float, comment="粗利益の 5 年の年平均の増加率%")
    op_growth_1y = Column(Float, comment="営業利益の増加率%。直近の本決算")
    op_growth_min_2y = Column(Float, comment="営業利益の 2 年の毎年の増加率の最低値%")
    op_growth_avg_2y = Column(Float, comment="営業利益の 2 年の年平均の増加率%")
    op_growth_min_3y = Column(Float, comment="営業利益の 3 年の毎年の増加率の最低値%")
    op_growth_avg_3y = Column(Float, comment="営業利益の 3 年の年平均の増加率%")
    op_growth_min_5y = Column(Float, comment="営業利益の 5 年の毎年の増加率の最低値%")
    op_growth_avg_5y = Column(Float, comment="営業利益の 5 年の年平均の増加率%")
    np_growth_1y = Column(Float, comment="純利益の増加率%。直近の本決算")
    np_growth_min_2y = Column(Float, comment="純利益の 2 年の毎年の増加率の最低値%")
    np_growth_avg_2y = Column(Float, comment="純利益の 2 年の年平均の増加率%")
    np_growth_min_3y = Column(Float, comment="純利益の 3 年の毎年の増加率の最低値%")
    np_growth_avg_3y = Column(Float, comment="純利益の 3 年の年平均の増加率%")
    np_growth_min_5y = Column(Float, comment="純利益の 5 年の毎年の増加率の最低値%")
    np_growth_avg_5y = Column(Float, comment="純利益の 5 年の年平均の増加率%")
    eps_growth_1y = Column(Float, comment="EPSの増加率%。直近の本決算")
    eps_growth_min_2y = Column(Float, comment="EPSの 2 年の毎年の増加率の最低値%")
    eps_growth_avg_2y = Column(Float, comment="EPSの 2 年の年平均の増加率%")
    eps_growth_min_3y = Column(Float, comment="EPSの 3 年の毎年の増加率の最低値%")
    eps_growth_avg_3y = Column(Float, comment="EPSの 3 年の年平均の増加率%")
    eps_growth_min_5y = Column(Float, comment="EPSの 5 年の毎年の増加率の最低値%")
    eps_growth_avg_5y = Column(Float, comment="EPSの 5 年の年平均の増加率%")
    sales_yoy_q = Column(Float, comment="売上の前年同期比%。直近の 3 か月")
    sales_yoy_cum = Column(Float, comment="売上の前年同期比%。直近の累計")
    gp_yoy_q = Column(Float, comment="粗利益の前年同期比%。直近の 3 か月")
    gp_yoy_cum = Column(Float, comment="粗利益の前年同期比%。直近の累計")
    op_yoy_q = Column(Float, comment="営業利益の前年同期比%。直近の 3 か月")
    op_yoy_cum = Column(Float, comment="営業利益の前年同期比%。直近の累計")
    np_yoy_q = Column(Float, comment="純利益の前年同期比%。直近の 3 か月")
    np_yoy_cum = Column(Float, comment="純利益の前年同期比%。直近の累計")
    eps_yoy_q = Column(Float, comment="EPSの前年同期比%。直近の 3 か月")
    eps_yoy_cum = Column(Float, comment="EPSの前年同期比%。直近の累計")
    fc_sales_growth = Column(Float, comment="売上の通期予想の増加率%。前期の実績と比べる")
    fc_op_growth = Column(Float, comment="営業利益の通期予想の増加率%。前期の実績と比べる")
    fc_np_growth = Column(Float, comment="純利益の通期予想の増加率%。前期の実績と比べる")
    fc_eps_growth = Column(Float, comment="EPSの通期予想の増加率%。前期の実績と比べる")
    fc_op_revision = Column(Float, comment="営業利益の通期予想の、期初の予想からの修正率%。上方がプラス、修正が無ければ 0")
    op_progress = Column(Float, comment="営業利益の進捗率%。1Q〜3Q だけ")
    op_progress_diff = Column(Float, comment="営業利益の進捗率の前年同期との差（ポイント）")
    per = Column(Float, comment="予想 PER")
    pbr = Column(Float, comment="PBR")
    dividend_yield = Column(Float, comment="予想配当利回り%")
    peg_3y = Column(Float, comment="予想 PER ÷ eps_growth_avg_3y")
    peg_fc = Column(Float, comment="予想 PER ÷ fc_eps_growth")
    roe = Column(Float, comment="ROE%。直近の本決算")
    equity_ratio = Column(Float, comment="自己資本比率%")
    op_margin = Column(Float, comment="営業利益率%。直近の本決算")
    payout_fc = Column(Float, comment="予想配当性向%。予想の年間配当 ÷ 予想 EPS")
    div_up_years = Column(Integer, comment="連続増配の年数。実績だけ")
    div_up_from_start = Column(Boolean, comment="div_up_years がデータの始まりまで続いた印。本当の年数はもっと長いかもしれない")
    market_cap = Column(Float, comment="時価総額（億円）。自己株を除く")
    turnover_20d = Column(Float, comment="売買代金の 20 営業日の平均（億円）。売買の無い日は 0 と数える")
    ret_20d = Column(Float, comment="20 日の騰落率%")
    ret_60d = Column(Float, comment="60 日の騰落率%")
    from_high_52w = Column(Float, comment="52 週高値からの距離%。高値と同じなら 0")
    rs_rank = Column(Integer, comment="RS。1〜99")
    last_earnings_date = Column(Date, comment="直近の決算短信の発表日")
    op_turned_profit = Column(Boolean, comment="累計の営業利益が前年同期の赤字から黒字になった")
    margin_type = Column(String, comment="貸借 / 信用 / その他。NULL は区分の記録が無い")
    margin_ratio = Column(Float, comment="信用倍率。信用買残 ÷ 信用売残。売残が 0 なら NULL")
    margin_long_days = Column(Float, comment="信用買残 ÷ 20 営業日の平均出来高（日）。分割の前後は株数をそろえる")
    margin_short_days = Column(Float, comment="信用売残 ÷ 20 営業日の平均出来高（日）")


class EarningsDatePub(Base):
    __tablename__ = "earnings_date_pubs"
    code = Column(String(5), primary_key=True, info={"ref": "stocks.code"})
    fq_name = Column(String(8), primary_key=True, comment="1Q | 2Q | 3Q | FY")
    pub_date = Column(Date, primary_key=True, info={"ref": "earnings_date_fetches.pub_date"})
    sch_date = Column(Date, nullable=True, comment="NULL は未定。欠測ではない")
    fye = Column(String(4), nullable=False, comment="MMDD。0299 は 2月末")
    co_name = Column(String, nullable=False)
    __table_args__ = (
        Index("ix_earnings_date_pubs_sch_date", "sch_date"),
        {
            "comment": (
                "決算発表予定の発表履歴。発表のたびに 1 行。現在の予定は (code, fq_name) で pub_date が最新の行。"
                "移動前の日が残っている"
            ),
        },
    )


class EarningsDateFetch(Base):
    __tablename__ = "earnings_date_fetches"
    __table_args__ = ({"comment": "取り終えた発表日。空の応答も n=0 で残す。pubs の写しではない"},)
    pub_date = Column(Date, primary_key=True)
    n = Column(Integer, nullable=False)


class EarningsEvent(Base):
    __tablename__ = "earnings_events"
    __table_args__ = ({
        "info": {"ref": {
            "code, disclosed_date": "statements.code, disclosed_date",
            "code, next_disclosed_date": "statements.code, disclosed_date",
            "code, base_date": "daily_prices.code, date",
            "code, end_date": "daily_prices.code, date",
        }},
        "comment": "決算発表イベントと発表後パフォーマンス",
    },)
    code = Column(String(5), primary_key=True)
    disclosed_date = Column(Date, primary_key=True)
    base_date = Column(Date, comment="決算後に買えた最初の値")
    base_price = Column(Float, comment="決算後に買えた最初の値")
    return_1d = Column(Float)
    return_5d = Column(Float)
    return_20d = Column(Float)
    return_60d = Column(Float)
    return_to_date = Column(Float)
    alpha_1d = Column(Float, comment="対TOPIX超過リターン")
    alpha_5d = Column(Float, comment="対TOPIX超過リターン")
    alpha_20d = Column(Float, comment="対TOPIX超過リターン")
    alpha_60d = Column(Float, comment="対TOPIX超過リターン")
    alpha_to_date = Column(Float, comment="対TOPIX超過リターン")
    disclosed_time = Column(String, comment="その日の決算短信のうち一番早い発表時刻")
    is_first = Column(Boolean, comment="その期（決算期 × 四半期）の最初の決算短信。訂正・予想修正だけは偽")
    next_disclosed_date = Column(Date, comment="同じ銘柄の次の期の最初の決算短信の日。まだ無ければ NULL")
    end_date = Column(Date, comment="return_to_next の終点（次の決算の前営業日。無ければ株価の最終日）")
    return_to_next = Column(Float, comment="次の決算の前日終値まで（%）")
    alpha_to_next = Column(Float, comment="対TOPIX超過リターン")


class MonthlyIssuer(Base):
    __tablename__ = "monthly_issuers"
    __table_args__ = ({"comment": "発行体ごとの月次属性"},)
    code = Column(String(5), primary_key=True, info={"ref": "stocks.code"})
    industry = Column(
        String(50), nullable=False, default="その他", server_default="その他",
        comment="月次業種。stocks.sector33 とは別",
    )
    last_ingested_at = Column(
        JstDateTime, nullable=True, comment="ingest でセルが変わったときだけ更新。NULL は新着ではない",
    )


class MonthlyTable(Base):
    __tablename__ = "monthly_tables"
    __table_args__ = ({"comment": "銘柄×年度の月次表 (暦月1〜12。会計月ではない)"},)
    code = Column(String(5), primary_key=True, info={"ref": "monthly_issuers.code"})
    year = Column(Integer, primary_key=True, comment="西暦4桁")


class MonthlyElement(Base):
    __tablename__ = "monthly_elements"
    __table_args__ = ({"info": {"ref": {"code, year": "monthly_tables.code, year"}}, "comment": "月次表の行"},)
    code = Column(String(5), primary_key=True)
    year = Column(Integer, primary_key=True)
    element = Column(String(50), primary_key=True, comment="登録時の正規名")
    sort_order = Column(Integer, nullable=False, comment="登録順")
    unit = Column(
        _one_of("number", "yoy_index", length=16), nullable=False,
        default="number", server_default="number", comment="number | yoy_index",
    )


class MonthlyElementSource(Base):
    __tablename__ = "monthly_element_sources"
    __table_args__ = ({
        "info": {"ref": {"code, year, element": "monthly_elements.code, year, element"}},
        "comment": "送られてきたままの行名 → 今の保存名。正規化の差分スナップショットの入力",
    },)
    code = Column(String(5), primary_key=True)
    year = Column(Integer, primary_key=True)
    source_label = Column(String(50), primary_key=True, comment="受け取ったまま（正規化前）。前後の空白だけ落とす")
    unit = Column(String(16), primary_key=True, comment="受け取ったまま（正規化前）。yoy_pct 可")
    element = Column(String(50), nullable=False, index=True, comment="今の保存名")
    via = Column(
        _one_of("api", "doc", "ir_html", "ir_json", "ir_xls", {"legacy": "記録前からある行。保存名そのものを入れる"}, length=16),
        nullable=False, comment="経路",
    )
    first_seen_at = Column(JstDateTime, nullable=False)
    last_seen_at = Column(JstDateTime, nullable=False)


class MonthlyValue(Base):
    __tablename__ = "monthly_values"
    __table_args__ = ({
        "info": {"ref": {"code, year, element": "monthly_elements.code, year, element"}},
        "comment": "月次セル",
    },)
    code = Column(String(5), primary_key=True)
    year = Column(Integer, primary_key=True)
    element = Column(String(50), primary_key=True)
    month = Column(Integer, primary_key=True)
    value = Column(Float, nullable=False, comment="数値のみ (単位・カンマ付き文字列は拒否)")


class MonthlyPastValue(Base):
    __tablename__ = "monthly_past_values"
    __table_args__ = ({
        "info": {"ref": {"code, year, element, month": "monthly_values.code, year, element, month"}},
        "comment": "会社の訂正や確報で差し替わる前の月次の値。as_of で当時の値を返すために持つ",
    },)
    code = Column(String(5), primary_key=True)
    year = Column(Integer, primary_key=True)
    element = Column(String(50), primary_key=True)
    month = Column(Integer, primary_key=True)
    until = Column(JstDateTime, primary_key=True, comment="次の値が読めるようになった日時。この時刻より前だけ、この値が見えていた")
    value = Column(Float, nullable=False)
    replaced_by = Column(Text, comment="次の値の出どころ（ファイル名、開示番号、URL）")


class MonthlyPublication(Base):
    __tablename__ = "monthly_publications"
    __table_args__ = ({
        "info": {"ref": {"code, year": "monthly_tables.code, year"}},
        "comment": "銘柄×暦年×月の最初の公表。セルごとでも開示の履歴でもない",
    },)
    code = Column(String(5), primary_key=True)
    year = Column(Integer, primary_key=True, comment="暦年")
    month = Column(Integer, primary_key=True, comment="1〜12")
    published_on = Column(
        Date, nullable=True,
        comment="JST の公表日。分からないときは NULL で、月末や取込日を入れない",
    )
    published_time = Column(
        String(8), nullable=True,
        comment="HH:MM:SS。TDnet の開示時刻があるときだけ。無ければ NULL",
    )
    basis = Column(
        _one_of(
            {"tdnet": "TDnet の開示日。時刻があれば published_time。いちばん確か"},
            {"ir_page": "IR のページ・表計算・JSON に書いてある暦日。時刻は無い"},
            {"manual": "人がニュース記事などで調べた発表日。出どころは残さない"},
            {"first_seen": "ページに公表日が無く、バッチがその月を最初に見た日。観測の上限"},
            {"unknown": "公表日は分からない。published_on は NULL。unknown_reason がある"},
            length=16,
        ),
        nullable=False,
        comment="日付の出どころ。同じ日なら tdnet、ir_page、manual、first_seen の順に確か",
    )
    confidence = Column(
        _one_of(
            {"exact": "題名の年月かページの暦日から、その月だと特定できた"},
            {"estimated": "取得日という上限か、人や AI が推定として書いた日"},
            {"unknown": "公表日は分からない。published_on は NULL"},
            length=16,
        ),
        nullable=False,
        comment="exact は題名かページの暦日。estimated は取得日か人や AI の推定。unknown は日付なし",
    )
    unknown_reason = Column(
        String(32), nullable=True,
        comment="basis が unknown のときだけ。carried_history / manual / no_source / "
                "no_page_date / unspecified。日付がある行は NULL",
    )
    source_ref = Column(
        Text, nullable=True,
        comment="ファイル名、開示番号、URL。日付そのものではない",
    )
    recorded_at = Column(JstDateTime, nullable=False, comment="この行を書いた、またはより確かだと入れ替えた時刻")


class DataVersion(Base):
    __tablename__ = "data_versions"
    __table_args__ = ({"comment": "読み取り結果を使い回すための版。対象表のトリガーが version を +1 する"},)
    name = Column(
        String, primary_key=True,
        comment="使い回す結果の名前。monthly_list は月次一覧（/monthly、/api/v1/tables、/sitemap.xml）",
    )
    version = Column(Integer, nullable=False, default=0, server_default="0")


def _tdnet_disclosure_no(context) -> str | None:
    row = context.get_current_parameters()
    doc_id = row["doc_id"]
    return {"tdnet": doc_id[-14:], "tdnet_pdf": doc_id}.get(row["source"])


class XbrlFiling(Base):
    __tablename__ = "xbrl_filings"
    id = Column(Integer, primary_key=True)
    code = Column(String(5), nullable=False, index=True, info={"ref": "stocks.code"},
                  comment="edinet は書類一覧の code。上場廃止で stocks に無いこともある")
    source = Column(_one_of("tdnet", "edinet", "tdnet_pdf", length=16), nullable=False, default="tdnet")
    doc_id = Column(
        String(64), nullable=False,
        comment="tdnet は TDnet xbrl_id（ZIP 名）、edinet は EDINET の docID、tdnet_pdf は開示番号 14 桁",
    )
    disclosure_no = Column(
        String(14), index=True, default=_tdnet_disclosure_no, info={"ref": "statements.disclosure_no"},
        comment="TDnet の開示番号 14 桁。tdnet は doc_id の末尾 14 桁、tdnet_pdf は doc_id。edinet は NULL",
    )
    doc_type = Column(
        _one_of("annual", "quarterly", "semiannual", "forecast_revision", "dividend_revision", "other", length=32),
        nullable=False, default="other",
    )
    period_type = Column(_one_of("FY", "Q1", "Q2", "Q3", length=8))
    fiscal_year_end = Column(Date)
    submitted_at = Column(JstDateTime, nullable=False)
    title = Column(Text)
    accounting_standard = Column(_one_of("JPGAAP", "IFRS", "USGAAP", length=16))
    is_amendment = Column(Boolean, nullable=False, default=False)
    raw_path = Column(
        Text, nullable=False,
        comment="tdnet は data/xbrl からの相対パス（manifest.path）。edinet は edinet:<doc_id>、tdnet_pdf は tdnet_pdf:<開示番号>",
    )
    raw_sha256 = Column(String(64), comment="manifest.sha256")
    parse_status = Column(_one_of("pending", "parsed", "failed", "skipped", length=16), nullable=False, default="pending")
    parse_error = Column(Text)
    parsed_at = Column(UtcDateTime)
    normalized_at = Column(UtcDateTime, comment="正規化を終えた時刻。行が 0 件でも入る。作り直しの始めに NULL へ戻す")
    documents_status = Column(
        _one_of("stored", {"empty": "選べる HTML が 0 件"}, length=16), comment="原文。NULL=まだ",
    )
    presentation_status = Column(_one_of("ok", "none", "gone", "failed", length=8), comment="表示リンク")
    created_at = Column(UtcDateTime, nullable=False)
    __table_args__ = (
        UniqueConstraint("source", "doc_id", name="uq_xbrl_filings_source_doc"),
        Index("idx_xbrl_filings_code_submitted", "code", "submitted_at"),
        Index("idx_xbrl_filings_parse_status", "parse_status"),
        Index(
            "idx_xbrl_filings_id_disclosure_cover",
            "id", "parse_status", "source", "disclosure_no", "submitted_at",
        ),
        Index(
            "idx_xbrl_filings_standard_disclosure_cover",
            "code", "parse_status", "fiscal_year_end", "accounting_standard", "disclosure_no", "submitted_at",
        ),
        {"comment": "開示 1 件（1 ZIP = 1 filing）"},
    )


class XbrlDocument(Base):
    __tablename__ = "xbrl_documents"
    __table_args__ = ({"comment": "短信 ZIP の表示用 HTML。書類ごとに表示順で並べる"},)
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), primary_key=True)
    seq = Column(Integer, primary_key=True, comment="表示順。0 から")
    part = Column(
        _one_of({
            "summary": "サマリー",
            "qualitative": "添付資料まるごと",
            "attachment": "qualitative.htm が無い書類の本表 iXBRL",
        }, length=16),
        nullable=False,
    )
    file_name = Column(Text, nullable=False, comment="ZIP の中のファイル名（パスなし）")
    html_gz = Column(LargeBinary, nullable=False, comment="元の HTML を gzip。script などの除去は表示のとき")
    bytes = Column(Integer, nullable=False, comment="圧縮前")
    sha256 = Column(String(64), nullable=False, comment="圧縮前")
    created_at = Column(UtcDateTime, nullable=False)


class TdnetDisclosure(Base):
    __tablename__ = "tdnet_disclosures"
    disclosure_no = Column(String(14), primary_key=True, comment="TDnet の開示番号（PDF 名・ZIP 名の後ろ 14 桁）")
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"})
    disclosed_at = Column(JstDateTime, nullable=False, comment="開示の時刻（分まで）")
    title = Column(Text, comment="TDnet の表題。statements だけで知った開示は NULL")
    pdf_name = Column(String(18), comment="TDnet の PDF 名（.pdf を除く 18 字）")
    xbrl_name = Column(String(18), comment="XBRL ZIP 名（.zip を除く 18 字）")
    origin = Column(
        _one_of({
            "tdnet_list": "TDnet の開示一覧（表題と時刻の正本）",
            "irbank": "IR BANK の開示一覧",
            "xbrl": "xbrl_filings（source が tdnet か tdnet_pdf）",
            "corpus_timely": "corpus.db の適時開示",
            "tdnet_pdf": "tdnet_pdf_documents",
            "statements": "J-Quants の statements（表題が無い）",
        }, length=16),
        nullable=False,
        comment="行を知った元。上ほど強く、弱い元は強い元の値を上書きせず、空の列だけ埋める（app/xbrl/disclosures.py の merge）",
    )
    __table_args__ = (
        Index("idx_tdnet_disclosures_code_at", "code", "disclosed_at"),
        {"comment": "TDnet の開示 1 件に 1 行。種類は持たず、表題から app/disclosure_kinds.py で決める"},
    )


TRANSCRIPT_SOURCES = {"logmi": "ログミーファイナンス（finance.logmi.jp）"}


class Transcript(Base):
    __tablename__ = "transcripts"
    source = Column(_one_of(TRANSCRIPT_SOURCES, length=8), primary_key=True)
    source_id = Column(String(32), primary_key=True, comment="元の記事番号")
    code = Column(String(5), info={"ref": "stocks.code"}, comment="記事の提供元の 5 桁。証券コードが無い記事は NULL")
    company_name = Column(Text, comment="記事の提供元")
    title = Column(Text, nullable=False)
    subtitle = Column(Text, comment="「2027年3月期第2四半期決算説明」など。期には直さない")
    held_on = Column(Date, comment="説明会の開催日")
    published_at = Column(JstDateTime, nullable=False, comment="記事の公開日時（秒まで）。corpus の available_at")
    url = Column(Text, nullable=False)
    status = Column(
        _one_of({
            "ok": "全文を取れ、code が stocks にある。corpus に入れた。取り直さない",
            "truncated": "会員の壁で本文が切れた。corpus に入れず、次の回に取り直す",
            "no_code": "証券コードが無いか stocks に無い。台帳と原本だけ。取り直さない",
        }, length=16),
        nullable=False,
    )
    fetched_at = Column(UtcDateTime, nullable=False)
    raw_sha256 = Column(String(64), nullable=False, comment="data/<source>/<source_id>.html.gz の中身（展開後）の")
    __table_args__ = (
        Index("idx_transcripts_code_at", "code", "published_at"),
        {"comment": "説明会の書き起こし 1 本に 1 行（KAB-846）。本文は corpus.db の sections（doc_id は <source>-<source_id>）"},
    )


class TranscriptTag(Base):
    __tablename__ = "transcript_tags"
    source = Column(_one_of(TRANSCRIPT_SOURCES, length=8), primary_key=True)
    source_id = Column(String(32), primary_key=True)
    tag = Column(String(64), primary_key=True)
    __table_args__ = ({"comment": "書き起こしの記事に付いたタグ（決算説明会・個人投資家向け説明会・質疑応答あり など）"},)


class TdnetPdfDocument(Base):
    __tablename__ = "tdnet_pdf_documents"
    __table_args__ = ({"comment": "TDnet の開示 PDF（IR BANK の保管分）を HTML に変換したもの"},)
    disclosure_no = Column(
        String(14), primary_key=True, info={"ref": "statements.disclosure_no"},
        comment="TDnet の docID（= XBRL ZIP 名の後ろ 14 桁）",
    )
    code = Column(String(5), nullable=False, index=True, info={"ref": "stocks.code"}, comment="statements から")
    disclosed_date = Column(Date, comment="statements から")
    disclosed_time = Column(String(8), comment="statements から")
    title = Column(Text, comment="1 ページ目の題名。取れなければ statements.type_of_document")
    status = Column(
        _one_of({"ok": "html あり", "missing": "PDF が 404", "failed": "取得・変換の失敗"}, length=16), nullable=False,
    )
    error = Column(Text, comment="status が failed のときの理由")
    html_gz = Column(LargeBinary, comment="変換後の HTML を gzip")
    bytes = Column(Integer, comment="変換後 HTML（圧縮前）")
    sha256 = Column(String(64), comment="変換後 HTML（圧縮前）")
    pages = Column(Integer, comment="元の PDF")
    pdf_bytes = Column(Integer, comment="元の PDF")
    pdf_sha256 = Column(String(64), comment="元の PDF")
    converter = Column(String(16), comment="変換器の版（app/xbrl/pdf/convert.py CONVERTER）")
    created_at = Column(UtcDateTime, nullable=False)


class XbrlElement(Base):
    __tablename__ = "xbrl_elements"
    id = Column(Integer, primary_key=True)
    namespace_uri = Column(Text, nullable=False)
    namespace_key = Column(String(64), nullable=False, comment="'jppfs_cor' / 'tse-ed-t' / 'jpigp_cor' / 'custom' 等")
    local_name = Column(String(255), nullable=False)
    label_ja = Column(Text)
    label_en = Column(Text)
    item_type = Column(String(16))
    is_custom = Column(Boolean, nullable=False, default=False)
    first_seen_at = Column(UtcDateTime, nullable=False)
    __table_args__ = (
        UniqueConstraint("namespace_uri", "local_name", name="uq_xbrl_elements_ns_local"),
        Index("idx_xbrl_elements_key", "namespace_key", "local_name"),
        Index("idx_xbrl_elements_local", "local_name"),
        {"comment": "XBRL の要素。名前空間 × 名前で 1 行"},
    )


Index(
    "idx_xbrl_elements_ext_key",
    literal_column("'ext:'").concat(XbrlElement.__table__.c.local_name),
    _table=XbrlElement.__table__,
)


class XbrlContext(Base):
    __tablename__ = "xbrl_contexts"
    id = Column(Integer, primary_key=True)
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), nullable=False)
    context_ref = Column(String(255), nullable=False)
    period_type = Column(_one_of("instant", "duration", length=16), nullable=False)
    start_date = Column(Date)
    end_date = Column(Date, nullable=False)
    is_consolidated = Column(Integer, nullable=False, default=1, comment="1=連結 / 0=単体。判定不能は 1")
    relative_period = Column(_one_of("current", "prior1", "prior2", length=16))
    dimensions_json = Column(Text, nullable=False, default="{}")
    has_dimensions = Column(Boolean, nullable=False, default=False)
    member_labels_json = Column(
        Text,
        comment="次元メンバー → その書類のラベル（日本語）。標準メンバーも会社が名前を付け替える",
    )
    __table_args__ = (
        UniqueConstraint("filing_id", "context_ref", name="uq_xbrl_contexts_filing_ref"),
        Index("idx_xbrl_contexts_filing", "filing_id"),
        {"comment": "開示ごとのコンテキスト（期間・連結か個別か・次元）"},
    )


class XbrlFact(Base):
    __tablename__ = "xbrl_facts"
    id = Column(Integer, primary_key=True)
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), nullable=False)
    element_id = Column(Integer, ForeignKey("xbrl_elements.id"), nullable=False)
    context_id = Column(Integer, ForeignKey("xbrl_contexts.id"), nullable=False)
    unit = Column(String(64))
    decimals = Column(Integer)
    scale = Column(Integer)
    value_num = Column(Numeric(30, 4), comment="scale/sign 適用後")
    value_text = Column(Text)
    is_nil = Column(Boolean, nullable=False, default=False)
    __table_args__ = (
        UniqueConstraint(
            "filing_id", "element_id", "context_id", "unit",
            name="uq_xbrl_facts_key",
        ),
        Index("idx_xbrl_facts_filing", "filing_id"),
        Index("idx_xbrl_facts_element", "element_id"),
        {"comment": "開示の値（生データ層）。開示 × 要素 × コンテキスト"},
    )


class XbrlPresentationRole(Base):
    __tablename__ = "xbrl_presentation_roles"
    __table_args__ = ({"comment": "書類の表示リンク（*pre.xml）のうち財務3表の区分"},)
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), primary_key=True)
    role = Column(String(255), primary_key=True, comment="区分名（role URI の最後。'rol_ConsolidatedBalanceSheet'）")
    seq = Column(Integer, nullable=False, comment="書類の中で保存した区分の順（0 から）")
    statement = Column(_one_of("BS", "PL", "CF", length=8), nullable=False)
    is_consolidated = Column(Boolean, nullable=False)
    is_ifrs = Column(Boolean, nullable=False)
    items_json = Column(
        Text, nullable=False,
        comment=(
            "区分の要素を表示の順に並べた JSON の配列。1 要素は [namespace_key, local_name, is_custom(0/1), "
            "preferredLabel の種類 or null, 深さ, 見出しの表示名 or null]。"
            "深さは区分の根からの段（0 から。落とした構造の要素は数えない）。"
            "表示名は見出しの要素（名前に Abstract）だけ。深さと表示名の無い古い行は 4 つ"
        ),
    )
    generated_at = Column(UtcDateTime, nullable=False)


class XbrlStdItem(Base):
    __tablename__ = "xbrl_std_items"
    id = Column(Integer, primary_key=True)
    code = Column(String(64), nullable=False, unique=True, comment="'net_sales'")
    statement = Column(_one_of("BS", "PL", "CF", "OTHER", "SEG", length=8), nullable=False)
    section = Column(String(64))
    label_ja = Column(String(128), nullable=False)
    display_order = Column(Integer, nullable=False, default=0)
    sign = Column(_one_of("natural", "invert", length=16), nullable=False, default="natural")
    is_required = Column(Boolean, nullable=False, default=False)
    unit = Column(
        String(32),
        comment=(
            "xbrl_financials.unit に入れる単位。NULL は fact の単位（JPY / USD / JPYPerShares 等）。"
            "fact が pure（人数・年数・比率）のときだけ科目側で persons / years / ratio と決める"
        ),
    )
    __table_args__ = ({"comment": "標準科目"},)


class XbrlElementMapping(Base):
    __tablename__ = "xbrl_element_mappings"
    id = Column(Integer, primary_key=True)
    std_item_id = Column(Integer, ForeignKey("xbrl_std_items.id"), nullable=False)
    namespace_key = Column(String(64), nullable=False)
    local_name = Column(String(255), nullable=False)
    priority = Column(Integer, nullable=False, default=100)
    accounting_standard = Column(String(16), comment="NULL=全共通")
    note = Column(Text)
    part = Column(
        _one_of({"months": "同じ科目・context の値に 月÷12 を足す（有報の「40歳3ヶ月」は年と月が別の要素）"}, length=16),
        comment="NULL は値そのもの",
    )
    __table_args__ = (
        UniqueConstraint(
            "std_item_id", "namespace_key", "local_name", "accounting_standard",
            name="uq_xbrl_element_mappings",
        ),
        Index("idx_xbrl_mappings_elem", "namespace_key", "local_name"),
        {"comment": "XBRL の要素 → 標準科目の対応"},
    )


class XbrlFinancial(Base):
    __tablename__ = "xbrl_financials"
    id = Column(Integer, primary_key=True)
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"})
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), nullable=False)
    std_item_id = Column(Integer, ForeignKey("xbrl_std_items.id"), nullable=False)
    is_consolidated = Column(Boolean, nullable=False)
    period_type = Column(_one_of("FY", "Q1", "Q2", "Q3", length=8), nullable=False)
    period_start = Column(Date)
    period_end = Column(Date, nullable=False)
    value = Column(Numeric(30, 4), nullable=False)
    unit = Column(String(32), nullable=False, default="JPY")
    value_kind = Column(
        _one_of("actual", "forecast", {"forecast_previous": "前回予想（EarnForecastRevision の PreviousMember）"}, length=24),
        nullable=False, default="actual", server_default="actual",
    )
    range_side = Column(
        _one_of({"point": "点予想"}, "lower", "upper", length=16), nullable=False, default="point", server_default="point",
        comment="レンジ予想",
    )
    target_period = Column(
        _one_of("FY", "H1", "Q1", "Q2", "Q3", "year_end", "annual", length=16),
        nullable=False, default="FY", server_default="FY", comment="数値が指す期間",
    )
    source_fact_id = Column(Integer, ForeignKey("xbrl_facts.id"))
    source_element_id = Column(Integer, ForeignKey("xbrl_elements.id"))
    source_layer = Column(_one_of({"primary": "本表", "summary": "短信サマリー（tse-ed-t / tse-re-t）"}, length=16))
    generated_at = Column(UtcDateTime, nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "filing_id", "std_item_id", "is_consolidated", "period_end",
            "value_kind", "range_side", "target_period",
            name="uq_xbrl_financials_key",
        ),
        Index(
            "idx_xbrl_financials_gp_cover",
            "code", "std_item_id", "value_kind", "is_consolidated",
            "period_start", "period_end", "value", "filing_id",
        ),
        {"comment": "標準科目ごとの値（正規化層）。xbrl_facts から再生成できる"},
    )


class XbrlPdfMatch(Base):
    __tablename__ = "xbrl_pdf_matches"
    fact_id = Column(Integer, ForeignKey("xbrl_facts.id"), primary_key=True)
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), nullable=False)
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"})
    is_consolidated = Column(Boolean, nullable=False)
    statement = Column(_one_of("BS", "PL", "CF", length=8), nullable=False)
    element_key = Column(String(300), comment="行のキー（'AdvancesReceived' / 'ext:<local_name>'）。付かなければ NULL")
    sign = Column(Integer, nullable=False, default=1, comment="PDF の値に掛けると XBRL の向き")
    matched_by = Column(_one_of("value", "name", "standard", "fix", length=8), comment="付かなければ NULL")
    generated_at = Column(UtcDateTime, nullable=False)
    __table_args__ = (
        Index("idx_xbrl_pdf_matches_filing", "filing_id"),
        Index("idx_xbrl_pdf_matches_code", "code"),
        Index("idx_xbrl_pdf_matches_key", "element_key", "code"),
        {"comment": "短信 PDF の行 → XBRL の要素。PDF だけの期の本表の当期 fact 1 つに 1 行。値は持たない"},
    )


class XbrlSegment(Base):
    __tablename__ = "xbrl_segments"
    id = Column(Integer, primary_key=True)
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"})
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), nullable=False)
    std_item_id = Column(Integer, ForeignKey("xbrl_std_items.id"), nullable=False, comment="statement='SEG'")
    axis = Column(String(255), nullable=False, comment="'jpcrp_cor:OperatingSegmentsAxis'")
    member = Column(String(255), nullable=False, comment="'prefix:localName'（会社独自は jpcrp030000-asr_E...）")
    member_label_ja = Column(String(255), comment="その書類のラベル")
    member_kind = Column(
        _one_of({
            "segment": "各セグメント",
            "subtotal": "報告セグメント計",
            "other": "その他",
            "total": "合計",
            "reconciling": "調整額",
            "unknown": "どれにも当たらない",
        }, length=16),
        nullable=False,
    )
    is_consolidated = Column(Boolean, nullable=False)
    period_type = Column(_one_of("FY", "Q1", "Q2", "Q3", length=8), nullable=False, comment="filing の period_type")
    period_start = Column(Date)
    period_end = Column(Date, nullable=False)
    value = Column(Numeric(30, 4), nullable=False)
    unit = Column(String(32), nullable=False, default="JPY")
    source_fact_id = Column(Integer, ForeignKey("xbrl_facts.id"))
    source_element_id = Column(Integer, ForeignKey("xbrl_elements.id"), comment="どの物差しを採ったか")
    is_prior = Column(Boolean, nullable=False, default=False, server_default="0", comment="その書類の前年同期の欄の値")
    generated_at = Column(UtcDateTime, nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "filing_id", "std_item_id", "axis", "member", "is_consolidated", "period_end",
            name="uq_xbrl_segments_key",
        ),
        Index("idx_xbrl_segments_lookup", "code", "std_item_id", "period_end"),
        Index("idx_xbrl_segments_filing", "filing_id"),
        {"comment": "セグメント注記の正規化層。xbrl_financials と同じく再生成できる"},
    )


GEO_METRICS = {
    "revenue": "外部顧客への売上高（売上収益）",
    "ppe": "有形固定資産（IFRS は非流動資産）",
}


class XbrlGeoStatus(Base):
    __tablename__ = "xbrl_geo_status"
    id = Column(Integer, primary_key=True)
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"})
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), nullable=False)
    metric = Column(_one_of(GEO_METRICS, length=8), nullable=False)
    status = Column(
        _one_of({
            "parsed": "表を読み、地域の和・合計行・書類の売上（有形固定資産は日本基準の BS）が合った",
            "omitted_domestic_90": "本邦が 90% を超える（または本邦以外が無い）ため記載を省略",
            "in_segments": "地域の内訳はセグメント情報と同じ区分のため記載を省略",
            "no_table": "地域の表も省略の文も無い",
            "failed": "規則で表を読めなかった",
            "mismatch": "読めたが、和・合計・売上のどれかが合わない",
        }, length=24),
        nullable=False,
    )
    reason = Column(Text, comment="parsed 以外の理由。省略の文、失敗の種類、不一致の差額")
    period_start = Column(Date)
    period_end = Column(Date)
    is_consolidated = Column(Boolean)
    unit_yen = Column(BigInteger, comment="表の単位（千円なら 1000）")
    total_yen = Column(BigInteger, comment="parsed のときの合計（合計行が無ければ地域の和）")
    sales_yen = Column(BigInteger, comment="照合に使った同じ書類の売上（revenue だけ）")
    generated_at = Column(UtcDateTime, nullable=False)
    __table_args__ = (
        UniqueConstraint("filing_id", "metric", name="uq_xbrl_geo_status_key"),
        Index("idx_xbrl_geo_status_code", "code", "metric"),
        {"comment": "有報の「地域ごとの情報」を読んだ結果。書類と metric ごとに 1 行。ZIP から作り直せる"},
    )


class XbrlGeoRegion(Base):
    __tablename__ = "xbrl_geo_regions"
    id = Column(Integer, primary_key=True)
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"})
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), nullable=False)
    metric = Column(_one_of(GEO_METRICS, length=8), nullable=False)
    seq = Column(Integer, nullable=False, comment="表の中の並び")
    region_label = Column(String(255), nullable=False, comment="書類の地域名（見出しの「(1)売上高/」などを外したもの）")
    raw_label = Column(String(255), nullable=False, comment="表の行・列の見出しをつないだまま")
    is_domestic = Column(Boolean, comment="日本・本邦・国内。合計行は NULL")
    is_total = Column(Boolean, nullable=False)
    in_sum = Column(Boolean, nullable=False, comment="地域の和に入れる行。合計・小計・「うち」は false")
    value = Column(BigInteger, nullable=False, comment="円")
    period_start = Column(Date)
    period_end = Column(Date)
    is_consolidated = Column(Boolean, nullable=False)
    generated_at = Column(UtcDateTime, nullable=False)
    __table_args__ = (
        UniqueConstraint("filing_id", "metric", "seq", name="uq_xbrl_geo_regions_key"),
        Index("idx_xbrl_geo_regions_lookup", "code", "metric", "period_end"),
        {"comment": "地域ごとの売上高・有形固定資産。xbrl_geo_status が parsed の書類だけ"},
    )


class XbrlMajorCustomerStatus(Base):
    __tablename__ = "xbrl_major_customer_status"
    id = Column(Integer, primary_key=True)
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"})
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), nullable=False)
    status = Column(
        _one_of({
            "parsed": "表を読み、どの顧客の売上高も書類の売上を超えなかった",
            "none": "売上高の 10% 以上を占める顧客がいない、または記載を省略した（該当事項なしの文や「－」だけの表）",
            "no_table": "主要な顧客の TextBlock も、セグメント注記の中の見出しも無い",
            "failed": "表や文はあるが、規則で読めなかった（単位が決まらない・円でない・範囲の表・文だけ）",
            "mismatch": "読めたが、売上高が書類の売上を超える顧客がある（単位の書き誤り。直さない）",
        }, length=16),
        nullable=False,
    )
    reason = Column(Text, comment="parsed 以外の理由。該当なしの文、失敗の種類、売上を超えた顧客")
    period_start = Column(Date)
    period_end = Column(Date)
    is_consolidated = Column(Boolean)
    unit_yen = Column(BigInteger, comment="表の単位（千円なら 1000）")
    unit_guessed = Column(Boolean, nullable=False, default=False,
                          comment="表に単位が無く、全行が売上の 9.5〜100% に入る円の単位が 1 つだけなのでそれを当てた")
    sales_yen = Column(BigInteger, comment="照合に使った同じ書類の売上（連結か個別かは表に合わせる）")
    generated_at = Column(UtcDateTime, nullable=False)
    __table_args__ = (
        UniqueConstraint("filing_id", name="uq_xbrl_major_customer_status_filing"),
        Index("idx_xbrl_major_customer_status_code", "code"),
        {"comment": "有報の「主要な顧客ごとの情報」を読んだ結果。書類ごとに 1 行。ZIP から作り直せる"},
    )


class XbrlMajorCustomer(Base):
    __tablename__ = "xbrl_major_customers"
    id = Column(Integer, primary_key=True)
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"})
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), nullable=False)
    seq = Column(Integer, nullable=False, comment="表の中の並び")
    name = Column(String(255), nullable=False, comment="書類の顧客名のまま（空白の連続を 1 つにしただけ。名寄せしない）")
    segment = Column(String(255), comment="関連するセグメント名（書類のまま。列が無ければ NULL）")
    value = Column(BigInteger, nullable=False, comment="円")
    period_end = Column(Date)
    is_consolidated = Column(Boolean, nullable=False)
    generated_at = Column(UtcDateTime, nullable=False)
    __table_args__ = (
        UniqueConstraint("filing_id", "seq", name="uq_xbrl_major_customers_key"),
        Index("idx_xbrl_major_customers_lookup", "code", "period_end"),
        {"comment": "主要な顧客ごとの売上高。xbrl_major_customer_status が parsed の書類だけ"},
    )


class XbrlShareholderFiling(Base):
    __tablename__ = "xbrl_shareholder_filings"
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), primary_key=True)
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"})
    doc_id = Column(String(64), nullable=False)
    as_of = Column(Date, comment="大株主・所有者別の instant（期末）")
    basis = Column(_one_of("shares", "voting_rights", "both", length=16), nullable=False)
    shares_per_unit = Column(Integer, comment="単元株式数（普通株式。無ければ NULL）")
    is_amendment = Column(Boolean, nullable=False, default=False)
    amends_doc_id = Column(String(8), info={"ref": "xbrl_shareholder_filings.doc_id"})
    original_doc_id = Column(String(8), nullable=False, info={"ref": "xbrl_shareholder_filings.doc_id"})
    is_latest = Column(Boolean, nullable=False, default=False, comment="同じ code / fiscal_year_end / doc_type のうち提出が新しい 1 件")
    withdrawn = Column(Boolean, nullable=False, default=False)
    generated_at = Column(UtcDateTime, nullable=False)
    __table_args__ = (
        Index("idx_xbrl_shareholder_filings_code", "code", "as_of"),
        Index("idx_xbrl_shareholder_filings_latest", "code", "is_latest"),
        {"comment": "有報の大株主・所有者別の 1 書類。xbrl_facts から正規化"},
    )


class XbrlMajorShareholder(Base):
    __tablename__ = "xbrl_major_shareholders"
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), primary_key=True)
    rank = Column(Integer, primary_key=True, comment="NoNMajorShareholdersMember の N")
    basis = Column(_one_of("shares", "voting_rights", length=16), primary_key=True)
    name = Column(Text)
    address = Column(Text)
    shares_held = Column(Numeric(30, 4), comment="所有株式数。議決権ベースの表は NULL")
    shareholding_ratio = Column(Numeric(18, 6), comment="0.1650 = 16.50%")
    voting_rights = Column(Numeric(30, 4), comment="所有議決権数（個）")
    voting_rights_ratio = Column(Numeric(18, 6))
    __table_args__ = (
        Index("idx_xbrl_major_shareholders_filing", "filing_id"),
        {"comment": "大株主の状況 1 行（順位 × 株式ベース / 議決権ベース）"},
    )


class XbrlShareholdingByCategory(Base):
    __tablename__ = "xbrl_shareholding_by_category"
    filing_id = Column(Integer, ForeignKey("xbrl_filings.id"), primary_key=True)
    share_class = Column(String(255), primary_key=True, comment="OrdinaryShareMember 等。軸が無ければ ''")
    category = Column(String(32), primary_key=True)
    shareholder_count = Column(Integer)
    units_held = Column(BigInteger, comment="所有株式数（単元）")
    shareholding_ratio = Column(Numeric(18, 6), comment="0.2780 = 27.80%。計の行は無いので NULL")
    shares_less_than_one_unit = Column(Numeric(30, 4), comment="単元未満株式。区分の計の行に載せる")
    __table_args__ = (
        Index("idx_xbrl_shareholding_by_category_filing", "filing_id"),
        {"comment": "所有者別状況 1 行（株式の種類 × 区分）"},
    )


class XbrlJobRun(Base):
    __tablename__ = "xbrl_job_runs"
    id = Column(Integer, primary_key=True)
    job_name = Column(_one_of("parse", "normalize", "edinet_xbrl", length=32), nullable=False)
    status = Column(_one_of("running", "success", "failed", "skipped", length=16), nullable=False)
    processed_count = Column(Integer, default=0)
    error_count = Column(Integer, default=0)
    message = Column(Text)
    started_at = Column(UtcDateTime, nullable=False)
    finished_at = Column(UtcDateTime)
    __table_args__ = ({"comment": "XBRL のバッチの実行記録"},)


class FxRate(Base):
    __tablename__ = "fx_rates"
    date = Column(Date, primary_key=True)
    quote = Column(String(3), primary_key=True, comment="ISO 4217（USD / JPY 等）")
    rate = Column(Float, nullable=False, comment="1 EUR = rate 単位の quote")
    __table_args__ = (
        Index("ix_fx_rates_quote_date", "quote", "date"),
        {"comment": "ECB 対EUR 日次レート。EUR 自身は持たない"},
    )


class FredSeries(Base):
    __tablename__ = "fred_series"
    __table_args__ = ({"comment": "FRED の系列の説明（fred/series の今の版）。登録は config/macro/fred_series.json"},)
    series_id = Column(String, primary_key=True, comment="FRED の系列 ID（例 DGS10）")
    title = Column(String, nullable=False)
    units = Column(String, comment="今の単位。古い版は別の基準年のことがある")
    frequency = Column(String)
    seasonal_adjustment = Column(String)
    observation_start = Column(Date)
    observation_end = Column(Date)
    last_updated = Column(String, comment="FRED の表記のまま（米中部時間）")
    fetched_at = Column(JstDateTime, nullable=False)


COMPANY_EXCEL_RULE = {
    "seen": "取り込んだ時刻",
    "file": "config の published（人が確かめた公表日。日付だけならその日の 23:59:59）",
    "text": "一覧のリンクの文字にある掲載日の 23:59:59（取り込んだ時刻より前のときだけ）",
    "url": "URL の置き場の年月（/2026/11/ など）の月末 23:59:59（取り込んだ時刻より前のときだけ）",
}


class CompanyExcelVersion(Base):
    __tablename__ = "company_excel_versions"
    __table_args__ = (
        UniqueConstraint("code", "sha256", name="uq_company_excel_versions_code_sha256"),
        Index("ix_company_excel_versions_code_visible", "code", "visible_at"),
        {"comment": "会社が IR ページに置く Excel（Dataset・ファクトブックなど）の版。中身（sha256）が変わるたびに 1 行。セルは持たず、原本を読む"},
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(5), nullable=False, info={"ref": "stocks.code"}, comment="普通株の 5 桁")
    source_url = Column(String, nullable=False, comment="この中身を最初に取った URL")
    file_name = Column(String, nullable=False, comment="共有置き場 company_excel/<code>/ に残した原本のファイル名")
    sha256 = Column(String(64), nullable=False)
    first_seen_at = Column(JstDateTime, nullable=False, comment="この中身を初めて取り込んだ時刻。取り直しても変えない")
    uploaded_at = Column(JstDateTime, comment="HTTP の Last-Modified（JST）。会社は公表前に置くことがあるので見える時刻に使わない")
    published = Column(String(19), comment="config/market/company_excel.json の published（人が確かめた公表日時）。無ければ NULL")
    visible_at = Column(JstDateTime, nullable=False, comment="as_of と比べる時刻。app/market/company_excel.py visible が決める")
    visible_rule = Column(_one_of(COMPANY_EXCEL_RULE), nullable=False)


class CompanyExcelUrl(Base):
    __tablename__ = "company_excel_urls"
    __table_args__ = ({"comment": "company_excel が取ったことのある URL。取り直す間隔を決めるのに使う"},)
    code = Column(String(5), primary_key=True, info={"ref": "stocks.code"}, comment="普通株の 5 桁")
    url = Column(String, primary_key=True)
    first_seen_at = Column(JstDateTime, nullable=False, comment="この URL を初めて取った時刻")
    checked_at = Column(JstDateTime, nullable=False, comment="最後に取って中身を確かめた時刻")
    sha256 = Column(String(64), nullable=False, comment="最後に取った中身")
    link_text = Column(String, comment="一覧のページでのリンクの文字。掲載日を読むのに使う")


class FredObservation(Base):
    __tablename__ = "fred_observations"
    series_id = Column(String, primary_key=True, info={"ref": "fred_series.series_id"})
    date = Column(Date, primary_key=True, comment="観測の期間の始め（月次なら月初）")
    realtime_start = Column(
        Date, primary_key=True,
        comment="この値が出た米国の日付（ALFRED の版）。翌日の 23:59:59 JST から見える。版の記録より前の観測は記録の始まりの日",
    )
    value = Column(Float, comment="FRED の「.」（値なし）は NULL")
    __table_args__ = (
        Index("ix_fred_observations_series_realtime", "series_id", "realtime_start"),
        {"comment": "FRED の観測を版ごとに持つ。前の版と同じ値の版は持たない"},
    )


JMTBA_STAGE = {"sokuhou": "速報", "kakuhou": "確報"}


class JmtbaRelease(Base):
    __tablename__ = "jmtba_releases"
    __table_args__ = ({"comment": "日本工作機械工業会の受注統計の号（速報・確報の PDF 1 つ）。見える時刻は app/jmtba.py readable_from"},)
    month = Column(String(7), primary_key=True, comment="対象月 YYYY-MM")
    stage = Column(_one_of(JMTBA_STAGE), primary_key=True)
    source_url = Column(String, nullable=False)
    sha256 = Column(String(64), nullable=False)
    pdf_created_at = Column(JstDateTime, comment="PDF の CreationDate（JST）")
    next_scheduled_at = Column(
        JstDateTime,
        comment="この号に書かれた次の号の掲示予定。「15時以降」は 15:00、日だけなら 23:59:59、「下旬」は月末の 23:59:59",
    )
    first_seen_at = Column(JstDateTime, nullable=False, comment="この号を初めて取り込んだ時刻。取り直しても変えない")
    uploaded_at = Column(
        JstDateTime, comment="この号の PDF がサイトに上がった時刻（HTTP の Last-Modified を JST に）。初めて分かった値を変えない",
    )


class JmtbaValue(Base):
    __tablename__ = "jmtba_values"
    __table_args__ = ({"comment": "受注統計の値を系列・月・号（速報・確報）ごとに持つ"},)
    series_id = Column(String, primary_key=True, comment="config/macro/jmtba_series.json の id")
    month = Column(String(7), primary_key=True, info={"ref": "jmtba_releases.month"})
    stage = Column(_one_of(JMTBA_STAGE), primary_key=True)
    value = Column(Float, nullable=False, comment="百万円。△ は負")
    mom = Column(Float, comment="前月比（%。印字のまま。「-」は NULL）")
    yoy = Column(Float, comment="前年同月比（%。印字のまま。「-」は NULL）")


BOJ_STAGE = {
    "": "単一系列",
    "mar": "3月調査",
    "jun": "6月調査",
    "sep": "9月調査",
    "dec": "12月調査",
    "est": "実績見込",
    "act": "実績",
}


class BojSeries(Base):
    __tablename__ = "boj_series"
    __table_args__ = ({"comment": "日本銀行の時系列統計データ検索サイト API の系列。登録は config/macro/boj_series.json"},)
    series_id = Column(String, primary_key=True, comment="config/macro/boj_series.json の id")
    db_name = Column(String, nullable=False, comment="日銀 API の DB 名（MD01・MD02・PR01・PR02・CO）")
    title = Column(String, nullable=False)
    units = Column(String)
    frequency = Column(String, nullable=False, comment="Monthly / Quarterly / Annual")
    last_updated = Column(Date, comment="日銀 API の LAST_UPDATE の最新日")
    fetched_at = Column(JstDateTime, nullable=False)


class BojObservation(Base):
    __tablename__ = "boj_observations"
    series_id = Column(String, primary_key=True, info={"ref": "boj_series.series_id"})
    date = Column(Date, primary_key=True, comment="観測期間の始め（月次は月初、四半期は 1/4/7/10 月初、年度は 4 月初）")
    stage = Column(_one_of(BOJ_STAGE), primary_key=True)
    published = Column(Date, primary_key=True, comment="公表日（過去期は安全側の公表月末、直近・改定は LAST_UPDATE または取得日）")
    readable_from = Column(JstDateTime, nullable=False, comment="as_of と比べる見える時刻（published の 23:59:59 JST）")
    value = Column(Float, comment="日銀 API の値。欠測は NULL")
    __table_args__ = (
        Index("ix_boj_observations_series_published", "series_id", "published"),
        {"comment": "日銀 API の観測を版・調査回ごとに持つ。前の版と同じ値の版は持たない"},
    )


class MaterialMonthly(Base):
    __tablename__ = "material_monthly"
    __table_args__ = ({"comment": "サプライタブの素材ごとの月次量"},)
    material_id = Column(String, primary_key=True, comment="config/supply/supply_chain.json の id（FK なし）")
    month = Column(String(7), primary_key=True, comment="YYYY-MM")
    metric = Column(
        _one_of(
            "production", "shipment", "inventory", "import", "export",
            {"processing": "原油処理", "domestic_sales": "国内向販売"},
        ),
        primary_key=True,
    )
    source = Column(
        String, primary_key=True, comment="seidou:<報告番号>（生産動態）/ sekiyu（石油統計）/ trade（貿易）",
    )
    value = Column(Float, nullable=False)
    unit = Column(String, nullable=False, comment="t / kl / 本 など。換算しない")
    revision = Column(Integer, nullable=False, comment="1 速報 / 2 確報 / 3 年報（年間補正後）")
    origin = Column(String, comment="取り込んだ e-Stat の表 ID か Excel のファイル名")
    is_estimate = Column(Boolean, nullable=False, default=False, comment="按分の推計値")
    updated_at = Column(UtcDateTime)


class MaterialTradeCountry(Base):
    __tablename__ = "material_trade_country"
    __table_args__ = ({
        "comment": (
            "素材の輸出入の相手国別の月次量（普通貿易統計の品別国別表）。material_monthly の trade の国別内訳。"
            "国合計を material_monthly に書かない素材も国別だけはここに持つ"
        ),
    },)
    material_id = Column(String, primary_key=True)
    month = Column(String(7), primary_key=True)
    flow = Column(_one_of("import", "export"), primary_key=True)
    country = Column(String(3), primary_key=True, comment="貿易統計の国コード（137 = サウジアラビア）")
    country_name = Column(String, nullable=False)
    value = Column(Float, nullable=False)
    unit = Column(String, nullable=False)
    revision = Column(Integer, nullable=False, comment="1 速報 / 2 確報")
    origin = Column(String)
    updated_at = Column(UtcDateTime)


class PtsSnapshot(Base):
    __tablename__ = "pts_snapshots"
    fetched_at = Column(JstDateTime, primary_key=True, comment="取得時刻")
    ranking = Column(_one_of("night_up", "night_down", "night_volume"), primary_key=True)
    code = Column(String(5), primary_key=True, info={"ref": "stocks.code"})
    session_date = Column(
        Date, nullable=False, comment="比べている通常取引の終値の日（株探の見出し「D日終値」から。取得日ではない）",
    )
    as_of = Column(String(5), comment="株探の「HH:MM現在」（15 分ディレイ）")
    rank = Column(Integer, nullable=False)
    name = Column(String)
    market = Column(String)
    base_close = Column(Float)
    pts_price = Column(Float)
    pts_chg_pct = Column(Float)
    volume = Column(Integer)
    __table_args__ = (
        Index("ix_pts_session_ranking", "session_date", "ranking"),
        {"comment": "株探の PTS ナイトタイムセッションのランキング。取得 1 回ごとにランキング全行を残す"},
    )


class EdinetFiler(Base):
    __tablename__ = "edinet_filers"
    __table_args__ = ({
        "comment": (
            "EDINET コードリスト（提出者）の写し。上場していない提出者（大量保有の保有者など）も持つ。"
            "リストから消えた提出者も残す"
        ),
    },)
    edinet_code = Column(String(6), primary_key=True)
    sec_code = Column(String(5), index=True, info={"ref": "stocks.code"}, comment="証券コード 5 桁")
    filer_name = Column(String)
    filer_name_en = Column(String)
    filer_name_kana = Column(String, comment="提出者名（ヨミ）。全角カタカナ")
    filer_type = Column(String, comment="提出者種別（内国法人・組合 / 外国法人・組合 / 個人 など）")
    listed = Column(String, comment="上場区分（上場 / 非上場）")
    is_consolidated = Column(String, comment="連結の有無（有 / 無）")
    capital = Column(String, comment="資本金（百万円）。リストの文字列のまま")
    fiscal_year_end = Column(String, comment="決算日（例 3月31日）")
    industry = Column(String, comment="提出者業種")
    jcn = Column(String(13), comment="提出者法人番号")
    list_date = Column(Date, comment="リストのダウンロード実行日")
    updated_at = Column(JstDateTime, nullable=False)


class EdinetDocument(Base):
    __tablename__ = "edinet_documents"
    file_date = Column(Date, primary_key=True, info={"ref": "edinet_list_days.file_date"})
    seq_number = Column(Integer, primary_key=True)
    doc_id = Column(String(8), nullable=False, index=True)
    code = Column(
        String(5), index=True, info={"ref": "stocks.code"},
        comment="開示時点の証券コード。上場廃止で stocks に無いこともある。2 つ以上の EDINET コードが使ったコードは NULL",
    )
    edinet_code = Column(String(6), index=True, info={"ref": "edinet_filers.edinet_code"})
    sec_code = Column(String(5), info={"ref": "stocks.code"})
    jcn = Column(String(13))
    filer_name = Column(String)
    fund_code = Column(String(6))
    ordinance_code = Column(String(3))
    form_code = Column(String(6))
    doc_type_code = Column(String(3), index=True)
    period_start = Column(Date)
    period_end = Column(Date)
    submit_datetime = Column(JstDateTime)
    doc_description = Column(Text)
    issuer_edinet_code = Column(String(6), index=True, info={"ref": "edinet_filers.edinet_code"})
    subject_edinet_code = Column(String(6), index=True, info={"ref": "edinet_filers.edinet_code"})
    subsidiary_edinet_codes = Column(Text, comment="カンマ区切り")
    current_report_reasons = Column(Text, comment="カンマ区切り")
    parent_doc_id = Column(String(8), info={"ref": "edinet_documents.doc_id"})
    ope_datetime = Column(JstDateTime)
    withdrawal_status = Column(String(1), nullable=False)
    doc_info_edit_status = Column(String(1), nullable=False)
    disclosure_status = Column(String(1), nullable=False)
    xbrl_flag = Column(Boolean, nullable=False)
    pdf_flag = Column(Boolean, nullable=False)
    attach_doc_flag = Column(Boolean, nullable=False)
    english_doc_flag = Column(Boolean, nullable=False)
    csv_flag = Column(Boolean, nullable=False)
    legal_status = Column(String(1), nullable=False)
    fetched_at = Column(JstDateTime, nullable=False)
    __table_args__ = (
        Index("ix_edinet_documents_code_type", "code", "doc_type_code", "submit_datetime"),
        {
            "comment": (
                "EDINET 書類一覧 API（type=2）の 1 行。docID は一意でない（修正・不開示・取下げが別レコードで出る）"
            ),
        },
    )


class EdinetArchive(Base):
    __tablename__ = "edinet_archives"
    __table_args__ = ({"comment": "EDINET の書類取得 API の ZIP を残した記録。中身は data/edinet → OneDrive"},)
    doc_id = Column(String(8), primary_key=True, info={"ref": "edinet_documents.doc_id"})
    file_type = Column(Integer, primary_key=True, comment="書類取得 API の type（1 / 5）")
    doc_type_code = Column(String(3))
    rel_path = Column(Text, nullable=False, comment="data/edinet からの相対パス")
    status = Column(
        _one_of({
            "saved": "data/edinet に書いた。backup_data が OneDrive へ写す（BACKUP_OFFSITE_MOVE=1 なら移す）",
            "gone": "取り直しのとき EDINET が 404。残っていない",
        }, length=8),
        nullable=False,
    )
    bytes = Column(Integer)
    sha256 = Column(String(64))
    saved_at = Column(JstDateTime, nullable=False)


class EdinetListDay(Base):
    __tablename__ = "edinet_list_days"
    __table_args__ = ({"comment": "書類一覧を取った日ごとの記録"},)
    file_date = Column(Date, primary_key=True)
    count = Column(Integer, nullable=False, comment="metadata.resultset.count")
    max_seq = Column(Integer)
    process_datetime = Column(JstDateTime, comment="EDINET 側の一覧作成時刻")
    finalized = Column(Boolean, nullable=False, comment="file_date より後に取った = その日の一覧は確定")
    fetched_at = Column(JstDateTime, nullable=False)


class LargeHoldingReport(Base):
    __tablename__ = "large_holding_reports"
    doc_id = Column(String(8), primary_key=True, info={"ref": "edinet_documents.doc_id"})
    file_date = Column(Date, nullable=False)
    submit_datetime = Column(JstDateTime)
    doc_type_code = Column(String(3), nullable=False, comment="350 大量保有・変更報告書 / 360 訂正")
    form_code = Column(String(6), comment="010000 大量保有 / 010002 変更 / 020002 短期大量譲渡 / 03xxxx 特例 など")
    title = Column(Text, comment="表紙の書類名（変更報告書ＮＯ．3 など）")
    filer_edinet_code = Column(String(6), index=True, info={"ref": "edinet_filers.edinet_code"})
    filer_name = Column(String)
    issuer_edinet_code = Column(String(6), info={"ref": "edinet_filers.edinet_code"})
    issuer_sec_code = Column(
        String(5), info={"ref": "stocks.code"}, comment="発行者の証券コード（CSV の 4 桁に 0 を付けた 5 桁）",
    )
    issuer_name = Column(String)
    code = Column(String(5), info={"ref": "stocks.code"}, comment="上場していなければ NULL")
    obligation_date = Column(Date, comment="報告義務発生日")
    filing_date = Column(Date, comment="表紙の提出日")
    reason = Column(Text, comment="提出事由（変更報告書だけ）")
    arrangement = Column(String, comment="提出形態（連名 / その他）")
    holder_count = Column(Integer, comment="提出者及び共同保有者の総数")
    shares_held = Column(BigInteger, comment="保有株券等の数（合計）")
    outstanding_shares = Column(BigInteger, comment="発行済株式等総数")
    holding_ratio = Column(Float, comment="株券等保有割合（0.0507 = 5.07%）")
    holding_ratio_prev = Column(Float, comment="直前の報告書の保有割合。大量保有報告書は NULL")
    joint_holders_text = Column(Text, comment="第3 共同保有者に関する事項（該当なしは NULL）")
    is_amendment = Column(Boolean, nullable=False, default=False)
    amends_doc_id = Column(
        String(8), info={"ref": "large_holding_reports.doc_id"},
        comment="訂正の対象（DEI の IdentificationOfDocumentSubjectToAmendment）",
    )
    original_doc_id = Column(
        String(8), nullable=False, index=True, info={"ref": "large_holding_reports.doc_id"},
        comment="訂正をたどった大元。訂正でなければ自分",
    )
    is_latest = Column(Boolean, nullable=False, default=False, comment="大元ごとに取下げでない最新の 1 件")
    withdrawn = Column(Boolean, nullable=False, default=False, comment="取下げ・不開示（edinet_documents から）")
    parse_status = Column(_one_of("parsed", "failed"), nullable=False)
    parse_error = Column(Text)
    fetched_at = Column(JstDateTime, nullable=False)
    __table_args__ = (
        Index("ix_large_holding_reports_code", "code", "obligation_date"),
        Index("ix_large_holding_reports_file_date", "file_date"),
        Index("ix_large_holding_reports_latest_file", "is_latest", "file_date"),
        {
            "comment": (
                "大量保有報告書・変更報告書・訂正（EDINET 書類種別 350 / 360）の 1 書類。"
                "中身は書類取得 API type=5（XBRL→CSV）"
            ),
        },
    )


class LargeHolding(Base):
    __tablename__ = "large_holdings"
    __table_args__ = ({
        "comment": "大量保有の 1 書類 × 提出者・共同保有者 1 人（CSV の FilerLargeVolumeHolder<N>Member）",
    },)
    doc_id = Column(String(8), primary_key=True, info={"ref": "large_holding_reports.doc_id"})
    holder_no = Column(Integer, primary_key=True, comment="書類の中の番号（1 始まり）")
    edinet_code = Column(String(6), index=True, info={"ref": "edinet_filers.edinet_code"})
    name = Column(String)
    holder_type = Column(String, comment="個人・法人の別（法人（株式会社）など）")
    shares_held = Column(BigInteger)
    outstanding_shares = Column(BigInteger)
    holding_ratio = Column(Float)
    holding_ratio_prev = Column(Float)
    base_date = Column(Date, comment="保有の基準日")
    purpose = Column(Text, comment="保有目的")
    important_proposal = Column(Text, comment="重要提案行為等（該当なしは NULL）")
    own_funds = Column(BigInteger, comment="取得資金: 自己資金額（円）")
    borrowings = Column(BigInteger, comment="借入金額計")
    other_funds = Column(BigInteger, comment="その他金額計")
    total_funds = Column(BigInteger, comment="取得資金合計")


class EdinetBuyback(Base):
    __tablename__ = "edinet_buybacks"
    doc_id = Column(String(8), primary_key=True, info={"ref": "edinet_documents.doc_id"})
    file_date = Column(Date, nullable=False)
    submit_datetime = Column(JstDateTime)
    doc_type_code = Column(String(3), nullable=False, comment="220 報告書 / 230 訂正")
    form_code = Column(String(6), comment="170000 株式会社 / 253000 投資法人")
    code = Column(String(5), info={"ref": "stocks.code"}, comment="書類一覧の code。stocks に無いこともある")
    edinet_code = Column(String(6), index=True, info={"ref": "edinet_filers.edinet_code"})
    filer_name = Column(String)
    report_month = Column(String(7), comment="報告月 YYYY-MM（報告期間の末日の月）")
    period_start = Column(Date, comment="報告期間")
    period_end = Column(Date)
    issued_shares = Column(BigInteger, comment="報告月末の発行済株式総数（投資法人は投資口）")
    treasury_shares = Column(BigInteger, comment="報告月末の保有自己株式数")
    resolution_count = Column(Integer, comment="決議の数（edinet_buyback_resolutions の行数）")
    month_shares = Column(BigInteger, comment="報告月に取得した株数（決議の合計）")
    month_amount = Column(BigInteger, comment="報告月に取得した価額の総額（円）")
    is_amendment = Column(Boolean, nullable=False, default=False)
    amends_doc_id = Column(String(8), info={"ref": "edinet_buybacks.doc_id"})
    original_doc_id = Column(String(8), nullable=False, index=True, info={"ref": "edinet_buybacks.doc_id"})
    is_latest = Column(Boolean, nullable=False, default=False, comment="大元ごとの最新の 1 件")
    withdrawn = Column(Boolean, nullable=False, default=False)
    parse_status = Column(_one_of("parsed", {"meta": "取得状況が対象外の訂正"}, "failed"), nullable=False)
    parse_error = Column(Text)
    fetched_at = Column(JstDateTime, nullable=False)
    __table_args__ = (
        Index("ix_edinet_buybacks_code", "code", "report_month"),
        {
            "comment": (
                "自己株券買付状況報告書・訂正（EDINET 書類種別 220 / 230）の 1 書類。"
                "中身は書類取得 API type=1（XBRL）のテキストブロックの表"
            ),
        },
    )


class EdinetBuybackResolution(Base):
    __tablename__ = "edinet_buyback_resolutions"
    __table_args__ = ({
        "comment": "自己株券買付状況報告書の 1 書類 × 決議 1 件（取締役会・株主総会・投資法人の役員会）",
    },)
    doc_id = Column(String(8), primary_key=True, info={"ref": "edinet_buybacks.doc_id"})
    resolution_no = Column(Integer, primary_key=True, comment="書類の中の順番（1 始まり）")
    kind = Column(_one_of("board", "shareholders"), nullable=False)
    body = Column(String, comment="決議した機関（取締役会・定時株主総会・役員会）")
    resolution_date = Column(Date, comment="決議日")
    acquire_from = Column(Date, comment="取得期間")
    acquire_to = Column(Date)
    limit_shares = Column(BigInteger, comment="決議の枠（株数）。無ければ NULL")
    limit_amount = Column(BigInteger, comment="決議の枠（価額の総額・円）")
    month_shares = Column(BigInteger, comment="報告月の取得（「－」は 0）")
    month_amount = Column(BigInteger)
    cumulative_shares = Column(BigInteger, comment="報告月末までの累計")
    cumulative_amount = Column(BigInteger)
    progress_shares = Column(Float, comment="進捗（書類の値。0.5297 = 52.97%）")
    progress_amount = Column(Float)
    label = Column(Text, comment="決議状況の行の見出し（そのまま）")


class EdinetTenderOffer(Base):
    __tablename__ = "edinet_tender_offers"
    __table_args__ = ({
        "comment": "公開買付け 1 件。届出書（240）を大元に、訂正・撤回・意見表明・報告書から決め直す",
    },)
    tender_offer_id = Column(
        String(8), primary_key=True, info={"ref": "edinet_tender_offer_docs.doc_id"},
        comment="大元の docID（ふつうは公開買付届出書）",
    )
    is_issuer = Column(Boolean, nullable=False, default=False, comment="発行者による公開買付け（自社株 TOB）")
    offeror_edinet_code = Column(String(6), index=True, info={"ref": "edinet_filers.edinet_code"})
    offeror_name = Column(String)
    offeror_code = Column(String(5), info={"ref": "stocks.code"}, comment="買付者が上場していれば")
    target_edinet_code = Column(String(6), index=True, info={"ref": "edinet_filers.edinet_code"})
    target_name = Column(String)
    target_code = Column(String(5), index=True, info={"ref": "stocks.code"}, comment="対象者")
    announced_date = Column(Date, comment="届出書の提出日")
    period_start = Column(Date, comment="買付け等の期間")
    period_end = Column(Date)
    price = Column(Float, comment="普通株式 1 株の買付価格（円）")
    price_initial = Column(Float, comment="届出書の当初の価格")
    planned_shares = Column(BigInteger, comment="買付予定数")
    min_shares = Column(BigInteger, comment="買付予定数の下限（無ければ NULL）")
    max_shares = Column(BigInteger, comment="買付予定数の上限（無ければ NULL）")
    holding_ratio_after = Column(Float, comment="買付け後の株券等所有割合（届出書は予定、報告書は結果）")
    opinion = Column(_one_of("support", "oppose", "neutral", "reserved"), comment="対象者の意見")
    recommendation = Column(_one_of("recommend", "leave", "not_recommend"), comment="応募")
    status = Column(_one_of("open", "succeeded", "failed", "withdrawn"), nullable=False)
    tendered_shares = Column(BigInteger, comment="応募数（株式換算）")
    purchased_shares = Column(BigInteger, comment="買付数")
    result_date = Column(Date, comment="公開買付報告書の提出日")
    latest_doc_id = Column(
        String(8), info={"ref": "edinet_tender_offer_docs.doc_id"}, comment="いちばん新しい書類",
    )
    doc_count = Column(Integer)
    updated_at = Column(JstDateTime, nullable=False)


class EdinetTenderOfferDoc(Base):
    __tablename__ = "edinet_tender_offer_docs"
    __table_args__ = ({
        "comment": "公開買付けの書類 1 件（240〜340）。届出・訂正・撤回・報告書・意見表明・対質問回答など",
    },)
    doc_id = Column(String(8), primary_key=True, info={"ref": "edinet_documents.doc_id"})
    tender_offer_id = Column(
        String(8), nullable=False, index=True, info={"ref": "edinet_tender_offers.tender_offer_id"},
        comment="大元（parent_doc_id をたどる）",
    )
    file_date = Column(Date, nullable=False)
    submit_datetime = Column(JstDateTime)
    doc_type_code = Column(String(3), nullable=False)
    ordinance_code = Column(String(3), comment="040 他社株 / 050 発行者（自社株）")
    form_code = Column(String(6))
    title = Column(Text)
    filer_edinet_code = Column(String(6), info={"ref": "edinet_filers.edinet_code"})
    filer_name = Column(String)
    subject_edinet_code = Column(
        String(6), info={"ref": "edinet_filers.edinet_code"}, comment="届出書・報告書は対象者、意見表明は買付者",
    )
    parent_doc_id = Column(String(8), info={"ref": "edinet_tender_offer_docs.doc_id"})
    withdrawn = Column(Boolean, nullable=False, default=False, comment="取下げ・不開示")
    period_start = Column(Date)
    period_end = Column(Date)
    price = Column(Float)
    planned_shares = Column(BigInteger)
    min_shares = Column(BigInteger)
    max_shares = Column(BigInteger)
    holding_ratio_after = Column(Float)
    target_name = Column(String)
    opinion = Column(_one_of("support", "oppose", "neutral", "reserved"))
    recommendation = Column(_one_of("recommend", "leave", "not_recommend"))
    opinion_text = Column(Text, comment="意見の内容（最初の段落）")
    success = Column(Boolean, comment="公開買付けの成否（報告書）")
    tendered_shares = Column(BigInteger)
    purchased_shares = Column(BigInteger)
    parse_status = Column(_one_of("parsed", {"meta": "中身を読まない書類"}, "failed"), nullable=False)
    parse_error = Column(Text)
    fetched_at = Column(JstDateTime, nullable=False)


class FinModel(Base):
    __tablename__ = "fin_models"
    __table_args__ = (
        UniqueConstraint("code", "model_key", "revision", name="uq_fin_models_code_key_revision"),
        {"comment": "AI が書いた銘柄・系列ごとの財務モデル（KAB-802 / KAB-830）。追記のみで、行を書き換えない・消さない"},
    )
    id = Column(Integer, primary_key=True)
    code = Column(String(5), nullable=False, comment="5 桁の銘柄コード。stocks に無い銘柄（上場前・外部）も持てる")
    model_key = Column(
        String(120), nullable=False, default="default", server_default="default",
        comment="モデル名と番号（Gemini はモデル名のみ）。旧系列は default または社名付きのキー",
    )
    revision = Column(Integer, nullable=False, comment="銘柄・系列ごとに 1 から増える版")
    ai_vendor = Column(String(32), comment="AI のブランド（GPT、Claude、Gemini、Grok）")
    ai_model = Column(String(64), comment="ブランド内のモデル名。Grok は NULL")
    ai_version = Column(String(120), comment="番号の文字列。番号なしは NULL")
    author_ai = Column(String(120), comment="この版の作成 AI（例 Claude Opus 5.5）。過去の未記録は NULL")
    doc_json = Column(
        Text, nullable=False,
        comment="検証を通ったモデル文書（app/fin_model の正規化後）。plan と計算結果は持たず、読むたびに文書から作る",
    )
    doc_hash = Column(String(64), nullable=False, comment="doc_json の SHA-256。最新の版と同じなら版を足さない")
    saved_at = Column(JstDateTime, nullable=False)


class FinModelReport(Base):
    __tablename__ = "fin_model_reports"
    __table_args__ = (
        Index("ix_fin_model_reports_model", "code", "model_key", "model_revision"),
        {
            "info": {"ref": {"code, model_key, model_revision": "fin_models.code, model_key, revision"}},
            "comment": "AI が書いた銘柄分析レポート（KAB-871）。財務モデルの 1 版に付く。追記のみで、行を書き換えない・消さない",
        },
    )
    id = Column(Integer, primary_key=True)
    code = Column(String(5), nullable=False, comment="5 桁の銘柄コード")
    model_key = Column(String(120), nullable=False, comment="レポートが付く財務モデルの系列（fin_models.model_key）")
    model_revision = Column(
        Integer, nullable=False,
        comment="レポートが付く財務モデルの版（fin_models.revision）。保存のときに版があることを確かめる。fin_models は消さないので参照は切れない",
    )
    ai_vendor = Column(String(32), nullable=False, comment="レポートを書いた AI のブランド（GPT、Claude、Gemini、Grok）")
    ai_model = Column(String(64), comment="ブランド内のモデル名。Grok は NULL")
    ai_version = Column(String(120), comment="番号の文字列。番号なしは NULL")
    author_ai = Column(String(120), nullable=False, comment="レポートを書いた AI（例 Claude Opus 5.5）。モデルの作成 AI と違ってよい")
    doc_json = Column(Text, nullable=False, comment="検証を通ったレポート文書（app/fin_model/report.py の正規化後）。数値の表は持たない")
    doc_hash = Column(
        String(64), nullable=False,
        comment="doc_json の SHA-256。同じ版・同じ AI の最新のレポートと同じなら行を足さない",
    )
    saved_at = Column(JstDateTime, nullable=False)


LIMIT_MOVE_SIDES = {"upper": "ストップ高", "lower": "ストップ安"}


class LimitMoveReason(Base):
    __tablename__ = "limit_move_reasons"
    __table_args__ = (
        Index("ix_limit_move_reasons_date_code", "date", "code"),
        {
            "info": {"ref": {"code, date": "daily_prices.code, date"}},
            "comment": "AI が調べたストップ高・ストップ安の理由（KAB-883）。追記のみで、同じ銘柄・日・方向では最新の行を出す",
        },
    )
    id = Column(Integer, primary_key=True)
    code = Column(String(5), nullable=False, comment="5 桁の銘柄コード")
    date = Column(Date, nullable=False, comment="ストップ高・ストップ安を付けた取引日")
    side = Column(_one_of(LIMIT_MOVE_SIDES, length=8), nullable=False)
    reason = Column(Text, nullable=False, comment="ストップ高・ストップ安の理由の要約（200 字まで）")
    sources_json = Column(Text, nullable=False, comment="根拠（開示・報道の title・url・date・note）の JSON 配列")
    doc_hash = Column(
        String(64), nullable=False,
        comment="正規化した理由文書の SHA-256。同じ銘柄・日・方向の最新の行と同じなら行を足さない",
    )
    saved_at = Column(JstDateTime, nullable=False)
