from __future__ import annotations

import io
import json
import sqlite3
import tempfile
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

from app.db import sqlite_readonly_engine
import jobs.monthly.tdnet_monthly_pdf_ingest as pdf_ingest
import jobs.monthly.tdnet_monthly_pdf_sidecar as sc

FY_MONTHS = ["9月", "10月", "11月", "12月", "1月", "2月", "上期計", "3月", "4月", "5月", "6月", "7月", "8月", "通期"]


def _fail(msg: str) -> None:
    raise SystemExit(msg)


def _row(label: str, cells: list[str], width: int = 8) -> str:
    return f"{label:<12}" + "".join(f"{c:>{width}}" for c in cells)


def _pdf_text(
    sales: list[str],
    stores: list[str],
    existing: list[str],
    *,
    extra_rows: list[str] | None = None,
    header: list[str] | None = None,
) -> str:
    cols = header or FY_MONTHS
    lines = [
        "2026年8月期 月次売上速報",
        "",
        "1. 全店                                        (前年同月比、%)",
        _row("", cols),
        _row("売上高", sales),
        _row("店舗数(店)", stores),
        *(extra_rows or []),
        "",
        "",
        "",
        "2. 既存店                                      (増減率、%)",
        _row("", cols),
        _row("売上高", existing),
        "",
        "(注) 既存店は開店から18ヶ月以上の店舗",
    ]
    return "\n".join(lines) + "\n"


def _cells(values: list[str], total: str = "") -> list[str]:
    months = values + [""] * (12 - len(values))
    return months[:6] + ["-" if total else ""] + months[6:] + [total]


PREV_SALES = ["105.5", "113.6", "117.8", "115.3", "119.8", "115.5", "112.3", "113.0", "120.0", "109.8"]
PREV_STORES = ["124", "127", "127", "129", "128", "128", "130", "133", "135", "135"]
PREV_EXIST = ["1.3", "3.8", "4.9", "2.1", "3.2", "2.1", "▲0.4", "2.7", "7.4", "▲3.3"]

PREV = _pdf_text(_cells(PREV_SALES, "114.4"), _cells(PREV_STORES, "-"), _cells(PREV_EXIST, "2.4"))
NEW = _pdf_text(
    _cells(PREV_SALES + ["115.1"], "114.4"),
    _cells(PREV_STORES + ["136"], "-"),
    _cells(PREV_EXIST + ["2.5"], "2.4"),
)
PREV_NAME = "20260706_428A_テスト_2026年8月期6月度売上速報.pdf"
NEW_NAME = "20260804_428A_テスト_2026年8月期7月度売上速報.pdf"
FY_YM = [(2025, 9), (2025, 10), (2025, 11), (2025, 12), (2026, 1), (2026, 2),
         (2026, 3), (2026, 4), (2026, 5), (2026, 6), (2026, 7)]


def _num(s: str) -> float:
    return -float(s[1:]) if s.startswith("▲") else float(s)


def _db_rows(n: int = 10) -> list[tuple[str, int, str, int, float]]:
    rows = []
    for (y, m), sales, stores, ex in zip(FY_YM[:n], PREV_SALES, PREV_STORES, PREV_EXIST):
        rows.append(("428A0", y, "全店 売上高(前年比)", m, float(sales)))
        rows.append(("428A0", y, "全店 店舗数", m, float(stores)))
        rows.append(("428A0", y, "既存 売上高(前年比)", m, round(_num(ex) + 100, 1)))
    return rows


def _seed_db(path: Path, rows: list[tuple[str, int, str, int, float]]) -> Path:
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE monthly_values (code TEXT, year INTEGER, element TEXT, month INTEGER, value REAL)")
        conn.execute(
            "CREATE TABLE monthly_elements (code TEXT, year INTEGER, element TEXT, sort_order INTEGER, unit TEXT)"
        )
        conn.executemany("INSERT INTO monthly_values VALUES (?, ?, ?, ?, ?)", rows)
        units = {"全店 売上高(前年比)": "yoy_index", "全店 店舗数": "number", "既存 売上高(前年比)": "yoy_index"}
        seen = sorted({(code, year, element) for code, year, element, _m, _v in rows})
        conn.executemany(
            "INSERT INTO monthly_elements VALUES (?, ?, ?, ?, ?)",
            [(code, year, element, i, units.get(element, "number")) for i, (code, year, element) in enumerate(seen)],
        )
        conn.commit()
    finally:
        conn.close()
    return path


def _db(rows: list[tuple[str, int, str, int, float]]) -> sc.DbIssuer:
    with tempfile.TemporaryDirectory() as tmp:
        path = _seed_db(Path(tmp) / "m.db", rows)
        engine = sqlite_readonly_engine(path)
        try:
            with engine.connect() as conn:
                return sc.load_db_issuer(conn, "428A0")
        finally:
            engine.dispose()


def _grids(text: str) -> list[sc.Grid]:
    return sc.parse_grids(sc.lines_from_layout(text))


def _capture(fn: Any) -> tuple[Any, str]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = fn()
    return rc, buf.getvalue()


def test_shared_mask_calendar_identity() -> None:
    from app.monthly.calendar import column_years
    from app.monthly import ingest
    from app.monthly.text_mask import mask as shared_mask

    if sc.mask is not shared_mask:
        _fail("sidecar.mask must be app.monthly.text_mask.mask")
    if sc.column_years is not column_years:
        _fail("sidecar.column_years must be app.monthly.calendar.column_years")
    if ingest.column_years is not column_years:
        _fail("ingest.column_years must be calendar.column_years")
    if shared_mask("2026年7月度 売上高 1,234") != "<D>度売上高<N>":
        _fail(f"shared mask {shared_mask('2026年7月度 売上高 1,234')!r}")
    if column_years([9, 10, 11, 12, 1], date(2026, 2, 5)) != [
        (2025, 9), (2025, 10), (2025, 11), (2025, 12), (2026, 1),
    ]:
        _fail(f"column_years {column_years([9, 10, 11, 12, 1], date(2026, 2, 5))}")
    labeled = (
        "            2025年9月  2025年10月  2025年11月\n"
        "売上高           101.0       102.0       103.0\n"
    )
    g = _grids(labeled)[0]
    cells = sc._series_cells(g, g.series[0], date(2026, 1, 5))
    if cells != {(2025, 9): 101.0, (2025, 10): 102.0, (2025, 11): 103.0}:
        _fail(f"header years {cells}")
    db = _db(_brand_db_rows())
    template = sc.learn(_grids(_brand_pdf(filled=6, extra=False)), date(2026, 9, 1), (2026, 8), db)
    if not template.known or not all(isinstance(k, sc.RowIdentity) for k in template.known):
        _fail("known must be RowIdentity")
    if any(k.ordinal != 0 for k in template.known):
        _fail("single-block fixture ordinal")
    extra = {
        sc.row_identity(g, s)
        for g in _grids(_brand_pdf(filled=7, extra=True))
        for s in g.series
        if g.ordinal == 1
    }
    if not extra:
        _fail("second block must have ordinal 1")
    if extra & template.known:
        _fail("new block identity must not be in known")


