from __future__ import annotations

import re
import unicodedata
import zlib
from collections.abc import Mapping

RADICALS = str.maketrans(
    "⺁⺂⺃⺄⺅⺆⺇⺈⺉⺊⺋⺌⺍⺎⺏⺐⺑⺒⺓⺔⺕⺖⺗⺘⺙⺛⺜⺝⺞⺟⺠⺡⺢⺣⺤⺥⺦⺧⺨⺩⺪⺫⺬⺭⺮⺯⺰⺱⺲⺳⺴⺵⺶⺷⺸"
    "⺹⺺⺻⺼⺽⺾⺿⻀⻁⻂⻃⻄⻅⻆⻇⻈⻉⻊⻋⻌⻍⻎⻏⻐⻑⻒⻓⻔⻕⻖⻗⻘⻙⻚⻛⻜⻝⻞⻟⻠⻡⻢⻣⻤⻥⻦⻧⻨⻩⻪⻫⻬⻭⻮⻯⻰⻱⻲⻳",
    "厂乛乚乙亻冂𠘨刀刂卜㔾小小兀尣尢𡯂巳幺彑𫜹忄心扌攵旡日月歺母民氵氺灬爫爫丬牛犭王𤴔目示礻𥫗糹纟罓罒㓁冗𦉫羊𦍌"
    "𦍋耂肀聿肉𦥑艹艹艹虎衤覀西见角𧢲讠贝𧾷车辶辶辶邑钅長镸长门𨸏阝雨青韦页风飞食𩙿飠饣𩠐马骨鬼鱼鸟卤麦黄黾斉齐歯齿竜龙龜亀龟",
)

LOOKALIKES = str.maketrans({"\u2027": "・", "\u00b7": "・", "\u2215": "/", "\u2044": "/"})
HSPACE = re.compile(r"[ \t\u3000]+")
_BLANK_LINES = re.compile(r"\n{3,}")
_STREAM = re.compile(rb"stream\r?\n")
_CMAP_HEAD = 512
_BFRANGE = re.compile(rb"beginbfrange(.*?)endbfrange", re.S)
_RANGE = re.compile(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]*>|\[[^\]]*\])")
_HEX = re.compile(rb"<([0-9A-Fa-f]*)>")
_CID_LIMIT = 0xFFFF


def _cmaps(pdf_bytes: bytes) -> list[bytes]:
    out = []
    for m in _STREAM.finditer(pdf_bytes):
        start = m.end()
        try:
            head = zlib.decompressobj().decompress(pdf_bytes[start:start + 4096], _CMAP_HEAD)
            inflated = True
        except zlib.error:
            head, inflated = pdf_bytes[start:start + _CMAP_HEAD], False
        if b"begincmap" not in head:
            continue
        body = pdf_bytes[start:pdf_bytes.find(b"endstream", start)]
        try:
            out.append(zlib.decompressobj().decompress(body) if inflated else body)
        except zlib.error:
            continue
    return out


def _utf16(hex_: bytes) -> str:
    return bytes.fromhex(hex_.decode()).decode("utf-16-be", "replace")


def _shifted(hex_: bytes, by: int) -> str:
    raw = bytearray(bytes.fromhex(hex_.decode()))
    last = (int.from_bytes(raw[-2:], "big") + by) & 0xFFFF
    raw[-2:] = last.to_bytes(2, "big")
    return bytes(raw).decode("utf-16-be", "replace")


def _range_texts(lo: int, hi: int, dst: bytes) -> list[str]:
    dsts = _HEX.findall(dst) if dst.startswith(b"[") else None
    last = min(hi, _CID_LIMIT, lo + len(dsts) - 1) if dsts is not None else min(hi, _CID_LIMIT)
    return [
        _utf16(dsts[c - lo]) if dsts is not None else _shifted(dst[1:-1], c - lo)
        for c in range(lo, last + 1)
    ]


def dropped_range_fixes(pdf_bytes: bytes) -> dict[int, str]:
    found: dict[int, set[str]] = {}
    for cmap in _cmaps(pdf_bytes):
        for block in _BFRANGE.findall(cmap):
            entries = []
            block_dropped = False
            for lo_hex, hi_hex, dst in _RANGE.findall(block):
                lo, hi = int(lo_hex, 16), int(hi_hex, 16)
                read_hi = lo & ~0xFF | hi & 0xFF
                if lo > read_hi or read_hi > _CID_LIMIT:
                    block_dropped = True
                try:
                    entries.append((lo, read_hi, _range_texts(lo, hi, dst)))
                except ValueError:
                    continue
            for lo, read_hi, texts in entries:
                for c, t in zip(range(lo, lo + len(texts)), texts):
                    if block_dropped or c > read_hi:
                        found.setdefault(c, set()).add(t)
    return {c: next(iter(ts)) for c, ts in found.items() if len(ts) == 1}


def norm_text(raw: str | None) -> str:
    s = unicodedata.normalize("NFKC", raw or "").translate(RADICALS).translate(LOOKALIKES).replace("\r\n", "\n").replace("\r", "\n")
    lines = [HSPACE.sub(" ", line).strip() for line in s.split("\n")]
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()


def page_chars(textpage, fixes: Mapping[int, str]) -> list[str] | None:
    import pypdfium2.raw as pdfium_c

    text = textpage.get_text_range()
    units = memoryview(text.encode("utf-16-le", "surrogatepass")).cast("H")
    if len(units) != pdfium_c.FPDFText_CountChars(textpage.raw):
        return None
    return [
        fixes[u] if u in fixes and pdfium_c.FPDFText_HasUnicodeMapError(textpage.raw, i) == 1 else chr(u)
        for i, u in enumerate(units)
    ]


def join_chars(chars: list[str]) -> str:
    return "".join(chars).encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")
