from __future__ import annotations

import json
import re
import sys
import traceback
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.config import BUYBACK_VALUE_FIXES_PATH
from app.db import run_sqlite_write, upsert
from app.edinet.archive import archived, download
from app.edinet.client import is_not_found, reraise
from app.edinet.documents import CodeLookup, now_jst
from app.edinet.textblocks import (
    Block,
    Instance,
    chain_root,
    doc_metas,
    edinet_doc_id,
    honbun_html,
    integer,
    is_dash,
    jp_dates,
    number,
    parse_html,
    public_html,
    read_instance,
    sample_ids,
    squash,
    years_ago,
)
from app.models import EdinetBuyback, EdinetBuybackResolution, EdinetDocument

if TYPE_CHECKING:
    from app.edinet_wrapper import EdinetClient

DOC_TYPES = ("220", "230")
AMENDMENT = "230"
KEEP_YEARS = 1
_ACQ_BLOCKS = (
    ("AcquisitionsByResolutionOfShareholdersMeetingTextBlock", "shareholders"),
    ("AcquisitionsByResolutionOfBoardOfDirectorsMeetingTextBlock", "board"),
    ("AcquisitionsOfTreasurySharesTextBlock", "board"),
)
_BODY_RE = re.compile(r"^(.*?)[(（]")
_ACQ_HEAD_RE = re.compile(r"[1１]\s*[．.、]?\s*【\s*取得状況\s*】")
_DISP_HEAD_RE = re.compile(r"[2２]\s*[．.、]?\s*【\s*処理状況\s*】")
_CHAPTER_HEAD_RE = re.compile(r"[1-3１-３]\s*[．.、]?\s*【\s*(?:取得状況|処理状況|保有状況)\s*】")
_AMENDS_HEAD_RE = re.compile(r"【\s*訂正事項\s*】")
_COVER_AMEND_RE = re.compile(r"提出書類.{0,120}訂正報告書")
_TRUE = frozenset({"true", "1", "t", "yes"})
_SCALED_UNIT_RE = re.compile(r"(千|万|百万|億)(株|円)")
_PROGRESS_TOL = 0.005
_PCT_RE = re.compile(r"[%％]")
_LOG = "edinet buyback"
_TRACE_FRAMES = 6
_MSG_MAX = 500
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(EDINET_API_KEY|JQUANTS_API_KEY|ESTAT_APP_ID|MCP_TOKEN|"
    r"R2_(?:ACCESS_KEY_ID|SECRET_ACCESS_KEY)|VPS_SSH_KEY|"
    r"SLACK_WEBHOOK(?:_URL)?(?:_[A-Z]+)?|BASIC_AUTH_PASSWORD|"
    r"Subscription-Key|Bearer|api[_-]?key|password)\s*[=:]\s*\S+"
)
_SECRET_QUERY_RE = re.compile(
    r"(?i)([?&](?:token|api_key|subscription-key|code|state|access_token|"
    r"refresh_token|client_secret|code_verifier)=)[^&\s\"]+"
)


class OutsideEdinetWindow(Exception):
    pass


_FIX_FIELDS = frozenset({"month_shares", "month_amount", "cumulative_shares", "cumulative_amount"})


@dataclass(frozen=True)
class ValueFix:
    kind: str
    resolution_date: date
    field: str
    recorded: int
    correct: int


def load_value_fixes(path: Path | None = None) -> dict[str, list[ValueFix]]:
    src = BUYBACK_VALUE_FIXES_PATH if path is None else path
    raw = json.loads(src.read_text(encoding="utf-8"))
    out: dict[str, list[ValueFix]] = {}
    for item in raw.get("fixes") or []:
        fix = ValueFix(
            kind=item["kind"], resolution_date=date.fromisoformat(item["resolution_date"]),
            field=item["field"], recorded=int(item["recorded"]), correct=int(item["correct"]),
        )
        if fix.field not in _FIX_FIELDS:
            raise ValueError(f"buyback value fix field not allowed: {fix.field}")
        doc_id = str(item["doc_id"]).strip()
        if any((f.kind, f.resolution_date, f.field) == (fix.kind, fix.resolution_date, fix.field)
               for f in out.get(doc_id, [])):
            raise ValueError(f"duplicate buyback value fix: {doc_id} {fix.field}")
        out.setdefault(doc_id, []).append(fix)
    return out


