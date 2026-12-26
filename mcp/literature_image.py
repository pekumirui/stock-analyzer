from __future__ import annotations

import resource
import struct
import sys

import resvg_py
from lxml import etree

MAX_MEMORY = 2 * 1024**3
MAX_SIDE_PX = 3400
MAX_BYTES = 3_500_000
SHRUNK_SIDE_PX = 2000


def without_files(svg: bytes) -> str:
    root = etree.fromstring(svg, etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True))
    for node in root.iter(etree.Element):
        for name, value in node.items():
            if etree.QName(name).localname == "href" and not value.strip().startswith(("#", "data:")):
                del node.attrib[name]
    return etree.tostring(root, encoding="unicode")


def png(svg: str, dpi: int) -> bytes:
    out = bytes(resvg_py.svg_to_bytes(svg_string=svg, dpi=dpi, background="#ffffff"))
    width, height = struct.unpack(">II", out[16:24])
    longest, limit = max(width, height), MAX_SIDE_PX if len(out) <= MAX_BYTES else SHRUNK_SIDE_PX
    if longest <= limit:
        return out
    return bytes(resvg_py.svg_to_bytes(svg_string=svg, dpi=dpi, background="#ffffff", width=max(1, width * limit // longest)))


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
    sys.stdout.buffer.write(png(without_files(sys.stdin.buffer.read()), int(sys.argv[1])))
