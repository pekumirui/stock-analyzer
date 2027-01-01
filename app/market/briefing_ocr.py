from __future__ import annotations

import os
import re
import statistics
import subprocess
from collections import defaultdict
from pathlib import Path

import numpy as np

from app.market.briefing_cells import Cell, cells
from app.market.briefing_text import norm_text

BEST = Path("/usr/local/share/stock-analyzer/tessdata")
JAPANESE = re.compile("[一-龠ァ-ヶぁ-ん]")


def _render(pdf: Path, page: int, size: int = 2350) -> bytes:
    return subprocess.run(
        [
            "pdftoppm",
            "-f",
            str(page),
            "-l",
            str(page),
            "-scale-to",
            str(size),
            "-singlefile",
            "-gray",
            str(pdf.resolve()),
        ],
        capture_output=True,
        check=True,
        timeout=45,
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
        for row in np.flatnonzero(mask.sum(axis=1) > view.shape[1] * 0.14):
            edges = np.flatnonzero(np.diff(np.r_[False, mask[row], False]))
            for start, stop in edges.reshape(-1, 2):
                if stop - start > 100:
                    view[row, start:stop] = 255
                    lines.append(row)
        counts.append(
            sum(1 for i, n in enumerate(lines) if not i or n > lines[i - 1] + 2)
        )
    if min(counts) < 3 or max(counts) < 7:
        return None
    return b"P5\n" + size + b"\n255\n" + gray.tobytes()


def _table_cells(pdf: Path, page: int) -> list[Cell]:
    try:
        image = _render(pdf, page, 4000)
    except subprocess.SubprocessError:
        return []
    _, size, _, pixels = image.split(b"\n", 3)
    width, height = map(int, size.split())
    gray = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width)
    scale = 2350 / 4000
    return [
        Cell(
            *(round(v * scale) for v in (c.x, c.y, c.right, c.bottom)),
            c.value,
            c.has_unit,
        )
        for c in cells(gray)
    ]


def _confirm_units(tsv: str, amounts: list[Cell]) -> str:
    lines = tsv.splitlines()
    for i in range(1, len(lines) - 1):
        number = lines[i].split("\t", 11)
        if len(number) != 12 or number[0] != "5" or not number[-1][:1].isdigit():
            continue
        sign, unit = (lines[j].split("\t", 11) for j in (i - 1, i + 1))
        if not (len(sign) == len(unit) == 12 and sign[:5] == number[:5] == unit[:5]):
            continue
        if len(sign[-1]) != 1 or sign[-1].isdigit() or not JAPANESE.match(unit[-1]):
            continue
        for c in amounts:
            if (
                number[-1] == c.value[1:]
                and c.y <= int(number[7]) + int(number[9]) / 2 <= c.bottom
                and abs(int(sign[6]) - c.x) < (c.bottom - c.y) * 0.35
                and c.x < int(number[6]) < c.right <= int(unit[6]) + 5
            ):
                lines[i - 1] = ""
                number[-1] = c.value
                lines[i] = "\t".join(number)
                break
    return "\n".join(lines)


