from __future__ import annotations

import resource
import struct
import sys

import resvg_py

MAX_MEMORY = 2 * 1024**3
MAX_SIDE_PX = 3400
MAX_BYTES = 3_500_000
SHRUNK_SIDE_PX = 2000


def png(svg: str, dpi: int) -> bytes:
    out = bytes(resvg_py.svg_to_bytes(svg_string=svg, dpi=dpi, background="#ffffff"))
    width, height = struct.unpack(">II", out[16:24])
    longest, limit = max(width, height), MAX_SIDE_PX if len(out) <= MAX_BYTES else SHRUNK_SIDE_PX
    if longest <= limit:
        return out
    return bytes(resvg_py.svg_to_bytes(svg_string=svg, dpi=dpi, background="#ffffff", width=max(1, width * limit // longest)))


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
    sys.stdout.buffer.write(png(sys.stdin.buffer.read().decode("utf-8", "replace"), int(sys.argv[1])))
