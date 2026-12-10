from __future__ import annotations

import re
import zlib

RADICALS = str.maketrans(
    "⺁⺂⺃⺄⺅⺆⺇⺈⺉⺊⺋⺌⺍⺎⺏⺐⺑⺒⺓⺔⺕⺖⺗⺘⺙⺛⺜⺝⺞⺟⺠⺡⺢⺣⺤⺥⺦⺧⺨⺩⺪⺫⺬⺭⺮⺯⺰⺱⺲⺳⺴⺵⺶⺷⺸"
    "⺹⺺⺻⺼⺽⺾⺿⻀⻁⻂⻃⻄⻅⻆⻇⻈⻉⻊⻋⻌⻍⻎⻏⻐⻑⻒⻓⻔⻕⻖⻗⻘⻙⻚⻛⻜⻝⻞⻟⻠⻡⻢⻣⻤⻥⻦⻧⻨⻩⻪⻫⻬⻭⻮⻯⻰⻱⻲⻳",
    "厂乛乚乙亻冂𠘨刀刂卜㔾小小兀尣尢𡯂巳幺彑𫜹忄心扌攵旡日月歺母民氵氺灬爫爫丬牛犭王𤴔目示礻𥫗糹纟罓罒㓁冗𦉫羊𦍌"
    "𦍋耂肀聿肉𦥑艹艹艹虎衤覀西见角𧢲讠贝𧾷车辶辶辶邑钅長镸长门𨸏阝雨青韦页风飞食𩙿飠饣𩠐马骨鬼鱼鸟卤麦黄黾斉齐歯齿竜龙龜亀龟",
)

_STREAM = re.compile(rb"stream\r?\n")
_CMAP_HEAD = 512
_BFRANGE = re.compile(rb"beginbfrange(.*?)endbfrange", re.S)
_BFCHAR = re.compile(rb"beginbfchar(.*?)endbfchar", re.S)
_RANGE = re.compile(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]*>|\[[^\]]*\])")
_PAIR = re.compile(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>")
_HEX = re.compile(rb"<([0-9A-Fa-f]*)>")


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
        out.append(zlib.decompressobj().decompress(body) if inflated else body)
    return out


def _utf16(hex_: bytes) -> str:
    return bytes.fromhex(hex_.decode()).decode("utf-16-be", "replace")


def _shifted(hex_: bytes, by: int) -> str:
    raw = bytearray(bytes.fromhex(hex_.decode()))
    last = (int.from_bytes(raw[-2:], "big") + by) & 0xFFFF
    raw[-2:] = last.to_bytes(2, "big")
    return bytes(raw).decode("utf-16-be", "replace")


def dropped_range_fixes(pdf_bytes: bytes) -> dict[int, str]:
    found: dict[int, set[str]] = {}
    kept: set[str] = set()
    for cmap in _cmaps(pdf_bytes):
        for block in _BFRANGE.findall(cmap):
            entries = []
            for lo_hex, hi_hex, dst in _RANGE.findall(block):
                lo, hi = int(lo_hex, 16), int(hi_hex, 16)
                dsts = _HEX.findall(dst) if dst.startswith(b"[") else None
                entries.append((lo, hi, lo & ~0xFF | hi & 0xFF, [
                    _utf16(dsts[c - lo]) if dsts is not None else _shifted(dst[1:-1], c - lo)
                    for c in range(lo, hi + 1)
                    if dsts is None or c - lo < len(dsts)
                ]))
            block_dropped = any(lo > read_hi for lo, _hi, read_hi, _texts in entries)
            for lo, _hi, read_hi, texts in entries:
                for c, t in zip(range(lo, lo + len(texts)), texts):
                    if block_dropped or c > read_hi:
                        found.setdefault(c, set()).add(t)
                    else:
                        kept.add(t)
        for block in _BFCHAR.findall(cmap):
            kept.update(_utf16(dst) for _src, dst in _PAIR.findall(block))
    return {
        c: next(iter(ts))
        for c, ts in found.items()
        if len(ts) == 1 and not 0xD800 <= c <= 0xDFFF and chr(c) not in kept
    }
