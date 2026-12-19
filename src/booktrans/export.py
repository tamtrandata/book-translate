"""Build the sellable PDFs from the original and the translated PDF (same page count).

print:        the original page, then its translation, for every page: no added blank page, so
              the file starts with the original's first page.
side-by-side: one landscape page per source page, original on the left, translation on the right.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import pymupdf

from .pdflock import one_at_a_time


class ExportError(RuntimeError):
    pass


def _check_pair(original: pymupdf.Document, translated: pymupdf.Document) -> None:
    if len(original) != len(translated):
        raise ExportError(
            f"original has {len(original)} pages but the translation has {len(translated)}; "
            "export needs the same page count"
        )


def _copy_outline(source: pymupdf.Document, target: pymupdf.Document,
                  page_of: Callable[[int], int | None]) -> None:
    """Carry `source`'s outline into `target`, with page number `page_of(p)` for source page `p` (1-based)."""
    entries = []
    for level, title, page, *_ in source.get_toc(simple=True):
        mapped = page_of(page)
        if mapped is not None:
            entries.append([level, title, mapped])
    if entries and not target.get_toc():
        target.set_toc(entries)


@one_at_a_time
def export_print(original: Path, translated: Path, out: Path) -> int:
    with pymupdf.open(original) as a, pymupdf.open(translated) as b, pymupdf.open() as doc:
        _check_pair(a, b)
        for i in range(len(a)):
            doc.insert_pdf(a, from_page=i, to_page=i)
            doc.insert_pdf(b, from_page=i, to_page=i)
        # Each source page p has its translation at output page 2p; clicking a chapter opens the translation.
        _copy_outline(b, doc, lambda p: 2 * p if 1 <= p <= len(b) else None)
        _copy_outline(a, doc, lambda p: 2 * p if 1 <= p <= len(a) else None)
        out.parent.mkdir(parents=True, exist_ok=True)
        doc.save(out, garbage=3, deflate=True)
        return len(doc)


@one_at_a_time
def export_side_by_side(original: Path, translated: Path, out: Path) -> int:
    with pymupdf.open(original) as a, pymupdf.open(translated) as b, pymupdf.open() as doc:
        _check_pair(a, b)
        for i in range(len(a)):
            ra, rb = a[i].rect, b[i].rect
            height = max(ra.height, rb.height)
            page = doc.new_page(width=ra.width + rb.width, height=height)
            page.show_pdf_page(pymupdf.Rect(0, 0, ra.width, ra.height), a, i)
            page.show_pdf_page(pymupdf.Rect(ra.width, 0, ra.width + rb.width, rb.height), b, i)
        _copy_outline(b, doc, lambda p: p if 1 <= p <= len(b) else None)
        _copy_outline(a, doc, lambda p: p if 1 <= p <= len(a) else None)
        out.parent.mkdir(parents=True, exist_ok=True)
        doc.save(out, garbage=3, deflate=True)
        return len(doc)
