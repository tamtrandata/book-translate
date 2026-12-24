"""Formulas printed with drawn brackets and bars.

Some publisher PDFs (O'Reilly's MathML output among them) draw the ( ) and | of inline formulas as
small vector curves and lines, not as text. BabelDOC reads only text, so a translator is shown
"p A B" for "p(A|B)", and BabelDOC moves the words but leaves the strokes where they were, over
the translated words. This module reads the strokes with PyMuPDF, puts each one back into the text of
the paragraph it sits in, and erases the strokes of translated paragraphs from a copy of the PDF, so
the translated formula is printed as text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable

import pymupdf

from .placeholders import PLACEHOLDER
from .pdflock import one_at_a_time

# Size limits of a drawn bracket or bar, in points, measured on O'Reilly's Think Bayes.
MIN_HEIGHT, MAX_HEIGHT, MAX_BRACKET_WIDTH, MAX_BAR_WIDTH = 5, 24, 4.5, 1.6
# A stroke counts as inside a paragraph's block when it fits the block grown by this much: a bracket
# is taller than the line it brackets.
BLOCK_GROW = (-3, -2, 3, 2)
ERASE_GROW = 0.3  # redaction rectangle around a stroke, so its edges go with it
MONO_SHARE = 0.6  # a block is code when this share of its characters is monospaced
MONO_NAME = re.compile(r"mono|courier|consolas|menlo|typewriter|cmtt|lucidaconsole|inconsolata", re.I)
MONOSPACED_FLAG = 8  # PyMuPDF span flag
MIN_PITCH_LETTERS, MAX_PITCH_SPREAD = 20, 1.1  # fixed pitch: widest letter at most 10% wider than the narrowest

# Private characters mark inserted strokes until the formulas are measured.
_MARK = {"(": "", ")": "", "|": ""}
_UNMARK = {v: k for k, v in _MARK.items()}


@dataclass(frozen=True)
class Stroke:
    page: int  # 0-based
    rect: tuple[float, float, float, float]
    char: str  # ( ) or |


@dataclass(frozen=True)
class Printed:
    """What one paragraph looks like on the page, as far as the PDF's text and strokes tell."""
    text: str | None = None  # paragraph text with its strokes put back; None when none was
    formulas: tuple[str, ...] = ()  # each formula as printed, e.g. p(A|B)
    strokes: tuple[Stroke, ...] = ()  # the strokes that went into `text`
    standalone: str | None = None  # "formula" when only formulas are printed, "code" for a block of code
    inexact: bool = False  # a stroke had to move past a placeholder, so a formula may not read as printed


def classify(drawing: dict) -> str | None:
    """The character a vector drawing stands for: ( ) | or None."""
    r = drawing["rect"]
    if drawing.get("fill") is None or not (MIN_HEIGHT <= r.height <= MAX_HEIGHT) or r.width > MAX_BRACKET_WIDTH:
        return None
    kinds = {it[0] for it in drawing["items"]}
    if kinds <= {"l", "re"} and r.width < MAX_BAR_WIDTH:
        return "|"
    if "c" in kinds:
        points = [p for it in drawing["items"] for p in it[1:] if isinstance(p, pymupdf.Point)]
        mid = (r.y0 + r.y1) / 2
        left = min(points, key=lambda p: p.x)
        # An opening bracket bulges to the left in the middle of its height; a closing one is at its edge.
        return "(" if abs(left.y - mid) < r.height * 0.3 else ")"
    return None


def page_strokes(page: pymupdf.Page) -> list[Stroke]:
    out = []
    for d in page.get_drawings():
        ch = classify(d)
        if ch:
            r = d["rect"]
            out.append(Stroke(page.number, (r.x0, r.y0, r.x1, r.y1), ch))
    return out


@dataclass
class _Char:
    ch: str
    box: tuple[float, float, float, float]
    mono: bool


