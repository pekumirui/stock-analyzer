from __future__ import annotations

import gzip
from collections import Counter
from pathlib import Path

import pytest

from app.corpus import tanshin_pdf
from app.corpus.plain import prose
from app.corpus.tanshin_sections import (
    HEADINGS, NOTE_HEADINGS, PROSE, SECTIONS, STATEMENTS, TOP_LEVEL_HEADINGS, Drop, lines, split,
)

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "corpus" / "tanshin_pdf"
ZIP_GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "corpus" / "tanshin_zip"
MARKERS = ("１．", "（１）", "(1)", "①", "【", "")


def _pdf(no: str) -> str:
    return tanshin_pdf.text(gzip.decompress((GOLDEN / f"{no}.html.gz").read_bytes()).decode("utf-8"))


def _heading(marker: str, key: str) -> str:
    return f"【{key}】" if marker == "【" else marker + key


def _nothing_lost(text: str) -> None:
    labelled = lines(text)
    kept = "\n".join(split(text).values())
    dropped = [ln.text for ln in labelled if ln.drop]
    assert Counter(kept.split("\n") if kept else []) + Counter(dropped) == Counter(text.split("\n"))
    assert not any(PROSE in ln.text for ln in labelled if ln.drop)


@pytest.mark.parametrize("marker", MARKERS)
@pytest.mark.parametrize(("key", "section"), sorted(HEADINGS.items()))
def test_every_counted_heading_starts_its_section(key: str, section: str, marker: str) -> None:
    before = "（１）経営成績に関する説明\n売上が増えた。"
    after = f"{_heading(marker, key)}\n本文の文。"

    got = split(f"{before}\n{after}")

    assert got == ({"results": f"{before}\n{after}"} if section == "results" else {"results": before, section: after})


@pytest.mark.parametrize(("key", "section"), sorted(TOP_LEVEL_HEADINGS.items()))
def test_short_headings_start_a_section_only_at_the_top_level(key: str, section: str) -> None:
    assert split(f"（１）経営成績に関する説明\n売上が増えた。\n３．{key}\n役員の異動。") == {
        "results": "（１）経営成績に関する説明\n売上が増えた。", section: f"３．{key}\n役員の異動。",
    }
    assert split(f"（１）経営成績に関する説明\n売上が増えた。\n（{key}）\n小さい事業。") == {
        "results": f"（１）経営成績に関する説明\n売上が増えた。\n（{key}）\n小さい事業。",
    }


@pytest.mark.parametrize("key", sorted(STATEMENTS))
def test_every_statement_heading_without_prose_is_dropped(key: str) -> None:
    text = f"２．連結財務諸表及び主な注記\n（１）{key}\n前連結会計年度\n資産合計\n（２）連結財務諸表に関する注記事項\n該当事項はありません。"

    assert split(text) == {"notes": "２．連結財務諸表及び主な注記\n（２）連結財務諸表に関する注記事項\n該当事項はありません。"}
    assert [ln.drop for ln in lines(text)][1:4] == [Drop.EMPTY_STATEMENT] * 3


@pytest.mark.parametrize("key", sorted(NOTE_HEADINGS))
def test_every_counted_note_heading_ends_an_empty_statement(key: str) -> None:
    text = f"２．四半期連結財務諸表及び主な注記\n（四半期連結包括利益計算書）\n（第３四半期連結累計期間）\n（{key}）\n該当事項はありません。"
    assert split(text) == {"notes": f"２．四半期連結財務諸表及び主な注記\n（{key}）\n該当事項はありません。"}


def test_a_statement_heading_inside_the_results_or_position_is_never_dropped() -> None:
    text = "（２）財政状態に関する説明\n（資産の部）\n流動資産は10億円増加し50億円\n（負債の部）\n短期借入金が減少"
    assert split(text) == {"financial_position": text}


def test_a_statement_heading_followed_by_prose_is_kept() -> None:
    text = "３．連結財務諸表及び主な注記\n（表示方法の変更）\n（連結損益計算書）\n前期の受取利息を組み替えた。"
    assert split(text) == {"notes": text}


def test_contents_units_and_empty_headings_are_dropped() -> None:
    text = (
        "○添付資料の目次\n１．経営成績等の概況 ……………… ２\n２．連結財務諸表及び主な注記 ……… ５\n"
        "１．経営成績等の概況\n（１）当期の経営成績の概況\n売上が増えた。\n（単位：百万円）\n"
        "（２）当期の財政状態の概況\n（３）今後の見通し\n増収を見込む。"
    )

    assert split(text) == {
        "results": "１．経営成績等の概況\n（１）当期の経営成績の概況\n売上が増えた。",
        "outlook": "（３）今後の見通し\n増収を見込む。",
    }
    assert [ln.drop for ln in lines(text) if ln.drop] == [Drop.CONTENTS] * 3 + [Drop.UNIT, Drop.EMPTY_HEADING]


def test_undotted_contents_end_where_the_top_level_number_starts_again() -> None:
    text = (
        "［添付資料の目次］\n１．経営成績及び財政状態\n２．要約四半期連結財務諸表及び主な注記\n３．補足情報\n"
        "１．経営成績及び財政状態（自 2026年４月１日 至 2026年６月30日）\n（１）経営成績\n売上収益が増えた。\n"
        "２．要約四半期連結財務諸表及び主な注記\n（１）要約四半期連結財務諸表に関する注記事項\n該当事項はありません。"
    )

    assert split(text) == {
        "other": "１．経営成績及び財政状態（自 2026年４月１日 至 2026年６月30日）",
        "results": "（１）経営成績\n売上収益が増えた。",
        "notes": "２．要約四半期連結財務諸表及び主な注記\n（１）要約四半期連結財務諸表に関する注記事項\n該当事項はありません。",
    }