def _apply_fixes(res: Resolution, fixes: list[ValueFix]) -> None:
    for fix in fixes:
        if (fix.kind, fix.resolution_date) != (res.kind, res.resolution_date):
            continue
        parsed = getattr(res, fix.field)
        if parsed != fix.recorded:
            print(f"WARNING {_LOG} value-fix-mismatch kind={fix.kind} "
                  f"resolution_date={fix.resolution_date.isoformat()} field={fix.field} "
                  f"recorded={fix.recorded} parsed={parsed}", flush=True)
            continue
        setattr(res, fix.field, fix.correct)


def _redact_log(text: str) -> str:
    from app.edinet_wrapper._redact import redact_text

    s = redact_text(text)
    s = _SECRET_ASSIGN_RE.sub(lambda m: m.group(1) + "=<redacted>", s)
    return _SECRET_QUERY_RE.sub(r"\1<redacted>", s)


def _short_path(path: str) -> str:
    norm = path.replace("\\", "/")
    for marker in ("/app/", "/jobs/", "/tests/"):
        at = norm.find(marker)
        if at >= 0:
            return norm[at + 1:]
    return Path(path).name


def _format_parse_error(doc_id: str, exc: BaseException) -> list[str]:
    msg = _redact_log(str(exc)).replace("\n", " ").strip()[:_MSG_MAX]
    lines = [f"{_LOG} parse-error doc_id={doc_id} type={type(exc).__name__} msg={msg}"]
    frames = traceback.extract_tb(exc.__traceback__)[-_TRACE_FRAMES:]
    for fr in frames:
        loc = _redact_log(f"{_short_path(fr.filename)}:{fr.lineno} {fr.name}")
        lines.append(f"{_LOG} parse-error   {loc}")
    return lines


def log_parse_error(doc_id: str, exc: BaseException) -> None:
    for line in _format_parse_error(doc_id, exc):
        print(line, file=sys.stderr, flush=True)


@dataclass
class Resolution:
    kind: str
    label: str
    body: str | None = None
    resolution_date: date | None = None
    acquire_from: date | None = None
    acquire_to: date | None = None
    limit_shares: int | None = None
    limit_amount: int | None = None
    month_shares: int | None = None
    month_amount: int | None = None
    cumulative_shares: int | None = None
    cumulative_amount: int | None = None
    progress_shares: float | None = None
    progress_amount: float | None = None
    _month_row: bool = False
    _month_from_report: tuple[int | None, int | None] | None = None
    _month_from_report_raw: tuple[int | None, int | None] | None = None
    _month_details: bool = False
    _kei_row: bool = False
    _month_parts: list[tuple[int | None, int | None]] = field(default_factory=list)
    _cum_ratio: tuple[float | None, float | None] | None = None


@dataclass
class ParsedBuyback:
    period_start: date | None = None
    period_end: date | None = None
    issued_shares: int | None = None
    treasury_shares: int | None = None
    amends: str | None = None
    resolutions: list[Resolution] = field(default_factory=list)
    acq_omitted: bool = False


def _values(row: list[str]) -> list[str]:
    return [c for c in row[1:] if c.strip()]


def _last2(row: list[str], conv, *, dash_zero: bool = False):
    vals = _values(row)[-2:]
    vals = [""] * (2 - len(vals)) + vals
    out = []
    for v in vals:
        if dash_zero and is_dash(v):
            out.append(0)
        else:
            out.append(conv(v))
    return out


def _pct(cell: str) -> float | None:
    v = number(cell)
    return None if v is None else round(float(v) / 100, 6)


def _count(cell: str) -> int | None:
    if _PCT_RE.search(cell):
        raise ValueError(f"株数・金額の欄が割合で書かれている: {squash(cell)}")
    return integer(cell)


def _start(label_cells: list[str], kind: str, row: list[str]) -> Resolution:
    raw = label_cells[0]
    head = squash(raw)
    res = Resolution(kind=kind, label=raw)
    m = _BODY_RE.match(head)
    res.body = (m[1] if m else head.split("での決議状況")[0]) or None
    dates = jp_dates(" ".join(label_cells))
    if dates:
        res.resolution_date = dates[0]
    _period(res, " ".join(label_cells))
    res.limit_shares, res.limit_amount = _last2(row, _count)
    return res


