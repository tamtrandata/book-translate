"""Intent: the captain chose to find words cut at a line end, re-lay the page and list what is left
(review of DISS-4, 'từ tiếng Việt bị cắt đôi ở cuối dòng'). Reviewer measurement that shaped these
tests: BabelDOC drops a "\\n" in the text together with its space and prints two words as one."""
import json
import re
from pathlib import Path

import pymupdf
import pytest

from booktrans import book as bk
from booktrans.languages import parse_pair
from booktrans.linebreaks import BrokenWord, NUDGE, find_line_defects, nudge


def pdf_with_lines(path, *lines):
    doc = pymupdf.open()
    page = doc.new_page(width=420, height=595)
    for i, line in enumerate(lines):
        page.insert_text((50, 100 + 14 * i), line, fontsize=11)
    doc.save(path)
    return path


def defects(tmp_path, lines, *translations):
    return find_line_defects(pdf_with_lines(tmp_path / "d.pdf", *lines), dict(zip(translations, translations)))


def test_a_word_cut_at_a_line_end_is_found_by_the_translation(tmp_path):
    cut, glued = defects(tmp_path, ["Alice khong kip t", "hay con tho"], "Alice khong kip thay con tho")
    assert [(b.page, b.before.split()[-1], b.after.split()[0]) for b in cut] == [(1, "t", "hay")] and glued == []


def test_a_cut_piece_that_is_capitalised_or_ends_in_a_vowel_is_found(tmp_path):
    cut, _ = defects(tmp_path, ["Roi no thay D", "ong va ngu", "Mot c", "on tho"], "Roi no thay Dong va ngu", "Mot con tho")
    assert [b.before.split()[-1] for b in cut] == ["D", "c"]


def test_a_quote_left_alone_at_a_line_end_is_found(tmp_path):
    cut, _ = defects(tmp_path, ['Ba noi ve no. "', "Toi se di"], 'Ba noi ve no. "Toi se di')
    assert [b.before.split()[-1] for b in cut] == ['"']


def test_ordinary_line_ends_are_not_found(tmp_path):
    """Short unvowelled words ('km', 'Mr') and a break after a dash are normal line ends."""
    cut, glued = defects(tmp_path, ["Ong Mr", "Rabbit di 5 km", "nua roi bo-", "qua song"],
                         "Ong Mr Rabbit di 5 km nua roi bo-qua song")
    assert cut == [] and glued == []


def test_a_line_end_is_not_a_cut_when_the_spaced_words_are_in_the_translation(tmp_path):
    cut, _ = defects(tmp_path, ["Co hai con", "tho"], "Co hai con tho", "contho la mot ten rieng")
    assert cut == []


def test_two_words_printed_as_one_are_found(tmp_path):
    _, glued = defects(tmp_path, ["mot haithay bon"], "mot hai thay bon")
    assert [g.text for g in glued] == ["haithay"]


def test_nudge_widens_the_gap_before_the_cut_word_and_never_adds_a_newline():
    broken = [BrokenWord(1, "Alice đã không kịp t", "hấy con thỏ chạy")]
    out, placed = nudge({"b": "Alice đã không kịp thấy con thỏ chạy qua."}, broken)
    assert placed == 1 and out["b"] == f"Alice đã không kịp{NUDGE}thấy con thỏ chạy qua." and "\n" not in out["b"]


def test_nudge_changes_only_the_paragraph_whose_words_after_the_cut_match():
    """Review: the first paragraph holding the same words used to be changed, whichever it was."""
    same_start = "Alice đã không kịp thấy gì cả."
    mine = "Alice đã không kịp thấy con thỏ chạy qua."
    out, placed = nudge({"a": same_start, "b": mine}, [BrokenWord(1, "Alice đã không kịp t", "hấy con thỏ chạy")])
    assert placed == 1 and out["a"] == same_start and NUDGE in out["b"]


def test_a_cut_word_that_is_in_no_translation_places_nothing():
    out, placed = nudge({"s": "một câu khác"}, [BrokenWord(1, "Alice đã không kịp t", "hấy gì")])
    assert placed == 0 and out == {"s": "một câu khác"}


