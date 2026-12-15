"""Intent: reviewable glossary; print and side-by-side exports (captain's words; DISS-3 spec)."""
import json

import pymupdf
import pytest

from alice_text import P1
from booktrans import book as bk
from booktrans.export import ExportError, export_print, export_side_by_side
from booktrans.glossary import Entry, Glossary, chunk_text
from booktrans.languages import parse_pair
from booktrans.providers import DeepSeekProvider

FIXTURE = "tests/fixtures/alice-a5-p4-6.pdf"


def translated_copy(tmp_path, n=3):
    """A same-size 'translation' PDF whose pages say VI-1..VI-n (the exporter only arranges pages)."""
    doc = pymupdf.open()
    for i in range(n):
        page = doc.new_page(width=420, height=594.96)
        page.insert_text((50, 100), f"VI-{i + 1}")
    path = tmp_path / "vi.pdf"
    doc.save(path)
    return path


def page_texts(path):
    with pymupdf.open(path) as d:
        return [p.get_text().strip().replace("\n", " ")[:20] for p in d], [(p.rect.width, p.rect.height) for p in d]


def test_print_edition_blank_first_original_on_even_pages(tmp_path):
    out = tmp_path / "print.pdf"
    n = export_print(FIXTURE, translated_copy(tmp_path), out)
    texts, _ = page_texts(out)
    assert n == 8 and texts[0] == ""  # blank + 3 pairs + closing blank so the count is even
    for i in range(3):
        original_page, translation_page = 2 + 2 * i, 3 + 2 * i  # 1-based
        assert original_page % 2 == 0 and translation_page % 2 == 1
        assert texts[translation_page - 1] == f"VI-{i + 1}"
    assert texts[1].startswith("Copyright, 1916")


def test_side_by_side_is_landscape_original_left_translation_right(tmp_path):
    out = tmp_path / "sbs.pdf"
    assert export_side_by_side(FIXTURE, translated_copy(tmp_path), out) == 3
    with pymupdf.open(out) as d:
        assert d[0].rect.width == pytest.approx(840) and d[0].rect.width > d[0].rect.height
        words = d[0].get_text("words")
        left = [w for w in words if w[0] < 420]
        right = [w for w in words if w[0] >= 420]
        assert any(w[4] == "Copyright," for w in left) and any(w[4] == "VI-1" for w in right)


def test_export_refuses_mismatched_page_counts(tmp_path):
    with pytest.raises(ExportError, match="same page count"):
        export_print(FIXTURE, translated_copy(tmp_path, 2), tmp_path / "x.pdf")


def test_glossary_extract_is_unapproved_and_blocks_translation_until_approved(standin, tmp_path):
    pair = parse_pair("en-vi")
    book = bk.Book(tmp_path / "b.pdf", tmp_path / "work", pair)
    book.work.mkdir()
    book.paragraphs_file.write_text(json.dumps({"paragraphs": [P1, "The White Rabbit ran."]}))
    g = bk.build_glossary(book, DeepSeekProvider(api_key="k", base_url=standin.url))
    assert not g.approved and {e.kind for e in g.entries} == {"name", "address"}
    with pytest.raises(bk.GlossaryNotApproved):
        bk.approved_glossary(book)
    g.approved = True
    g.save(book.glossary_file)
    assert {e.source: e.target for e in bk.approved_glossary(book).relevant("The White Rabbit")}["White Rabbit"] == "Thỏ Trắng"


def test_relevant_entries_match_case_insensitively_and_addresses_are_global():
    g = Glossary(True, [Entry("Duchess", "Nữ công tước"), Entry("A to B", "x / y", "address"), Entry("Mock Turtle", "Rùa Giả")])
    assert [e.source for e in g.relevant("the DUCHESS spoke")] == ["Duchess", "A to B"]


def test_chunk_text_samples_a_long_book_to_a_bounded_number_of_chunks():
    book = ["word " * 500] * 400
    assert len(chunk_text(book, max_chars=12000, max_chunks=8)) == 8


class SliceEngine:
    """Renders 'translated' pages for exactly the requested pages, as BabelDOC does."""
    def render(self, pdf, translations, out_pdf, work, pages=None):
        import shutil
        shutil.copy(bk._slice(bk.Book(pdf, work, parse_pair("en-vi")), pages), out_pdf)


@pytest.mark.parametrize("pages,count", [("-2", 2), ("1,3", 2), ("2-3", 2)])
def test_partial_page_lists_render_exports_and_layout_report(tmp_path, pages, count):
    """A page spec such as '-2' crashed after the paid translation; lists were measured against the wrong pages."""
    book = bk.Book(__import__("pathlib").Path(FIXTURE).resolve(), tmp_path / "work", parse_pair("en-vi"))
    book.work.mkdir()
    (book.work / "translations.json").write_text("{}")
    out = bk.render_outputs(book, SliceEngine(), tmp_path / "out", ["print", "side-by-side"], pages)
    with pymupdf.open(out["print"]) as d:
        assert len(d) == 2 * count + 2  # blank first page, a pair per page, closing blank
    with pymupdf.open(out["side-by-side"]) as d:
        assert len(d) == count
    report = json.loads((book.work / "layout-report.json").read_text())
    from booktrans.verify import font_shrinks
    sliced = book.work / "original-slice.pdf"  # original and render hold the same pages: measure them in step
    assert report["shrunk_over_15_percent"] == [vars(s) for s in font_shrinks(sliced, sliced)]
    assert all(s["page"] <= count for s in report["shrunk_over_15_percent"])