def _period(res: Resolution, text: str) -> bool:
    text = squash(text)
    for key in ("取得期間", "取得日"):
        at = text.find(key)
        if at < 0:
            continue
        after = jp_dates(text[at:])
        if len(after) >= 2 and key == "取得期間":
            res.acquire_from, res.acquire_to = after[0], after[1]
        elif after:
            res.acquire_from = res.acquire_to = after[0]
        return bool(after)
    return False


def _zero_cum_month_ok(month: int | None, cum: int | None, lim: int | None,
                       prog: float | None) -> bool:
    if month is None or cum is None or lim is None or prog is None:
        return False
    if month <= 0 or cum != 0 or lim <= 0:
        return False
    return abs(prog - month / lim) <= _PROGRESS_TOL


def _sum_month_parts(parts: list[tuple[int | None, int | None]]) -> tuple[int | None, int | None]:
    shares = amount = None
    for s, a in parts:
        if s is not None:
            shares = (0 if shares is None else shares) + s
        if a is not None:
            amount = (0 if amount is None else amount) + a
    return shares, amount


def _finish_month(res: Resolution) -> None:
    if res.month_shares is None:
        if res._kei_row and res._month_details and res._month_parts:
            res.month_shares, res.month_amount = _sum_month_parts(res._month_parts)
        elif res._month_details:
            raise ValueError("取得状況に計の行が無く、報告月の内訳がある")
        elif res._month_from_report is not None:
            res.month_shares, res.month_amount = res._month_from_report
        elif res._month_row:
            res.month_shares, res.month_amount = 0, 0
    if res._cum_ratio is not None:
        for unit, ratio, month, lim in (
            ("株", res._cum_ratio[0], res.month_shares, res.limit_shares),
            ("円", res._cum_ratio[1], res.month_amount, res.limit_amount),
        ):
            if ratio is None or month is None or not lim or abs(ratio - month / lim) > _PROGRESS_TOL:
                raise ValueError(f"累計の行の割合が当月÷枠と合わない({unit}): {ratio} / 当月 {month} / 枠 {lim}")
    raw = res._month_from_report_raw
    for unit, month_attr, cum_attr, lim_attr, prog_attr, idx in (
        ("株", "month_shares", "cumulative_shares", "limit_shares", "progress_shares", 0),
        ("円", "month_amount", "cumulative_amount", "limit_amount", "progress_amount", 1),
    ):
        month = getattr(res, month_attr)
        cum = getattr(res, cum_attr)
        if month is None or cum is None or month <= cum:
            continue
        if _zero_cum_month_ok(month, cum, getattr(res, lim_attr), getattr(res, prog_attr)):
            continue
        report = None if raw is None else raw[idx]
        if not res._month_details and report is not None and report <= cum:
            setattr(res, month_attr, report)
        else:
            raise ValueError(f"報告月の取得が累計を超えている({unit}): {month} > {cum}")


def parse_acquisitions(block: Block, kind: str,
                       fixes: list[ValueFix] = ()) -> list[Resolution]:
    out: list[Resolution] = []
    cur: Resolution | None = None
    for row in block.rows():
        cells = [c for c in row if c.strip()]
        if not cells:
            continue
        label = squash(row[0]) or squash(cells[0])
        if "決議状況" in label:
            cur = _start([row[0] or cells[0]], kind, row)
            out.append(cur)
        elif cur is None:
            continue
        elif cur.acquire_to is None and label.startswith(("(取得期間", "取得期間", "(取得日")):
            _period(cur, label)
        elif "報告月における取得" in label:
            cur._month_row = True
            raw = _last2(row, _count)
            cur._month_from_report_raw = (raw[0], raw[1])
            shares, amount = _last2(row, _count, dash_zero=True)
            cur._month_from_report = (shares, amount)
            if raw[0] is not None or raw[1] is not None:
                cur._month_parts.append((raw[0], raw[1]))
        elif label == "計" and cur.month_shares is None:
            cur._kei_row = True
            raw = _last2(row, _count)
            if raw[0] is not None or raw[1] is not None:
                cur.month_shares, cur.month_amount = _last2(row, _count, dash_zero=True)
        elif "累計" in label or "累積" in label:
            if any(_PCT_RE.search(v) for v in _values(row)[-2:]):
                ratio = _last2(row, _pct)
                cur._cum_ratio = (ratio[0], ratio[1])
            else:
                cur.cumulative_shares, cur.cumulative_amount = _last2(row, _count, dash_zero=True)
        elif "進捗" in label:
            cur.progress_shares, cur.progress_amount = _last2(row, _pct)
        elif cur._month_row and not cur._kei_row and cur.month_shares is None:
            extra = _last2(row, _count)
            if extra[0] is not None or extra[1] is not None:
                cur._month_details = True
                cur._month_parts.append((extra[0], extra[1]))
    for r in out:
        _apply_fixes(r, fixes)
        _finish_month(r)
    return out