def test_workaround_comments_removed() -> None:
    src = (ROOT / "jobs" / "monthly" / "tdnet_monthly_pdf_sidecar.py").read_text(encoding="utf-8")
    gone = (
        "pdfplumber は VPS に無いので import しない",
        "jobs は app を import しない",
        "type: ignore",
        "序数を含めないと",
        "8 (0) の (0) は FC 店舗数",
        "数値の直前の - は空セル",
        "前回の PDF にあった (表の序数",
    )
    for fragment in gone:
        if fragment in src:
            _fail(f"workaround comment remains: {fragment}")


def test_tokens() -> None:
    cases = {"105.5": 105.5, "1,234": 1234.0, "▲3.3": -3.3, "△0.4": -0.4, "-": None, "275店": 275.0, "(6)": 6.0}
    for token, want in cases.items():
        ok, got = sc.parse_number(token)
        if not ok or got != want:
            _fail(f"parse_number {token!r} -> {ok} {got}")
    if sc.parse_number("売上高")[0]:
        _fail("label is not a number")
    months = {"9月": 9, "10月度": 10, "2025年7月": 7, "25年4月": 4, "2025/7": 7, "Sep.": 9, "June": 6, "上期計": None}
    for token, want in months.items():
        if sc._month_of(token) != want:
            _fail(f"_month_of {token!r} -> {sc._month_of(token)}")
    if sc._year_of("25年4月") != 2025 or sc._year_of("2026/7") != 2026 or sc._year_of("7月") is not None:
        _fail("_year_of")


def test_signed_tokens() -> None:
    cases = {"+6": 6.0, "+14.1%": 14.1, "±0": 0.0, "±0.0": 0.0}
    for token, want in cases.items():
        ok, got = sc.parse_number(token)
        if not ok or got != want:
            _fail(f"parse_number {token!r} -> {ok} {got}")
    if sc.parse_number("±1")[0]:
        _fail("±1 is not a number")
    text = (
        "             11月   12月    1月    2月    3月\n"
        "店舗数          5      6      6      6      7\n"
        "(増減)         +1     +1     ±0     ±0     +1\n"
    )
    g = _grids(text)[0]
    cells = sc._series_cells(g, g.series[1], date(2026, 4, 1))
    if cells != {(2025, 11): 1.0, (2025, 12): 1.0, (2026, 1): 0.0, (2026, 2): 0.0, (2026, 3): 1.0}:
        _fail(f"signed row {cells}")


def test_future_months_printed_as_zero() -> None:
    fy = [f"{m}月" for m in (4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3)]
    text = "\n".join([
        _row("", fy),
        _row("屋台屋博多劇場", ["47", "47", "47", "47", "47", "48", "48", "48"]),
        _row("合計", ["83", "84", "85", "85", "87", "88", "88", "88", "0", "0", "0", "0"]),
        _row("新規出店", ["1", "0", "0", "0", "1", "0", "0", "0"]),
    ]) + "\n"
    g = _grids(text)[0]
    total = sc._series_cells(g, g.series[1], date(2026, 12, 7))
    if total != {(2026, m): v for m, v in zip(range(4, 12), (83, 84, 85, 85, 87, 88, 88, 88))}:
        _fail(f"zeros after the last filled month must not shift the year: {total}")
    opened = sc._series_cells(g, g.series[2], date(2026, 12, 7))
    if opened.get((2026, 11)) != 0 or len(opened) != 8:
        _fail(f"a zero in a filled month stays: {opened}")


def test_year_label_rows() -> None:
    months = [f"{m}月" for m in range(1, 13)]
    text = "\n".join([
        _row("", months),
        _row("2025 年", ["4,451", "4,524", "4,631", "4,683", "4,776", "4,834",
                        "4,935", "5,025", "5,106", "5,200", "5,312", "5,450"]),
        _row("2026 年", ["5,583", "5,682", "5,831", "5,981", "6,182", "6,316",
                        "6,465", "6,602", "6,731", "6,846"]),
    ]) + "\n"
    g = _grids(text)[0]
    if [s.label for s in g.series] != ["2025年", "2026年"]:
        _fail(f"year rows {[s.label for s in g.series]}")
    cells = sc._series_cells(g, g.series[1], date(2026, 11, 20))
    if cells.get((2026, 10)) != 6846 or cells.get((2026, 1)) != 5583 or len(cells) != 10:
        _fail(f"year row cells {cells}")


def test_row_grid_columns() -> None:
    grids = _grids(PREV)
    if len(grids) != 2:
        _fail(f"expected 2 grids, got {len(grids)}")
    g = grids[0]
    sales = next(s for s in g.series if s.key == ("売上高", 0))
    cells = sc._series_cells(g, sales, date(2026, 7, 6))
    if cells.get((2026, 6)) != 109.8 or cells.get((2025, 9)) != 105.5 or len(cells) != 10:
        _fail(f"sales cells {cells}")
    stores = next(s for s in g.series if s.key == ("店舗数(店)", 0))
    if sc._series_cells(g, stores, date(2026, 7, 6)).get((2026, 3)) != 130:
        _fail("store count after the blank 上期計 column must land on 3月")


def test_lines_from_tsv_merges_split_month() -> None:
    head = "level\tpage_num\tpar_num\tblock_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
    words = [
        (10, 100, "9月"), (60, 100, "10"), (72, 100, "月"), (110, 100, "11月"),
        (10, 115, "売上高"), (40, 115.5, "101.0"), (80, 115.2, "99.5"), (115, 114.8, "▲1.0"),
    ]
    tsv = "\n".join(
        [head] + [f"5\t1\t0\t0\t0\t0\t{x}\t{y}\t{len(t) * 6}\t10\t100\t{t}" for x, y, t in words]
    )
    lines = sc.lines_from_tsv(tsv)
    if [t.text for t in lines[0].toks] != ["9月", "10月", "11月"]:
        _fail(f"header tokens {[t.text for t in lines[0].toks]}")
    if [t.text for t in lines[1].toks] != ["売上高", "101.0", "99.5", "▲1.0"]:
        _fail(f"row tokens {[t.text for t in lines[1].toks]}")


