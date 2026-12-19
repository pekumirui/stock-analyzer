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
    note: str = ""
    direction: str = ""


TITLE = '状態遷移（行の状態を持つ列）'

INTRO = '手書き。値の一覧は機能別のスキーマページ（[XBRL スキーマ](xbrl.md) など）にある。ここにはコードが実際に書き換える遷移だけを置く。`[*]` は行の新規作成か、列を NULL に戻す先。条件は図のラベルでなく表を正とする。図と Enum・表と根拠の関数のずれ、状態を持つ列の書き漏れは `tests/nonfunctional/test_state_diagrams.py` が見つける。遷移はコードから抜き出せないので、状態を書く実装を変えたら手で直す。'

EXCLUDED_INTRO = '以下の列は、取り込みのたびに計算し直す値で、前回の状態から遷移する列ではない。'

TRANSITIONS: dict[tuple[str, str], Machine] = {
    ('xbrl_filings', 'parse_status'): Machine(
        intro='開示書類 1 件ごとのパース進捗を表す列であり、TDnet の短信 ZIP・EDINET の報告書・TDnet の短信 PDF の 3 経路が共通で使用する。',
        edges=(
            Edge('[*]', 'pending', '取込を始める', '取込を始める。既存行を取り込み直すときも `pending` に戻す', (('app/xbrl/store.py', 'parse_zip_into_filing'), ('app/xbrl/pdf/__init__.py', '_upsert'))),
            Edge('[*]', 'failed', 'EDINET で本体が 404', 'EDINET の書類本体が 404 なら、新しい行を `failed` で作る', (('app/edinet/xbrl.py', 'store_missing'),)),
            Edge('pending', 'parsed', '本表を保存', 'fact を保存した（ZIP も PDF も同じ保存関数）', (('app/xbrl/store.py', 'store_package'),)),
            Edge('pending', 'skipped', 'iXBRL が無い', 'ZIP に iXBRL が無い', (('app/xbrl/store.py', 'parse_zip_into_filing'),)),
            Edge('pending', 'failed', '読めない', 'fact が 0 件、例外、PDF の版式を解釈できない', (('app/xbrl/store.py', 'parse_zip_into_filing'), ('app/xbrl/store.py', 'mark_failed'), ('app/xbrl/pdf/__init__.py', '_sync'))),
            Edge('parsed', 'pending', '読み直す', '`--reparse`、ZIP の SHA-256 の変化、PDF の指紋の変化', (('app/xbrl/jobs.py', '_plan_row'), ('app/edinet/xbrl.py', 'pending_documents'), ('app/xbrl/pdf/__init__.py', '_sync'))),
            Edge('failed', 'pending', '読み直す', '`--retry-failed` か `--reparse`。PDF は指紋の変化', (('app/xbrl/jobs.py', '_plan_row'), ('app/edinet/xbrl.py', 'pending_documents'), ('app/xbrl/pdf/__init__.py', '_sync'))),
            Edge('skipped', 'pending', '読み直す', '`--reparse` か ZIP の SHA-256 の変化', (('app/xbrl/jobs.py', '_plan_row'), ('app/edinet/xbrl.py', 'pending_documents'))),
            Edge('parsed', 'skipped', 'EDINET で取下げ', 'EDINET で取下げ・不開示になった', (('app/edinet/xbrl.py', 'retract'),)),
        ),
    ),
    ('xbrl_job_runs', 'status'): Machine(
        intro='XBRL 系バッチ（`xbrl_parse`・`xbrl_normalize`・`edinet_xbrl`）の 1 回ごとの実行結果を表す。',
        edges=(
            Edge('[*]', 'running', '始める', 'バッチを始める', (('app/xbrl/jobs.py', 'start_run'),)),
            Edge('running', 'success', 'エラー 0 件', 'エラー 0 件で終わった', (('app/xbrl/jobs.py', 'run_parse'), ('app/xbrl/jobs.py', 'run_normalize'), ('jobs/edinet/edinet_xbrl.py', 'main'))),
            Edge('running', 'failed', 'エラーあり', 'エラーが 1 件以上', (('app/xbrl/jobs.py', 'run_parse'), ('app/xbrl/jobs.py', 'run_normalize'), ('jobs/edinet/edinet_xbrl.py', 'main'))),
            Edge('running', 'skipped', 'EDINET が保守中', 'EDINET API が保守中で見送った', (('jobs/edinet/edinet_xbrl.py', 'main'),)),
        ),
        note='プロセス異常終了などで `finish_run` に到達しなかった行は `running` のまま残る（後から別状態へ進める回収処理は設けていない）。',
    ),
    ('xbrl_filings', 'documents_status'): Machine(
        intro='短信 ZIP の原文 HTML を `xbrl_documents` に入れたかを表す。行を作った時点では NULL。同じ値への上書きは矢印にしない。NULL に戻す代入は無い。',
        edges=(
            Edge('[*]', 'stored', 'HTML がある', 'パース直後か cron の回ごとの埋め直しで、表示用 HTML がある', (('app/xbrl/documents.py', 'store_documents'), ('app/xbrl/jobs.py', '_store_documents_logged'), ('app/xbrl/documents.py', 'fill_missing_documents'))),
            Edge('[*]', 'empty', 'HTML が 0 件', '同じ呼び出しで HTML が 0 件。埋め直しは `empty` を選ばない', (('app/xbrl/documents.py', 'store_documents'), ('app/xbrl/jobs.py', '_store_documents_logged'), ('app/xbrl/documents.py', 'fill_missing_documents'))),
            Edge('stored', 'empty', '読み直して 0 件', 'パースをやり直して 0 件', (('app/xbrl/documents.py', 'store_documents'), ('app/xbrl/jobs.py', '_store_documents_logged'))),
            Edge('empty', 'stored', '読み直して HTML がある', 'パースをやり直して HTML がある（パース経路だけ）', (('app/xbrl/documents.py', 'store_documents'), ('app/xbrl/jobs.py', '_store_documents_logged'))),
        ),
    ),
    ('xbrl_filings', 'presentation_status'): Machine(
        intro='財務 3 表に当たる表示リンクを読めたかを表す。行を作った時点では NULL。右向きの `[*]` は commit された NULL 戻しで、行は残る。同じ値への上書きは矢印にしない。同じトランザクションで NULL にしてから書き直したときは、commit された値だけを遷移とみなす。',
        edges=(
            Edge('[*]', 'ok', '3 表の区分がある', 'ZIP のパースか backfill で、3 表の区分がある', (('app/xbrl/store.py', 'store_package'), ('app/xbrl/store.py', 'store_presentation'), ('app/xbrl/presentation_backfill.py', 'fill_one'))),
            Edge('[*]', 'none', '区分が無い', '表示リンクは読めたが区分が無い。PDF の成功は常にここ', (('app/xbrl/store.py', 'store_package'), ('app/xbrl/store.py', 'store_presentation'), ('app/xbrl/pdf/__init__.py', '_sync'), ('app/xbrl/presentation_backfill.py', 'fill_one'))),
            Edge('[*]', 'failed', '表示リンクが読めない', '表示リンクが読めない。backfill は `redo` でないとき', (('app/xbrl/store.py', 'store_package'), ('app/xbrl/store.py', 'store_presentation'), ('app/xbrl/parser.py', '_read_presentation'), ('app/xbrl/presentation_backfill.py', '_mark'), ('app/xbrl/presentation_backfill.py', 'fill_one'))),
            Edge('[*]', 'gone', 'ZIP が無い', 'backfill が ZIP を入手できない（`redo` でないとき）', (('app/xbrl/presentation_backfill.py', '_mark'), ('app/xbrl/presentation_backfill.py', 'fill_one'))),
            Edge('ok', 'none', '区分が無くなった', 'ZIP を読み直して区分が無い', (('app/xbrl/store.py', 'store_package'), ('app/xbrl/jobs.py', 'parse_manifest_row'))),
            Edge('ok', 'failed', '読めなくなった', 'ZIP を読み直して表示リンクが読めない', (('app/xbrl/store.py', 'store_package'), ('app/xbrl/parser.py', '_read_presentation'), ('app/xbrl/jobs.py', 'parse_manifest_row'))),
            Edge('ok', '[*]', 'NULL に戻す', '`store_package` の前で commit した（iXBRL が無い、fact が 0 件、例外、PDF の版式、取下げ）', (('app/xbrl/store.py', 'delete_filing_payload'), ('app/xbrl/store.py', 'parse_zip_into_filing'), ('app/xbrl/store.py', 'mark_failed'), ('app/xbrl/pdf/__init__.py', '_sync'), ('app/edinet/xbrl.py', 'retract'))),
            Edge('none', 'ok', '区分が付いた', 'ZIP を読み直して区分が付いた', (('app/xbrl/store.py', 'store_package'), ('app/xbrl/jobs.py', 'parse_manifest_row'))),
            Edge('none', 'failed', '読めなくなった', 'ZIP を読み直して表示リンクが読めない', (('app/xbrl/store.py', 'store_package'), ('app/xbrl/parser.py', '_read_presentation'), ('app/xbrl/jobs.py', 'parse_manifest_row'))),
            Edge('none', '[*]', 'NULL に戻す', '`ok` と同じ', (('app/xbrl/store.py', 'delete_filing_payload'), ('app/xbrl/store.py', 'parse_zip_into_filing'), ('app/xbrl/store.py', 'mark_failed'), ('app/xbrl/pdf/__init__.py', '_sync'), ('app/edinet/xbrl.py', 'retract'))),
            Edge('failed', 'ok', '区分が付いた', 'ZIP を読み直して区分が付いた', (('app/xbrl/store.py', 'store_package'), ('app/xbrl/jobs.py', 'parse_manifest_row'))),
            Edge('failed', 'none', '区分が無い', 'ZIP を読み直して区分が無い', (('app/xbrl/store.py', 'store_package'), ('app/xbrl/jobs.py', 'parse_manifest_row'))),
            Edge('failed', '[*]', 'NULL に戻す', '`ok` と同じ', (('app/xbrl/store.py', 'delete_filing_payload'), ('app/xbrl/store.py', 'parse_zip_into_filing'), ('app/xbrl/store.py', 'mark_failed'), ('app/xbrl/pdf/__init__.py', '_sync'), ('app/edinet/xbrl.py', 'retract'))),
            Edge('gone', 'ok', '読み直して区分がある', 'ZIP を読み直して区分が付いた', (('app/xbrl/store.py', 'store_package'), ('app/xbrl/jobs.py', 'parse_manifest_row'))),
            Edge('gone', 'none', '読み直して区分が無い', 'ZIP を読み直して区分が無い', (('app/xbrl/store.py', 'store_package'), ('app/xbrl/jobs.py', 'parse_manifest_row'))),
            Edge('gone', 'failed', '読み直して読めない', 'ZIP を読み直して表示リンクが読めない', (('app/xbrl/store.py', 'store_package'), ('app/xbrl/parser.py', '_read_presentation'), ('app/xbrl/jobs.py', 'parse_manifest_row'))),
            Edge('gone', '[*]', 'NULL に戻す', '`ok` と同じ。PDF の行は `gone` にならない', (('app/xbrl/store.py', 'delete_filing_payload'), ('app/xbrl/store.py', 'parse_zip_into_filing'), ('app/xbrl/store.py', 'mark_failed'), ('app/edinet/xbrl.py', 'retract'))),
        ),
        direction='LR',
    ),
    ('tdnet_pdf_documents', 'status'): Machine(
        intro='IR BANK の TDnet PDF を HTML にできたかを表す。`ok` と `missing` は取り込みの対象に戻らない。同じ値への上書きは矢印にしない。',
        edges=(
            Edge('[*]', 'ok', 'HTML にできた', '新しい開示の PDF を HTML にできた。検証用の `put_html` も行が無ければ `ok` で作る', (('jobs/xbrl/tdnet_pdf_ingest.py', 'ingest_one'), ('tools/tdnet_pdf/verify_financials.py', 'put_html'))),
            Edge('[*]', 'missing', 'PDF が 404', '新しい開示で IR BANK が 404', (('jobs/xbrl/tdnet_pdf_ingest.py', '_mark'), ('jobs/xbrl/tdnet_pdf_ingest.py', 'run'))),
            Edge('[*]', 'failed', '取得か変換に失敗', 'PDF でない、途中までの PDF、変換の例外', (('jobs/xbrl/tdnet_pdf_ingest.py', '_mark'), ('jobs/xbrl/tdnet_pdf_ingest.py', 'run'))),
            Edge('failed', 'ok', '取り直して HTML にできた', '`--retry-failed` で HTML にできた。`put_html` も上書きする', (('jobs/xbrl/tdnet_pdf_ingest.py', 'ingest_one'), ('jobs/xbrl/tdnet_pdf_ingest.py', 'targets'), ('tools/tdnet_pdf/verify_financials.py', 'put_html'))),
            Edge('failed', 'missing', '取り直して 404', '`--retry-failed` で 404', (('jobs/xbrl/tdnet_pdf_ingest.py', '_mark'), ('jobs/xbrl/tdnet_pdf_ingest.py', 'targets'))),
            Edge('missing', 'ok', '手元の HTML を ok で上書き', '`put_html` だけが上書きする。取込は `missing` を取り直さない', (('tools/tdnet_pdf/verify_financials.py', 'put_html'),)),
        ),
    ),
    ('monthly_publications', 'basis'): Machine(
        intro='銘柄 × 暦年 × 月の最初の公表日が、どの出どころの日付かを表す。あとから訂正しても、より遅い日付では置き換えない。日付がある行を `unknown` に戻すことはない。',
        edges=(
            Edge('[*]', 'tdnet', '新規の月', 'その月の最初の行を TDnet の開示日で作る', (('app/monthly/publications.py', 'note'),)),
            Edge('[*]', 'ir_page', '新規の月', 'その月の最初の行をページ・URL・表計算・JSON の暦日で作る', (('app/monthly/publications.py', 'note'),)),
            Edge('[*]', 'first_seen', '新規の月', 'その月の最初の行を、バッチが月を最初に見た日で作る', (('app/monthly/publications.py', 'note'),)),
            Edge('[*]', 'unknown', '新規の月', 'その月の最初の行を、日付が無い理由付きで作る', (('app/monthly/publications.py', 'note'),)),
            Edge('unknown', 'tdnet', '日付が付く', '日付の無い行に、TDnet の開示日が来る', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
            Edge('unknown', 'ir_page', '日付が付く', '日付の無い行に、ページ上の暦日が来る', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
            Edge('unknown', 'first_seen', '日付が付く', '日付の無い行に、最初に見た日が来る', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
            Edge('unknown', 'manual', '人が調べた日付', '日付の無い行に、人がニュース記事などで調べた発表日を書く', (('app/monthly/publications.py', 'assign'),)),
            Edge('first_seen', 'manual', '人が調べた日付', '取得日（`estimated`）の行に、人が調べた `exact` の発表日を書く', (('app/monthly/publications.py', 'assign'),)),
            Edge('manual', 'tdnet', '同じ日かより前', '同じ確かさで、同じ日かより前の TDnet 開示日が来る', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
            Edge('manual', 'ir_page', '同じ日かより前', '同じ確かさで、同じ日かより前のページ上の暦日が来る', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
            Edge('first_seen', 'tdnet', '同じ日かより前', 'より確かな開示日、または同じ確かさで同じ日かより前の開示日が来る', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
            Edge('first_seen', 'ir_page', '同じ日かより前', 'より確かなページの暦日、または同じ確かさで同じ日かより前の暦日が来る', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
            Edge('ir_page', 'tdnet', '同じ日かより前', '同じ確かさで、同じ日かより前の TDnet 開示日が来る', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
            Edge('tdnet', 'ir_page', 'より前のページ日付', '同じ確かさで、開示日より前のページ上の暦日が来る', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
            Edge('tdnet', 'first_seen', '同じ確かさでより前', '同じ確かさで、開示日より前の観測日が来る', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
        ),
        note='取得日（`first_seen` は `estimated`）は、題名から特定した `exact` の開示日が後でも置き換わらない。',
    ),
    ('monthly_publications', 'confidence'): Machine(
        intro='その日付を、どの確かさでその月に結び付けたかを表す。`exact` は題名の年月かページの暦日、`estimated` は月末から 45 日以内の開示か取得日、`unknown` は日付が無い。より低い確かさへは戻さない。',
        edges=(
            Edge('[*]', 'exact', '新規の月', '題名の年月かページの暦日で行を作る', (('app/monthly/publications.py', 'note'),)),
            Edge('[*]', 'estimated', '新規の月', '45 日以内の開示、または取得日で行を作る', (('app/monthly/publications.py', 'note'),)),
            Edge('[*]', 'unknown', '新規の月', '日付の無い行を作る', (('app/monthly/publications.py', 'note'),)),
            Edge('unknown', 'exact', '題名かページの暦日', '日付の無い行に、題名かページの暦日が来る', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
            Edge('unknown', 'estimated', '推定か取得日', '日付の無い行に、推定か取得日が来る', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
            Edge('estimated', 'exact', '題名かページの暦日', '推定や取得日の行に、題名かページの暦日が来る。推定の方が早くても `exact` が勝つ', (('app/monthly/publications.py', 'note'), ('app/monthly/publications.py', 'better'))),
        ),
    ),
    ('briefing_documents', 'storage'): Machine(
        intro='決算説明資料の PDF が VPS の `data/briefing` にあるか、OneDrive に移したかを表す。OneDrive の行は取り込みが取り直さないので、手元へ戻す矢印は無い。`local` から `onedrive` へ移るのは `BACKUP_OFFSITE_MOVE=1` のときだけ（[SQLite バックアップ](../DESIGN_backup.md)「共有ファイルの退避」）。',
        edges=(
            Edge('[*]', 'local', '手元に保存', 'TDnet・会社のページ・IR BANK から PDF を `data/briefing` に保存して索引を作る', (('app/market/briefing_store.py', 'record_briefing'), ('jobs/market/tdnet_briefing_r2.py', 'index_saved'), ('jobs/market/homepage_briefing.py', 'fetch_issuer'))),
            Edge('[*]', 'onedrive', '古い資料を直接 OneDrive へ', 'IR BANK の古い資料を手元に置かず OneDrive へ送り、届いたものだけ索引を作る', (('tools/briefing/irbank_ingest.py', '_ship_old'), ('tools/briefing/irbank_ingest.py', '_index'))),
            Edge('local', 'onedrive', 'OneDrive へ移した', '`BACKUP_OFFSITE_MOVE=1` で `briefing_offsite` が OneDrive へ移し、`rclone check` で一致したとき', (('jobs/market/briefing_offsite.py', '_run_once'), ('app/market/briefing_store.py', 'mark_storage'))),
        ),
    ),
    ('edinet_archives', 'status'): Machine(
        intro='EDINET の書類 ZIP を OneDrive 退避用に `data/edinet` へ保存したかを表す。退避の backfill は記録のある書類を選ばないので、`saved` から `gone` へは進まない。',
        edges=(
            Edge('[*]', 'saved', 'ZIP を保存', '取込か backfill が EDINET から正しい ZIP を取れたとき', (('app/edinet/archive.py', 'download'), ('app/edinet/archive.py', 'backfill'), ('app/edinet/archive.py', 'save'))),
            Edge('[*]', 'gone', 'EDINET が 404', 'backfill で EDINET が 404 を返したとき', (('app/edinet/archive.py', 'backfill'), ('app/edinet/archive.py', 'mark_gone'))),
            Edge('gone', 'saved', 'あとで取れた', '取込が同じ書類を取り直して ZIP が取れたとき（`download` は印を見ない）', (('app/edinet/archive.py', 'download'), ('app/edinet/archive.py', 'save'))),
        ),
    ),
    ('edinet_buybacks', 'parse_status'): Machine(
        intro='自己株券買付状況報告書 1 件の読み取り結果。`meta` は取得状況を省いた書類。`parsed` と `meta` は `--reparse`、`failed` は `--retry-failed` か `--reparse` でだけ読み直す。保存期間を過ぎて退避も無い書類は `failed` で記録する。',
        edges=(
            Edge('[*]', 'parsed', '読めた', '新しい書類を読めたとき', (('app/edinet/buybacks.py', 'ingest_document'), ('app/edinet/buybacks.py', 'report_row'))),
            Edge('[*]', 'meta', '取得状況が省略', '新しい書類を読めたが、取得状況が省かれていたとき', (('app/edinet/buybacks.py', 'ingest_document'), ('app/edinet/buybacks.py', 'report_row'))),
            Edge('[*]', 'failed', '読めない・取れない', '読めない、404、保存期間を過ぎて退避が無いとき', (('app/edinet/buybacks.py', 'store_failed'), ('app/edinet/buybacks.py', 'mark_outside_window'))),
            Edge('parsed', 'meta', '読み直す', '`--reparse` で読み直し、取得状況が省かれていたとき', (('app/edinet/buybacks.py', 'pending_documents'), ('app/edinet/buybacks.py', 'report_row'))),
            Edge('parsed', 'failed', '読み直す', '`--reparse` で読み直して読めなかったとき', (('app/edinet/buybacks.py', 'pending_documents'), ('app/edinet/buybacks.py', 'store_failed'))),
            Edge('meta', 'parsed', '読み直す', '`--reparse` で読み直し、取得状況が読めたとき', (('app/edinet/buybacks.py', 'pending_documents'), ('app/edinet/buybacks.py', 'report_row'))),
            Edge('meta', 'failed', '読み直す', '`--reparse` で読み直して読めなかったとき', (('app/edinet/buybacks.py', 'pending_documents'), ('app/edinet/buybacks.py', 'store_failed'))),
            Edge('failed', 'parsed', '読み直す', '`--retry-failed` か `--reparse` で読めたとき', (('app/edinet/buybacks.py', 'pending_documents'), ('app/edinet/buybacks.py', 'report_row'))),
            Edge('failed', 'meta', '読み直す', '`--retry-failed` か `--reparse` で読め、取得状況が省かれていたとき', (('app/edinet/buybacks.py', 'pending_documents'), ('app/edinet/buybacks.py', 'report_row'))),
        ),
    ),
    ('edinet_tender_offer_docs', 'parse_status'): Machine(
        intro='公開買付の書類 1 件の読み取り結果。`meta` は本文を読まない書類種別で、種別は変わらないので `parsed` / `failed` と行き来しない。読み直しの指定は `edinet_buybacks.parse_status` と同じ。',
        edges=(
            Edge('[*]', 'parsed', '読めた', '本文を読む種別の書類を読めたとき', (('app/edinet/tender_offers.py', 'ingest_document'),)),
            Edge('[*]', 'meta', '本文を読まない種別', '本文を読まない種別の書類を記録するとき（保存期間外も同じ）', (('app/edinet/tender_offers.py', 'ingest_document'), ('app/edinet/tender_offers.py', 'mark_outside_window'))),
            Edge('[*]', 'failed', '読めない・取れない', 'XBRL が無い、読めない、404、保存期間を過ぎて退避が無いとき', (('app/edinet/tender_offers.py', 'store_failed'), ('app/edinet/tender_offers.py', 'mark_outside_window'))),
            Edge('parsed', 'failed', '読み直す', '`--reparse` で読み直して読めなかったとき', (('app/edinet/tender_offers.py', 'pending_documents'), ('app/edinet/tender_offers.py', 'store_failed'))),
            Edge('failed', 'parsed', '読み直す', '`--retry-failed` か `--reparse` で読めたとき', (('app/edinet/tender_offers.py', 'pending_documents'), ('app/edinet/tender_offers.py', 'ingest_document'))),
        ),
    ),
    ('large_holding_reports', 'parse_status'): Machine(
        intro='大量保有報告書 1 件の CSV の読み取り結果。読み直しの指定は `edinet_buybacks.parse_status` と同じ。',
        edges=(
            Edge('[*]', 'parsed', '読めた', '新しい書類の CSV を読めたとき', (('app/edinet/large_holdings.py', 'ingest_document'),)),
            Edge('[*]', 'failed', '読めない・取れない', '読めない、404、保存期間を過ぎて退避が無いとき', (('app/edinet/large_holdings.py', 'store_failed'), ('app/edinet/large_holdings.py', 'mark_outside_window'))),
            Edge('parsed', 'failed', '読み直す', '`--reparse` で読み直して読めなかったとき', (('app/edinet/large_holdings.py', 'pending_documents'), ('app/edinet/large_holdings.py', 'store_failed'))),
            Edge('failed', 'parsed', '読み直す', '`--retry-failed` か `--reparse` で読めたとき', (('app/edinet/large_holdings.py', 'pending_documents'), ('app/edinet/large_holdings.py', 'ingest_document'))),
        ),
    ),
    ('transcripts', 'status'): Machine(
        intro='説明会の書き起こし 1 本を取り込めたかを表す（KAB-846）。`ok` と `no_code` は取込が取り直さない。`truncated` は毎回取り直す。原本からの作り直し（`tools/logmi/backfill.py --from-raw`）は、その時の `stocks` で決め直す。同じ値への上書きは矢印にしない。',
        edges=(
            Edge('[*]', 'ok', '全文を取れ code が stocks にある', '記事に会員の壁（`LockForm_container`）が無く、提供元の証券コードが `stocks` にある。corpus.db に入れる', (('app/transcripts/__init__.py', 'status_of'), ('app/transcripts/__init__.py', 'store'))),
            Edge('[*]', 'truncated', '会員の壁で本文が切れた', 'ログインしても本文が会員の壁で切れた。corpus.db に入れない', (('app/transcripts/__init__.py', 'status_of'),)),
            Edge('[*]', 'no_code', '証券コードが無いか stocks に無い', '証券コードが無いか `stocks` に無い。台帳と原本だけ', (('app/transcripts/__init__.py', 'status_of'),)),
            Edge('truncated', 'ok', '取り直して全文を取れた', '次の回の `retry_truncated` で取り直し、全文を取れたとき', (('app/transcripts/logmi.py', 'Run.retry_truncated'), ('app/transcripts/__init__.py', 'status_of'))),
            Edge('truncated', 'no_code', '取り直したら code が stocks に無い', '次の回の `retry_truncated` で取り直したとき、その銘柄が `stocks` に無い', (('app/transcripts/logmi.py', 'Run.retry_truncated'), ('app/transcripts/__init__.py', 'status_of'))),
            Edge('ok', 'no_code', '原本から作り直したとき stocks に無い', '`--from-raw` で作り直したとき、その銘柄が `stocks` に無い。corpus.db の行は消さない', (('app/transcripts/__init__.py', 'rebuild'),)),
            Edge('no_code', 'ok', '原本から作り直したとき stocks にある', '`--from-raw` で作り直したとき、その銘柄が `stocks` にある', (('app/transcripts/__init__.py', 'rebuild'),)),
        ),
    ),
}

EXCLUDED: dict[tuple[str, str], str] = {
    ('edinet_tender_offers', 'status'): '最新の提出書類から毎回計算し直す（`app/edinet/tender_offers.py` の `offer_row`）',
    ('xbrl_geo_status', 'status'): '有報を読むたびに行を消して作り直す（`app/edinet/geo_regions.py` の `store_geo`）',
    ('xbrl_major_customer_status', 'status'): '有報を読むたびに行を消して作り直す（`app/edinet/major_customers.py` の `store_customers`）',
}