class LayoutEngine:
    """Behaves as BabelDOC 0.8.2 was measured: a newline is dropped with its space (words print glued);
    a wider gap before 'thay' moves the break before it, or, when `glues`, prints the words as one."""
    def __init__(self, obeys=True, glues=False):
        self.obeys, self.glues = obeys, glues
        self.texts = []

    def render(self, pdf, translations, out_pdf, work, pages=None):
        text = next(iter(translations.values()))
        self.texts.append(text)
        text = re.sub(r"\s*\n\s*", "", text)
        if self.glues and NUDGE in text:
            lines = [text.replace(NUDGE, "")]
        elif self.obeys and NUDGE in text:
            lines = text.split(NUDGE)
        else:
            cut = text.index("thay") + 1
            lines = [text[:cut], text[cut:]]
        pdf_with_lines(out_pdf, *lines)



def render(tmp_path, engine):
    src = pdf_with_lines(tmp_path / "b.pdf", "EN")
    book = bk.Book(src, tmp_path / "work", parse_pair("en-vi"))
    book.work.mkdir()
    (book.work / "translations.json").write_text(json.dumps({"EN": "mot hai ba thay bon nam"}))
    out = bk.render_outputs(book, engine, tmp_path / "out", [])
    return json.loads((book.work / "layout-report.json").read_text()), out["full"]


def test_a_cut_word_is_re_laid_and_the_report_is_clean(tmp_path):
    engine = LayoutEngine()
    report, full = render(tmp_path, engine)
    assert len(engine.texts) == 2 and "\n" not in engine.texts[1] and NUDGE in engine.texts[1]
    assert report["broken_words"] == [] and report["glued_words"] == [] and report["broken_word_render_passes"] == 1
    assert "mot hai ba" in pymupdf.open(full)[0].get_text()


def test_a_word_the_engine_keeps_cutting_is_listed_and_the_first_render_kept(tmp_path):
    engine = LayoutEngine(obeys=False)
    report, full = render(tmp_path, engine)
    assert report["broken_word_render_passes"] == 0
    assert [b["before"].split()[-1] for b in report["broken_words"]] == ["t"]
    assert not full.with_name(full.name + ".try").exists()


def test_a_render_that_glues_words_is_dropped_and_never_shipped(tmp_path):
    report, full = render(tmp_path, LayoutEngine(glues=True))
    assert report["glued_words"] == [] and len(report["broken_words"]) == 1 and report["broken_word_render_passes"] == 0
    assert pymupdf.open(full)[0].get_text().splitlines()[:2] == ["mot hai ba t", "hay bon nam"]  # first render kept



@pytest.mark.e2e
def test_real_babeldoc_cut_words_on_alice_pages_are_re_laid_without_gluing_words(tmp_path):
    """Alice pages 7 and 35 with real Vietnamese saved from a run: BabelDOC cuts words there at the first render."""
    from booktrans.engine.babeldoc_engine import BabelDocEngine

    pair = parse_pair("en-vi")
    pdf = Path("tests/fixtures/alice-a5-full.pdf").resolve()
    translations = json.loads(Path("tests/fixtures/alice-p7-p35-translations.json").read_text())
    book = bk.Book(pdf, tmp_path / "work", pair)
    book.work.mkdir()
    (book.work / "translations.json").write_text(json.dumps(translations))
    engine = BabelDocEngine(pair)

    first = tmp_path / "first.pdf"
    engine.render(pdf, translations, first, book.work, "7,35")
    cut_before, glued_before = find_line_defects(first, translations)
    assert len(cut_before) >= 3 and glued_before == []  # the pages do show the defect

    out = bk.render_outputs(book, engine, tmp_path / "out", [], "7,35")
    report = json.loads((book.work / "layout-report.json").read_text())
    cut_after, glued_after = find_line_defects(out["full"], translations)
    assert glued_after == [] and [vars(b) for b in cut_after] == report["broken_words"]
    assert len(cut_after) < len(cut_before) and report["broken_word_render_passes"] >= 1