def test_lines_from_tsv_merges_split_sign() -> None:
    head = "level\tpage_num\tpar_num\tblock_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
    words = [
        (89, "全店(%)", 68), (331, "5.0", 24), (385, "▲", 12), (397, "7.1", 16),
        (450, "▲1.8", 31), (505, "-", 5), (560, "2.2", 19), (606, "+", 9), (618, "2.7", 19),
    ]
    tsv = "\n".join([head] + [f"5\t1\t0\t0\t0\t0\t{x}\t368.6\t{w}\t18\t100\t{t}" for x, t, w in words])
    toks = [t.text for t in sc.lines_from_tsv(tsv)[0].toks]
    if toks != ["全店(%)", "5.0", "▲7.1", "▲1.8", "-", "2.2", "+2.7"]:
        _fail(f"split sign tokens {toks}")


def test_lines_from_tsv_joins_spaced_parens() -> None:
    head = "level\tpage_num\tpar_num\tblock_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
    rows = {
        100: [
            (46.1, 76.6, "旅客数（前年比）"),
            (147.2, 42.9, "816,378"), (192.7, 5.5, "（"), (201.7, 24.2, "+5.0"), (232.3, 5.5, "）"),
            (400.6, 5.5, "0"), (408.8, 5.5, "（"), (426.1, 7.7, "+."), (446.9, 5.5, "）"),
            (520.0, 37.0, "#DIV/0!"), (560.0, 5.5, "（"), (572.0, 20.0, "####"), (598.0, 5.5, "）"),
            (660.4, 29.6, "36,722"), (692.7, 5.5, "（"), (711.1, 5.5, "-"), (732.3, 5.5, "）"),
        ],
        130: [(46.1, 30.0, "売上高"), (78.0, 5.5, "（"), (86.0, 30.0, "前年比"), (118.0, 5.5, "）")],
    }
    tsv = "\n".join(
        [head] + [f"5\t1\t0\t0\t0\t0\t{x}\t{y}\t{w}\t10.94\t100\t{t}" for y, words in rows.items() for x, w, t in words]
    )
    lines = sc.lines_from_tsv(tsv)
    toks = [t.text for t in lines[0].toks]
    if toks != ["旅客数(前年比)", "816,378(+5.0)", "0(+.)", "#DIV/0!(####)", "36,722(-)"]:
        _fail(f"a value and its ( ratio ) printed as separate words are one cell: {toks}")
    got = [(sc.parse_number(t), sc.paren_number(t)) for t in toks[1:]]
    want = [((True, 816378.0), 5.0), ((True, 0.0), None), ((True, None), None), ((True, 36722.0), None)]
    if got != want:
        _fail(f"spreadsheet errors and broken numbers in a cell are empty: {got}")
    if [t.text for t in lines[1].toks] != ["売上高", "(", "前年比", ")"]:
        _fail(f"a label in parens is not a cell: {[t.text for t in lines[1].toks]}")


def test_tied_rows_resolved_by_the_same_row_in_another_table() -> None:
    def half(months: list[str], kilo: list[str], seat: list[str]) -> list[str]:
        return [_row("", months, width=12), _row("旅キロ", kilo, width=12), _row("座キロ", seat, width=12), ""]

    def pdf(jul: tuple[str, str], aug: tuple[str, str] | None) -> str:
        second = ([jul[0], aug[0]] if aug else [jul[0]]), ([jul[1], aug[1]] if aug else [jul[1]])
        return "\n".join(
            half(["4月", "5月", "6月"], ["100(+1.0)", "100(+2.0)", "100(+3.0)"], ["100(+4.0)", "100(+5.0)", "100(+6.0)"])
            + half(["7月", "8月", "9月"], *second)
        ) + "\n"

    db = sc.DbIssuer(
        values={
            "旅客キロ(前年比)": {(2026, 4): 101.0, (2026, 5): 102.0, (2026, 6): 103.0, (2026, 7): 102.5},
            "座席キロ(前年比)": {(2026, 4): 104.0, (2026, 5): 105.0, (2026, 6): 106.0, (2026, 7): 102.5},
        },
        units={"旅客キロ(前年比)": "yoy_index", "座席キロ(前年比)": "yoy_index"},
    )
    template = sc.learn(_grids(pdf(("100(+2.5)", "100(+2.5)"), None)), date(2026, 8, 5), (2026, 7), db)
    rules = {r.element: (r.grid, r.key, r.alts) for r in template.rules}
    if rules != {"旅客キロ(前年比)": (1, ("旅キロ()", 0), ()), "座席キロ(前年比)": (1, ("座キロ()", 0), ())}:
        _fail(f"the row whose earlier months match the DB wins the tie: {rules}")
    extracted = sc.apply(template, _grids(pdf(("100(+2.5)", "100(+2.5)"), ("100(+3.0)", "100(+4.0)"))), date(2026, 9, 5), (2026, 8))
    aug = {x.rule.element: x.cells[(2026, 8)] + x.rule.shift for x in extracted}
    if aug != {"旅客キロ(前年比)": 103.0, "座席キロ(前年比)": 104.0}:
        _fail(f"tied rows that diverge later are read from the learned row: {aug}")


def test_transposed_grid() -> None:
    text = (
        "              月次売上高   前年同月比\n"
        "   3月度         2,559        95.9%\n"
        "   4月度         2,170        98.3%\n"
        "   5月度         2,498       103.1%\n"
        "   6月度         2,415       119.6%\n"
        "   7月度\n"
    )
    grids = _grids(text)
    if len(grids) != 1 or len(grids[0].series) != 2:
        _fail(f"transposed grids {[(g.skeleton, len(g.series)) for g in grids]}")
    g = grids[0]
    cells = sc._series_cells(g, g.series[1], date(2026, 7, 13))
    if cells != {(2026, 3): 95.9, (2026, 4): 98.3, (2026, 5): 103.1, (2026, 6): 119.6}:
        _fail(f"transposed cells {cells}")