def test_after_the_notes_start_a_results_or_outlook_heading_stays_in_the_notes() -> None:
    text = (
        "（３）連結業績予想などの将来予測情報に関する説明\n据え置く。\n２．中間連結財務諸表及び主な注記\n（重要な後発事象）\n"
        "５．今後の見通し\n影響は精査中です。\n３．その他\n役員の異動。"
    )

    assert split(text) == {
        "outlook": "（３）連結業績予想などの将来予測情報に関する説明\n据え置く。",
        "notes": "２．中間連結財務諸表及び主な注記\n（重要な後発事象）\n５．今後の見通し\n影響は精査中です。",
        "other": "３．その他\n役員の異動。",
    }


def test_a_heading_not_in_the_table_stays_in_the_section_it_is_in() -> None:
    text = "（１）経営成績に関する説明\n（セグメント別の状況）\n小売が伸びた。\n２．その他の施設における来場者数は以下の合計となります。"
    assert split(text) == {"results": text}


def test_zip_text_of_a_real_quarterly_is_split_and_loses_nothing() -> None:
    text = (GOLDEN / "20261013549981.zip.txt").read_text()

    parts = split(text)

    assert list(parts) == ["results", "financial_position", "outlook", "notes"]
    assert parts["results"].startswith("１．当四半期決算に関する定性的情報\n（１）経営成績に関する説明\n当第３四半期連結累計期間")
    assert parts["financial_position"].startswith("（２）財政状態に関する説明\n")
    assert parts["outlook"].startswith("（３）連結業績予想などの将来予測情報に関する説明\n")
    assert parts["notes"].startswith("２．四半期連結財務諸表及び主な注記\n（３）四半期連結財務諸表に関する注記事項\n（継続企業の前提に関する注記）")
    assert not any("…" in body for body in parts.values())
    _nothing_lost(text)


@pytest.mark.parametrize(("no", "sections"), [
    ("20260727500063", ["results", "financial_position", "outlook", "notes"]),
    ("20260406599085", ["results", "financial_position", "outlook", "notes"]),
    ("20220203579393", ["notes", "other"]),
    ("20250512541775", ["results", "financial_position", "outlook", "dividend", "other", "notes"]),
])
def test_pdf_text_of_real_tanshin_is_split_and_loses_nothing(no: str, sections: list[str]) -> None:
    text = _pdf(no)

    assert list(split(text)) == sections
    _nothing_lost(text)


def _zip(doc_id: str) -> str:
    return prose(gzip.decompress((ZIP_GOLDEN / f"{doc_id}.qualitative.htm.gz").read_bytes()).decode("utf-8-sig"))


def test_zip_html_of_a_real_annual_is_split_into_every_section() -> None:
    text = _zip("081220261113579695")

    parts = split(text)

    assert list(parts) == ["results", "financial_position", "outlook", "dividend", "other", "notes"]
    assert parts["financial_position"].startswith("（２）当期の財政状態の概況\n（資産）")
    assert "（３）当期のキャッシュ・フローの概況" in parts["financial_position"]
    assert parts["dividend"].startswith("（５）利益配分に関する基本方針及び当期・次期の配当\n")
    assert parts["other"].startswith("２．会計基準の選択に関する基本的な考え方\n")
    assert parts["notes"].startswith("３．連結財務諸表及び主な注記\n（５）連結財務諸表に関する注記事項\n")
    assert "（表示方法の変更に関する注記）\n（連結損益計算書）\n前連結会計年度において" in parts["notes"]
    assert not any("連結株主資本等変動計算書" in body for body in parts.values())
    _nothing_lost(text)


def test_zip_html_of_a_real_quarterly_is_split_and_drops_the_empty_statements() -> None:
    text = _zip("081220261203591593")

    parts = split(text)

    assert list(parts) == ["results", "financial_position", "outlook", "notes"]
    assert parts["outlook"].startswith("（３）連結業績予想などの将来予測情報に関する説明\n")
    assert parts["notes"].startswith("２．四半期連結財務諸表及び主な注記\n（３）四半期連結財務諸表に関する注記事項\n")
    assert [ln.text for ln in lines(text) if ln.drop is Drop.EMPTY_STATEMENT] == [
        "（１）四半期連結貸借対照表", "（２）四半期連結損益計算書及び四半期連結包括利益計算書",
        "（四半期連結損益計算書）", "（四半期連結包括利益計算書）",
    ]
    _nothing_lost(text)


def test_same_disclosure_from_zip_and_pdf_gets_the_same_sections() -> None:
    zip_parts = split((GOLDEN / "20261013549981.zip.txt").read_text())
    pdf_parts = split(_pdf("20261013549981"))

    assert list(pdf_parts) == list(zip_parts)


def test_section_names_are_identifiers_with_japanese_names() -> None:
    assert all(name.isascii() and name.islower() for name in SECTIONS)
    assert set(HEADINGS.values()) | set(TOP_LEVEL_HEADINGS.values()) <= set(SECTIONS)
