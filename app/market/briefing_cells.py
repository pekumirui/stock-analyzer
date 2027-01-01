from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache

import numpy as np
from PIL import Image, ImageDraw, ImageFont


@dataclass(frozen=True)
class Cell:
    x: int
    y: int
    right: int
    bottom: int
    value: str
    has_unit: bool = False


def _runs(mask):
    return np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2).tolist()


def _trim(mask):
    rows = np.flatnonzero(mask.any(axis=1))
    if not len(rows):
        return None
    return mask[rows[0] : rows[-1] + 1]


def _feature(mask):
    img = Image.fromarray(mask.astype("uint8") * 255)
    return (
        np.asarray(
            img.resize((14, 20), Image.Resampling.BILINEAR), dtype=np.float32
        ).ravel()
        / 255
    )


@cache
def _templates():
    fonts = [ImageFont.load_default(size=48)]
    for name in [
        "LiberationSans-Regular",
        "LiberationSans-Bold",
        "LiberationSerif-Regular",
        "DejaVuSans",
    ]:
        try:
            fonts.append(ImageFont.truetype(name + ".ttf", 48))
        except OSError:
            continue
    features = []
    for font in fonts:
        for ch in "0123456789%":
            im = Image.new("L", (80, 80))
            ImageDraw.Draw(im).text((5, 5), ch, font=font, fill=255)
            ink = np.asarray(im) >= 128
            features.append(_feature(_trim(ink[:, ink.any(axis=0)])))
    return np.array(features)


def _digit(mask):
    feature = _feature(mask)
    losses = np.abs(_templates() - feature).mean(axis=1).reshape(-1, 11).min(axis=0)
    first, second = losses.argsort()[:2]
    if losses[first] > 0.255 or losses[second] - losses[first] < 0.018:
        return None
    return "0123456789%"[first]