def test_paren_number_is_a_second_series() -> None:
    text = "\n".join([
        _row("", ["4月", "5月", "6月", "上半期平均"], width=10),
        _row("稼働店舗数", ["319(166)", "320（167）", "321(168)", "－"], width=10),
        _row("店舗数(前年店舗数)", ["64(67)", "63(67)", "▲2(▲1)"], width=10),
    ]) + "\n"
    g = _grids(text)[0]
    got = {s.label: sc._series_cells(g, s, date(2026, 7, 3)) for s in g.series}
    want = {
        "稼働店舗数": {(2026, 4): 319, (2026, 5): 320, (2026, 6): 321},
        "稼働店舗数()": {(2026, 4): 166, (2026, 5): 167, (2026, 6): 168},
        "店舗数(前年店舗数)": {(2026, 4): 64, (2026, 5): 63, (2026, 6): -2},
        "店舗数(前年店舗数)()": {(2026, 4): 67, (2026, 5): 67, (2026, 6): -1},
    }
    if got != want:
        _fail(f"a number with a number in parens is read as the main number and a () series: {got}")
    rows = [("428A0", 2026, el, m, v) for el, s in (("店舗数", "稼働店舗数"), ("FC 店舗数", "稼働店舗数()"))
            for (_y, m), v in want[s].items()]
    rules = {r.element: r.key for r in sc.learn([g], date(2026, 7, 3), (2026, 6), _db(rows)).rules}
    if rules != {"店舗数": ("稼働店舗数", 0), "FC 店舗数": ("稼働店舗数()", 0)}:
        _fail(f"the DB element may hold either number: {rules}")


def test_paren_number_in_transposed_grid() -> None:
    text = (
        "        3月   111.3   3   0   237(4)\n"
        "        4月   116.9   3   0   240(4)\n"
        "        5月   123.7   5(1)   0   255(5)\n"
    )
    g = _grids(text)[0]
    got = {s.label: sc._series_cells(g, s, date(2026, 6, 7)) for s in g.series}
    if got.get("col1") != {(2026, 3): 3, (2026, 4): 3, (2026, 5): 5} or got.get("col1()") != {(2026, 5): 1}:
        _fail(f"store openings with FC openings in parens: {got}")
    if got.get("col3") != {(2026, 3): 237, (2026, 4): 240, (2026, 5): 255} or len(got) != 6:
        _fail(f"store count with FC stores in parens: {got}")


def test_learn_apply_payload() -> None:
    db = _db(_db_rows())
    template = sc.learn(_grids(PREV), date(2026, 7, 6), (2026, 6), db, source=PREV_NAME)
    units = {r.element: (r.unit, r.shift) for r in template.rules}
    want = {
        "全店 売上高(前年比)": ("yoy_index", 0.0),
        "全店 店舗数": ("number", 0.0),
        "既存 売上高(前年比)": ("yoy_pct", 100.0),
    }
    if units != want:
        _fail(f"learned units {units}")
    new_as_of = date(2026, 8, 4)
    extracted = sc.apply(template, _grids(NEW), new_as_of, (2026, 7))
    sc.verify(extracted, db, (2026, 7))
    payload = sc.build_payload("428A", new_as_of, extracted, source=NEW_NAME, learned_from=PREV_NAME)
    if payload["months"] != [9, 10, 11, 12, 1, 2, 3, 4, 5, 6, 7]:
        _fail(f"months {payload['months']}")
    if payload["columns"][0] != "2025-09" or payload["columns"][-1] != "2026-07":
        _fail(f"columns {payload['columns']}")
    rows = {r["element"]: r for r in payload["rows"]}
    if rows["全店 売上高(前年比)"]["values"]["7"] != 115.1:
        _fail(f"sales 7 {rows['全店 売上高(前年比)']}")
    if rows["全店 店舗数"]["values"]["7"] != 136 or not isinstance(rows["全店 店舗数"]["values"]["7"], int):
        _fail("store count stays an int")
    ex = rows["既存 売上高(前年比)"]
    if ex["unit"] != "yoy_pct" or ex["values"]["3"] != -0.4 or ex["values"]["7"] != 2.5:
        _fail(f"existing yoy_pct {ex}")
    if "year" in json.dumps(payload):
        _fail("payload must not send year")


def test_format_change_is_manual() -> None:
    db = _db(_db_rows())
    template = sc.learn(_grids(PREV), date(2026, 7, 6), (2026, 6), db)
    header = FY_MONTHS[:-1] + ["累計"]
    changed = _pdf_text(
        _cells(PREV_SALES + ["115.1"], "114.4"),
        _cells(PREV_STORES + ["136"], "-"),
        _cells(PREV_EXIST + ["2.5"], "2.4"),
        header=header,
    )
    try:
        sc.apply(template, _grids(changed), date(2026, 8, 4), (2026, 7))
    except sc.FormatChanged as e:
        if "見出し" not in str(e):
            _fail(f"format change reason {e}")
    else:
        _fail("changed header must raise FormatChanged")


def test_new_row_is_manual() -> None:
    db = _db(_db_rows())
    template = sc.learn(_grids(PREV), date(2026, 7, 6), (2026, 6), db)
    with_new = _pdf_text(
        _cells(PREV_SALES + ["115.1"], "114.4"),
        _cells(PREV_STORES + ["136"], "-"),
        _cells(PREV_EXIST + ["2.5"], "2.4"),
        extra_rows=[_row("新業態", _cells([""] * 10 + ["25"]))],
    )
    try:
        sc.apply(template, _grids(with_new), date(2026, 8, 4), (2026, 7))
    except sc.FormatChanged as e:
        if "新業態" not in str(e):
            _fail(f"new row reason {e}")
    else:
        _fail("a new row with this month's value must raise FormatChanged")


UC_MONTHS = ["3月", "4月", "5月", "6月", "7月", "8月", "9月"]


def _brand_block(title: str, sales: list[str], guests: list[str], prices: list[str], stores: list[str]) -> str:
    return "\n".join([
        title,
        _row("", UC_MONTHS),
        _row("売上高", sales),
        _row("客数", guests),
        _row("客単価", prices),
        _row("対象店舗数", stores),
        "",
    ])


def _brand_filled(n_filled: int, make) -> list[str]:
    return [make(i) if i < n_filled else "-" for i in range(len(UC_MONTHS))]


def _brand_pdf(*, filled: int, extra: bool) -> str:
    first = _brand_block(
        "（3）the 3rd Burger業態",
        _brand_filled(filled, lambda i: f"{100.0 + i:.1f}"),
        _brand_filled(filled, lambda i: "100.0"),
        _brand_filled(filled, lambda i: f"{100.0 + i * 0.1:.1f}"),
        _brand_filled(filled, lambda i: "10"),
    )
    if not extra:
        return first
    blank = ["-"] * (len(UC_MONTHS) - 1)
    return first + _brand_block(
        "（5）もつ焼てけ八業態",
        blank + ["104.9"],
        blank + ["104.6"],
        blank + ["100.3"],
        blank + ["1"],
    )