def _blocks(page: pymupdf.Page) -> list[tuple[tuple[float, float, float, float], list[_Char]]]:
    out = []
    for b in page.get_text("rawdict")["blocks"]:
        if b["type"] != 0:
            continue
        chars = []
        for line in b["lines"]:
            for span in line["spans"]:
                mono = bool(span["flags"] & MONOSPACED_FLAG) or bool(MONO_NAME.search(span["font"]))
                chars += [_Char(c["c"], tuple(c["bbox"]), mono) for c in span["chars"]]
        out.append((tuple(b["bbox"]), chars))
    return out


def _same_box(a, b) -> bool:
    return all(abs(x - y) < 0.5 for x, y in zip(a, b))


def _slot(chars: list[_Char], stroke: Stroke) -> tuple[int, bool]:
    """Where a stroke sits among the block's characters: the index of the character it comes before, and
    whether it took the place of a printed space, which is when no other space is beside it (a drawn
    bracket stands where the PDF kept a space, and a space next to it is a real gap)."""
    x0, y0, x1, y1 = stroke.rect
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    end_of_line = None
    for i, c in enumerate(chars):
        if not (c.box[1] - 1 <= cy <= c.box[3] + 1):
            continue
        if c.ch.isspace() and c.box[0] - 0.5 <= cx <= c.box[2] + 0.5:
            beside = (i > 0 and chars[i - 1].ch.isspace()) or (i + 1 < len(chars) and chars[i + 1].ch.isspace())
            return i, not beside
        if (c.box[0] + c.box[2]) / 2 > cx:
            return i, False
        end_of_line = i + 1
    return (end_of_line if end_of_line is not None else len(chars)), False


def _paragraph_chars(raw: str) -> tuple[str, list[int]]:
    """The characters of a paragraph that are neither blanks nor part of a placeholder, with their positions."""
    masked = bytearray(len(raw))
    for m in PLACEHOLDER.finditer(raw):
        masked[m.start():m.end()] = b"\x01" * (m.end() - m.start())
    idx = [i for i, ch in enumerate(raw) if not ch.isspace() and not masked[i]]
    return "".join(raw[i] for i in idx), idx


