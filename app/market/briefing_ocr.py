from __future__ import annotations

import os
import re
import statistics
import subprocess
from collections import defaultdict
from pathlib import Path

import numpy as np

from app.market.briefing_text import norm_text

BEST = Path("/usr/local/share/stock-analyzer/tessdata")
JAPANESE = re.compile("[一-龠ァ-ヶぁ-ん]")


def _render(pdf: Path, page: int) -> bytes:
    return subprocess.run(
        ["pdftoppm", "-f", str(page), "-l", str(page), "-scale-to", "2350", "-singlefile", "-gray", str(pdf.resolve())],
        capture_output=True, check=True, timeout=45,
    ).stdout


def _without_grid(image: bytes) -> bytes | None:
    magic, size, depth, pixels = image.split(b"\n", 3)
    if magic != b"P5" or depth != b"255":
        raise ValueError("expected 8-bit PGM")
    width, height = map(int, size.split())
    gray = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width).copy()
    counts = []
    dark = gray < 200
    for view, mask in ((gray, dark), (gray.T, dark.T)):
        lines = []
        for row in np.flatnonzero(mask.sum(axis=1) > view.shape[1] * .14):
            edges = np.flatnonzero(np.diff(np.r_[False, mask[row], False]))
            for start, stop in edges.reshape(-1, 2):
                if stop - start > 100:
                    view[row, start:stop] = 255
                    lines.append(row)
        counts.append(sum(1 for i, n in enumerate(lines) if not i or n > lines[i - 1] + 2))
    if min(counts) < 3 or max(counts) < 7:
        return None
    return b"P5\n" + size + b"\n255\n" + gray.tobytes()


def clean_tsv(tsv: str) -> tuple[str, float]:
    lines = defaultdict(list)
    for row in tsv.splitlines():
        cols = row.split("\t", 11)
        if len(cols) != 12 or cols[0] != "5":
            continue
        token = norm_text(cols[-1])
        if token:
            lines[tuple(cols[2:5])].append((token, float(cols[10]), int(cols[6]), int(cols[8]), int(cols[9])))
    result = []
    weight = 0.0
    for words in lines.values():
        line = ""
        scores = []
        right = last_height = 0
        for word, score, x, width, height in words:
            if score < 18 and len(word) > 4 and not JAPANESE.search(word):
                continue
            if word in ("|", "[", "]", "_") and score < 60:
                continue
            gap = x - right
            unit = max(height, last_height)
            latin = re.search("[a-zA-Z0-9]$", line) and re.match("[a-zA-Z0-9]", word)
            if line and (gap > .64 * unit or (latin and gap > .21 * unit)):
                line += " "
            line += word
            right, last_height = x + width, height
            scores.extend([score] * len(word))
        if not scores:
            continue
        confidence = statistics.mean(scores)
        if confidence < 40 or not re.search("[一-龠ぁ-んァ-ンa-zA-Z0-9]", line):
            continue
        if confidence < 65 and (len(line) < 4 or not re.search("[一-龠ぁ-んァ-ン0-9]", line)):
            continue
        if confidence < 75 and re.search(r"(.)\1{5,}", line):
            continue
        if line.count("|") + line.count("_") > len(line) * .35:
            continue
        result.append(re.sub(r"(?<=[一-龠ァ-ヶぁ-ん]) (?=[一-龠ァ-ヶぁ-ん])", "", line))
        weight += (confidence - 40) * len(scores)
    return "\n".join(result), weight


def _read(image: bytes, mode: int, best: Path | None) -> tuple[str, float]:
    language = ["--tessdata-dir", str(best), "-l", "jpn"] if best else ["-l", "jpn+eng"]
    run = subprocess.run(
        ["tesseract", "stdin", "stdout", *language, "--dpi", "180", "--psm", str(mode), "-c", "tessedit_create_tsv=1"],
        env={**os.environ, "OMP_THREAD_LIMIT": "1"}, input=image, capture_output=True, check=True, timeout=90,
    )
    if not run.stdout.startswith(b"level\t"):
        raise ValueError("missing tesseract TSV")
    return clean_tsv(run.stdout.decode())


def recognize(pdf: Path, page: int) -> str:
    image = _render(pdf, page)
    grid = _without_grid(image)
    if grid:
        text, _ = _read(grid, 6, BEST)
        if len(text) > 50 and JAPANESE.search(text):
            return text
    text, score = _read(image, 3, BEST)
    if len(text) < 30 or score < 20 * len(text) or not JAPANESE.search(text):
        header, size, depth, pixels = image.split(b"\n", 3)
        bw = bytes(0 if i < 125 else 255 for i in range(256))
        contrast = b"\n".join((header, size, depth, pixels.translate(bw)))
        fallback, weight = _read(contrast, 6, None)
        if weight > score:
            text = fallback
    return text
