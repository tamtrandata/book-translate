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
    """Lines from different text blocks whose boxes cover each other: text printed over text."""
    found: list[Overlap] = []
    with pymupdf.open(pdf) as doc:
        for pno in pages if pages is not None else range(len(doc)):
            lines = _lines(doc[pno])
            for i, (ra, ta, ba) in enumerate(lines):
                for rb, tb, bb in lines[i + 1:]:
                    if ba == bb:
                        continue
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