def _brand_db_rows(last_month: int = 8) -> list[tuple[str, int, str, int, float]]:
    rows = []
    for i, m in enumerate(range(3, last_month + 1)):
        rows.append(("428A0", 2026, "既存 売上高(前年比)", m, 100.0 + i))
        rows.append(("428A0", 2026, "既存 客数(前年比)", m, 100.0))
        rows.append(("428A0", 2026, "既存 客単価(前年比)", m, round(100.0 + i * 0.1, 1)))
        rows.append(("428A0", 2026, "既存 店舗数", m, 10.0))
    return rows


def test_same_skeleton_new_block_is_manual() -> None:
    prev = _brand_pdf(filled=6, extra=False)
    new = _brand_pdf(filled=7, extra=True)
    db = _db(_brand_db_rows())
    template = sc.learn(_grids(prev), date(2026, 9, 1), (2026, 8), db)
    prev_grids, new_grids = _grids(prev), _grids(new)
    if len(prev_grids) != 1 or len(new_grids) != 2:
        _fail(f"fixture grids prev={len(prev_grids)} new={len(new_grids)}")
    if prev_grids[0].skeleton != new_grids[1].skeleton:
        _fail("fixture blocks must share a skeleton")
    got_fp = sc.fingerprint(new_grids, sc._used(template.rules))
    if got_fp != template.fingerprint:
        _fail(f"fingerprint must stay the same so only known-keys catch the block: {got_fp}")
    extracted = sc.apply(template, _grids(_brand_pdf(filled=7, extra=False)), date(2026, 10, 1), (2026, 9))
    sc.verify(extracted, db, (2026, 9))
    try:
        sc.apply(template, new_grids, date(2026, 10, 1), (2026, 9))
    except sc.FormatChanged as e:
        msg = str(e)
        if "新しい行" not in msg or "表2" not in msg or "売上高" not in msg:
            _fail(f"same-skeleton new block reason {e}")
    else:
        _fail("a new block with the same headings must raise FormatChanged")


def test_blank_same_skeleton_block_stays_ready() -> None:
    n = len(UC_MONTHS)
    blank = _brand_pdf(filled=7, extra=False) + _brand_block(
        "（5）もつ焼てけ八業態",
        ["-"] * n,
        ["-"] * n,
        ["-"] * n,
        ["-"] * n,
    )
    db = _db(_brand_db_rows())
    template = sc.learn(_grids(_brand_pdf(filled=6, extra=False)), date(2026, 9, 1), (2026, 8), db)
    if len(_grids(blank)) != 1:
        _fail(f"all-blank extra block must not parse as a grid: {len(_grids(blank))}")
    extracted = sc.apply(template, _grids(blank), date(2026, 10, 1), (2026, 9))
    sc.verify(extracted, db, (2026, 9))


def test_verify_rejects_mismatch_and_jump() -> None:
    db = _db(_db_rows())
    template = sc.learn(_grids(PREV), date(2026, 7, 6), (2026, 6), db)
    shifted = [str(float(v) + 5) for v in PREV_SALES] + ["115.1"]
    bad = _pdf_text(_cells(shifted, "114.4"), _cells(PREV_STORES + ["136"], "-"), _cells(PREV_EXIST + ["2.5"], "2.4"))
    extracted = sc.apply(template, _grids(bad), date(2026, 8, 4), (2026, 7))
    try:
        sc.verify(extracted, db, (2026, 7))
    except sc.FormatChanged as e:
        if "食い違う" not in str(e):
            _fail(f"mismatch reason {e}")
    else:
        _fail("rows that disagree with DB must not be written")
    jump = _pdf_text(
        _cells(PREV_SALES + ["115.1"], "114.4"),
        _cells(PREV_STORES + ["1,360"], "-"),
        _cells(PREV_EXIST + ["2.5"], "2.4"),
    )
    extracted = sc.apply(template, _grids(jump), date(2026, 8, 4), (2026, 7))
    try:
        sc.verify(extracted, db, (2026, 7))
    except sc.FormatChanged as e:
        if "桁違い" not in str(e):
            _fail(f"jump reason {e}")
    else:
        _fail("a 10x store count must not be written")


def test_learn_needs_every_element() -> None:
    rows = _db_rows() + [("428A0", 2026, "客数(前年比)", 6, 97.0)]
    try:
        sc.learn(_grids(PREV), date(2026, 7, 6), (2026, 6), _db(rows))
    except sc.NoTemplate as e:
        if "客数(前年比)" not in str(e):
            _fail(f"missing element reason {e}")
    else:
        _fail("an element the PDF cannot reproduce must stop the template")


def test_duplicate_months_use_column_keys() -> None:
    rule = sc.RowRule("売上高", "number", 0, ("売上高", 0), 0.0)
    cells = {(2025, 7): 10.0, (2026, 6): 11.0, (2026, 7): 12.0}
    payload = sc.build_payload("9267", date(2026, 8, 5), [sc.Extracted(rule, cells)], source="a", learned_from="b")
    if payload["months"] != [7, 6, 7] or payload["columns"] != ["2025-07", "2026-06", "2026-07"]:
        _fail(f"duplicate month columns {payload['months']} {payload['columns']}")
    if payload["rows"][0]["values"] != {"0": 10, "1": 11, "2": 12}:
        _fail(f"column keys {payload['rows'][0]['values']}")


def test_ambiguous_rows_must_agree() -> None:
    text = "\n".join([_row("", FY_MONTHS), _row("全店", _cells(["101.0", "102.0"])), _row("既存店", _cells(["101.0", "102.0"]))])
    rows = [("428A0", 2025, "全店 売上高(前年比)", 9, 101.0), ("428A0", 2025, "全店 売上高(前年比)", 10, 102.0)]
    template = sc.learn(sc.parse_grids(sc.lines_from_layout(text)), date(2025, 11, 5), (2025, 10), _db(rows))
    if not template.rules[0].alts:
        _fail("identical rows must be kept as alternatives")
    diverged = "\n".join([
        _row("", FY_MONTHS),
        _row("全店", _cells(["101.0", "102.0", "103.0"])),
        _row("既存店", _cells(["101.0", "102.0", "99.0"])),
    ])
    try:
        sc.apply(template, sc.parse_grids(sc.lines_from_layout(diverged)), date(2025, 12, 5), (2025, 11))
    except sc.FormatChanged:
        pass
    else:
        _fail("alternatives that diverge must not be written")