def _holding(block: Block | None) -> tuple[int | None, int | None]:
    issued = treasury = None
    if block is None:
        return issued, treasury
    for row in block.rows():
        label = squash(row[0]) if row else ""
        vals = _values(row)
        if not vals:
            continue
        if label.startswith("発行済") and issued is None:
            issued = integer(vals[-1])
        elif label.startswith("保有自己") and treasury is None:
            treasury = integer(vals[-1])
    return issued, treasury


def _acq_kind(text: str) -> str | None:
    s = squash(text)
    if "株主総会決議" in s:
        return "shareholders"
    if "取締役会決議" in s or "役員会" in s:
        return "board"
    return None


def _acq_section(html: str) -> str | None:
    for m in _ACQ_HEAD_RE.finditer(html):
        rest = html[m.start():]
        after = html[m.end():]
        nxt = _CHAPTER_HEAD_RE.search(after)
        table = re.search(r"<table\b", after, re.I)
        if nxt is not None and (table is None or nxt.start() < table.start()):
            if "該当事項はありません" not in squash(after[:nxt.start()]):
                continue
        end = _DISP_HEAD_RE.search(rest)
        return rest[:end.start()] if end else rest
    return None


def _pick_acq_honbun(honbun: str | list[str] | None) -> str | None:
    if honbun is None:
        return None
    files = [honbun] if isinstance(honbun, str) else [h for h in honbun if h]
    if not files:
        return None
    hits = [h for h in files if _ACQ_HEAD_RE.search(h)]
    if len(hits) > 1:
        raise ValueError(f"取得状況の本文 iXBRL が複数ある: {len(hits)} 件")
    if len(hits) == 1:
        return hits[0]
    return files[0] if len(files) == 1 else None


def _check_acq_units(rows: list[list[str]]) -> None:
    header = None
    for row in rows:
        joined = squash("".join(row))
        if "株式数" in joined or "価額" in joined:
            header = joined
            break
    if header is None:
        raise ValueError("取得状況の表に株式数/価額の見出しが無い")
    if _SCALED_UNIT_RE.search(header) or "(株)" not in header or "(円)" not in header:
        raise ValueError("取得状況の単位が株・円ではない")


def _check_honbun_resolution(r: Resolution) -> None:
    for unit, month, cum, lim, prog in (
        ("株", r.month_shares, r.cumulative_shares, r.limit_shares, r.progress_shares),
        ("円", r.month_amount, r.cumulative_amount, r.limit_amount, r.progress_amount),
    ):
        if cum is not None and lim is not None and cum > lim:
            raise ValueError(f"累計が枠を超えている({unit}): {cum} > {lim}")
        zero_ok = _zero_cum_month_ok(month, cum, lim, prog)
        if month is not None and cum is not None and month > cum and not zero_ok:
            raise ValueError(f"報告月の取得が累計を超えている({unit}): {month} > {cum}")
        if prog is not None and cum is not None and lim and not zero_ok:
            expected = cum / lim
            if abs(prog - expected) > _PROGRESS_TOL:
                raise ValueError(f"進捗率が累計÷枠と合わない({unit}): {prog} vs {expected}")