def clean_tsv(tsv: str, numeric: list[Cell] | None = None) -> tuple[str, float]:
    lines = defaultdict(list)
    positions = {}
    rows = defaultdict(list)
    if numeric:
        amounts = [c for c in numeric if c.has_unit]
        if amounts:
            tsv = _confirm_units(tsv, amounts)
    for cell in sorted(numeric or [], key=lambda c: c.y + c.bottom):
        if cell.has_unit:
            continue
        center = (cell.y + cell.bottom) / 2
        height = cell.bottom - cell.y
        key = next(reversed(rows), center)
        if center - key > height * 0.45:
            key = center
        rows[key].append(cell)
        positions[key] = key
        lines[key].append((cell.value, 100, cell.x, cell.right - cell.x, height, True))
    for row in tsv.splitlines():
        cols = row.split("\t", 11)
        if len(cols) != 12 or cols[0] != "5":
            continue
        token = norm_text(cols[-1])
        if token:
            x, y, width, height = map(int, cols[6:10])
            key = tuple(cols[2:5])
            center = y + height / 2
            if rows:
                nearest = min(rows, key=lambda r: abs(center - r))
                row_cells = rows[nearest]
                if abs(nearest - center) <= 0.65 * (
                    row_cells[0].bottom - row_cells[0].y
                ):
                    if any(c.x <= x + width / 2 < c.right for c in row_cells):
                        continue
                    if (
                        not re.search(r"\d", token)
                        or abs(nearest - center) <= 0.65 * height
                    ):
                        key = nearest
                positions.setdefault(key, center)
            lines[key].append((token, float(cols[10]), x, width, height, False))
    result = []
    weight = 0.0
    for key in sorted(lines, key=positions.get) if rows else lines:
        words = lines[key]
        if rows:
            words.sort(key=lambda item: item[2])
        previous_cell = False
        line = ""
        scores = []
        right = last_height = 0
        for word, score, x, width, height, is_cell in words:
            if score < 18 and len(word) > 4 and not JAPANESE.search(word):
                continue
            if word in ("|", "[", "]", "_") and score < 60:
                continue
            gap = x - right
            unit = max(height, last_height)
            latin = re.search("[a-zA-Z0-9]$", line) and re.match("[a-zA-Z0-9]", word)
            if line and (
                is_cell
                or previous_cell
                or gap > 0.64 * unit
                or (latin and gap > 0.21 * unit)
            ):
                line += " "
            previous_cell = is_cell
            line += word
            right, last_height = x + width, height
            scores.extend([score] * len(word))
        if not scores:
            continue
        confidence = statistics.mean(scores)
        if confidence < 40 or not re.search("[一-龠ぁ-んァ-ンa-zA-Z0-9]", line):
            continue
        if confidence < 65 and (
            len(line) < 4 or not re.search("[一-龠ぁ-んァ-ン0-9]", line)
        ):
            continue
        if confidence < 75 and re.search(r"(.)\1{5,}", line):
            continue
        if line.count("|") + line.count("_") > len(line) * 0.35:
            continue
        result.append(re.sub(r"(?<=[一-龠ァ-ヶぁ-ん]) (?=[一-龠ァ-ヶぁ-ん])", "", line))
        weight += (confidence - 40) * len(scores)
    return "\n".join(result), weight


def _read(image: bytes, mode: int, best: Path | None) -> str:
    language = ["--tessdata-dir", str(best), "-l", "jpn"] if best else ["-l", "jpn+eng"]
    run = subprocess.run(
        [
            "tesseract",
            "stdin",
            "stdout",
            *language,
            "--dpi",
            "180",
            "--psm",
            str(mode),
            "-c",
            "tessedit_create_tsv=1",
        ],
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        input=image,
        capture_output=True,
        check=True,
        timeout=90,
    )
    if not run.stdout.startswith(b"level\t"):
        raise ValueError("missing tesseract TSV")
    return run.stdout.decode()


def _select(image: bytes) -> tuple[str, str]:
    grid = _without_grid(image)
    if grid:
        tsv = _read(grid, 6, BEST)
        text, _ = clean_tsv(tsv)
        if len(text) > 50 and JAPANESE.search(text):
            return tsv, text
    tsv = _read(image, 3, BEST)
    text, score = clean_tsv(tsv)
    if len(text) < 30 or score < 20 * len(text) or not JAPANESE.search(text):
        header, size, depth, pixels = image.split(b"\n", 3)
        bw = bytes(0 if i < 125 else 255 for i in range(256))
        contrast = b"\n".join((header, size, depth, pixels.translate(bw)))
        retry = _read(contrast, 6, None)
        fallback, weight = clean_tsv(retry)
        if weight > score:
            return retry, fallback
    return tsv, text


def recognize(pdf: Path, page: int) -> str:
    tsv, text = _select(_render(pdf, page))
    if len(re.findall(r"\t[^\t\n]*\d{2}[^\t\n]*$", tsv, re.M)) < 6:
        return text
    numeric = _table_cells(pdf, page)
    return clean_tsv(tsv, numeric)[0] if numeric else text
