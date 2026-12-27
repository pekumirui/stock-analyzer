from __future__ import annotations

from dataclasses import dataclass

START = "[*]"

Basis = tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    label: str
    when: str
    basis: Basis


@dataclass(frozen=True)
class Machine:
    intro: str
    edges: tuple[Edge, ...]


STORE = "app/xbrl/store.py"
PDF = "app/xbrl/pdf/__init__.py"
EDINET_XBRL = "app/edinet/xbrl.py"
XBRL_JOBS = "app/xbrl/jobs.py"
BACKFILL = "app/xbrl/presentation_backfill.py"
DOCUMENTS = "app/xbrl/documents.py"
TDNET_PDF = "jobs/xbrl/tdnet_pdf_ingest.py"
VERIFY_PDF = "tools/tdnet_pdf/verify_financials.py"
PUBS = "app/monthly/publications.py"
BRIEFING = "app/market/briefing_store.py"
ARCHIVE = "app/edinet/archive.py"
BUYBACKS = "app/edinet/buybacks.py"
TENDER = "app/edinet/tender_offers.py"
LARGE = "app/edinet/large_holdings.py"
TRANSCRIPTS = "app/transcripts/__init__.py"
LOGMI = "app/transcripts/logmi.py"
LITERATURE = "app/literature/store.py"
LITERATURE_FETCH = "app/literature/fetch.py"
LITERATURE_JSTAGE = "app/literature/jstage.py"

INTRO = (
    "正は `app/schema_states.py`（`python -m tools.schema.render` で作り直す）。"
    "値の一覧は機能別のスキーマページ（[XBRL スキーマ](xbrl.md) など）にある。"
    "`[*]` は行の新規作成、行の削除、列を NULL にすることを表す。"
    "遷移は DB に届いた値の並びで数える。同じトランザクションの中で flush しただけの値"
    "（commit の前に書き直す値や、rollback で消える値）も 1 つの状態として数え、メモリの上で書き直しただけの値は数えない。"
    "同じ値への上書きは矢印にしない。条件は図のラベルでなく表を正とする。\n\n"
    "テストの間は `tools/schema/state_check.py` が、宣言に無い遷移を app・jobs・tools・mcp・analyzer のコードが書いたテストを落とす。"
    "宣言にも除外にも無い Enum 列を、既にある行の上で書き換えたテストも落とす（列の名前によらない）。"
    "SQLite の一時トリガーで見るので、ORM の flush も Core の upsert や UPDATE・生の SQL も同じに数える。"
    "テストのコードが自分で用意した行と、別のプロセスや SQLAlchemy を通らない sqlite3 の接続"
    "（`tools/prodslice/load.py` などの丸ごとの写し）は見ない。"
)
EXCLUDED_INTRO = (
    "以下の列は、前回の値から移る状態ではないので図を描かない。"
    "書き直すたびに今の入力から値を決め直すか、決まった順位で強い方を残すか、決めた行を正しい値に直すだけである。"
)

LITERATURE_STATES = ("found", "rejected", "borderline", "wanted", "has_pdf", "no_text", "ready")

_REREAD_NULL = (
    "ZIP・EDINET を読み直す前と、iXBRL が無い・fact が 0 件・読む途中の例外・EDINET の 404・取下げのときに NULL に戻す（行は残る）。"
    "読み直せば同じトランザクションで `[*]` から新しい値が入る"
)
_REREAD_NULL_BASIS = (
    (STORE, "delete_filing_payload"),
    (STORE, "parse_zip_into_filing"),
    (STORE, "mark_failed"),
    (EDINET_XBRL, "store_missing"),
    (EDINET_XBRL, "retract"),
)
_PUB_NEW = ((PUBS, "record_written"), (PUBS, "note"))
_PUB_BETTER = ((PUBS, "assign"), (PUBS, "note"), (PUBS, "better"))
_PUB_BETTER_WHEN = (
    "人の割り当てで、より確かな日付か、同じ確かさでより前の日付（同じ日なら tdnet > ir_page > manual > first_seen の順で上）が来たとき。"
    "今の行が `exact` なら `override=true` のときだけで、そのときは日付も確かさも問わない"
)
_PUB_DROP = ((PUBS, "drop"), (PUBS, "_drop_gone"))
_PUB_DROP_WHEN = "その月の値が無くなったとき"
_DATED = ("tdnet", "ir_page", "manual", "first_seen")
_BUYBACK_READ = ((BUYBACKS, "pending_documents"), (BUYBACKS, "ingest_document"), (BUYBACKS, "store_report"))
_BUYBACK_FAIL = ((BUYBACKS, "pending_documents"), (BUYBACKS, "ingest_document"), (BUYBACKS, "store_failed"))
_REBUILD = ((TRANSCRIPTS, "rebuild"), (TRANSCRIPTS, "store"), (TRANSCRIPTS, "status_of"))
_RETRY = ((LOGMI, "Run.retry_truncated"), (TRANSCRIPTS, "store"), (TRANSCRIPTS, "status_of"))

