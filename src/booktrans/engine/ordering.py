"""Put paragraphs BabelDOC asked about back into reading order.

BabelDOC does not ask for paragraphs in page order (on the Alice sample, page 3's text came
before page 2's), and gives no position. Context and the joining of cut sentences need the
true order, so each paragraph is located in the PDF's own text by its first characters. One PDF
text block can reach BabelDOC as several pieces, so a paragraph claims the stretch of text it
covers, not the whole block.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from pathlib import Path

import pymupdf

from ..paragraphs import OPENING_QUOTES
from ..placeholders import PLACEHOLDER, strip_placeholders

PREFIX = 24  # alphanumeric characters used to find a paragraph


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", "", strip_placeholders(text).lower())


class _Block:
    __slots__ = ("start", "text", "page", "box", "opens_with_quote")

    def __init__(self, start: int, text: str, page: int, box: tuple[float, float, float, float], quote: bool):
        self.start, self.text, self.page, self.box, self.opens_with_quote = start, text, page, box, quote


def _blocks(pdf: Path) -> list[_Block]:
    """Text blocks in the PDF's own order, each with its offset in the book's normalised text stream."""
    out: list[_Block] = []
    pos = 0
    with pymupdf.open(pdf) as doc:
        for pno, page in enumerate(doc):
            for b in page.get_text("blocks"):
                if b[6] == 0:
                    t = _norm(b[4])
                    out.append(_Block(pos, t, pno, (b[0], b[1], b[2], b[3]), b[4].lstrip()[:1] in OPENING_QUOTES))
                    pos += len(t)
    return out


def _place(pdf: Path, paragraphs: list[str]):
    """Where each located paragraph starts in the book's text stream; the blocks and a lookup come with it."""
    blocks = _blocks(pdf)
    stream = "".join(b.text for b in blocks)
    taken = bytearray(len(stream))  # characters of the stream a paragraph already covers
    starts = [b.start for b in blocks]

    def block_at(offset: int) -> _Block:
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if starts[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return blocks[lo]

    def claim(offset: int, length: int) -> None:
        taken[offset:offset + length] = b"\x01" * len(taken[offset:offset + length])

    def find(key: str, wanted_end: set[int] | None = None) -> int | None:
        for m in re.finditer(re.escape(key), stream):
            if taken[m.start()]:
                continue
            if wanted_end is None or m.start() + len(key) in wanted_end:
                return m.start()
        return None

    placed: dict[int, float] = {}  # paragraph index -> offset in the stream
    lengths: dict[int, int] = {}  # paragraph index -> characters of the stream it covers
    for i, p in enumerate(paragraphs):
        norm = _norm(p)
        if len(norm) < 6:
            continue
        at = find(norm[:PREFIX])
        if at is None and PLACEHOLDER.search(p):
            # A placeholder stands for printed characters the paragraph's text lacks ('p(vanilla|Bowl 1)=3/4'
            # reads 'p vanilla Bowl {v1}/ 4'), so only the words before the first placeholder can match.
            head = _norm(PLACEHOLDER.split(p)[0])
            if len(head) >= 6:
                at = find(head[:PREFIX])
                norm = head
        if at is not None:
            placed[i] = at
            claim(at, len(norm))
            lengths[i] = len(norm)

    # A short piece (BabelDOC cuts blocks anywhere, e.g. '"Ta' | 'ke some more tea') belongs directly
    # before the located paragraph whose text it runs into.
    for i, p in enumerate(paragraphs):
        norm = _norm(p)
        if i in placed or not 2 <= len(norm) < 6:
            continue
        at = find(norm, {int(o) for o in placed.values()})
        if at is not None:
            placed[i] = at
            claim(at, len(norm))
            lengths[i] = len(norm)

    # A drop cap is a one-letter block beside the first lines of the paragraph that starts mid-word.
    # The paragraph's left edge sits anywhere from the letter's left edge to just past its right edge
    # (a body of three lines or fewer sits wholly beside the letter), so compare with the letter's box.
    for i, p in enumerate(paragraphs):
        letter = _norm(p)
        if i in placed or len(letter) != 1 or not p.strip().isupper():
            continue
        for j, off in sorted(placed.items(), key=lambda kv: kv[1]):
            if not paragraphs[j].lstrip()[:1].islower():
                continue
            body = block_at(int(off))
            if int(off) != body.start:
                continue  # a later piece of its block is not the paragraph that opens beside a letter
            cand = next((c for c in blocks if c.text == letter and c.page == body.page and not taken[c.start]
                         and c.box[0] - 5 <= body.box[0] <= c.box[2] + 15 and abs(c.box[1] - body.box[1]) <= 25), None)
            if cand:
                # Sort just before its paragraph: a heading between them in the PDF's order does not matter.
                placed[i] = off - 0.5
                claim(cand.start, len(cand.text))
                break

    # BabelDOC hands an opening quote over as a paragraph of its own: it belongs to the first piece of a
    # PDF block that starts with a quote mark which that piece's own text lacks. The marks are identical,
    # so the k-th lone mark simply takes the k-th such block.
    openers = []
    for j, off in sorted(placed.items(), key=lambda kv: kv[1]):
        if float(off).is_integer() and block_at(int(off)).start == off and block_at(int(off)).opens_with_quote \
                and paragraphs[j].lstrip()[:1] not in OPENING_QUOTES:
            openers.append(off)
    for i, p in enumerate(paragraphs):
        if i not in placed and p.strip() in OPENING_QUOTES and openers:
            placed[i] = openers.pop(0) - 0.5

    return blocks, placed, block_at, lengths, taken


def reading_order(pdf: Path, paragraphs: list[str]) -> list[str]:
    _, placed, _, _, _ = _place(pdf, paragraphs)
    # Unlocated paragraphs keep their place after the previous located one. A drop cap (half-offset key)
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


@dataclass(frozen=True)
class Location:
    page: int  # 1-based
    box: tuple[float, float, float, float]  # the PDF text block the paragraph sits in, in points
    offset: int = 0  # where the paragraph starts in the block's text, counted in letters and digits
    length: int = 0  # letters and digits of the block's text the paragraph covers
    interrupted: bool = False  # a text block no paragraph holds (a displayed formula, code) lies between this
    # paragraph and the next one on the same page: a sentence that goes on after it was cut there


def locate(pdf: Path, paragraphs: list[str]) -> list[Location | None]:
    """Page and block of each paragraph, in the order given (None where the text cannot be found)."""
    blocks, placed, block_at, lengths, taken = _place(pdf, paragraphs)
    out: list[Location | None] = []
    where: list[int | None] = []  # index of each paragraph's block
    for i in range(len(paragraphs)):
        if i not in placed:
            out.append(None)
            where.append(None)
            continue
        b = block_at(math.ceil(placed[i]))  # a drop cap or opening quote sorts half a character early
        out.append(Location(b.page + 1, b.box, max(0, math.ceil(placed[i]) - b.start), lengths.get(i, 0)))
        where.append(blocks.index(b))

    def unheld(k: int) -> bool:
        b = blocks[k]
        return bool(b.text) and sum(taken[b.start:b.start + len(b.text)]) < len(b.text) / 2

    for i in range(len(paragraphs) - 1):
        a, c = where[i], where[i + 1]
        if a is not None and c is not None and a < c and blocks[a].page == blocks[c].page \
                and any(unheld(k) for k in range(a + 1, c)):
            out[i] = replace(out[i], interrupted=True)
    return out