def parse_acquisitions_honbun(html: str, fixes: list[ValueFix] = ()) -> list[Resolution]:
    section = _acq_section(html)
    if section is None:
        raise ValueError("取得状況の章が無い")
    out: list[Resolution] = []
    kind: str | None = None
    for k, v in parse_html(section).items:
        if k == "X":
            got = _acq_kind(v)
            if got:
                kind = got
            continue
        if kind is None:
            raise ValueError("取得状況の表に株主総会/取締役会の見出しが無い")
        _check_acq_units(v)
        out += parse_acquisitions(Block(items=[("T", v)]), kind, fixes)
    if not out:
        if "該当事項はありません" in squash(section):
            return []
        raise ValueError("取得状況の決議が読めない")
    seen: set[tuple[str, date | None]] = set()
    for r in out:
        key = (r.kind, r.resolution_date)
        if key in seen:
            raise ValueError(f"同じ区分・同じ決議日の決議が重複: {r.kind} {r.resolution_date}")
        seen.add(key)
        _check_honbun_resolution(r)
    return out


def _doc_texts(inst: Instance, honbun: str | list[str] | None) -> str:
    parts = [v for v in inst.facts.values() if v]
    if honbun is None:
        pass
    elif isinstance(honbun, str):
        parts.append(honbun)
    else:
        parts.extend(h for h in honbun if h)
    return "\n".join(parts)


def _truthy(raw: str | None) -> bool:
    return squash(raw).lower() in _TRUE


def is_amendment_doc(inst: Instance, honbun: str | list[str] | None = None,
                     *, amendment: bool = False) -> bool:
    if amendment:
        return True
    if _truthy(inst.value("AmendmentFlagDEI")):
        return True
    title = inst.value("DocumentTitleCoverPage") or ""
    if "訂正報告書" in squash(title):
        return True
    return bool(_COVER_AMEND_RE.search(squash(_doc_texts(inst, honbun))))


def _amendment_items(text: str) -> str | None:
    m = _AMENDS_HEAD_RE.search(text) or re.search(r"訂正事項", text)
    if not m:
        return None
    rest = text[m.end():]
    table_at = re.search(r"<table\b", rest, re.I)
    before = rest[:table_at.start()] if table_at else rest[:2000]
    return squash(before + "\n" + rest[:800])


def _allow_missing_acq(inst: Instance, honbun: str | list[str] | None,
                       *, amendment: bool) -> bool:
    if not is_amendment_doc(inst, honbun, amendment=amendment):
        return False
    items = _amendment_items(_doc_texts(inst, honbun))
    if items is None:
        return False
    return "取得状況" not in items


def parse_buyback(inst: Instance, honbun: str | list[str] | None = None,
                  *, amendment: bool = False,
                  texts: str | list[str] | None = None,
                  fixes: list[ValueFix] = ()) -> ParsedBuyback:
    out = ParsedBuyback()
    period = jp_dates(inst.value("ReportingPeriodCoverPage"))
    if len(period) >= 2:
        out.period_start, out.period_end = period[0], period[1]
    out.issued_shares, out.treasury_shares = _holding(inst.block("HoldingOfTreasurySharesTextBlock"))
    out.amends = edinet_doc_id(inst.value("IdentificationOfDocumentSubjectToAmendmentDEI"))
    seen = False
    for local, kind in _ACQ_BLOCKS:
        block = inst.block(local)
        if block is None:
            continue
        seen = True
        out.resolutions += parse_acquisitions(block, kind, fixes)
    if not seen:
        html = _pick_acq_honbun(honbun)
        detect = texts if texts is not None else honbun
        if html is not None and _acq_section(html) is not None:
            out.resolutions += parse_acquisitions_honbun(html, fixes)
        elif _allow_missing_acq(inst, detect, amendment=amendment):
            out.acq_omitted = True
        elif html is None:
            raise ValueError(f"取得状況のテキストブロックが無い: {inst.name}")
        else:
            raise ValueError("取得状況の章が無い")
    return out


