"""Build the sellable PDFs from the original and the translated PDF (same page count).

print:        blank first page, then original on even pages and translation on the next odd
              page. A printed book opens on a right-hand page, so page 1 is blank and every
              later open spread (2-3, 4-5, ...) shows original left, translation right.
side-by-side: one landscape page per source page, original on the left, translation on the right.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf


class ExportError(RuntimeError):
    pass


def _check_pair(original: pymupdf.Document, translated: pymupdf.Document) -> None:
    if len(original) != len(translated):
        raise ExportError(
            f"original has {len(original)} pages but the translation has {len(translated)}; "
            "export needs the same page count"
        )


def export_print(original: Path, translated: Path, out: Path) -> int:
    with pymupdf.open(original) as a, pymupdf.open(translated) as b, pymupdf.open() as doc:
        _check_pair(a, b)
        first = a[0].rect
        doc.new_page(width=first.width, height=first.height)  # blank page 1
        for i in range(len(a)):
            doc.insert_pdf(a, from_page=i, to_page=i)
            doc.insert_pdf(b, from_page=i, to_page=i)
        if len(doc) % 2:
            last = b[len(b) - 1].rect
            doc.new_page(width=last.width, height=last.height)  # even total for the printer
        out.parent.mkdir(parents=True, exist_ok=True)
        doc.save(out, garbage=3, deflate=True)
        return len(doc)


def export_side_by_side(original: Path, translated: Path, out: Path) -> int:
    with pymupdf.open(original) as a, pymupdf.open(translated) as b, pymupdf.open() as doc:
        _check_pair(a, b)
        for i in range(len(a)):
            ra, rb = a[i].rect, b[i].rect
            height = max(ra.height, rb.height)
            page = doc.new_page(width=ra.width + rb.width, height=height)
            page.show_pdf_page(pymupdf.Rect(0, 0, ra.width, ra.height), a, i)
            page.show_pdf_page(pymupdf.Rect(ra.width, 0, ra.width + rb.width, rb.height), b, i)
        out.parent.mkdir(parents=True, exist_ok=True)
        doc.save(out, garbage=3, deflate=True)
        return len(doc)
