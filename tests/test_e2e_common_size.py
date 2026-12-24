"""Intent (DISS-90): "Thêm vài ký tự vào một số đoạn không làm cỡ chữ chung của cả sách tụt từ 8,4 xuống 7,2 pt hay chân
trang từ 7,0 xuống 6,0 pt". The typesetter holds every paragraph to one common size that it takes from how many
characters the book sets at each scale step (0.05 of the source size). It used to take the one step with the most
characters, so with two steps a few characters apart, a few characters added to paragraphs at the smaller step moved the
whole book down by that step.
Here a synthetic page has twelve boxes of the DISS-89 shape (three source lines of 12 pt, 18 pt apart): seven whose
Vietnamese of 393 characters fits at scale 0.7 (8.4 pt) and five of 549 characters that fit at 0.6 (7.2 pt). The first
set holds 2751 characters and the second 2745; three characters added to each of the five make them the larger set by
nine. The source text is the Daodejing, in the public domain; the Vietnamese is written for this test.
Run with: pytest -m e2e"""
import json
from importlib.metadata import version
from pathlib import Path

import pymupdf
import pytest

from booktrans.book import Book, prepare
from booktrans.engine.fonts import is_patched
from booktrans.languages import Pair
from booktrans.paragraphs import occurrence_key

from replay_engine import ReplayEngine
from test_e2e_tight_lines import ANSWER, CJK_FONT, SOURCE

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not is_patched(version("babeldoc")),
                       reason="the patched BabelDOC wheel is built for macOS on Apple Silicon only"),
    pytest.mark.skipif(not CJK_FONT.exists(), reason="BabelDOC's Source Han Serif font is not in its cache"),
]

PAGE_W, PAGE_H = 595.0, 842.0
TOP, BOX_HEIGHT, COUNT = 30.0, 55.0, 12
PITCH = (PAGE_H - 60.0) / COUNT
SOURCE_SIZE = 12.0
SMALL, LARGE = 393, 549  # characters of a paragraph that fits at scale 0.7, and of one that fits at 0.6
ADDED = 3  # characters added to each of the five paragraphs of 549
SET = "ABAABABAABAB"  # which paragraph of the page has which length, A for 393 and B for 549
HALF_STEP = 0.5 * 0.05 * SOURCE_SIZE


def vietnamese(length):
    words, text = " ".join([ANSWER] * 3).split(), ""
    for word in words:
        if len(text) + len(word) + (1 if text else 0) > length:
            break
        text += (" " if text else "") + word
    assert len(text) == length, "pick a length at which a word ends"
    return text


def page_of_boxes(pdf: Path) -> list[dict]:
    boxes = []
    with pymupdf.open() as doc:
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_font(fontname="cjk", fontfile=str(CJK_FONT))
        third = len(SOURCE) // 3
        for number in range(COUNT):
            top = TOP + number * PITCH
            boxes.append({"xyxy": [70.1, top, 524.0, top + BOX_HEIGHT], "conf": 0.8 - number * 0.001, "cls": 1})
            source = SOURCE[number * 3:] + SOURCE[:number * 3]
            for line, baseline in enumerate((13.0, 31.0, 49.0)):
                page.insert_text((70.9, top + baseline), source[line * third:(line + 1) * third], fontname="cjk",
                                 fontsize=SOURCE_SIZE)
        doc.subset_fonts()
        doc.save(pdf)
    return boxes


def printed_sizes(folder: Path, large: int) -> list[float]:
    """The size printed in each box of the page, top to bottom, when the long paragraphs have `large` characters."""
    folder.mkdir()
    pdf, layout = folder / "page.pdf", folder / "layout.json"
    boxes = page_of_boxes(pdf)
    layout.write_text(json.dumps({"names": {"0": "title", "1": "plain text", "2": "abandon"}, "boxes": boxes}))
    engine = ReplayEngine(Pair("zh", "vi"))
    engine.layout = layout
    book = Book(pdf, folder / "work", Pair("zh", "vi"))
    paragraphs = prepare(book, engine)
    assert len(paragraphs) == COUNT, paragraphs
    pieces = json.loads(book.paragraphs_file.read_text())["pieces"]
    answers = {occurrence_key(piece["page"], piece["occurrence"], text): vietnamese(SMALL if kind == "A" else large)
               for piece, text, kind in zip(pieces, paragraphs, SET)}
    out = folder / "out.pdf"
    engine.render(pdf, answers, out, book.work)
    sizes = [0.0] * COUNT
    with pymupdf.open(out) as doc:
        for block in doc[0].get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    if span["text"].strip():
                        box = round((span["origin"][1] - TOP - BOX_HEIGHT / 2) / PITCH)
                        sizes[box] = max(sizes[box], span["size"])
    return sizes


def test_a_few_added_characters_do_not_move_the_size_of_every_paragraph(tmp_path):
    assert SET.count("A") * SMALL > SET.count("B") * LARGE  # the paragraphs of 393 start as the larger set...
    assert SET.count("A") * SMALL < SET.count("B") * (LARGE + ADDED)  # ...and the paragraphs of 549 end as it
    before = printed_sizes(tmp_path / "before", LARGE)
    after = printed_sizes(tmp_path / "after", LARGE + ADDED)
    assert all(size > 0 for size in before + after), (before, after)
    for number, (was, now) in enumerate(zip(before, after)):
        assert abs(now - was) < HALF_STEP, f"box {number} went from {was} pt to {now} pt: {before} then {after}"