def _prev_resolution(db: Session, doc: EdinetDocument, rep: ParsedBuyback, r: Resolution):
    B, R = EdinetBuyback, EdinetBuybackResolution
    prev_month = (rep.period_start - timedelta(days=1)).strftime("%Y-%m")
    prev_id = db.scalar(
        select(B.doc_id)
        .where(B.edinet_code == doc.edinet_code, B.report_month == prev_month,
               B.parse_status == "parsed", B.withdrawn.is_(False), B.doc_id != doc.doc_id)
        .order_by(B.submit_datetime.desc(), B.doc_id.desc()).limit(1)
    )
    if prev_id is None:
        return None
    rows = db.scalars(select(R).where(
        R.doc_id == prev_id, R.kind == r.kind, R.resolution_date == r.resolution_date)).all()
    return rows[0] if len(rows) == 1 else None


def fill_ratio_cumulative(db: Session, doc: EdinetDocument, rep: ParsedBuyback) -> None:
    for r in rep.resolutions:
        if r._cum_ratio is None:
            continue
        if rep.period_start is None or r.resolution_date is None or not doc.edinet_code:
            raise ValueError("累計が割合で書かれていて、前月の行を引く鍵（報告期間・決議日・提出者）が無い")
        first = r.acquire_from is not None and r.acquire_from >= rep.period_start
        prev = None if first else _prev_resolution(db, doc, rep, r)
        if not first and prev is None:
            raise ValueError("累計が割合で書かれていて、前月の累計が無い")
        checks = []
        for unit, month_attr, cum_attr, lim_attr, prog_attr in (
            ("株", "month_shares", "cumulative_shares", "limit_shares", "progress_shares"),
            ("円", "month_amount", "cumulative_amount", "limit_amount", "progress_amount"),
        ):
            base = 0
            if prev is not None:
                base, prev_m = getattr(prev, cum_attr), getattr(prev, month_attr)
                if base is None or (prev_m is not None and prev_m > base):
                    raise ValueError(f"累計が割合で書かれていて、前月の累計が使えない({unit}): {base}")
            cum = base + getattr(r, month_attr)
            lim, prog = getattr(r, lim_attr), getattr(r, prog_attr)
            if cum > lim:
                raise ValueError(f"累計が枠を超えている({unit}): {cum} > {lim}")
            setattr(r, cum_attr, cum)
            checks.append("none" if prog is None else
                          "ok" if abs(prog - cum / lim) <= _PROGRESS_TOL else "mismatch")
        print(f"{_LOG} cum-derived doc_id={doc.doc_id} resolution={r.resolution_date} "
              f"shares={r.cumulative_shares} amount={r.cumulative_amount} "
              f"progress-check={checks[0]}/{checks[1]}", flush=True)


def report_row(doc: EdinetDocument, rep: ParsedBuyback, lookup: CodeLookup,
               fetched_at: datetime) -> dict:
    is_amendment = doc.doc_type_code == AMENDMENT
    amends = (rep.amends or edinet_doc_id(doc.parent_doc_id)) if is_amendment else None
    month = [r for r in rep.resolutions if r.month_shares is not None]
    month_amounts = [r.month_amount for r in month if r.month_amount is not None]
    return {
        "doc_id": doc.doc_id,
        "file_date": doc.file_date,
        "submit_datetime": doc.submit_datetime,
        "doc_type_code": doc.doc_type_code,
        "form_code": doc.form_code,
        "code": doc.code or lookup.code_for(doc.sec_code, doc.edinet_code),
        "edinet_code": doc.edinet_code,
        "filer_name": doc.filer_name,
        "report_month": rep.period_end.strftime("%Y-%m") if rep.period_end else None,
        "period_start": rep.period_start,
        "period_end": rep.period_end,
        "issued_shares": rep.issued_shares,
        "treasury_shares": rep.treasury_shares,
        "resolution_count": len(rep.resolutions),
        "month_shares": sum(r.month_shares for r in month) if month else None,
        "month_amount": sum(month_amounts) if month_amounts else None,
        "is_amendment": is_amendment,
        "amends_doc_id": amends,
        "original_doc_id": doc.doc_id,
        "parse_status": "meta" if rep.acq_omitted else "parsed",
        "parse_error": None,
        "fetched_at": fetched_at,
    }


