from __future__ import annotations

import json
import resource
import sys

import pypdfium2 as pdfium
from pypdfium2 import raw

MAX_MEMORY = 2 * 1024**3
MAX_CPU_SEC = 20
FIRST_PAGE_CHARS = 20_000


def probe(path: str, max_pages: int) -> dict[str, object]:
    try:
        document = pdfium.PdfDocument(path)
    except pdfium.PdfiumError as e:
        return {"error": "password" if e.err_code == raw.FPDF_ERR_PASSWORD else "broken"}
    pages = len(document)
    if not 0 < pages <= max_pages:
        return {"pages": pages}
    try:
        for number in range(pages):
            document[number].close()
        text = document[0].get_textpage().get_text_range(0, -1)
    except pdfium.PdfiumError:
        return {"error": "broken"}
    return {"pages": pages, "first_page": text[:FIRST_PAGE_CHARS]}


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
    resource.setrlimit(resource.RLIMIT_CPU, (MAX_CPU_SEC, MAX_CPU_SEC))
    print(json.dumps(probe(sys.argv[1], int(sys.argv[2]))))
