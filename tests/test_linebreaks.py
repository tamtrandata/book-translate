"""Intent: the captain chose to find words cut at a line end, re-lay the page and list what is left
(review of DISS-4, 'từ tiếng Việt bị cắt đôi ở cuối dòng')."""
import json

import pymupdf

from booktrans import book as bk
from booktrans.languages import parse_pair
from booktrans.linebreaks import BrokenWord, find_broken_words, nudge


def pdf_with_lines(path, *lines):
    doc = pymupdf.open()
    page = doc.new_page(width=420, height=595)
    for i, line in enumerate(lines):
        page.insert_text((50, 100 + 14 * i), line, fontsize=11)
    doc.save(path)
    return path


def test_a_line_ending_with_the_front_of_a_word_is_found(tmp_path):
    p = pdf_with_lines(tmp_path / "a.pdf", "Alice khong kip t", "hay con tho", "Ban da thay no")
    assert [(b.page, b.before.split()[-1], b.after.split()[0]) for b in find_broken_words(p)] == [(1, "t", "hay")]


def test_an_opening_quote_left_alone_at_a_line_end_is_found(tmp_path):
    p = pdf_with_lines(tmp_path / "q.pdf", 'Ba noi ve no. "', "Toi se di")
    assert [b.before.split()[-1] for b in find_broken_words(p)] == ['"']


def test_ordinary_line_ends_are_not_found(tmp_path):
    p = pdf_with_lines(tmp_path / "ok.pdf", 'Alice noi "xin chao"', "Mr Rabbit va 5 con", "tho den")
    assert find_broken_words(p) == []


def test_nudge_puts_a_line_break_before_the_cut_word_only_where_it_was_cut():
    other = "Nó không kịp thấy gì cả."  # same words elsewhere; its three words before differ
    mine = "Alice đã không kịp thấy con thỏ chạy qua."
    broken = [BrokenWord(1, "Alice đã không kịp t", "hấy con thỏ chạy")]
    out, placed = nudge({"a": other, "b": mine}, broken)
    assert placed == 1
    assert out["b"] == "Alice đã không kịp\nthấy con thỏ chạy qua." and out["a"] == other


def test_nudge_moves_a_stranded_opening_quote_with_its_word():
    broken = [BrokenWord(2, 'đã nói về nó. "', "Tôi sẽ đi")]
    out, placed = nudge({"s": 'Ông đã nói về nó. "Tôi sẽ đi ngay.'}, broken)
    assert placed == 1 and out["s"] == 'Ông đã nói về nó.\n"Tôi sẽ đi ngay.'


def test_a_cut_word_that_is_not_in_any_translation_places_nothing():
    out, placed = nudge({"s": "một câu khác"}, [BrokenWord(1, "Alice đã không kịp t", "hấy gì")])
    assert placed == 0 and out == {"s": "một câu khác"}


class LayoutEngine:
    """Sets 'thay' on a second line cut after its first letter unless the text asks for a break before it."""
    def __init__(self, obeys):
        self.obeys = obeys
        self.texts = []

    def render(self, pdf, translations, out_pdf, work, pages=None):
        text = next(iter(translations.values()))
        self.texts.append(text)
        if self.obeys and "\n" in text:
            lines = text.split("\n")
        else:
            text = text.replace("\n", " ")
            cut = text.index("thay") + 1
            lines = [text[:cut], text[cut:]]
        pdf_with_lines(out_pdf, *lines)


def render(tmp_path, engine):
    src = pdf_with_lines(tmp_path / "b.pdf", "EN")
    book = bk.Book(src, tmp_path / "work", parse_pair("en-vi"))
    book.work.mkdir()
    (book.work / "translations.json").write_text(json.dumps({"EN": "mot hai ba thay bon nam"}))
    bk.render_outputs(book, engine, tmp_path / "out", [])
    return json.loads((book.work / "layout-report.json").read_text())


def test_cut_word_is_re_laid_once_and_the_report_is_clean(tmp_path):
    engine = LayoutEngine(obeys=True)
    report = render(tmp_path, engine)
    assert len(engine.texts) == 2 and engine.texts[1] == "mot hai ba\nthay bon nam"
    assert report["broken_words"] == [] and report["broken_word_render_passes"] == 1


def test_a_word_the_engine_keeps_cutting_is_listed_after_two_more_passes(tmp_path):
    engine = LayoutEngine(obeys=False)
    report = render(tmp_path, engine)
    assert len(engine.texts) == 1 + bk.MAX_NUDGE_PASSES
    assert report["broken_word_render_passes"] == 2
    assert [b["before"].split()[-1] for b in report["broken_words"]] == ["mot hai ba t".split()[-1]]
