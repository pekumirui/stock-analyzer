from datetime import date

from jobs.monthly.monthly_gap import find_gap, open_corrections

TODAY = date(2026, 12, 12)


def _doc(disclosed: date, month: tuple[int, int], name: str = "x.pdf"):
    return (disclosed, month, name)


def test_reports_series_stopped_before_a_disclosed_month() -> None:
    docs = [_doc(date(2026, 10, 20), (2026, 9)), _doc(date(2026, 11, 20), (2026, 10), "oct.pdf")]
    gap = find_gap("9007", docs, (2026, 9), TODAY)
    assert gap is not None
    assert gap.line() == "gap monthly code=9007 pdf_month=2026-10 db_latest=2026-09 days=22 pdf=oct.pdf"


def test_quiet_when_db_has_the_month() -> None:
    docs = [_doc(date(2026, 11, 20), (2026, 10))]
    assert find_gap("9007", docs, (2026, 10), TODAY) is None


def test_waits_grace_days_after_disclosure() -> None:
    docs = [_doc(date(2026, 12, 10), (2026, 11))]
    assert find_gap("9007", docs, (2026, 10), TODAY) is None
    assert find_gap("9007", docs, (2026, 10), date(2026, 12, 13)) is not None


def test_quiet_for_issuers_without_values_or_skipped() -> None:
    docs = [_doc(date(2026, 11, 20), (2026, 10))]
    assert find_gap("1234", docs, None, TODAY) is None
    assert find_gap("8798", docs, (2026, 1), TODAY) is None


def test_names_the_oldest_unfilled_pdf() -> None:
    docs = [_doc(date(2026, 11, 13), (2026, 10), "oct.pdf"), _doc(date(2026, 12, 8), (2026, 11), "nov.pdf")]
    gap = find_gap("7685", docs, (2026, 9), TODAY)
    assert (gap.pdf, gap.pdf_month, gap.days) == ("oct.pdf", (2026, 10), 29)


CORRECTION = "20261210_8410_セブン銀行_(訂正)「2026年10月 月次データ(単体)」の一部訂正について.pdf"
MONTHLY = "20261210_8410_セブン銀行_2026年11月 月次データ(単体).pdf"
PDFS = [(date(2026, 12, 10), CORRECTION), (date(2026, 12, 10), MONTHLY)]


def test_names_a_correction_no_value_was_taken_from() -> None:
    lines = [c.line() for c in open_corrections("8410", PDFS, set(), set(), TODAY)]
    assert lines == [f"gap monthly correction code=8410 days=2 pdf={CORRECTION}"]


def test_correction_is_settled_by_a_value_revised_from_it_or_by_a_person() -> None:
    assert open_corrections("8410", PDFS, {CORRECTION}, set(), TODAY) == []
    assert open_corrections("8410", PDFS, set(), {CORRECTION}, TODAY) == []
    assert len(open_corrections("8410", PDFS, {MONTHLY}, set(), TODAY)) == 1


def test_correction_file_name_matches_in_either_unicode_form() -> None:
    import unicodedata

    pdf = "20261210_8410_バンク_(訂正)「10月」.pdf"
    decomposed = unicodedata.normalize("NFD", pdf)
    assert decomposed != pdf
    assert open_corrections("8410", [(date(2026, 12, 10), decomposed)], {pdf}, set(), TODAY) == []
