"""Intent (DISS-109), the owner's words: "fix lại lỗi mục lục bản dịch không giống với bản gốc". Real BabelDOC
on a contents page with spaced dot leaders, which it alone reads as one paragraph and prints as one justified
block. The book is made here, and the answers are written for it; run with: pytest -m e2e"""
import pymupdf
import pytest

from booktrans import book as bk
from booktrans.engine.babeldoc_engine import BabelDocEngine
from booktrans.languages import parse_pair
from contents_sample import BASELINES, ENTRIES, LEADER_RIGHT, NUMBER_RIGHT, make_book, printed_rows

pytestmark = pytest.mark.e2e


def test_a_contents_page_keeps_one_row_an_entry_through_real_babeldoc(tmp_path):
    pair = parse_pair("en-vi")
    book = bk.Book(make_book(tmp_path / "book.pdf"), tmp_path / "work", pair)
    engine = BabelDocEngine(pair)
    paragraphs = bk.prepare(book, engine)
    titles = [" ".join(title.split()) for title, _, _ in ENTRIES]
    assert [p for p in paragraphs if p in titles] == titles
    assert not [p for p in paragraphs if "Preface" in p and len(p) > len("Preface")]
    heading = paragraphs.index("Contents")
    assert paragraphs[heading + 1:heading + 1 + len(titles)] == titles

    answers = dict(zip(titles, (vi for _, _, vi in ENTRIES)), Contents="Mục lục")
    out = tmp_path / "out.pdf"
    engine.render(book.pdf, answers, out, book.work)

    rows = printed_rows(out)
    assert [(r["title"], r["number"]) for r in rows] == [(vi, number) for _, number, vi in ENTRIES]
    assert [r["baseline"] for r in rows] == [round(y) for y in BASELINES]
    for row in rows:
        assert row["number_end"] == pytest.approx(NUMBER_RIGHT, abs=0.5)
        assert row["leader_end"] == pytest.approx(LEADER_RIGHT, abs=0.5)
    with pymupdf.open(out) as doc:
        assert "Mục lục" in doc[0].get_text()
        assert [link["page"] for link in doc[0].get_links()] == [1]

    part = tmp_path / "part.pdf"
    engine.render(book.pdf, answers, part, book.work, "1")
    assert [(r["title"], r["number"]) for r in printed_rows(part)] == [(vi, number) for _, number, vi in ENTRIES]