def resolution_rows(doc_id: str, rep: ParsedBuyback) -> list[dict]:
    return [{
        "doc_id": doc_id,
        "resolution_no": i,
        "kind": r.kind,
        "body": r.body,
        "resolution_date": r.resolution_date,
        "acquire_from": r.acquire_from,
        "acquire_to": r.acquire_to,
        "limit_shares": r.limit_shares,
        "limit_amount": r.limit_amount,
        "month_shares": r.month_shares,
        "month_amount": r.month_amount,
        "cumulative_shares": r.cumulative_shares,
        "cumulative_amount": r.cumulative_amount,
        "progress_shares": r.progress_shares,
        "progress_amount": r.progress_amount,
        "label": r.label,
    } for i, r in enumerate(rep.resolutions, start=1)]


def keep_after(today: date | None = None) -> date:
    return years_ago(today or now_jst().date(), KEEP_YEARS)


def _candidates(db: Session):
    T = EdinetDocument
    return (select(T)
            .where(T.doc_type_code.in_(DOC_TYPES), T.xbrl_flag.is_(True),
                   T.withdrawal_status != "2", T.disclosure_status == "0",
                   T.doc_info_edit_status != "1"))


def pending_documents(
    db: Session,
    *,
    start: date | None = None,
    end: date | None = None,
    retry_failed: bool = False,
    reparse: bool = False,
    limit: int | None = None,
    today: date | None = None,
) -> list[EdinetDocument]:
    T = EdinetDocument
    floor = keep_after(today)
    if start and start > floor:
        floor = start
    q = _candidates(db).where(T.file_date >= floor).order_by(T.file_date.desc(), T.seq_number)
    if end:
        q = q.where(T.file_date <= end)
    status = dict(db.execute(select(EdinetBuyback.doc_id, EdinetBuyback.parse_status)).all())
    out, seen = [], set()
    for d in db.scalars(q):
        if d.doc_id in seen:
            continue
        seen.add(d.doc_id)
        st = status.get(d.doc_id)
        if st in ("parsed", "meta") and not reparse:
            continue
        if st == "failed" and not (retry_failed or reparse):
            continue
        out.append(d)
        if limit and len(out) >= limit:
            break
    return out


def store_report(db: Session, row: dict, resolutions: list[dict]) -> None:
    def write():
        upsert(db, EdinetBuyback, [row], commit=False)
        db.execute(delete(EdinetBuybackResolution).where(EdinetBuybackResolution.doc_id == row["doc_id"]))
        upsert(db, EdinetBuybackResolution, resolutions, commit=False)

    run_sqlite_write(db, write)


def store_failed(db: Session, doc: EdinetDocument, exc: Exception, fetched_at: datetime) -> None:
    row = {c.name: None for c in EdinetBuyback.__table__.columns}
    is_amendment = doc.doc_type_code == AMENDMENT
    row.update({
        "doc_id": doc.doc_id, "file_date": doc.file_date, "submit_datetime": doc.submit_datetime,
        "doc_type_code": doc.doc_type_code, "form_code": doc.form_code, "code": doc.code,
        "edinet_code": doc.edinet_code, "filer_name": doc.filer_name,
        "is_amendment": is_amendment,
        "amends_doc_id": edinet_doc_id(doc.parent_doc_id) if is_amendment else None,
        "original_doc_id": doc.doc_id, "is_latest": False, "withdrawn": False,
        "parse_status": "failed", "parse_error": f"{type(exc).__name__}: {exc}"[:2000],
        "fetched_at": fetched_at,
    })
    store_report(db, row, [])


def mark_outside_window(db: Session, *, today: date | None = None) -> int:
    cutoff = keep_after(today)
    have = set(db.scalars(select(EdinetBuyback.doc_id)))
    seen: set[str] = set()
    n = 0
    fetched_at = now_jst()
    for doc in db.scalars(_candidates(db).where(EdinetDocument.file_date < cutoff)):
        if doc.doc_id in seen or doc.doc_id in have:
            continue
        seen.add(doc.doc_id)
        store_failed(db, doc, OutsideEdinetWindow(f"file_date={doc.file_date} keep_years={KEEP_YEARS}"),
                     fetched_at)
        n += 1
    return n


