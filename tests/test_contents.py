"""Intent (DISS-109), the owner's words: "fix lại lỗi mục lục bản dịch không giống với bản gốc". The task's goal:
each contents entry on a line of its own, only its title translated, dot leader and page number kept in their
columns as in the original. The book is made here; BabelDOC's part is in test_e2e_contents.py."""
import json
import shutil

import pymupdf
import pytest

from booktrans import book as bk, contents
from booktrans.languages import parse_pair
from booktrans.linebreaks import find_line_defects
from contents_sample import BASELINES, ENTRIES, LEADER_RIGHT, NUMBER_RIGHT, make_book, printed_rows

PAIR = parse_pair("en-vi")
TITLES = [
    "Preface", "Unit 1: The Village Library and Its Readers", "Unit 2: Rivers", "Unit 10: Weather and Seasons",
    "Appendix 1: A List of the Public Gardens, Museums and Reading Rooms of the Old Town", "Index",
]
NUMBERS = ["5", "7", "12", "67", "228", "284"]


@pytest.fixture
def source(tmp_path):
    return make_book(tmp_path / "book.pdf")


@pytest.fixture
def printed(tmp_path, source):
    """The page as booktrans leaves it: the rows taken out, then printed back with the answers."""
    rows = contents.find(source)
    out = tmp_path / "out.pdf"
    contents.strip(source, out, rows)
    answers = {title: vi for title, (_, _, vi) in zip(TITLES, ENTRIES)}
    contents.paint(source, out, rows, answers, PAIR, [1, 2, 3])
    return out


def test_each_entry_is_one_title_and_its_page_number_and_two_dotted_lines_of_a_form_are_none(source):
    rows = contents.find(source)

    assert [(r.page, r.title, r.number) for r in rows] == [(1, t, n) for t, n in zip(TITLES, NUMBERS)]


def test_the_copy_babeldoc_reads_has_no_contents_rows_and_keeps_the_rest(tmp_path, source):
    out = tmp_path / "stripped.pdf"

    contents.strip(source, out, contents.find(source))

    with pymupdf.open(out) as doc, pymupdf.open(source) as original:
        assert doc[0].get_text().split() == ["Contents"]
        assert doc[1].get_text() == original[1].get_text()
        assert doc[2].get_text() == original[2].get_text()


def test_each_answer_is_printed_on_its_row_with_leader_and_page_number_in_the_original_columns(printed):
    rows = printed_rows(printed)

    assert [(r["title"], r["number"]) for r in rows] == [
        ("Lời nói đầu", "5"), ("Bài 1: Thư viện làng và bạn đọc", "7"), ("Bài 2: Sông ngòi", "12"),
        ("Bài 10: Thời tiết và các mùa", "67"),
        ("Phụ lục 1: Danh sách các vườn hoa công cộng, bảo tàng và phòng đọc sách của khu phố cổ trong thành phố",
         "228"),
        ("Mục tra cứu", "284"),
    ]
    assert [r["baseline"] for r in rows] == [round(y) for y in BASELINES]
    for row in rows:
        assert row["number_end"] == pytest.approx(NUMBER_RIGHT, abs=0.5)
        assert row["leader_end"] == pytest.approx(LEADER_RIGHT, abs=0.5)
        assert row["title_end"] < row["leader_start"]


def test_a_page_number_is_not_reported_as_two_words_glued_together(printed):
    """Page "12" beside units 1 and 2: the layout report must not call the fixed page a faulty one."""
    answers = {title: vi for title, (_, _, vi) in zip(TITLES, ENTRIES)}

    assert find_line_defects(printed, answers) == ([], [])


def test_a_title_too_long_for_its_row_is_set_smaller_and_still_leaves_a_leader(printed):
    with pymupdf.open(printed) as doc:
        sizes = {span["text"].strip()[:7]: round(span["size"], 1)
                 for block in doc[0].get_text("dict")["blocks"] for line in block.get("lines", [])
                 for span in line["spans"] if span["text"].strip()}

    assert sizes["Phụ lục"] < 11.0
    assert sizes["Mục tra"] == 11.0
    assert printed_rows(printed)[4]["dots"] >= 3


def test_a_one_digit_unit_number_stays_right_aligned_over_a_two_digit_one(printed):
    with pymupdf.open(printed) as doc:
        ends = {}
        for block in doc[0].get_text("rawdict")["blocks"]:
            for line in block.get("lines", []):
                text = "".join(c["c"] for s in line["spans"] for c in s["chars"])
                chars = [c for s in line["spans"] for c in s["chars"]]
                if text.startswith("Bài"):
                    colon = text.index(":")
                    ends[text[:colon].split()[-1]] = chars[colon]["origin"][0]

    assert ends["1"] == pytest.approx(ends["10"], abs=0.5)


def test_the_link_of_an_entry_still_leads_to_its_page(printed):
    with pymupdf.open(printed) as doc:
        links = doc[0].get_links()

    assert [link["page"] for link in links] == [1]


def test_a_book_read_before_contents_rows_were_kept_apart_is_read_again(tmp_path, source):
    """Without this the stored read, one paragraph for the whole page, would be reused after the fix."""
    book = bk.Book(source, tmp_path / "work", PAIR)
    book.work.mkdir()
    old = {"pages": None, "pdf": bk.fingerprint(source), "reader": "0.8.2+booktrans.8",
           "paragraphs": ["Preface . . . . 5"], "pieces": [{}]}
    book.paragraphs_file.write_text(json.dumps(old))

    assert not bk.is_prepared(book)

    book.paragraphs_file.write_text(json.dumps({**old, "contents": 1}))
    assert bk.is_prepared(book)


def test_an_old_read_of_a_book_without_a_contents_page_is_kept(tmp_path, source):
    prose = tmp_path / "prose.pdf"
    with pymupdf.open(source) as doc:
        doc.select([1])
        doc.save(prose)
    book = bk.Book(prose, tmp_path / "work", PAIR)
    book.work.mkdir()
    book.paragraphs_file.write_text(json.dumps(
        {"pages": None, "pdf": bk.fingerprint(prose), "reader": "0.8.2+booktrans.8", "paragraphs": ["x"],
         "pieces": [{}]}))

    assert bk.is_prepared(book)
