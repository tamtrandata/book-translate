"""Take a symbol off a page when the translated text prints over it."""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf

from ..pdflock import one_at_a_time

# Symbol fonts whose glyphs are pictures (a pencil, a bullet) with no letter behind them. Plain "Symbol" is left
# out: it also carries Greek letters and mathematical signs that a translation keeps.
DINGBAT_FONT = re.compile(r"wingdings|webdings|dingbats", re.IGNORECASE)

# Where a glyph of the source and the same glyph of the render may differ, in points.
SAME_PLACE = 0.5

# BabelDOC's writer sets each glyph with a text matrix of its own, a text object wrapping a single glyph in a
# page it passes through and one wrapping a whole run in a page it typesets:
#   BT /C2_2 13.98 Tf 1 0 0 1 120.9 46.1603 Tm <0022> Tj ET
#   /zadb 14 Tf 1 0 0 1 120.9 47 Tm <22> Tj
# so the font a glyph is drawn in is the last one set before it, and only the glyph's own operators are cut out;
# the font it set stays, which the glyphs after it may rely on.
FONT_SET = rb"/(?P<font>[^\s/\[\]<>()]+)\s+[-\d.]+\s+Tf"
GLYPH = (rb"(?<![\d.])1 0 0 1\s+(?P<x>-?[\d.]+)\s+(?P<y>-?[\d.]+)\s+Tm\s+"
         rb"(?:<[0-9A-Fa-f\s]*>|\((?:[^()\\]|\\.)*\))\s*Tj\s*")
OPERATION = re.compile(FONT_SET + rb"|" + GLYPH)


def _near(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return abs(a[0] - b[0]) <= SAME_PLACE and abs(a[1] - b[1]) <= SAME_PLACE


def overprinted(page: pymupdf.Page) -> list[tuple[float, float]]:
    """The origin of each symbol glyph of the page that the middle of a letter, a digit or a mark lies in."""
    symbols, others = [], []
    for block in page.get_text("rawdict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                dingbat = bool(DINGBAT_FONT.search(span["font"]))
                for char in span["chars"]:
                    if char["c"].isspace():
                        continue
                    x0, y0, x1, y1 = char["bbox"]
                    if dingbat:
                        symbols.append((char["bbox"], char["origin"]))
                    else:
                        others.append(((x0 + x1) / 2, (y0 + y1) / 2))
    return [origin for (x0, y0, x1, y1), origin in symbols
            if any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in others)]


@one_at_a_time
def drop_overprinted_symbols(source: Path, rendered: Path, pages: list[int]) -> int:
    """Take each symbol out of `rendered` that its translated text prints over and the source page did not.

    The layout model may draw a symbol of the page (the pencil in front of a footer's title) as a region of its
    own that is no text, so BabelDOC leaves the symbol where it was while the translated paragraph beside it, longer
    than the source, grows through it. The symbol is a picture with no words to translate, so it is the one given
    up. A symbol that the source already had text over, a decoration for one, is left. Returns how many were taken."""
    with pymupdf.open(source) as before_doc:
        before = {number: overprinted(before_doc[number - 1]) for number in pages}
    taken = 0
    with pymupdf.open(rendered) as doc:
        for number in pages:
            page = doc[number - 1]
            to_pdf = ~page.transformation_matrix
            doomed = [tuple(pymupdf.Point(*origin) * to_pdf) for origin in overprinted(page)
                      if not any(_near(origin, old) for old in before[number])]
            if not doomed:
                continue
            fonts = {name for _, _, _, base, name, *_ in page.get_fonts(full=True) if DINGBAT_FONT.search(base)}

            font = None

            def drop(match):
                nonlocal font, taken
                if match["font"] is not None:
                    font = match["font"].decode("latin-1")
                    return match.group(0)
                if font in fonts and any(_near((float(match["x"]), float(match["y"])), at) for at in doomed):
                    taken += 1
                    return b""
                return match.group(0)

            for xref in page.get_contents():
                stream = doc.xref_stream(xref)
                kept = OPERATION.sub(drop, stream)
                if kept != stream:
                    doc.update_stream(xref, kept)
        if taken:
            copy = rendered.with_name(rendered.name + ".tmp")
            doc.save(copy, deflate=True)
    if taken:
        copy.replace(rendered)
    return taken
