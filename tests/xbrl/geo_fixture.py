from __future__ import annotations

import io
import zipfile
from html import escape

JP_REV = "RevenuesFromExternalCustomersInformationForEachRegionTextBlock"
JP_PPE = "PropertyPlantAndEquipmentInformationForEachRegionTextBlock"
IFRS_GEO = "InformationAboutGeographicalAreasIFRSTextBlock"
NS = {
    "xbrli": "http://www.xbrl.org/2003/instance",
    "xbrldi": "http://xbrl.org/2006/xbrldi",
    "jpdei_cor": "http://disclosure.edinet-fsa.go.jp/taxonomy/jpdei/2013-08-31/jpdei_cor",
    "jpcrp_cor": "http://disclosure.edinet-fsa.go.jp/taxonomy/jpcrp/2025-11-01/jpcrp_cor",
    "jppfs_cor": "http://disclosure.edinet-fsa.go.jp/taxonomy/jppfs/2025-11-01/jppfs_cor",
}
_CONTEXTS = {
    "FilingDateInstant": "<xbrli:instant>2026-06-26</xbrli:instant>",
    "CurrentYearDuration": "<xbrli:startDate>2025-04-01</xbrli:startDate><xbrli:endDate>2026-03-31</xbrli:endDate>",
    "CurrentYearInstant": "<xbrli:instant>2026-03-31</xbrli:instant>",
    "PriorYearDuration": "<xbrli:startDate>2024-04-01</xbrli:startDate><xbrli:endDate>2025-03-31</xbrli:endDate>",
}


def table(*rows: list[str]) -> str:
    body = "".join("<tr>" + "".join(f"<td><p>{escape(c)}</p></td>" for c in r) + "</tr>" for r in rows)
    return f"<table>{body}</table>"


def para(*texts: str) -> str:
    return "".join(f"<p>{escape(t)}</p>" for t in texts)


def instance(blocks: list[tuple[str, str]], *, standard: str = "Japan GAAP",
             facts: dict[str, int] | None = None, context: str = "CurrentYearDuration") -> str:
    attrs = " ".join(f'xmlns:{p}="{u}"' for p, u in NS.items())
    contexts = "".join(
        f'<xbrli:context id="{cid}"><xbrli:entity><xbrli:identifier scheme="x">E99999</xbrli:identifier>'
        f"</xbrli:entity><xbrli:period>{period}</xbrli:period></xbrli:context>"
        for cid, period in _CONTEXTS.items()
    )
    els = [f'<jpdei_cor:AccountingStandardsDEI contextRef="FilingDateInstant">{standard}</jpdei_cor:AccountingStandardsDEI>']
    els += [f'<jpcrp_cor:{name} contextRef="{context}">{escape(body)}</jpcrp_cor:{name}>' for name, body in blocks]
    for name, value in (facts or {}).items():
        ctx = "CurrentYearInstant" if name == "PropertyPlantAndEquipment" else context
        els.append(f'<jppfs_cor:{name} contextRef="{ctx}" unitRef="JPY" decimals="-6">{value}</jppfs_cor:{name}>')
    return (f'<?xml version="1.0" encoding="UTF-8"?><xbrli:xbrl {attrs}>{contexts}' + "".join(els) + "</xbrli:xbrl>")


def geo_zip(blocks: list[tuple[str, str]], *, extra: dict[str, str] | None = None, **kw) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("XBRL/PublicDoc/jpcrp030000-asr-001_E99999-000_2026-03-31_01_2026-06-26.xbrl", instance(blocks, **kw))
        for path, body in (extra or {}).items():
            zf.writestr(path, body)
    return buf.getvalue()