_VERDICTS = {
    "rejected": "確率が 0.15 未満",
    "borderline": "確率が 0.15 以上 0.5 未満（要旨が無ければ 0.7 未満）、API が続けて断った",
    "wanted": "確率が 0.5 以上（要旨が無ければ 0.7 以上）。または、手で足すと頼まれて判定を待たずに載せた",
}
_JUDGED = ((LITERATURE, "save_judgement"), (LITERATURE, "judged_state"), (LITERATURE, "record_failure"))
_JUDGED_INTO = {**dict.fromkeys(_VERDICTS, _JUDGED), "wanted": (*_JUDGED, (LITERATURE, "settle_borderline"), (LITERATURE, "list_anyway"))}
_RENEWED = ((LITERATURE, "put_record"), (LITERATURE, "_renew"))
_TEXT_SAVED = ((LITERATURE, "save_text"),)
_PDF_ATTACHED = ((LITERATURE, "attach_pdf"), (LITERATURE, "place_pdf"))

TRANSITIONS: dict[tuple[str, str], Machine] = {
    ("xbrl_filings", "parse_status"): Machine(
        intro=(
            "開示書類 1 件ごとのパース進捗。TDnet の短信 ZIP（`tdnet`）・EDINET の報告書（`edinet`）・TDnet の短信 PDF（`tdnet_pdf`）の 3 経路が使う。"
            "読む前に `pending` にして flush し、同じトランザクションで終わりの状態に書き換えるので、`pending` は commit されない。"
            "PDF の行は `skipped` にならない。"
        ),
        edges=(
            Edge(START, "pending", "行を作る", "新しい開示の行を `pending` で作る。EDINET の本体が 404 のときも、いったん `pending` で作ってから `failed` にする", (
                (STORE, "parse_zip_into_filing"), (PDF, "_upsert"), (EDINET_XBRL, "store_missing"))),
            Edge("pending", "parsed", "本表を保存", "fact と表示リンクを保存した（ZIP・EDINET・PDF とも同じ保存関数）", ((STORE, "store_package"),)),
            Edge("pending", "skipped", "iXBRL が無い", "ZIP に iXBRL が無い", ((STORE, "parse_zip_into_filing"),)),
            Edge("pending", "failed", "読めない", "fact が 0 件、読む途中の例外、PDF の版式を解釈できない、EDINET の本体が 404", (
                (STORE, "parse_zip_into_filing"), (STORE, "mark_failed"), (PDF, "_sync"), (EDINET_XBRL, "store_missing"))),
            Edge("parsed", "pending", "読み直す", "ZIP は SHA-256 の変化か `--reparse`、EDINET は `--reparse`（`--restating` を含む）、PDF は指紋の変化か reparse の指定", (
                (STORE, "parse_zip_into_filing"), (PDF, "_upsert"))),
            Edge("skipped", "pending", "読み直す", "ZIP は SHA-256 の変化か `--reparse`、EDINET は `--reparse`", ((STORE, "parse_zip_into_filing"),)),
            Edge("failed", "pending", "読み直す", "ZIP は `--retry-failed`（`--reparse` だけでは読み直さない）、EDINET は `--retry-failed` か `--reparse`、PDF は指紋の変化か reparse の指定", (
                (STORE, "parse_zip_into_filing"), (PDF, "_upsert"))),
            Edge("parsed", "failed", "EDINET で本体が 404", "EDINET を読み直す回に書類本体が 404。`pending` を経ずに `failed` にする", (
                (EDINET_XBRL, "store_missing"), (STORE, "mark_failed"))),
            Edge("skipped", "failed", "EDINET で本体が 404", "`parsed` と同じ", ((EDINET_XBRL, "store_missing"), (STORE, "mark_failed"))),
            Edge("parsed", "skipped", "EDINET で取下げ", "EDINET で取下げ・不開示になった `parsed` の行", ((EDINET_XBRL, "retract"),)),
            Edge("parsed", START, "PDF の行を消す", "PDF の行で、同じ開示の ZIP を読めたか、PDF から本表を作れなくなった（`_plan` が対象外とした）", (
                (PDF, "_sync"), (STORE, "delete_filing"))),
            Edge("failed", START, "PDF の行を消す", "`parsed` と同じ", ((PDF, "_sync"), (STORE, "delete_filing"))),
        ),
    ),
    ("xbrl_job_runs", "status"): Machine(
        intro=(
            "XBRL 系バッチ（`xbrl_parse`・`xbrl_normalize`・`edinet_xbrl`）の 1 回ごとの実行結果を表す。"
            "プロセスが落ちるなどで `finish_run` に届かなかった行は `running` のまま残る（あとから別の状態へ進める回収処理は無い）。"
        ),
        edges=(
            Edge(START, "running", "始める", "バッチを始める", ((XBRL_JOBS, "start_run"),)),
            Edge("running", "success", "エラー 0 件", "エラー 0 件で終わった", (
                (XBRL_JOBS, "finish_run"), (XBRL_JOBS, "run_parse"), (XBRL_JOBS, "run_normalize"), ("jobs/edinet/edinet_xbrl.py", "main"))),
            Edge("running", "failed", "エラーあり", "エラーが 1 件以上。EDINET はエラーと読めなかった書類の合計で数える", (
                (XBRL_JOBS, "finish_run"), (XBRL_JOBS, "run_parse"), (XBRL_JOBS, "run_normalize"), ("jobs/edinet/edinet_xbrl.py", "main"))),
            Edge("running", "skipped", "EDINET が保守中", "EDINET API が保守中で見送った", ((XBRL_JOBS, "finish_run"), ("jobs/edinet/edinet_xbrl.py", "main"))),
        ),
    ),
    ("xbrl_filings", "documents_status"): Machine(
        intro=(
            "短信 ZIP の原文 HTML を `xbrl_documents` に入れたかを表す。値を持つのは `tdnet` の行だけ。"
            "行を作った時点では NULL で、NULL に戻す代入も、値を持ったまま行を消す処理も無い。"
        ),
        edges=(
            Edge(START, "stored", "HTML がある", "パース直後か cron の回ごとの埋め直しで、表示用 HTML がある", (
                (DOCUMENTS, "store_documents"), (XBRL_JOBS, "_store_documents_logged"), (DOCUMENTS, "fill_missing_documents"))),
            Edge(START, "empty", "HTML が 0 件", "パース直後か cron の回ごとの埋め直しで、表示用 HTML が 0 件", (
                (DOCUMENTS, "store_documents"), (XBRL_JOBS, "_store_documents_logged"), (DOCUMENTS, "fill_missing_documents"))),
            Edge("stored", "empty", "読み直して 0 件", "パースをやり直して 0 件", ((DOCUMENTS, "store_documents"), (XBRL_JOBS, "_store_documents_logged"))),
            Edge("empty", "stored", "読み直して HTML がある", "パースをやり直して HTML がある。埋め直しは `empty` の行を選ばないので、パース経路だけ", (
                (DOCUMENTS, "store_documents"), (XBRL_JOBS, "_store_documents_logged"))),
        ),
    ),
    ("xbrl_filings", "presentation_status"): Machine(
        intro=(
            "財務 3 表に当たる表示リンクを読めたかを表す。行を作った時点では NULL。"
            "読み直しはいつも先に NULL に戻すので、値から値へ直接は移らない。"
            "`tdnet_pdf` の行は表示リンクを持たないので `none` か NULL にしかならない。"
        ),
        edges=(
            Edge(START, "ok", "3 表の区分がある", "ZIP のパースか backfill で、3 表の区分がある", (
                (STORE, "parse_zip_into_filing"), (STORE, "store_package"), (BACKFILL, "fill_one"))),
            Edge(START, "none", "区分が無い", "表示リンクは読めたが区分が無い。PDF の成功は常にここ", (
                (STORE, "parse_zip_into_filing"), (STORE, "store_package"), (PDF, "_sync"), (BACKFILL, "fill_one"))),
            Edge(START, "failed", "表示リンクが読めない", "ZIP の表示リンクを読む途中で例外。backfill は `redo` でないとき", (
                (STORE, "parse_zip_into_filing"), (STORE, "store_package"), (BACKFILL, "_mark"), (BACKFILL, "fill_one"))),
            Edge(START, "gone", "ZIP が無い", "backfill が ZIP を入手できない（`redo` でないとき）", ((BACKFILL, "_mark"), (BACKFILL, "fill_one"))),
            Edge("ok", START, "NULL に戻す", _REREAD_NULL, _REREAD_NULL_BASIS),
            Edge("none", START, "NULL に戻すか行を消す", f"{_REREAD_NULL}。PDF の行は読み直す前と版式を解釈できないときに NULL に戻し、対象外になれば行を消す", (
                *_REREAD_NULL_BASIS, (PDF, "_sync"), (STORE, "delete_filing"))),
            Edge("failed", START, "NULL に戻す", _REREAD_NULL, _REREAD_NULL_BASIS),
            Edge("gone", START, "NULL に戻す", _REREAD_NULL, _REREAD_NULL_BASIS),
        ),
    ),
    ("tdnet_pdf_documents", "status"): Machine(
        intro=(
            "IR BANK の TDnet PDF を HTML にできたかを表す。通常の取込は `ok` と `missing` の開示を選ばず、`--retry-failed` は `failed` だけを選び直す。"
            "毎日の cron の `--redo` は今の変換器（`converter`）で作っていない開示を選び直すので、`missing` と `failed` の行も取り直す。"
            "`--redo` は失敗しても印を付けないので、`ok` から別の状態へは移らない。"
        ),
        edges=(
            Edge(START, "ok", "HTML にできた", "新しい開示の PDF を HTML にできた。検証用の `put_html` も行が無ければ `ok` で作る", (
                (TDNET_PDF, "ingest_one"), (TDNET_PDF, "run"), (VERIFY_PDF, "put_html"))),
            Edge(START, "missing", "PDF が 404", "新しい開示で IR BANK が 404（`--redo` でないとき）", ((TDNET_PDF, "_mark"), (TDNET_PDF, "run"))),
            Edge(START, "failed", "取得か変換に失敗", "PDF でない、途中までの PDF、変換の例外（`--redo` でないとき）", ((TDNET_PDF, "_mark"), (TDNET_PDF, "run"))),
            Edge("failed", "ok", "取り直して HTML にできた", "`--retry-failed` か `--redo` で HTML にできた。`put_html` も上書きする", (
                (TDNET_PDF, "targets"), (TDNET_PDF, "redo_targets"), (TDNET_PDF, "ingest_one"), (VERIFY_PDF, "put_html"))),
            Edge("failed", "missing", "取り直して 404", "`--retry-failed` で 404", ((TDNET_PDF, "targets"), (TDNET_PDF, "_mark"))),
            Edge("missing", "ok", "取り直して HTML にできた", "`--redo` で取り直して HTML にできた。`put_html` も上書きする", (
                (TDNET_PDF, "redo_targets"), (TDNET_PDF, "ingest_one"), (VERIFY_PDF, "put_html"))),
        ),
    ),
    ("monthly_publications", "basis"): Machine(
        intro=(
            "銘柄 × 暦年 × 月の最初の公表日が、どの出どころの日付かを表す。新しい月は取込が作り、すでにある月を置き換えるのはほぼ人の割り当て"
            "（API の `put_publication`、MCP の `monthly_set_publication`）だけ。置き換えの順は `better` が決める。"
            "`override=true` の割り当ては順を問わずに書くので、どの basis からどの basis へも移り、`unknown` にも戻る。"
        ),
        edges=(
            Edge(START, "tdnet", "新しい月", "その月の値が初めて入ったとき、TDnet の開示日で行を作る", _PUB_NEW),
            Edge(START, "ir_page", "新しい月", "その月の値が初めて入ったとき、ページ・URL・表計算・JSON の暦日で行を作る", _PUB_NEW),
            Edge(START, "first_seen", "新しい月", "その月の値が初めて入ったとき、バッチが月を最初に見た日で行を作る", _PUB_NEW),
            Edge(START, "unknown", "新しい月", "その月の値が初めて入ったとき、日付の無い理由付きで行を作る。人が値を直した月もここ", (*_PUB_NEW, (PUBS, "record_manual"))),
            Edge(START, "manual", "人が調べた日付", "人が調べた発表日を、行の無い月に割り当てる", ((PUBS, "assign"), (PUBS, "note"))),
            *(Edge("unknown", b, "日付が付く", "日付の無い行に日付を割り当てる。確かさが上がるので日付は見ない", _PUB_BETTER) for b in _DATED),
            *(Edge(a, b, "より確か・前の日付", _PUB_BETTER_WHEN, _PUB_BETTER) for a in _DATED for b in _DATED if a != b),
            *(Edge(a, "unknown", "override で unknown", "`override=true` で日付の無い `unknown` を割り当てる", ((PUBS, "assign"),)) for a in _DATED),
            *(Edge(a, START, "値が無くなった", _PUB_DROP_WHEN, _PUB_DROP) for a in (*_DATED, "unknown")),
        ),
    ),
    ("monthly_publications", "confidence"): Machine(
        intro=(
            "その日付を、どの確かさでその月に結び付けたかを表す。`exact` は題名・本文の年月、ページの暦日、TDnet の開示日、人の割り当て、"
            "`estimated` は最初に見た日（API の本文で指定したときも）、`unknown` は日付が無い。"
            "ふつうは確かさが上がる向きにだけ移り、下がるのは `override=true` の人の割り当てだけ。"
        ),
        edges=(
            Edge(START, "exact", "新しい月", "題名・本文の年月、ページの暦日、TDnet の開示日、人の割り当てで行を作る", (*_PUB_NEW, (PUBS, "assign"))),
            Edge(START, "estimated", "新しい月", "最初に見た日で行を作る。API の本文が `estimated` を指定したときも", (*_PUB_NEW, (PUBS, "assign"))),
            Edge(START, "unknown", "新しい月", "日付の無い行を作る", (*_PUB_NEW, (PUBS, "record_manual"))),
            Edge("unknown", "exact", "日付が付く", "日付の無い行に `exact` の日付を割り当てる", _PUB_BETTER),
            Edge("unknown", "estimated", "日付が付く", "日付の無い行に `estimated` の日付を割り当てる", _PUB_BETTER),
            Edge("estimated", "exact", "より確かな日付", "推定の行に `exact` を割り当てる。`exact` の方が遅くても勝つ", _PUB_BETTER),
            Edge("exact", "estimated", "override", "`override=true` で `estimated` を割り当てる", ((PUBS, "assign"),)),
            Edge("exact", "unknown", "override", "`override=true` で `unknown` を割り当てる", ((PUBS, "assign"),)),
            Edge("estimated", "unknown", "override", "`override=true` で `unknown` を割り当てる", ((PUBS, "assign"),)),
            *(Edge(a, START, "値が無くなった", _PUB_DROP_WHEN, _PUB_DROP) for a in ("exact", "estimated", "unknown")),
        ),
    ),
    ("briefing_documents", "storage"): Machine(
        intro=(
            "決算説明資料の PDF が VPS の `data/briefing` にあるか、OneDrive に移したかを表す。OneDrive の行は取り込みが取り直さないので、手元へ戻す矢印は無い。"
            "`local` から `onedrive` へ移るのは `BACKUP_OFFSITE_MOVE=1` のときだけ（[SQLite バックアップ](../DESIGN_backup.md)「共有ファイルの退避」）。行は消さない。"
        ),
        edges=(
            Edge(START, "local", "手元に保存", "TDnet・会社のページから PDF を `data/briefing` に保存して索引を作る。列を足す前の古い行の空の値も `local` で埋める", (
                (BRIEFING, "record_briefing"), ("jobs/market/tdnet_briefing_r2.py", "index_saved"), ("jobs/market/homepage_briefing.py", "fetch_issuer"),
                (BRIEFING, "fill_blank_storage"))),
            Edge("local", "onedrive", "OneDrive へ移した", "`BACKUP_OFFSITE_MOVE=1` で `briefing_offsite` が OneDrive へ移し、`rclone check` で一致したとき", (
                ("jobs/market/briefing_offsite.py", "_run_once"), (BRIEFING, "mark_storage"))),
        ),
    ),
    ("edinet_archives", "status"): Machine(
        intro="EDINET の書類 ZIP を OneDrive 退避用に `data/edinet` へ保存したかを表す。退避の backfill は記録のある書類を選ばないので、`saved` から `gone` へは進まない。行は消さない。",
        edges=(
            Edge(START, "saved", "ZIP を保存", "取込か backfill が EDINET から正しい ZIP を取れたとき", ((ARCHIVE, "download"), (ARCHIVE, "backfill"), (ARCHIVE, "save"))),
            Edge(START, "gone", "EDINET が 404", "backfill で EDINET が 404 を返したとき", ((ARCHIVE, "backfill"), (ARCHIVE, "mark_gone"))),
            Edge("gone", "saved", "あとで取れた", "取込が同じ書類を取り直して ZIP が取れたとき（`download` は印を見ない）", ((ARCHIVE, "download"), (ARCHIVE, "save"))),
        ),
    ),
    ("edinet_buybacks", "parse_status"): Machine(
        intro=(
            "自己株券買付状況報告書 1 件の読み取り結果。`meta` は取得状況を省いた書類。`parsed` と `meta` は `--reparse`、`failed` は `--retry-failed` か `--reparse` でだけ読み直す。"
            "保存期間を過ぎて退避も無い書類は `failed` で記録する。行は消さない。"
        ),
        edges=(
            Edge(START, "parsed", "読めた", "新しい書類を読めたとき", ((BUYBACKS, "ingest_document"), (BUYBACKS, "store_report"))),
            Edge(START, "meta", "取得状況が省略", "新しい書類を読めたが、取得状況が省かれていたとき", ((BUYBACKS, "ingest_document"), (BUYBACKS, "store_report"))),
            Edge(START, "failed", "読めない・取れない", "読めない、404、保存期間を過ぎて退避が無いとき", ((BUYBACKS, "store_failed"), (BUYBACKS, "mark_outside_window"))),
            Edge("parsed", "meta", "読み直す", "`--reparse` で読み直し、取得状況が省かれていたとき", _BUYBACK_READ),
            Edge("parsed", "failed", "読み直す", "`--reparse` で読み直して、読めないか 404 のとき", _BUYBACK_FAIL),
            Edge("meta", "parsed", "読み直す", "`--reparse` で読み直し、取得状況が読めたとき", _BUYBACK_READ),
            Edge("meta", "failed", "読み直す", "`--reparse` で読み直して、読めないか 404 のとき", _BUYBACK_FAIL),
            Edge("failed", "parsed", "読み直す", "`--retry-failed` か `--reparse` で読めたとき", _BUYBACK_READ),
            Edge("failed", "meta", "読み直す", "`--retry-failed` か `--reparse` で読め、取得状況が省かれていたとき", _BUYBACK_READ),
        ),
    ),
    ("edinet_tender_offer_docs", "parse_status"): Machine(
        intro=(
            "公開買付の書類 1 件の読み取り結果。`meta` は本文を読まない書類種別で、種別は変わらないので `parsed` / `failed` と行き来しない。"
            "読み直しの指定は `edinet_buybacks.parse_status` と同じ。行は消さない。"
        ),
        edges=(
            Edge(START, "parsed", "読めた", "本文を読む種別の書類を読めたとき", ((TENDER, "ingest_document"),)),
            Edge(START, "meta", "本文を読まない種別", "本文を読まない種別の書類を記録するとき（保存期間外も同じ）", ((TENDER, "ingest_document"), (TENDER, "mark_outside_window"))),
            Edge(START, "failed", "読めない・取れない", "XBRL が無い、読めない、404、保存期間を過ぎて退避が無いとき", ((TENDER, "store_failed"), (TENDER, "mark_outside_window"))),
            Edge("parsed", "failed", "読み直す", "`--reparse` で読み直して、読めないか 404 のとき", ((TENDER, "pending_documents"), (TENDER, "store_failed"))),
            Edge("failed", "parsed", "読み直す", "`--retry-failed` か `--reparse` で読めたとき", ((TENDER, "pending_documents"), (TENDER, "ingest_document"))),
        ),
    ),
    ("large_holding_reports", "parse_status"): Machine(
        intro="大量保有報告書 1 件の CSV の読み取り結果。読み直しの指定は `edinet_buybacks.parse_status` と同じ。行は消さない。",
        edges=(
            Edge(START, "parsed", "読めた", "新しい書類の CSV を読めたとき", ((LARGE, "ingest_document"), (LARGE, "store_report"))),
            Edge(START, "failed", "読めない・取れない", "読めない、404、保存期間を過ぎて退避が無いとき", ((LARGE, "store_failed"), (LARGE, "mark_outside_window"))),
            Edge("parsed", "failed", "読み直す", "`--reparse` で読み直して、読めないか 404 のとき", ((LARGE, "pending_documents"), (LARGE, "store_failed"))),
            Edge("failed", "parsed", "読み直す", "`--retry-failed` か `--reparse` で読めたとき", ((LARGE, "pending_documents"), (LARGE, "ingest_document"), (LARGE, "store_report"))),
        ),
    ),
    ("transcripts", "status"): Machine(
        intro=(
            "説明会の書き起こし 1 本を取り込めたかを表す（KAB-846）。取込は `ok` と `no_code` を取り直さず、`truncated` は毎回取り直す。"
            "原本からの作り直し（`tools/logmi/backfill.py --from-raw`）は、その時の `stocks` と今のパーサーで全行を決め直すので、どの状態の間でも移る。行は消さない。"
        ),
        edges=(
            Edge(START, "ok", "全文を取れ code が stocks にある", "記事に会員の壁（`LockForm_container`）が無く、提供元の証券コードが `stocks` にある。corpus.db に入れる", (
                (TRANSCRIPTS, "status_of"), (TRANSCRIPTS, "store"))),
            Edge(START, "truncated", "会員の壁で本文が切れた", "証券コードは `stocks` にあるが、ログインしても本文が会員の壁で切れた。corpus.db に入れない", (
                (TRANSCRIPTS, "status_of"), (TRANSCRIPTS, "store"))),
            Edge(START, "no_code", "証券コードが無いか stocks に無い", "証券コードが無いか `stocks` に無い（本文が切れていてもこちら）。台帳と原本だけ", (
                (TRANSCRIPTS, "status_of"), (TRANSCRIPTS, "store"))),
            Edge("truncated", "ok", "取り直して全文を取れた", "次の回の `retry_truncated` で取り直したか、原本から作り直して、全文を取れたとき", (*_RETRY, (TRANSCRIPTS, "rebuild"))),
            Edge("truncated", "no_code", "code が stocks に無い", "取り直したか作り直したとき、その銘柄が `stocks` に無い", (*_RETRY, (TRANSCRIPTS, "rebuild"))),
            Edge("ok", "no_code", "作り直して stocks に無い", "`--from-raw` で作り直したとき、その銘柄が `stocks` に無い。corpus.db の行は消さない", _REBUILD),
            Edge("no_code", "ok", "作り直して stocks にある", "`--from-raw` で作り直したとき、その銘柄が `stocks` にあり、全文", _REBUILD),
            Edge("ok", "truncated", "作り直して壁を見つけた", "`--from-raw` で作り直したとき、今のパーサーが原本を壁で切れていると読んだ（パーサーを変えたとき）", _REBUILD),
            Edge("no_code", "truncated", "作り直して stocks にある", "`--from-raw` で作り直したとき、code があとから `stocks` に入り、原本が壁で切れていた", _REBUILD),
        ),
    ),
    ("statements", "source"): Machine(
        intro=(
            "決算サマリ 1 行の値をどこから入れたかを表す。J-Quants の行は短信 XBRL が来ると XBRL の値で上書きして `xbrl` にし、"
            "そのあとの J-Quants の取り込みは空欄だけを埋めて `xbrl` のまま残す。NULL は列ができる前の J-Quants の行。"
        ),
        edges=(
            Edge(START, "jquants", "J-Quants", "J-Quants の応答で行を作る", (("app/market/ingest.py", "upsert_statements"),)),
            Edge(START, "xbrl", "短信 XBRL", "J-Quants より先に短信 XBRL で行を作る。NULL の行に XBRL が来たときも", (("app/xbrl/statements.py", "merge_into"),)),
            Edge("jquants", "xbrl", "短信 XBRL", "J-Quants の行に短信 XBRL の値を上書きする", (("app/xbrl/statements.py", "merge_into"),)),
        ),
    ),
}