def _put_back(raw: str, chars: list[str], marks: list[tuple[int, Stroke, bool]],
              start: int) -> tuple[str, list[Stroke], bool] | None:
    """Insert into `raw` the strokes that fall inside the paragraph that starts at `chars[start]`.

    `chars` are the block's printed characters without blanks; each mark is a stroke with the number of
    those characters before it and whether it stood on a printed space. The paragraph's own characters
    are aligned with the stream because a placeholder stands for printed characters its text lacks.
    The last item is True when a stroke had to go after a placeholder: BabelDOC hides a subscript or an
    equals sign inside one, and no place for the bracket prints the formula as it was.
    """
    pchars, pidx = _paragraph_chars(raw)
    wtext = "".join(chars[start:start + len(pchars) * 2 + 50])
    if not pchars or not wtext:
        return None
    a_of_b = [-1] * len(wtext)
    for a, b, size in SequenceMatcher(None, pchars, wtext, autojunk=False).get_matching_blocks():
        for t in range(size):
            a_of_b[b + t] = a + t
    matched = [b for b, a in enumerate(a_of_b) if a >= 0]
    if len(matched) < max(1, len(pchars) // 2):
        return None
    edits: list[tuple[int, str, bool, Stroke]] = []
    moved = False
    for pos, stroke, on_space in marks:
        rel = pos - start
        if not 0 <= rel <= matched[-1] + 1:
            continue
        # A bracket that closes the previous paragraph or opens the next one stands on the border.
        if (rel == 0 and stroke.char != "(") or (rel == matched[-1] + 1 and stroke.char != ")"):
            continue
        prev = max((b for b in matched if b < rel), default=None)
        nxt = min((b for b in matched if b >= rel), default=None)
        u_before = rel - (prev + 1) if prev is not None else rel
        a_prev = a_of_b[prev] if prev is not None else -1
        a_next = a_of_b[nxt] if nxt is not None else len(pchars)
        if u_before == 0:
            j, after_placeholders = a_prev + 1, False
        else:
            # Beside or inside the printed characters of a placeholder, whose text cannot be cut: the stroke
            # goes after them, near its place; left on the page it would be drawn over the translation.
            j, after_placeholders = a_next, True
            moved = True
        g_start = pidx[j - 1] + 1 if j > 0 else 0
        g_end = pidx[j] if j < len(pidx) else len(raw)
        edits.append((g_end if after_placeholders else g_start, stroke.char, on_space, stroke))
    if not edits:
        return raw, [], False
    text = raw
    # Right to left, so earlier positions stay valid; strokes at one position keep their printed order.
    by_pos: dict[int, list[tuple[str, bool]]] = {}
    for pos, ch, on_space, _ in edits:
        by_pos.setdefault(pos, []).append((ch, on_space))
    for pos in sorted(by_pos, reverse=True):
        group = by_pos[pos]
        left = right = pos
        # A stroke that took the place of a printed space: the blank beside the gap goes, except between a
        # closing bracket and the word after it (p(A) p(B)), which stay apart.
        word_follows = text[right:].lstrip()[:1].isalnum() or text[right:].lstrip()[:1] == "{"
        if any(on for _, on in group) and not (group[-1][0] == ")" and word_follows):
            if right < len(text) and text[right].isspace():
                right += 1
            elif left > 0 and text[left - 1].isspace():
                left -= 1
        text = text[:left] + "".join(_MARK[ch] for ch, _ in group) + text[right:]
    return text, [e[3] for e in edits], moved


_WORD = re.compile(r"[^\W_]|['’]")


def _formulas(marked: str) -> list[str]:
    """Each bracketed formula in the text, from the word before its opening bracket to its closing one."""
    out, stack = [], []
    for i, ch in enumerate(marked):
        if ch == _MARK["("]:
            stack.append(i)
        elif ch == _MARK[")"] and stack:
            start = stack.pop()
            if stack:
                continue  # a formula inside another is part of it
            lo = start
            while lo > 0 and _WORD.match(marked[lo - 1]):
                lo -= 1
            out.append(marked[lo:i + 1])
    return ["".join(_UNMARK.get(c, c) for c in f) for f in out]


def _only_formulas(marked: str) -> bool:
    """True when every letter of the text is inside a formula or just before its opening bracket (the p of
    p(A)): the piece is a formula on a line of its own."""
    outside, depth = [], 0
    for ch in marked:
        if ch == _MARK["("]:
            if not depth:
                outside.append(ch)
            depth += 1
        elif depth:
            depth -= ch == _MARK[")"]
        else:
            outside.append(ch)
    plain = re.sub(r"[^\W\d_]+(?=\ue000)", "", PLACEHOLDER.sub(" ", "".join(outside)))
    return not any(ch.isalpha() for ch in plain)


@one_at_a_time
def read(pdf: Path, paragraphs: list[str], locations: list, *, chinese: bool = False) -> list[Printed | None]:
    """What each paragraph looks like on the page; None for a paragraph the page could not place.

    `locations` is the engine's answer for each paragraph: an object with page (1-based), box and offset, or None.
    """
    result: list[Printed | None] = [None] * len(paragraphs)
    by_page: dict[int, list[int]] = {}
    for i, loc in enumerate(locations):
        if loc is not None:
            by_page.setdefault(loc.page - 1, []).append(i)
    with pymupdf.open(pdf) as doc:
        for pno, indexes in by_page.items():
            page = doc[pno]
            strokes = page_strokes(page)
            blocks = _blocks(page)
            for i in indexes:
                result[i] = _read_one(page, blocks, strokes, paragraphs[i], locations[i], chinese=chinese)
    return result


def _fixed_pitch(letters: list[_Char]) -> bool:
    """True when the letters all have one width: typewriter text. LaTeX's own fonts carry neither a name
    nor a flag that says so; in a proportional font an i and an m differ by a factor of two or three."""
    widths = {}
    for c in letters:
        if c.ch.isalpha():
            widths.setdefault(c.ch, []).append(c.box[2] - c.box[0])
    if sum(len(v) for v in widths.values()) < MIN_PITCH_LETTERS or len(widths) < 6:
        return False
    flat = [w for v in widths.values() for w in v]
    return max(flat) <= MAX_PITCH_SPREAD * min(flat)


def _looks_like_code(letters: list[_Char], *, chinese: bool = False) -> bool:
    if not letters:
        return False
    if sum(c.mono for c in letters) / len(letters) >= MONO_SHARE:
        return True
    if chinese:
        han = sum("\u3400" <= c.ch <= "\u9fff" or "\uf900" <= c.ch <= "\ufaff" for c in letters)
        if han > len(letters) / 2:
            return False
    return _fixed_pitch(letters)


def _read_one(page: pymupdf.Page, blocks, strokes: list[Stroke], raw: str, loc, *, chinese: bool = False) -> Printed:
    block = next((chars for box, chars in blocks if _same_box(box, loc.box)), None)
    if not block:
        return Printed()
    letters = [c for c in block if not c.ch.isspace()]
    if _looks_like_code(letters, chinese=chinese):
        return Printed(standalone="code")
    box = pymupdf.Rect(loc.box) + BLOCK_GROW
    inside = [s for s in strokes if box.contains(pymupdf.Rect(s.rect))]
    if not inside:
        return Printed()
    # The block's printed stream: its characters without blanks, and where each stroke comes in.
    slots = sorted(((_slot(block, s), s) for s in inside), key=lambda t: (t[0][0], t[1].rect[0]))
    chars: list[str] = []
    marks: list[tuple[int, Stroke, bool]] = []
    queue = iter(slots)
    nxt = next(queue, None)
    for i, c in enumerate(block + [None]):
        while nxt is not None and nxt[0][0] <= i:
            marks.append((len(chars), nxt[1], nxt[0][1]))
            nxt = next(queue, None)
        if c is not None and not c.ch.isspace():
            chars.append(c.ch)
    placed = _put_back(raw, chars, marks, _start_in_stream(block, loc.offset))
    if placed is None or not placed[1]:
        return Printed()
    marked, used, moved = placed
    formulas = _formulas(marked)
    text = "".join(_UNMARK.get(c, c) for c in marked)
    kind = "formula" if formulas and _only_formulas(marked) else None
    return Printed(text, tuple(formulas), tuple(used), kind, moved and bool(formulas))


def _start_in_stream(block: list[_Char], offset: int) -> int:
    """Index among the block's characters without blanks where a paragraph starts: `offset` letters and
    digits into the block."""
    seen = n = 0
    for c in block:
        if c.ch.isspace():
            continue
        if seen >= offset:
            return n
        seen += c.ch.isalnum()
        n += 1
    return n


@one_at_a_time
def erase(pdf: Path, out: Path, strokes: dict[int, Iterable[tuple[float, float, float, float]]]) -> None:
    """Copy `pdf` to `out` without the given drawn strokes (page number from 0 -> rectangles).

    Only line art wholly inside a rectangle goes; text and pictures stay.
    """
    with pymupdf.open(pdf) as doc:
        for pno, rects in strokes.items():
            page = doc[pno]
            for r in rects:
                page.add_redact_annot(pymupdf.Rect(r) + (-ERASE_GROW, -ERASE_GROW, ERASE_GROW, ERASE_GROW), fill=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                                  text=pymupdf.PDF_REDACT_TEXT_NONE)
        doc.save(out, garbage=3, deflate=True)
