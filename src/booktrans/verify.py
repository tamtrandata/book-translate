"""Checks on a rendered PDF: text that overlaps other text, and source text left behind."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .checks import _sentence_untranslated
from .formulas import page_strokes
from .languages import Pair
from .pdflock import one_at_a_time

OVERLAP_FRACTION = 0.3  # share of the smaller line's area covered by another line


@dataclass
class StrokeOverText:
    page: int
    char: str  # the bracket or bar the stroke draws
    over: str  # the text it covers


@dataclass
class Overlap:
    page: int
    a: str
    b: str


def _lines(page: pymupdf.Page) -> list[tuple[pymupdf.Rect, str]]:
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            text = "".join(s["text"] for s in line["spans"]).strip()
            if text:
                out.append((pymupdf.Rect(line["bbox"]), text))
    return out


@one_at_a_time
def find_overlaps(pdf: Path) -> list[Overlap]:
    """Pairs of lines (from any blocks, one block included) whose boxes cover each other: text over text."""
    found: list[Overlap] = []
    with pymupdf.open(pdf) as doc:
        for pno in range(len(doc)):
            lines = _lines(doc[pno])
            for i, (ra, ta) in enumerate(lines):
                for rb, tb in lines[i + 1:]:
                    inter = ra & rb
                    if inter.is_empty:
                        continue
                    smaller = min(ra.get_area(), rb.get_area())
                    if smaller > 0 and inter.get_area() / smaller > OVERLAP_FRACTION:
                        found.append(Overlap(pno + 1, ta, tb))
    return found


@one_at_a_time
def leftover_source_lines(pdf: Path, pair: Pair) -> list[tuple[int, str]]:
    """Lines that still read as the source language in the translated PDF."""
    out = []
    with pymupdf.open(pdf) as doc:
        for pno, page in enumerate(doc):
            for _, text in _lines(page):
                if _sentence_untranslated(text, pair):
                    out.append((pno + 1, text))
    return out


@one_at_a_time
def text_of(pdf: Path, sort: bool = False) -> str:
    with pymupdf.open(pdf) as doc:
        return "\n".join(p.get_text(sort=sort) for p in doc)


MAX_SHRINK = 0.15  # approved plan: font size may shrink at most 15% before a paragraph is flagged


@dataclass
class Shrink:
    page: int
    text: str
    ratio: float  # 0.2 means the translated text is 20% smaller than the original


def _block_sizes(page: pymupdf.Page) -> list[tuple[pymupdf.Rect, float, str]]:
    out = []
    for block in page.get_text("dict")["blocks"]:
        sizes = [s["size"] for ln in block.get("lines", []) for s in ln["spans"] if s["text"].strip()]
        if sizes:
            text = " ".join(s["text"] for ln in block["lines"] for s in ln["spans"]).strip()
            out.append((pymupdf.Rect(block["bbox"]), sum(sizes) / len(sizes), text))
    return out


@one_at_a_time
def font_shrinks(original: Path, translated: Path) -> list[Shrink]:
    """Paragraph boxes whose translated text is set more than MAX_SHRINK smaller than the original.

    BabelDOC chooses the size; this measures it afterwards by pairing each output block with the
    original block it overlaps most, so a stronger shrink is flagged for the owner instead of passing.
    """
    found: list[Shrink] = []
    with pymupdf.open(original) as a, pymupdf.open(translated) as b:
        for i in range(len(b)):
            src = _block_sizes(a[i])
            for rect, size, text in _block_sizes(b[i]):
                best = max(src, key=lambda s: (s[0] & rect).get_area(), default=None)
                if best is None or (best[0] & rect).get_area() < 0.5 * min(best[0].get_area(), rect.get_area()):
                    continue
                ratio = 1 - size / best[1]
                if ratio > MAX_SHRINK:
                    found.append(Shrink(i + 1, text[:40], ratio))
    return found


@one_at_a_time
def missing_translations(pdf: Path, translations: dict[str, str]) -> list[str]:
    """Translations whose ending cannot be found in the rendered PDF: text that was cut off."""
    import re

    def norm(t: str) -> str:
        return re.sub(r"[\W_]+", "", t.lower())

    # A page rebuilt over a scan stores the letters of neighbouring paragraphs in turns, so the stored order alone
    # loses paragraphs that are all there; reading the page from top to bottom finds them.
    stream, by_position = norm(text_of(pdf)), norm(text_of(pdf, sort=True))
    missing = []
    for src, dst in translations.items():
        n = norm(re.sub(r"\{\s*v\s*\d+\s*\}|<\s*/?\s*style[^>]*>", " ", dst))
        if len(n) >= 20 and n[-15:] not in stream and n[-15:] not in by_position:
            missing.append(dst[-40:])
    return missing


@one_at_a_time
def strokes_over_text(pdf: Path) -> list[StrokeOverText]:
    """Drawn brackets and bars (formulas that print them as lines, not letters) that cover a letter.

    A stroke in the original sits in the gap a printed space leaves; after translation, one the
    translated text no longer accounts for lands on the words that moved there.
    """
    found: list[StrokeOverText] = []
    with pymupdf.open(pdf) as doc:
        for page in doc:
            strokes = page_strokes(page)
            if not strokes:
                continue
            chars = [c for b in page.get_text("rawdict")["blocks"] if b["type"] == 0
                     for l in b["lines"] for s in l["spans"] for c in s["chars"] if not c["c"].isspace()]
            for st in strokes:
                core = pymupdf.Rect(st.rect) + (0.4, 0.4, -0.4, -0.4)  # touching a letter's edge is not covering it
                hit = next((c["c"] for c in chars if core.intersects(pymupdf.Rect(c["bbox"]))
                            and (core & pymupdf.Rect(c["bbox"])).get_area() > 0.15 * core.get_area()), None)
                if hit:
                    found.append(StrokeOverText(page.number + 1, st.char, hit))
    return found
