"""Intent: the captain's report says the translated PDF loses its table of contents and asks that it be kept
so chapters can be clicked and opened. The attached excerpt has no outline at all, so this uses a local sample
PDF with a known 4-entry outline tree and known target pages, renders it with real BabelDOC, then checks all
three booktrans outputs (full translation, print, side-by-side): the outline tree must keep its entries and
clicking an entry's target page must show that chapter in Vietnamese. Local fake text only; no service call.

Run: .venv/bin/python -m pytest -m e2e tests/test_toc_survives_export.py -q
"""
from __future__ import annotations

import pymupdf
import pytest

from booktrans.engine.babeldoc_engine import BabelDocEngine
from booktrans.export import export_print, export_side_by_side
from booktrans.languages import parse_pair
from pdf_samples import make_toc

pytestmark = pytest.mark.e2e

EXPECTED_TOC = [
    [1, "Contents", 1],
    [1, "Chapter 1 Introduction", 2],
    [2, "1.1 Background", 3],
    [1, "Chapter 2 Method", 4],
]
TITLES_VI = {
    "Contents": "Mục lục",
    "Chapter 1 Introduction": "Chương 1 Giới thiệu",
    "1.1 Background": "1.1 Bối cảnh",
    "Chapter 2 Method": "Chương 2 Phương pháp",
}
BODY_VI = ("Đây là đoạn văn bản dịch thử nghiệm để trang có nội dung và giữ đúng bố cục ban đầu. "
           "Câu thứ hai thêm vài chữ bình thường cho đủ dòng. Câu thứ ba kết thúc đoạn văn gọn gàng.")


def toc_of(pdf):
    with pymupdf.open(pdf) as doc:
        return doc.get_toc()


def page_text(pdf, page_no):
    with pymupdf.open(pdf) as doc:
        return doc[page_no - 1].get_text()


def check_outline(pdf, expected_targets):
    got = toc_of(pdf)
    assert len(got) == len(EXPECTED_TOC), f"outline has {len(got)} entries, expected {len(EXPECTED_TOC)}: {got}"
    for entry, expected, target in zip(got, EXPECTED_TOC, expected_targets):
        assert entry[:2] == expected[:2], f"outline entry {entry} does not match {expected}"
        assert entry[2] == target, f"{entry[1]} points to page {entry[2]}, expected page {target}"
        landing = page_text(pdf, target)
        heading_vi = TITLES_VI[entry[1]]
        assert heading_vi in landing, f"{entry[1]} lands on page {target}, which lacks {heading_vi!r}"


def test_outline_survives_translation_and_export(tmp_path):
    source = tmp_path / "toc-source.pdf"
    manifest = make_toc(source)
    assert manifest["toc"] == EXPECTED_TOC
    assert len(manifest["links"]) == 3

    engine = BabelDocEngine(parse_pair("en-vi"))
    work = tmp_path / "work"
    paragraphs = engine.extract(source, work)
    mapping = {p: TITLES_VI.get(p, BODY_VI) for p in paragraphs}
    mono = tmp_path / "toc-mono.pdf"
    engine.render(source, mapping, mono, work)

    print_pdf = tmp_path / "toc-print.pdf"
    sbs_pdf = tmp_path / "toc-side-by-side.pdf"
    export_print(source, mono, print_pdf)
    export_side_by_side(source, mono, sbs_pdf)

    # Full translation and side-by-side: one output page per source page, so the targets stay 1,2,3,4.
    check_outline(mono, [1, 2, 3, 4])
    # Print alternates original page then translated page: source page p is output page 2p-1 (original)
    # and 2p (translation). A chapter click should open the translated page, 2p, for every entry.
    check_outline(print_pdf, [2, 4, 6, 8])
    check_outline(sbs_pdf, [1, 2, 3, 4])