TRANSITIONS[("works", "state")] = Machine(
    intro=(
        "論文 1 本が、集める → 判定 → 本文の取得 のどこにいるかを表す（`data/literature/literature.db`。[論文ライブラリ](../jobs/literature.md)）。"
        "どの手順も今の値から次にやることを決めるので、途中で落ちて流し直しても同じ所から続く。"
        "変換に続けて失敗した論文も `has_pdf` のままにし、理由を `fail_reason` に残す。"
    ),
    edges=(
        Edge(START, "found", "書誌を入れた", "場所の一覧に新しく現れた論文を入れる", ((LITERATURE, "put_record"), (LITERATURE, "_create"))),
        *(Edge("found", s, "判定した", when, _JUDGED_INTO[s]) for s, when in _VERDICTS.items()),
        *(Edge(a, b, "判定し直した", f"質問かモデルを変えて判定し直し、{_VERDICTS[b]}", _JUDGED_INTO[b])
          for a in ("rejected", "borderline") for b in _VERDICTS if a != b),
        *(Edge(s, "found", "題名か要旨が変わった", "集め直して題名か要旨が変わった。もう一度判定する", _RENEWED) for s in ("rejected", "borderline")),
        *(Edge(s, "wanted", "arXiv の版が上がった", "arXiv に新しい版が出た（取り下げを除く）。`has_pdf` は arXiv の番号が後から付いたときも", _RENEWED)
          for s in ("ready", "has_pdf")),
        Edge("no_text", "wanted", "本文が現れた", "arXiv の新しい版か番号、OpenAlex の PDF が後から付いた", _RENEWED),
        Edge("wanted", "ready", "本文を入れた", "arXiv の Web 版を Markdown にできた。図はまだ無くてもよい", _TEXT_SAVED),
        Edge("has_pdf", "ready", "本文を入れた", "PDF を Markdown にできた", _TEXT_SAVED),
        *(Edge(s, "has_pdf", "PDF が付いた", when, (*_PDF_ATTACHED, (LITERATURE_JSTAGE, "take")) if "J-STAGE" in when else _PDF_ATTACHED) for s, when in (
            ("wanted", "arXiv の Web 版が無いか読めず PDF を取れた。arXiv に無く OpenAlex か J-STAGE の PDF を取れた"), ("borderline", "持ち主が PDF を付けた"),
            ("no_text", "J-STAGE の PDF を取れた。または、持ち主が PDF を付けた"), ("ready", "持ち主が PDF を付けた"))),
        Edge("wanted", "no_text", "取れる本文が無い", "取り下げ、arXiv にも OpenAlex にも本文が無い、PDF が使えない、続けて取れなかった。J-STAGE の PDF を待つ論文は、番が来るまでここにいる", (
            (LITERATURE_FETCH, "from_arxiv"), (LITERATURE_FETCH, "from_openalex"), (LITERATURE_JSTAGE, "take"), (LITERATURE, "mark_no_text"), (LITERATURE, "record_failure"))),
        *(Edge(s, START, "1 件にまとめた", "別々に入った 2 行が同じ論文と分かり、進んでいる方へまとめて消す", ((LITERATURE, "_join"),))
          for s in LITERATURE_STATES),
    ),
)

