"""Checks on a rendered PDF: text that overlaps other text, and source text left behind."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .checks import _sentence_untranslated
from .languages import Pair

OVERLAP_FRACTION = 0.3  # share of the smaller line's area covered by another line


@dataclass
class Overlap:
    page: int
    a: str
    b: str


def _lines(page: pymupdf.Page) -> list[tuple[pymupdf.Rect, str, int]]:
    out = []
    for bi, block in enumerate(page.get_text("dict")["blocks"]):
        for line in block.get("lines", []):
            text = "".join(s["text"] for s in line["spans"]).strip()
            if text:
                out.append((pymupdf.Rect(line["bbox"]), text, bi))
    return out


def find_overlaps(pdf: Path, pages: list[int] | None = None) -> list[Overlap]:
    """Pairs of lines (from any blocks, one block included) whose boxes cover each other: text over text."""
    found: list[Overlap] = []
    with pymupdf.open(pdf) as doc:
        for pno in pages if pages is not None else range(len(doc)):
            lines = _lines(doc[pno])
            for i, (ra, ta, _) in enumerate(lines):
                for rb, tb, _ in lines[i + 1:]:
                    inter = ra & rb
                    if inter.is_empty:
                        continue
                    smaller = min(ra.get_area(), rb.get_area())
                    if smaller > 0 and inter.get_area() / smaller > OVERLAP_FRACTION:
                        found.append(Overlap(pno + 1, ta, tb))
    return found


def leftover_source_lines(pdf: Path, pair: Pair) -> list[tuple[int, str]]:
    """Lines that still read as the source language in the translated PDF."""
    out = []
    with pymupdf.open(pdf) as doc:
        for pno, page in enumerate(doc):
            for _, text, _ in _lines(page):
                if _sentence_untranslated(text, pair):
                    out.append((pno + 1, text))
    return out


def text_of(pdf: Path) -> str:
    with pymupdf.open(pdf) as doc:
        return "\n".join(p.get_text() for p in doc)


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


def font_shrinks(original: Path, translated: Path, first_page: int = 1) -> list[Shrink]:
    """Paragraph boxes whose translated text is set more than MAX_SHRINK smaller than the original.

    BabelDOC chooses the size; this measures it afterwards by pairing each output block with the
    original block it overlaps most, so a stronger shrink is flagged for the owner instead of passing.
    """
    found: list[Shrink] = []
    with pymupdf.open(original) as a, pymupdf.open(translated) as b:
        for i in range(len(b)):
            src = _block_sizes(a[first_page - 1 + i])
            for rect, size, text in _block_sizes(b[i]):
                best = max(src, key=lambda s: (s[0] & rect).get_area(), default=None)
                if best is None or (best[0] & rect).get_area() < 0.5 * min(best[0].get_area(), rect.get_area()):
                    continue
                ratio = 1 - size / best[1]
                if ratio > MAX_SHRINK:
                    found.append(Shrink(first_page + i, text[:40], ratio))
    return found


def missing_translations(pdf: Path, translations: dict[str, str]) -> list[str]:
    """Translations whose ending cannot be found in the rendered PDF: text that was cut off."""
    import re

    def norm(t: str) -> str:
        return re.sub(r"[\W_]+", "", t.lower())

    stream = norm(text_of(pdf))
    missing = []
    for src, dst in translations.items():
        n = norm(re.sub(r"\{\s*v\s*\d+\s*\}|<\s*/?\s*style[^>]*>", " ", dst))
        if len(n) >= 20 and n[-15:] not in stream:
            missing.append(dst[-40:])
    return missing
