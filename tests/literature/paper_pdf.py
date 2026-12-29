from __future__ import annotations

import hashlib
from collections.abc import Sequence


def make_pdf(pages: Sequence[Sequence[str]], bookmarks: Sequence[bytes] = ()) -> bytes:
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for lines in pages:
        drawn = "".join(f"({_escaped(line)}) Tj T*\n" for line in lines)
        stream = f"BT /F1 9 Tf 11 TL 40 760 Td\n{drawn}ET".encode("latin-1")
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
        kids.append(len(objects) + 1)
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 792] /Contents %d 0 R "
                       b"/Resources << /Font << /F1 3 0 R >> >> >>" % len(objects))
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % k for k in kids), len(kids))
    if bookmarks:
        first, last = len(objects) + 2, len(objects) + 1 + len(bookmarks)
        objects[0] = b"<< /Type /Catalog /Pages 2 0 R /Outlines %d 0 R >>" % (first - 1)
        objects.append(b"<< /Type /Outlines /First %d 0 R /Last %d 0 R /Count %d >>" % (first, last, len(bookmarks)))
        for number, title in enumerate(bookmarks, start=first):
            following = b"/Next %d 0 R " % (number + 1) if number < last else b""
            objects.append(b"<< /Title <%s> /Parent %d 0 R %s>>" % (title.hex().encode(), first - 1, following))
    out, at = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, start=1):
        at.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % a for a in at)
    return bytes(out + b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, start))


def _escaped(line: str) -> str:
    return line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


WORDS = ("alpha", "bravo", "cargo", "delta", "ember", "fjord", "grape", "hotel", "igloo", "joker", "koala", "lemon", "mango",
         "noble", "ocean", "piano", "quilt", "robin", "sugar", "tiger", "ultra", "vivid", "wagon", "xenon", "yacht", "zebra")


def sentence(seed: int) -> str:
    noise = hashlib.sha256(str(seed).encode()).digest()
    words = " ".join(WORDS[n % len(WORDS)] for n in noise[:9])
    return f"The {words} moved prices by {noise[10] % 90 + 10}.{noise[11] % 100:02d} percent."


def paragraph(page: int, number: int) -> list[str]:
    return [sentence(page * 100 + number * 10 + n) for n in range(4)]