def _dest(tmp: Path, files: dict[str, str]) -> Path:
    dest = tmp / "monthly"
    (dest / "428A").mkdir(parents=True)
    for name, text in files.items():
        (dest / "428A" / name).write_text(text, encoding="utf-8")
    return dest


def _read_layout(path: Path) -> list[sc.Line]:
    return sc.lines_from_layout(path.read_text(encoding="utf-8"))


def _mini_table(rows: list[tuple[str, list[str]]]) -> str:
    lines = ["月次", "", _row("", ["8月", "9月", "10月"])]
    for label, vals in rows:
        lines.append(_row(label, vals))
    return "\n".join(lines) + "\n"


def _issuer_dir(tmp: Path, code: str, files: dict[str, str]) -> Path:
    dest = tmp / "monthly"
    folder = dest / code
    folder.mkdir(parents=True)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    return dest


def test_same_month_other_rows_are_manual_not_auto() -> None:
    revenue_sep = _mini_table([("営業収益", ["100", "110", "-"])])
    accounts = _mini_table([("営業日数", ["20", "21", "22"])])
    revenue_oct = _mini_table([("営業収益", ["100", "110", "120"])])
    files = {
        "20261006_7177_9月度営業収益.pdf": revenue_sep,
        "20261105_7177_10月度開示.pdf": accounts,
        "20261116_7177_10月度営業収益.pdf": revenue_oct,
    }
    base = [
        ("71770", 2026, "営業収益", 8, 100.0),
        ("71770", 2026, "営業収益", 9, 110.0),
        ("71770", 2026, "営業日数", 8, 20.0),
        ("71770", 2026, "営業日数", 9, 21.0),
        ("71770", 2026, "営業日数", 10, 22.0),
    ]
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        dest = _issuer_dir(tmp, "7177", files)
        missing = _seed_db(tmp / "missing.db", base)
        rc, out = _capture(lambda: sc.run(dest, missing, only=["7177"], read_lines=_read_layout))
        if rc != 0 or "manual 7177" not in out or "手動投入が必要" not in out or "営業収益" not in out:
            _fail(f"unfilled revenue row must be manual: {out}")
        if "current 7177" in out or list(dest.glob(f"**/*{sc.SIDECAR_SUFFIX}")):
            _fail(f"must not auto-write a sidecar: {out}")
        stored = _seed_db(tmp / "stored.db", base + [("71770", 2026, "営業収益", 10, 120.0)])
        rc, out = _capture(lambda: sc.run(dest, stored, only=["7177"], read_lines=_read_layout))
        if rc != 0 or "current 7177" not in out or "manual 7177" in out:
            _fail(f"filled revenue row must stay current: {out}")
        if list(dest.glob(f"**/*{sc.SIDECAR_SUFFIX}")):
            _fail("current must not write a sidecar")
        only_oct = {
            "20261105_7177_10月度開示.pdf": accounts,
            "20261116_7177_10月度営業収益.pdf": revenue_oct,
        }
        bare = _issuer_dir(tmp / "bare", "7177", only_oct)
        rc, out = _capture(lambda: sc.run(bare, missing, only=["7177"], read_lines=_read_layout))
        if rc != 0 or "manual 7177" not in out or "手動投入が必要" not in out:
            _fail(f"without an older teacher the new row must still be manual: {out}")
        if list(bare.glob(f"**/*{sc.SIDECAR_SUFFIX}")):
            _fail("fallback must not write a sidecar")


def _cvs_pdf(month: int, sales: list[str]) -> str:
    fy = [f"{m}月" for m in (3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2)] + ["累計"]
    cells = sales + ["‐"] * (12 - len(sales)) + [f"{sum(int(v) for v in sales):,}"]
    return "\n".join([
        "2027年2月期月次業績(速報)に関するお知らせ",
        f"当社は、2026年{month}月度の月次業績につきまして、次のとおりご報告いたします。",
        "",
        _row("", fy),
        _row("今期", cells),
    ]) + "\n"


def test_report_month_from_title_then_body() -> None:
    def no_body(_path: Path) -> list[sc.Line]:
        raise AssertionError("a month in the file name must not need the body")

    askul = Path("20261028_2678_アスクル_2027年5月期10月度月次業績のお知らせ.pdf")
    if sc.report_month_of(askul, date(2026, 10, 28), no_body) != (2026, 10):
        _fail("month-end release names its own month in the title")
    def festaria(path: Path) -> list[sc.Line]:
        if "8月" in path.name:
            return sc.lines_from_layout("■月次動向(8月度)\n")
        return sc.lines_from_layout("■月次動向(9月度)\n※一時休業しております(2026年7月度月次速報にてお知らせ)\n")

    names = [
        "20260914_2736_フェスタリアHD_国内事業月次売上速報(8月速報).pdf",
        "20261013_2736_フェスタリアHD_国内事業月次売上速報(9月速報).pdf",
    ]
    pdfs = [(date(2026, 9, 14), Path(names[0])), (date(2026, 10, 13), Path(names[1]))]
    months = [d.month for d in sc.report_docs(pdfs, festaria)]
    if months != [(2026, 8), (2026, 9)]:
        _fail(f"a body month older than an earlier release is a reference, not the report month: {months}")
    sales = ["677", "684", "700", "611", "656", "696", "636", "711"]
    files = {
        "20261030_2687_CVSベイ_2027年2月期月次業績(速報)に関するお知らせ.pdf": _cvs_pdf(9, sales[:7]),
        "20261201_2687_CVSベイ_2027年2月期月次業績(速報)に関するお知らせ.pdf": _cvs_pdf(10, sales),
    }
    rows = [("26870", 2026, "連結売上高", m, float(v)) for m, v in zip(range(3, 10), sales)]
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        dest = _issuer_dir(tmp, "2687", files)
        rc, out = _capture(lambda: sc.run(dest, _seed_db(tmp / "m.db", rows), read_lines=_read_layout))
        written = list(dest.glob(f"**/*{sc.SIDECAR_SUFFIX}"))
        if rc != 0 or len(written) != 1:
            _fail(f"body month must anchor a two-month lag release: {out}")
        payload = json.loads(written[0].read_text(encoding="utf-8"))
        if payload["columns"][-1] != "2026-10" or payload["rows"][0]["values"]["10"] != 711:
            _fail(f"October from the 2026-12-01 release: {payload}")