def ingest_document(db: Session, client: EdinetClient, doc: EdinetDocument,
                    lookup: CodeLookup, *, today: date | None = None,
                    fixes: dict[str, list[ValueFix]] | None = None) -> str:
    from app.edinet_wrapper import DocumentFileType

    expired = doc.file_date < keep_after(today)
    if expired and not archived(db, doc.doc_id, DocumentFileType.MAIN):
        store_failed(db, doc, OutsideEdinetWindow(f"file_date={doc.file_date} keep_years={KEEP_YEARS}"),
                     now_jst())
        return "missing"
    try:
        got = download(db, client, doc, DocumentFileType.MAIN, expired=expired)
    except Exception as exc:
        reraise(exc)
        if is_not_found(exc):
            store_failed(db, doc, exc, now_jst())
            return "missing"
        return "error"
    fetched_at = now_jst()
    try:
        inst = read_instance(got.content, doc.doc_id)
        honbun = honbun_html(got.content, doc.doc_id)
        rep = parse_buyback(inst, honbun, amendment=doc.doc_type_code == AMENDMENT,
                            texts=public_html(got.content, doc.doc_id),
                            fixes=(load_value_fixes() if fixes is None else fixes).get(doc.doc_id, ()))
        fill_ratio_cumulative(db, doc, rep)
        row = report_row(doc, rep, lookup, fetched_at)
        res = resolution_rows(doc.doc_id, rep)
    except Exception as exc:
        log_parse_error(doc.doc_id, exc)
        store_failed(db, doc, exc, fetched_at)
        return "failed"
    store_report(db, row, res)
    status = row["parse_status"]
    print(f"{_LOG} {status} doc_id={doc.doc_id} type={doc.doc_type_code} code={row['code']} "
          f"month={row['report_month']} resolutions={len(res)} shares={row['month_shares']}", flush=True)
    return status


def refresh_versions(db: Session) -> int:
    R = EdinetBuyback
    reports = db.execute(select(
        R.doc_id, R.amends_doc_id, R.original_doc_id, R.is_latest, R.withdrawn,
        R.parse_status, R.submit_datetime,
    )).all()
    if not reports:
        return 0
    gone = {k for k, m in doc_metas(db, DOC_TYPES).items() if m.gone}
    amends = {r.doc_id: r.amends_doc_id for r in reports}
    root = {r.doc_id: chain_root(r.doc_id, amends) for r in reports}
    best: dict[str, tuple] = {}
    for r in reports:
        if r.parse_status != "parsed" or r.doc_id in gone:
            continue
        key = (r.submit_datetime or datetime.min, r.doc_id)
        g = root[r.doc_id]
        if g not in best or key > best[g]:
            best[g] = key
    latest = {k[1] for k in best.values()}

    def write():
        n = 0
        for r in reports:
            want = {"original_doc_id": root[r.doc_id], "withdrawn": r.doc_id in gone,
                    "is_latest": r.doc_id in latest}
            if (r.original_doc_id, r.withdrawn, r.is_latest) != tuple(want.values()):
                db.execute(update(R).where(R.doc_id == r.doc_id).values(**want))
                n += 1
        return n

    return run_sqlite_write(db, write)


def run(db: Session, client: EdinetClient, docs: list[EdinetDocument],
        *, today: date | None = None, fixes: dict[str, list[ValueFix]] | None = None) -> dict:
    out = {"parsed": 0, "meta": 0, "failed": 0, "missing": 0, "errors": 0}
    lookup = CodeLookup.load(db)
    table = load_value_fixes() if fixes is None else fixes
    ids: dict[str, list[str]] = {"missing": [], "failed": [], "error": []}
    for doc in sorted(docs, key=lambda d: d.file_date):
        st = ingest_document(db, client, doc, lookup, today=today, fixes=table)
        out[st if st in out else "errors"] += 1
        if st in ids:
            ids[st].append(doc.doc_id)
        elif st not in ("parsed", "meta"):
            ids["error"].append(doc.doc_id)
    for key, tag in (("missing", "missing"), ("failed", "parse-error"), ("error", "download-error")):
        if ids[key]:
            print(f"{_LOG} {tag} n={len(ids[key])} sample={sample_ids(ids[key])}", flush=True)
    out["refreshed"] = refresh_versions(db)
    return out


def exit_status(st: dict) -> int:
    return 0 if st["failed"] + st["errors"] == 0 else 1