TRANSITIONS[("batches", "status")] = Machine(
    intro=(
        "論文 1 本を Message Batches に送ってから、結果を受け取るまで（`data/literature/literature.db`）。`sent` の行がある論文は送らない。"
        "送る前に仮の番号で行を作り、送れたら本当の番号に直す。その間に落ちたら、次の回が Batch の一覧で送れたかを確かめる。"
    ),
    edges=(
        Edge(START, "sent", "送る", "PDF を送る直前", ((LITERATURE, "batch_sent"),)),
        Edge("sent", "done", "本文を入れた", "結果を受け取り、検査を通って本文を入れた", ((LITERATURE, "batch_received"),)),
        Edge("sent", "failed", "入れられなかった", "検査で落ちた、期限切れ、API の誤り、送ったあとに PDF か状態が変わった", ((LITERATURE, "batch_received"),)),
        Edge("sent", START, "送れていなかった", "API が受け付けなかったか、落ちた回の Batch が一覧に無い。論文が 1 件にまとまり、同じ Batch の行が残る方にもあるときも", (
            (LITERATURE, "batch_unsent"), (LITERATURE, "_join"))),
        *(Edge(s, START, "1 件にまとめた", "論文が 1 件にまとまり、同じ Batch の行が残る方にもある", ((LITERATURE, "_join"),)) for s in ("done", "failed")),
    ),
)

