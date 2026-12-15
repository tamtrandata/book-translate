"""Put paragraphs BabelDOC asked about back into reading order.

BabelDOC does not ask for paragraphs in page order (on the Alice sample, page 3's text came
before page 2's), and gives no position. Context and the joining of cut sentences need the
true order, so each paragraph is located in the PDF's own text by its first characters.
"""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf

from ..paragraphs import OPENING_QUOTES
from ..placeholders import strip_placeholders

PREFIX = 24  # alphanumeric characters used to find a paragraph


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", "", strip_placeholders(text).lower())


def _blocks(pdf: Path) -> list[tuple[int, str, int, tuple[float, float], bool]]:
    """(block number across the book, normalised text, page, (x0, y0), starts with a quote mark)
    in the PDF's own text order."""
    out: list[tuple[int, str, int, tuple[float, float], bool]] = []
    with pymupdf.open(pdf) as doc:
        for pno, page in enumerate(doc):
            for b in page.get_text("blocks"):
                if b[6] == 0:
                    out.append((len(out), _norm(b[4]), pno, (b[0], b[1]), b[4].lstrip()[:1] in OPENING_QUOTES))
    return out


def reading_order(pdf: Path, paragraphs: list[str]) -> list[str]:
    blocks = _blocks(pdf)
    stream = "".join(b[1] for b in blocks)
    starts, pos = [], 0
    for _, t, *_ in blocks:
        starts.append(pos)
        pos += len(t)

    def block_of(offset: int) -> int:
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if starts[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return lo

    placed: dict[int, int] = {}  # paragraph index -> block index
    used: set[int] = set()
    for i, p in enumerate(paragraphs):
        key = _norm(p)[:PREFIX]
        if len(key) < 6:
            continue
        for m in re.finditer(re.escape(key), stream):
            b = block_of(m.start())
            if b not in used:
                placed[i] = b
                used.add(b)
                break

    # A drop cap is a one-letter block at the top-left corner of the block that starts mid-word.
    # It is not always next to it in the PDF's text order (a heading can sit between), so use position.
    for i, p in enumerate(paragraphs):
        letter = _norm(p)
        if i in placed or len(letter) != 1 or not p.strip().isupper():
            continue
        for j, b in sorted(placed.items(), key=lambda kv: kv[1]):
            if not paragraphs[j].lstrip()[:1].islower():
                continue
            _, _, page, (x0, y0), _ = blocks[b]
            cand = next((c for c in blocks if c[1] == letter and c[2] == page and c[0] not in used
                         and abs(c[3][0] - x0) <= 15 and abs(c[3][1] - y0) <= 25), None)
            if cand:
                # Sort key just before its paragraph: a heading between them in the PDF's order does not matter.
                placed[i] = b - 0.5
                used.add(cand[0])
                break

    # BabelDOC hands an opening quote over as a paragraph of its own: it belongs to a located paragraph
    # whose PDF block starts with a quote mark that the paragraph's own text lacks. The marks are
    # identical, so the k-th lone mark simply takes the k-th such block.
    openers = [b for j, b in sorted(placed.items(), key=lambda kv: kv[1])
               if float(b).is_integer() and blocks[b][4] and paragraphs[j].lstrip()[:1] not in OPENING_QUOTES]
    for i, p in enumerate(paragraphs):
        if i not in placed and p.strip() in OPENING_QUOTES and openers:
            placed[i] = openers.pop(0) - 0.5

    # Unlocated paragraphs keep their place after the previous located one. A drop cap (half-block key)
    # never serves as the anchor, so stray fragments cannot land between a big letter and its paragraph.
    keyed: list[tuple[float, int]] = []
    last = -1.0
    for i in range(len(paragraphs)):
        if i in placed:
            key = placed[i]
            if float(key).is_integer():
                last = key
        else:
            last += 0.001
            key = last
        keyed.append((key, i))
    return [paragraphs[i] for _, i in sorted(keyed)]