def _store_pdf(month: int, this_year: str) -> str:
    return "\n".join([
        f"2027年2月期 {month}月度 月次売上高前年比速報のお知らせ",
        "",
        "2.店舗数、新店、閉店の状況",
        "             期首     当月           累計         月度末",
        "           店舗数   新店   閉店   新店   閉店   店舗数",
        f"当年    {this_year}",
        "前年          175      1      0      6      4      177",
    ]) + "\n"


STORE_PDFS = {
    "20260907_9876_コックス_2027年2月期 8月度 月次売上高前年比速報のお知らせ.pdf":
        _store_pdf(8, "      174      1      1      5      2      177"),
    "20261005_9876_コックス_2027年2月期 9月度 月次売上高前年比速報のお知らせ.pdf":
        _store_pdf(9, "      174      0      2      5      4      175"),
    "20261105_9876_コックス_2027年2月期 10月度 月次売上高前年比速報のお知らせ.pdf":
        _store_pdf(10, "      174      ０      １      ５      ５      174"),
    "20261207_9876_コックス_2027年2月期 11月度 月次売上高前年比速報のお知らせ.pdf":
        _store_pdf(11, "      174      1      0      6      5      175"),
}


def _store_rows(closed: tuple[float, float, float] = (1.0, 2.0, 1.0)) -> list[tuple[str, int, str, int, float]]:
    rows = []
    for m, stores, opened, shut in zip((8, 9, 10), (177.0, 175.0, 174.0), (1.0, 0.0, 0.0), closed):
        rows += [("98760", 2026, "店舗数", m, stores), ("98760", 2026, "出店", m, opened), ("98760", 2026, "退店", m, shut)]
    return rows


def _run_one(code: str, files: dict[str, str], rows: list[tuple[str, int, str, int, float]]) -> tuple[str, Any]:
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        dest = _issuer_dir(tmp, code, files)
        _rc, out = _capture(lambda: sc.run(dest, _seed_db(tmp / "m.db", rows), read_lines=_read_layout))
        written = list(dest.glob(f"**/*{sc.SIDECAR_SUFFIX}"))
        return out, json.loads(written[0].read_text(encoding="utf-8")) if written else None


def test_single_month_table_cells() -> None:
    out, payload = _run_one("9876", STORE_PDFS, _store_rows())
    if payload is None:
        _fail(f"a table without month columns must be learned from earlier releases: {out}")
    got = {row["element"]: row["values"] for row in payload["rows"]}
    if got != {"出店": {"11": 1}, "店舗数": {"11": 175}, "退店": {"11": 0}} or payload["columns"] != ["2026-11"]:
        _fail(f"November store counts from 当年 / 当月 and 月度末: {payload}")


def test_single_month_cells_stop_on_new_column() -> None:
    files = dict(STORE_PDFS)
    nov = next(name for name in files if "11月度" in name)
    files[nov] = files[nov].replace("   月度末", "   月度末   改装").replace("   店舗数\n", "   店舗数   店舗\n").replace(
        "      175\n", "      175      2\n", 1,
    )
    out, payload = _run_one("9876", files, _store_rows())
    if payload is not None or "manual 9876" not in out:
        _fail(f"a new column in the store table must go to manual: {out}")


def test_dated_rows_are_not_single_month_cells() -> None:
    text = "  2026年8月   114.5%\n  2026年9月    98.7%\n  前年同月比(単月)   98.7%\n"
    rows = {k.row[0] for k in sc.parse_cells(sc.lines_from_layout(text))}
    if rows != {"前年同月比(単月)"}:
        _fail(f"a row named by a month moves every month and cannot be a fixed cell: {rows}")


def test_single_month_cells_need_changing_evidence() -> None:
    out, payload = _run_one("9876", STORE_PDFS, _store_rows(closed=(0.0, 0.0, 0.0)))
    if payload is not None or "再現できない行: 退店" not in out:
        _fail(f"a value that never changed cannot tell which cell holds it: {out}")


def test_single_month_cells_skip_text_after_value() -> None:
    def ginza(month: int, ginza: str, honten: str) -> str:
        return "\n".join([
            f"株式会社松屋 2026年{month}月売上速報",
            "",
            "  店名   前年比(%)",
            f"  銀座店    {ginza}",
            "  ※「銀座店」のみの売上高対前年増減率(%)を表記しております。",
            f"  銀座本店  {honten}   {month}月は婦人服が前年比約16%減となりました。",
        ]) + "\n"

    files = {
        "20260901_8237_松屋_2026年8月売上速報.pdf": ginza(8, "-11.3", "-11.0"),
        "20261001_8237_松屋_2026年9月売上速報.pdf": ginza(9, "0.2", "-1.9"),
        "20261102_8237_松屋_2026年10月売上速報.pdf": ginza(10, "5.5", "9.4"),
        "20261201_8237_松屋_2026年11月売上速報.pdf": ginza(11, "-14.0", "-11.2"),
    }
    rows = []
    for m, a, b in ((8, 88.7, 89.0), (9, 100.2, 98.1), (10, 105.5, 109.4)):
        rows += [("82370", 2026, "銀座店 売上高(前年比)", m, a), ("82370", 2026, "銀座本店 売上高(前年比)", m, b)]
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        dest = _issuer_dir(tmp, "8237", files)
        db_path = _seed_db(tmp / "m.db", rows)
        with sqlite3.connect(db_path) as conn:
            conn.execute("UPDATE monthly_elements SET unit = 'yoy_index'")
        _rc, out = _capture(lambda: sc.run(dest, db_path, read_lines=_read_layout))
        written = list(dest.glob(f"**/*{sc.SIDECAR_SUFFIX}"))
        if len(written) != 1:
            _fail(f"single store percentages must be learned: {out}")
        rows_out = json.loads(written[0].read_text(encoding="utf-8"))["rows"]
    got = {row["element"]: (row["unit"], row["values"]) for row in rows_out}
    want = {
        "銀座店 売上高(前年比)": ("yoy_pct", {"11": -14}),
        "銀座本店 売上高(前年比)": ("yoy_pct", {"11": -11.2}),
    }
    if got != want:
        _fail(f"store percentages {got}")


