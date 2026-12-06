from __future__ import annotations

import gzip
import re
import unicodedata
from pathlib import Path

import pytest

from app.corpus import tanshin_pdf

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "corpus" / "tanshin_pdf"
FORECAST = Path(__file__).resolve().parents[1] / "golden" / "tdnet_pdf" / "html" / "20211215452790.html.gz"


def _html(path: Path) -> str:
    return gzip.decompress(path.read_bytes()).decode("utf-8")


def _paragraphs(body: str) -> set[str]:
    lines = (re.sub(r"\s+", "", unicodedata.normalize("NFKC", ln)) for ln in body.split("\n"))
    return {ln for ln in lines if ln and not tanshin_pdf.TOC_ENTRY.search(ln)}


@pytest.mark.parametrize(("no", "zip_only", "pdf_only"), [
    ("20261013549981", set(), {"当第3四半期連結累計期間前第3四半期連結累計期間"}),
    ("20260928541171", {"1品種別製品生産実績(百万円)"}, {"当中間会計期間", "前年同期比"}),
])
def test_pdf_paragraphs_match_the_zip_paragraphs_of_the_same_disclosure(no: str, zip_only: set, pdf_only: set) -> None:
    zip_paras = _paragraphs((GOLDEN / f"{no}.zip.txt").read_text())
    pdf_paras = _paragraphs(tanshin_pdf.text(_html(GOLDEN / f"{no}.html.gz")))

    assert zip_paras - pdf_paras == zip_only
    assert pdf_paras - zip_paras == pdf_only


def test_svg1_text_starts_at_the_attachment_and_drops_furniture_and_tables() -> None:
    body = tanshin_pdf.text(_html(GOLDEN / "20260727500063.html.gz"))
    lines = body.split("\n")

    assert lines[:3] == ["○添付資料の目次", "１．経営成績等の概況", "（１）当四半期の経営成績の概況"]
    assert ("以上の結果、営業利益は前年同四半期比１億43百万円増の１億50百万円、経常利益は１億23百万円増の"
            "１億48百万円、四半期純利益は85百万円増の99百万円となりました。") in lines
    assert not any("重松製作所（7980）" in ln or "…" in ln or "上場会社名" in ln for ln in lines)
    assert not any(tanshin_pdf.NUMBERS.fullmatch(re.sub(r"\s+", "", ln)) for ln in lines)


def test_a_notice_without_an_attachment_gives_no_text() -> None:
    assert tanshin_pdf.text(_html(FORECAST)) == ""