def _prefix(mask):
    h, w = mask.shape
    if h < 3 and w < 5:
        return None
    if h < w * 0.3 and mask.mean() > 0.72:
        return "-"
    if h < 5 or not 0.65 < h / w < 1.3:
        return None
    top, mid, bottom = (part.mean() for part in np.array_split(mask, 3))
    spans = [np.flatnonzero(part.any(axis=0)) for part in np.array_split(mask, 5)]
    if (
        all(len(span) for span in spans)
        and mask.sum(axis=1)[-max(1, h // 8) :].max() >= w * 0.8
    ):
        widths = [int(span[-1] - span[0] + 1) / w for span in spans]
        if (
            widths[0] < 0.42
            and 0.38 < widths[2] < 0.81
            and all(a < b for a, b in zip(widths, widths[1:]))
        ):
            return "▲" if mid > 0.35 and bottom > 0.6 else "△"
    if (
        mid > 0.32
        and top < 0.29
        and bottom < 0.29
        and mask[:, w // 2].sum() >= 0.85 * h
        and mask[h // 2].sum() >= 0.85 * w
    ):
        return "+"
    return None


def _number(mask):
    glyphs = []
    bottoms = []
    for left, right in _runs(mask.any(axis=0)):
        glyph = _trim(mask[:, left:right])
        if glyph.size > 2:
            glyphs.append(glyph)
            bottoms.append(int(np.flatnonzero(mask[:, left:right].any(axis=1))[-1]))
    if not 1 <= len(glyphs) <= 18:
        return None
    height = max(g.shape[0] for g in glyphs)
    if height < 11:
        return None
    value = ""
    for i, glyph in enumerate(glyphs):
        h, w = glyph.shape
        if i == 0 and len(glyphs) > 1 and (w >= height * 0.65 or h < height * 0.38):
            sign = _prefix(glyph)
            if sign:
                value += sign
                continue
        if h < height * 0.56 and w < height * 0.32:
            baseline = np.median(
                [
                    bottom
                    for bottom, g in zip(bottoms, glyphs)
                    if g.shape[0] > height * 0.75
                ]
            )
            if bottoms[i] < baseline - height * 0.15:
                return None
            value += (
                "," if h > 1.36 * w or bottoms[i] > baseline + height * 0.10 else "."
            )
        elif 0.78 <= h / height and 0.15 <= w / h <= 1.4:
            digit = _digit(glyph)
            if digit is None:
                return None
            value += digit
        else:
            return None
    if re.fullmatch(r"[▲△+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?", value):
        return value
    return None


def _rules(gray):
    dark = gray < 225
    return [
        (a, b)
        for a, b in _runs(dark.mean(axis=1) > 0.36)
        if any(r - l > gray.shape[1] * 0.24 for l, r in _runs(dark[(a + b) // 2]))
    ]


def _signed_amount(mask):
    runs = _runs(mask.any(axis=0))
    if not 3 <= len(runs) <= 18:
        return None
    start, end = runs[0]
    if _prefix(_trim(mask[:, start:end])) not in ("+", "△", "▲"):
        return None
    for _, stop in reversed(runs[1:-1]):
        value = _number(mask[:, :stop])
        if value and value[0] in "+△▲":
            return start, stop, value
    return None


def _ruled(gray):
    output = []
    lines = _rules(gray)
    for (_, top), (bottom, _) in zip(lines, lines[1:]):
        if not 14 <= bottom - top <= gray.shape[0] * 0.16:
            continue
        band = gray[top:bottom]
        vertical = [
            (l, r) for l, r in _runs((band < 225).mean(axis=0) > 0.91) if r - l < 16
        ]
        if len(vertical) < 4:
            continue
        row = []
        amounts = []
        for (_, left), (right, _) in zip(vertical, vertical[1:]):
            if right - left < 20:
                continue
            segment = band[:, left:right]
            mask = segment < 135
            for y1, y2 in _runs(mask.any(axis=1)):
                if y2 - y1 < 11:
                    continue
                value = _number(mask[y1:y2])
                if value:
                    row.append(Cell(left, top + y1, right, top + y2, value))
                elif amount := _signed_amount(mask[y1:y2]):
                    start, stop, value = amount
                    amounts.append(
                        Cell(left + start, top + y1, left + stop, top + y2, value, True)
                    )
        if len({c.x for c in row}) >= 2:
            output.extend(row)
        output.extend(amounts)
    return output


def _unruled(gray):
    ink = gray < 140
    for mask in [ink, ink.T]:
        for y in np.flatnonzero(mask.sum(axis=1) > 100):
            for l, r in _runs(mask[y]):
                if r - l > 100:
                    mask[y, l:r] = False
    out = _bands(ink, 0)
    if len(out) < 6:
        width = gray.shape[1]
        for left, right in ((0, width // 2), (width // 2, width)):
            out.extend(_bands(ink[:, left:right], left))
    return out if len(out) >= 6 else []


def _bands(ink, offset):
    out = []
    for top, bottom in _runs(ink.any(axis=1)):
        h = bottom - top
        if not 16 <= h <= 105:
            continue
        row = ink[top:bottom]
        seg = []
        for l, r in _runs(row.any(axis=0)):
            if seg and l - seg[-1][1] < h * 0.48:
                seg[-1][1] = r
            else:
                seg.append([l, r])
        cells = []
        for l, r in seg:
            if r - l < h or l < h * 0.5 or ink.shape[1] - r < h * 0.5:
                continue
            v = _number(row[:, l:r])
            if v and len(v) >= 3:
                cells.append(Cell(l + offset, top, r + offset, bottom, v))
        if len(cells) >= 2 and any(re.search("[.,%]", c.value) for c in cells):
            out += cells
    return out


def cells(gray: np.ndarray) -> list[Cell]:
    ruled = _ruled(gray)
    output = list(ruled)
    for c in _unruled(gray):
        if not any(
            other.x < c.right
            and other.right > c.x
            and other.y < c.bottom
            and other.bottom > c.y
            for other in output
        ):
            output.append(c)
    return output
