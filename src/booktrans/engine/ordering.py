"""Put paragraphs BabelDOC asked about back into reading order.

BabelDOC does not ask for paragraphs in page order (on the Alice sample, page 3's text came
before page 2's), and gives no position. Context and the joining of cut sentences need the
true order, so each paragraph is located in the PDF's own text by its first characters.
"""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf

from ..placeholders import strip_placeholders

PREFIX = 24  # alphanumeric characters used to find a paragraph


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", "", strip_placeholders(text).lower())


def _blocks(pdf: Path) -> list[tuple[int, str]]:
    """(block number across the whole book, normalised text) in the PDF's own text order."""
    out: list[tuple[int, str]] = []
    with pymupdf.open(pdf) as doc:
        for page in doc:
            for b in page.get_text("blocks"):
                if b[6] == 0:
                    out.append((len(out), _norm(b[4])))
    return out


def reading_order(pdf: Path, paragraphs: list[str]) -> list[str]:
    blocks = _blocks(pdf)
    stream = "".join(t for _, t in blocks)
    starts, pos = [], 0
    for _, t in blocks:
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

    # A drop cap is a one-letter block just before the block that starts mid-word.
    for i, p in enumerate(paragraphs):
        letter = _norm(p)
        if i in placed or len(letter) != 1 or not p.strip().isupper():
            continue
        for j, b in sorted(placed.items(), key=lambda kv: kv[1]):
            nxt = paragraphs[j].lstrip()
            if nxt[:1].islower() and b > 0 and blocks[b - 1][1] == letter and (b - 1) not in used:
                placed[i] = b - 1
                used.add(b - 1)
                break

    # Unlocated paragraphs keep their place relative to the previous located one.
    keyed: list[tuple[float, int]] = []
    last = -1.0
    for i in range(len(paragraphs)):
        last = placed[i] if i in placed else last + 0.001
        keyed.append((last, i))
    return [paragraphs[i] for _, i in sorted(keyed)]