EXCLUDED: dict[tuple[str, str], str] = {
    ("edinet_tender_offers", "status"): "最新の提出書類から毎回計算し直す（`app/edinet/tender_offers.py` の `offer_row`）",
    ("xbrl_geo_status", "status"): "有報を読むたびに行を消して作り直す（`app/edinet/geo_regions.py` の `store_geo`）",
    ("xbrl_major_customer_status", "status"): "有報を読むたびに行を消して作り直す（`app/edinet/major_customers.py` の `store_customers`）",
    ("xbrl_filings", "doc_type"): "書類を読むたびに、書類のメタデータから書き直す（`app/xbrl/store.py` の `parse_zip_into_filing`、`app/xbrl/pdf/__init__.py` の `_upsert`）",
    ("xbrl_filings", "period_type"): "書類を読むたびに、書類のメタデータから書き直す（`app/xbrl/store.py` の `parse_zip_into_filing`）",
    ("xbrl_filings", "accounting_standard"): "書類を読むたびに、書類のメタデータと名前空間から書き直す（`app/xbrl/store.py` の `parse_zip_into_filing`）",
    ("xbrl_financials", "source_layer"): "正規化のたびに、値を取った要素から書き直す（`app/xbrl/normalize.py` の `normalize_filing`）",
    ("tdnet_disclosures", "origin"): "同じ開示が別の出どころから来たら、Enum の並びで前にある強い出どころを残す（`app/xbrl/disclosures.py` の `merge`）",
    ("tanshin_covers", "source"): "表紙を読むたびに、読んだ候補の出どころで書き直す（`app/market/tanshin_cover.py` の `save_cover`）",
    ("homepages", "source"): "取り込みのたびに候補から選び直す。`manual` の行だけは選び直さない（`app/market/homepages.py` の `sync_homepages`）",
    ("company_excel_versions", "visible_rule"): "見える時刻を決めた規則。今の規則で計算し直して時刻が早まったときだけ書き直す（`app/market/company_excel.py` の `revisit_visible`）",
    ("monthly_elements", "unit"): "人が行の単位を直したときだけ書き直す（`app/api/monthly/doc.py` の `_doc_apply`、`app/api/monthly/elements.py`）",
}