def test_run_writes_once() -> None:
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        dest = _dest(tmp, {PREV_NAME: PREV, NEW_NAME: NEW})
        db_path = _seed_db(tmp / "m.db", _db_rows())
        rc, out = _capture(lambda: sc.run(dest, db_path, dry_run=True, read_lines=_read_layout))
        if rc != 0 or "plan 428A" not in out or list(dest.glob(f"**/*{sc.SIDECAR_SUFFIX}")):
            _fail(f"dry-run must not write: {out}")
        rc, out = _capture(lambda: sc.run(dest, db_path, read_lines=_read_layout))
        written = list(dest.glob(f"**/*{sc.SIDECAR_SUFFIX}"))
        if rc != 0 or len(written) != 1 or "ok 428A" not in out:
            _fail(f"expected one sidecar: {out}")
        if written[0].name != NEW_NAME[:-4] + sc.SIDECAR_SUFFIX:
            _fail(f"sidecar name {written[0].name}")
        payload = json.loads(written[0].read_text(encoding="utf-8"))
        if payload["code"] != "428A" or payload["as_of"] != "2026-08-04" or payload["learned_from"] != PREV_NAME:
            _fail(f"payload head {payload}")
        _rc, out = _capture(lambda: sc.run(dest, db_path, read_lines=_read_layout))
        if "same=1" not in out:
            _fail(f"second run must be unchanged: {out}")
        current = _seed_db(tmp / "current.db", _db_rows(11) + [("428A0", 2026, "全店 売上高(前年比)", 7, 115.1)])
        _rc, out = _capture(lambda: sc.run(dest, current, only=["428A"], read_lines=_read_layout))
        if "current 428A" not in out:
            _fail(f"ingested month must be current: {out}")


def test_run_reports_manual() -> None:
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        broken = NEW.replace("売上高", "売上")
        dest = _dest(tmp, {PREV_NAME: PREV, NEW_NAME: broken})
        db_path = _seed_db(tmp / "m.db", _db_rows())
        rc, out = _capture(lambda: sc.run(dest, db_path, read_lines=_read_layout))
        if rc != 0 or "manual 428A" not in out or "manual=1" not in out:
            _fail(f"format change must be reported as manual: {out}")
        if list(dest.glob(f"**/*{sc.SIDECAR_SUFFIX}")):
            _fail("manual must not write a sidecar")


def test_run_reports_same_skeleton_new_block() -> None:
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        prev_name = "20260901_428A_テスト_8月度.pdf"
        new_name = "20261001_428A_テスト_9月度.pdf"
        dest = _dest(
            tmp,
            {
                prev_name: _brand_pdf(filled=6, extra=False),
                new_name: _brand_pdf(filled=7, extra=True),
            },
        )
        db_path = _seed_db(tmp / "m.db", _brand_db_rows())
        rc, out = _capture(lambda: sc.run(dest, db_path, read_lines=_read_layout))
        if rc != 0 or "manual 428A" not in out or "新しい行" not in out or "表2" not in out:
            _fail(f"same-skeleton new block must be manual: {out}")
        if list(dest.glob(f"**/*{sc.SIDECAR_SUFFIX}")):
            _fail("unlearned block must not write a sidecar")


@dataclass
class FakeClient:
    mapping: dict[str, int]
    posts: list[dict[str, Any]] = field(default_factory=list)

    def post_json(self, url: str, body: dict[str, Any]) -> tuple[int, Any]:
        self.posts.append(body)
        updated = [] if body.get("dry_run") else [{"year": 2026, "element": "x", "months": [7]}]
        return 200, {
            "code": "428A0", "fy_end_month": 8, "layout": "fiscal", "as_of": body["as_of"],
            "mapping": self.mapping, "updated": updated,
        }

    def get_json(self, url: str) -> tuple[int, Any]:
        return 200, {"years": [2025, 2026]}


def test_ingest_checks_mapping_before_post() -> None:
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        dest = _dest(tmp, {PREV_NAME: PREV, NEW_NAME: NEW})
        db_path = _seed_db(tmp / "m.db", _db_rows())
        _capture(lambda: sc.run(dest, db_path, read_lines=_read_layout))
        good = {str(m): (2025 if m >= 9 else 2026) for m in (9, 10, 11, 12, 1, 2, 3, 4, 5, 6, 7)}
        client = FakeClient(good)
        kwargs = {
            "ledger_path": tmp / "ledger.json", "client": client, "today": date(2026, 8, 4),
            "pattern": f"*{sc.SIDECAR_SUFFIX}", "label": pdf_ingest.LABEL, "registry": False,
            "empty_ok": True, "precheck": pdf_ingest.check_columns,
        }
        rc, out = _capture(lambda: pdf_ingest.run(dest, **kwargs))
        if rc != 0 or [bool(p.get("dry_run")) for p in client.posts] != [True, False]:
            _fail(f"dry_run then POST expected: {out} {client.posts}")
        if any("columns" in p or "source" in p for p in client.posts):
            _fail("sidecar bookkeeping keys must not be posted")
        _rc, out = _capture(lambda: pdf_ingest.run(dest, **kwargs))
        if "skipped=1" not in out or len(client.posts) != 2:
            _fail(f"ledger must skip the same sidecar: {out}")
        wrong = FakeClient({**good, "9": 2026})
        kwargs.update(client=wrong, ledger_path=tmp / "ledger2.json")
        rc, out = _capture(lambda: pdf_ingest.run(dest, **kwargs))
        if rc != 1 or "fail precheck" not in out or len(wrong.posts) != 1:
            _fail(f"mapping mismatch must stop before POST: {out}")
        empty = tmp / "empty" / "monthly"
        empty.mkdir(parents=True)
        rc, out = _capture(lambda: pdf_ingest.run(empty, **kwargs))
        if rc != 0:
            _fail(f"no sidecar is a normal day: {out}")


def main_tests() -> None:
    test_shared_mask_calendar_identity()
    test_workaround_comments_removed()
    test_tokens()
    test_signed_tokens()
    test_future_months_printed_as_zero()
    test_year_label_rows()
    test_row_grid_columns()
    test_lines_from_tsv_merges_split_month()
    test_lines_from_tsv_merges_split_sign()
    test_lines_from_tsv_joins_spaced_parens()
    test_tied_rows_resolved_by_the_same_row_in_another_table()
    test_transposed_grid()
    test_paren_number_is_a_second_series()
    test_paren_number_in_transposed_grid()
    test_learn_apply_payload()
    test_format_change_is_manual()
    test_new_row_is_manual()
    test_same_skeleton_new_block_is_manual()
    test_blank_same_skeleton_block_stays_ready()
    test_verify_rejects_mismatch_and_jump()
    test_learn_needs_every_element()
    test_duplicate_months_use_column_keys()
    test_ambiguous_rows_must_agree()
    test_same_month_other_rows_are_manual_not_auto()
    test_run_writes_once()
    test_run_reports_manual()
    test_run_reports_same_skeleton_new_block()
    test_ingest_checks_mapping_before_post()
    print("ok: tdnet monthly pdf sidecar")
