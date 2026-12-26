from __future__ import annotations

import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

MAX_BYTES = 50 * 1024 * 1024
MAX_PAGES = 300
MARK = b"%PDF-"
TITLE_SHARE = 0.5
PIECE = 10
PIECE_CJK = 4
CJK = re.compile(r"[぀-ヿ㐀-鿿]")
PROBE = Path(__file__).with_name("pdf_probe.py")
PROBE_TIMEOUT_SEC = 30


class BadPdf(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def first_page(path: Path) -> str:
    with path.open("rb") as f:
        if f.read(len(MARK)) != MARK:
            raise BadPdf("NOT_PDF", "PDF ではありません。")
    try:
        done = subprocess.run([sys.executable, "-I", str(PROBE), str(path), str(MAX_PAGES)], capture_output=True,
                              timeout=PROBE_TIMEOUT_SEC, check=False)
    except subprocess.TimeoutExpired as e:
        raise BadPdf("BROKEN_PDF", "PDF を読むのに時間がかかりすぎます。") from e
    found = json.loads(done.stdout) if done.returncode == 0 else {"error": "broken"}
    if found.get("error") == "password":
        raise BadPdf("LOCKED_PDF", "開くのにパスワードが要る PDF です。外してから付けてください。")
    if "error" in found or not found["pages"]:
        raise BadPdf("BROKEN_PDF", "PDF が壊れていて読めません。")
    if found["pages"] > MAX_PAGES:
        raise BadPdf("TOO_MANY_PAGES", f"{found['pages']} ページあります。{MAX_PAGES} ページまでです。")
    return found["first_page"]


def _folded(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", value).casefold() if c.isalnum())


def names_the_paper(title: str, page: str) -> bool:
    name, body = _folded(title), _folded(page)
    size = PIECE_CJK if CJK.search(title) else PIECE
    pieces = {name[i:i + size] for i in range(max(1, len(name) - size + 1))}
    return sum(piece in body for piece in pieces) >= TITLE_SHARE * len(pieces)
