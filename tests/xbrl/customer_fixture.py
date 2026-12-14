from __future__ import annotations

import io
import zipfile
from html import escape

JP_CUSTOMERS = "jpcrp_cor:InformationForEachOfMainCustomersTextBlock"
IFRS_CUSTOMERS = "jpigp_cor:InformationAboutMajorCustomersIFRSTextBlock"
JP_SEGMENT_NOTES = "jpcrp_cor:NotesSegmentInformationEtcConsolidatedFinancialStatementsTextBlock"
IFRS_NOTES = "jpigp_cor:NotesToConsolidatedFinancialStatementsIFRSTextBlock"
CURRENT, PRIOR, NONCONSOLIDATED = "CurrentYearDuration", "PriorYearDuration", "CurrentYearDuration_NonConsolidatedMember"
NS = {
    "xbrli": "http://www.xbrl.org/2003/instance",
    "xbrldi": "http://xbrl.org/2006/xbrldi",
    "jpdei_cor": "http://disclosure.edinet-fsa.go.jp/taxonomy/jpdei/2013-08-31/jpdei_cor",
    "jpcrp_cor": "http://disclosure.edinet-fsa.go.jp/taxonomy/jpcrp/2025-11-01/jpcrp_cor",
    "jppfs_cor": "http://disclosure.edinet-fsa.go.jp/taxonomy/jppfs/2025-11-01/jppfs_cor",
    "jpigp_cor": "http://disclosure.edinet-fsa.go.jp/taxonomy/jpigp/2025-11-01/jpigp_cor",
    "ext": "http://disclosure.edinet-fsa.go.jp/jpcrp030000/asr/001/E99999-000/2026-03-31/01/2026-06-26",
}
_YEAR = "<xbrli:startDate>2025-04-01</xbrli:startDate><xbrli:endDate>2026-03-31</xbrli:endDate>"
_NONCONSOLIDATED = ("<xbrli:scenario><xbrldi:explicitMember dimension=\"jppfs_cor:ConsolidatedOrNonConsolidatedAxis\">"
                    "jppfs_cor:NonConsolidatedMember</xbrldi:explicitMember></xbrli:scenario>")
_CONTEXTS = {
    "FilingDateInstant": ("<xbrli:instant>2026-06-26</xbrli:instant>", ""),
    CURRENT: (_YEAR, ""),
    PRIOR: ("<xbrli:startDate>2024-04-01</xbrli:startDate><xbrli:endDate>2025-03-31</xbrli:endDate>", ""),
    NONCONSOLIDATED: (_YEAR, _NONCONSOLIDATED),
}


def table(*rows: list[str]) -> str:
    body = "".join("<tr>" + "".join(f"<td><p>{escape(c)}</p></td>" for c in r) + "</tr>" for r in rows)
    return f"<table>{body}</table>"


def para(*texts: str) -> str:
    return "".join(f"<p>{escape(t)}</p>" for t in texts)


def instance(blocks: list[tuple[str, str, str]], facts: list[tuple[str, int, str]] = ()) -> str:
    attrs = " ".join(f'xmlns:{p}="{u}"' for p, u in NS.items())
    contexts = "".join(
        f'<xbrli:context id="{cid}"><xbrli:entity><xbrli:identifier scheme="x">E99999</xbrli:identifier>'
        f"</xbrli:entity><xbrli:period>{period}</xbrli:period>{scenario}</xbrli:context>"
        for cid, (period, scenario) in _CONTEXTS.items()
    )
    els = [f"<{name} contextRef=\"{ctx}\">{escape(body)}</{name}>" for name, body, ctx in blocks]
    els += [f'<jppfs_cor:{name} contextRef="{ctx}" unitRef="JPY" decimals="-3">{value}</jppfs_cor:{name}>'
            for name, value, ctx in facts]
    return f'<?xml version="1.0" encoding="UTF-8"?><xbrli:xbrl {attrs}>{contexts}' + "".join(els) + "</xbrli:xbrl>"


def customers_zip(blocks: list[tuple[str, str, str]], facts: list[tuple[str, int, str]] = (),
                  extra: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("XBRL/PublicDoc/jpcrp030000-asr-001_E99999-000_2026-03-31_01_2026-06-26.xbrl",
                    instance(blocks, facts))
        for path, body in (extra or {}).items():
            zf.writestr(path, body)
    return buf.getvalue()
