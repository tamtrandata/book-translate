"""Intent (DISS-91): "Màn xem lại không liệt kê một dòng có bản dịch trống cho mảnh chữ đã gộp vào đoạn bên dưới."

On page 2 of the sample book (the real reading in tests/head_fragment_fixture.py) the layout model cuts 林海 from the
first line of 林海音原名…; it is translated with that paragraph and printed blank (DISS-86), yet the review screen
listed it as a row with nothing to read and nothing worth editing."""

import json
from dataclasses import asdict
from importlib.metadata import version

import pymupdf
import pytest

from head_fragment_fixture import ROWS, pieces
from test_head_fragment import PAIR, key, row, run
from booktrans import book as bk, edits as hand_edits, review

FRAGMENT, BODY = (2, 6), (2, 11)  # 林海 and the paragraph 林海音原名… whose first line it starts


@pytest.fixture
def book(tmp_path):
    book = bk.Book(tmp_path / "source.pdf", tmp_path / "work", PAIR)
    book.work.mkdir(parents=True)
    with pymupdf.open() as doc:
        for _ in range(2):
            doc.new_page(width=595, height=842)
        doc.save(book.pdf)
    book.paragraphs_file.write_text(json.dumps(
        {"pdf": "captured", "reader": version("babeldoc"), "paragraphs": [r["text"] for r in ROWS],
         "pieces": [asdict(p) for p in pieces(ROWS)]}, ensure_ascii=False))
    result, _ = run(tmp_path, ROWS, {"預卜著": "Lâm Hải Âm, từ khi chào đời đã có điềm chẳng bình thường."})
    (book.work / "translations.json").write_text(json.dumps(result.translations, ensure_ascii=False))
    return book


def listed(book, tmp_path, page):
    return {p["id"]: p for p in review.page_view(book, None, tmp_path / "out", page)["paragraphs"]}


def index_of(page, number):
    return next(i for i, r in enumerate(ROWS) if (r["page"], r["index"]) == (page, number))


def test_a_fragment_merged_into_the_paragraph_below_gets_no_row(book, tmp_path):
    rows = listed(book, tmp_path, 2)
    assert index_of(*FRAGMENT) not in rows
    assert row(*FRAGMENT)["text"] == "林海"
    assert not [p for p in rows.values() if p["source"] == "林海"]


def test_the_paragraph_the_fragment_starts_keeps_its_row_and_its_translation(book, tmp_path):
    body = listed(book, tmp_path, 2)[index_of(*BODY)]
    assert body["source"] == row(*BODY)["text"]
    assert body["translation"].startswith("Lâm Hải Âm")


def test_the_other_rows_of_both_pages_are_listed_as_before(book, tmp_path):
    # Read off the screen before DISS-91's change: page 2 listed these eight rows, the first of them the fragment.
    # Row 17, the paragraph 37 年, 林海音和… that the fixture cuts to "37 年 , 林 海 音 和", was then missing from the
    # list because spaced Chinese characters passed for lone letters (DISS-92); the real paragraph is long and listed.
    assert set(listed(book, tmp_path, 1)) == {1, 2, 5, 6, 7, 8}
    assert set(listed(book, tmp_path, 2)) == {16, 17, 18, 19, 20, 21, 22, 23}


def test_a_fragment_the_owner_edited_keeps_its_row_because_that_edit_still_prints(book, tmp_path):
    hand_edits.write(book, {key(*FRAGMENT): "Lâm Hải"})
    fragment = listed(book, tmp_path, 2)[index_of(*FRAGMENT)]
    assert fragment["edited"] is True
    assert fragment["translation"] == "Lâm Hải"
