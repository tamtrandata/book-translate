"""Intent: the captain chose to find words cut at a line end, re-lay the page and list what is left
(review of DISS-4, 'từ tiếng Việt bị cắt đôi ở cuối dòng'), including a word cut between two text blocks of
the page (DISS-82, 'chữ tuổi hay lập ở trang 7 không còn in thành t|uổi, lậ|p'), and not to list a line that ends
after a full-width closing mark such as 】 (DISS-85, 'dòng hết bằng dấu đóng 】 bị liệt kê là từ bị cắt')."""
import json
import re
from pathlib import Path

import pymupdf
import pytest

from booktrans import book as bk
from booktrans.engine.fonts import FONT_DIR
from booktrans.languages import parse_pair
from booktrans.linebreaks import BrokenWord, NUDGE, find_line_defects, find_wide_gaps, nudge


CJK_MARKS = re.compile(r"([\u3000-\u303f\uff00-\uffef]+)")  # Crimson Pro has none of these; the book's CJK font prints them


def pdf_with_lines(path, *lines, footer="", pitch=14, size=11, vietnamese=False):
    doc = pymupdf.open()
    page = doc.new_page(width=420, height=595)
    font = {}
    if vietnamese:
        page.insert_font(fontname="crimson", fontfile=str(FONT_DIR / "CrimsonPro-Regular.ttf"))
        font = {"fontname": "crimson"}
    marks = vietnamese and any(CJK_MARKS.search(line) for line in lines)
    if marks:
        cjk = pymupdf.Font("cjk")
        crimson = pymupdf.Font(fontfile=str(FONT_DIR / "CrimsonPro-Regular.ttf"))
        page.insert_font(fontname="cjk", fontbuffer=cjk.buffer)
    for i, line in enumerate(lines):
        if not marks:
            page.insert_text((50, 100 + pitch * i), line, fontsize=size, **font)
            continue
        x = 50
        for run in filter(None, CJK_MARKS.split(line)):
            is_mark = CJK_MARKS.fullmatch(run) is not None
            page.insert_text((x, 100 + pitch * i), run, fontsize=size, fontname="cjk" if is_mark else "crimson")
            x += (cjk if is_mark else crimson).text_length(run, fontsize=size)
    if footer:
        page.insert_text((50, 500), footer, fontsize=11)
    if marks:
        doc.subset_fonts()  # the CJK font is 3.5 MB whole
    doc.save(path, garbage=4, deflate=True)
    return path


def text_blocks(path):
    return [b for b in pymupdf.open(path)[0].get_text("blocks") if b[6] == 0]


def defects(tmp_path, lines, *translations):
    return find_line_defects(pdf_with_lines(tmp_path / "d.pdf", *lines), dict(zip(translations, translations)))


def test_a_word_cut_at_a_line_end_is_found_by_the_translation(tmp_path):
    cut, glued = defects(tmp_path, ["Alice khong kip t", "hay con tho"], "Alice khong kip thay con tho")
    assert [(b.page, b.before.split()[-1], b.after.split()[0]) for b in cut] == [(1, "t", "hay")] and glued == []


def test_cut_pieces_that_are_capitalised_or_end_in_a_vowel_are_found(tmp_path):
    cut, _ = defects(tmp_path, ["Roi no thay D", "ong va ngu", "Dong de", "u ma", "Mot c", "on tho"],
                     "Roi no thay Dong va ngu", "Dong deu ma", "Mot con tho")
    assert [b.before.split()[-1] for b in cut] == ["D", "de", "c"]


def test_a_cut_word_is_found_although_the_two_words_side_by_side_start_the_same_way(tmp_path):
    """'la' / 'm' is a cut of 'lam' even when 'la mot' is in the book."""
    cut, _ = defects(tmp_path, ["Anh se la", "m viec ngay", "Toi la mot nguoi"], "Anh se lam viec ngay", "Toi la mot nguoi")
    assert [(b.before.split()[-1], b.after.split()[0]) for b in cut] == [("la", "m")]


def test_a_word_touching_a_placeholder_is_still_recognised(tmp_path):
    cut, glued = defects(tmp_path, ["Roi kip thay c", "on tho di"], "Roi <style id='2'>kip thay</style>con tho di")
    assert [b.before.split()[-1] for b in cut] == ["c"] and glued == []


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


# Page 7 of the Chinese test book: BabelDOC sets the text smaller but keeps the source's 18 pt line pitch, which
# PyMuPDF reads as two text blocks at 10.8 pt.
PAGE_7_LINES = ["Phong Hoa” của Đại học Quốc lậ", "p Thành Công http://www.lib.ncku.edu.tw/service/ex"]
PAGE_7_TRANSLATION = ("Thêm thông tin: Triển lãm đặc biệt tưởng niệm bà Lâm Hải Âm “Hải Âm Phong Hoa” "
                      "của Đại học Quốc lập Thành Công http://www.lib.ncku.edu.tw/service/ex")


def test_a_word_cut_between_two_text_blocks_is_found(tmp_path):
    pdf = pdf_with_lines(tmp_path / "p7.pdf", *PAGE_7_LINES, pitch=18, size=10.8, vietnamese=True)
    assert len(text_blocks(pdf)) == 2  # the fixture really puts the two pieces in different blocks
    cut, glued = find_line_defects(pdf, {"p": PAGE_7_TRANSLATION})
    assert [(b.page, b.before.split()[-1], b.after.split()[0]) for b in cut] == [(1, "lậ", "p")] and glued == []


def pdf_with_text_at(path, *placed):
    doc = pymupdf.open()
    page = doc.new_page(width=420, height=595)
    page.insert_font(fontname="crimson", fontfile=str(FONT_DIR / "CrimsonPro-Regular.ttf"))
    for x, y, text in placed:
        page.insert_text((x, y), text, fontsize=10.8, fontname="crimson")
    doc.save(path)
    return path


@pytest.mark.parametrize("first, second", [
    pytest.param((50, 500), (100, 100), id="a block above the line, listed after it in the page's order"),
    pytest.param((50, 100), (50, 300), id="a block far below"),
    pytest.param((50, 100), (230, 118), id="a block below that starts to the right of where the line ends"),
])
def test_lines_in_two_text_blocks_that_do_not_run_on_from_each_other_are_not_one_word(tmp_path, first, second):
    pdf = pdf_with_text_at(tmp_path / "c.pdf", (*first, "của Đại học Quốc lậ"), (*second, "p Thành Công và"))
    assert len(text_blocks(pdf)) == 2
    cut, glued = find_line_defects(pdf, {"p": PAGE_7_TRANSLATION})
    assert cut == [] and glued == []


# Page 7 of the Chinese test book, end of the "Tóm tắt nội dung" line: the translation runs 】 into the next word.
CLOSED_LINES = ["Nhà xuất bản Mộc Mã Văn Hóa 【Tóm tắt nội dung】", "Đây là câu chuyện về cái giá của sự phản bội"]
CLOSED_TRANSLATION = "Nhà xuất bản Mộc Mã Văn Hóa 【Tóm tắt nội dung】Đây là câu chuyện về cái giá của sự phản bội"


@pytest.mark.parametrize("pitch, blocks", [
    pytest.param(12, 1, id="both lines in one text block"),
    pytest.param(20, 2, id="the lines in two text blocks, as on page 7"),
])
def test_a_line_that_ends_after_a_closing_mark_run_on_by_the_translation_is_not_a_cut_word(tmp_path, pitch, blocks):
    pdf = pdf_with_lines(tmp_path / "close.pdf", *CLOSED_LINES, pitch=pitch, size=9.6, vietnamese=True)
    assert len(text_blocks(pdf)) == blocks
    assert "dung】" in pymupdf.open(pdf)[0].get_text()  # the fixture prints the mark as the book's text layer does
    cut, glued = find_line_defects(pdf, {"p": CLOSED_TRANSLATION})
    assert cut == [] and glued == []


@pytest.mark.parametrize("mark", ["】", "」", "）", "。", "，"])
def test_any_full_width_closing_mark_or_stop_may_end_a_line(tmp_path, mark):
    lines = [f"Nhà xuất bản Mộc Mã Văn Hóa 【Tóm tắt nội dung{mark}", CLOSED_LINES[1]]
    pdf = pdf_with_lines(tmp_path / "mark.pdf", *lines, pitch=12, size=9.6, vietnamese=True)
    cut, _ = find_line_defects(pdf, {"p": "".join(lines)})
    assert cut == []


def test_a_full_width_opening_mark_left_at_a_line_end_is_still_a_cut(tmp_path):
    """A line may not end on 【; unlike 】 it is a fault, as a lone quote is."""
    pdf = pdf_with_lines(tmp_path / "open.pdf", "Nhà xuất bản Mộc Mã Văn Hóa 【", "Tóm tắt nội dung】Đây là câu chuyện",
                         pitch=12, size=9.6, vietnamese=True)
    cut, _ = find_line_defects(pdf, {"p": "Nhà xuất bản Mộc Mã Văn Hóa 【Tóm tắt nội dung】Đây là câu chuyện"})
    assert [(b.before.split()[-1], b.after.split()[0]) for b in cut] == [("【", "Tóm")]


def test_two_words_printed_as_one_are_found(tmp_path):
    _, glued = defects(tmp_path, ["mot haithay bon"], "mot hai thay bon")
    assert [g.text for g in glued] == ["haithay"]


def test_a_wide_hole_inside_a_line_is_found_and_a_gap_at_a_line_end_is_not(tmp_path):
    holes = find_wide_gaps(pdf_with_lines(tmp_path / "h.pdf", f"noi cua{NUDGE}Minh. Roi", f"Alice khong kip{NUDGE}", "thay con tho"))
    assert [(h.page, h.text) for h in holes] == [(1, "noi cua    Minh. Roi")]  # the PDF's text gives each gap as a space


def test_nudge_widens_the_gap_before_the_cut_word_and_never_adds_a_newline():
    broken = [BrokenWord(1, "Alice đã không kịp t", "hấy con thỏ chạy")]
    out, placed = nudge({"b": "Alice đã không kịp thấy con thỏ chạy qua."}, broken)
    assert placed == broken and out["b"] == f"Alice đã không kịp{NUDGE}thấy con thỏ chạy qua." and "\n" not in out["b"]


def test_nudge_changes_only_the_paragraph_whose_words_after_the_cut_match():
    same_start = "Alice đã không kịp thấy gì cả."
    mine = "Alice đã không kịp thấy con thỏ chạy qua."
    out, placed = nudge({"a": same_start, "b": mine}, [BrokenWord(1, "Alice đã không kịp t", "hấy con thỏ chạy")])
    assert len(placed) == 1 and out["a"] == same_start and NUDGE in out["b"]


def test_a_phrase_that_occurs_twice_is_left_alone_and_stays_listed():
    twice = {"a": "Nó nói của Mình. Rồi đi.", "b": "Nó nói của Mình. Rồi về."}
    out, placed = nudge(twice, [BrokenWord(1, "Nó nói của M", "ình. Rồi")])
    assert placed == [] and out == twice
    out, placed = nudge(twice, [BrokenWord(1, "Nó nói của M", "ình. Rồi đi.")])
    assert len(placed) == 1 and NUDGE in out["a"] and NUDGE not in out["b"]  # longer context tells them apart


def test_a_full_stop_that_starts_a_line_is_never_nudged():
    out, placed = nudge({"s": "Nó nói của Mình."}, [BrokenWord(1, "Nó nói của Mình", ".")])
    assert placed == [] and out == {"s": "Nó nói của Mình."}


def test_a_cut_word_that_is_in_no_translation_places_nothing():
    out, placed = nudge({"s": "một câu khác"}, [BrokenWord(1, "Alice đã không kịp t", "hấy gì")])
    assert placed == [] and out == {"s": "một câu khác"}


def test_a_gap_goes_before_a_word_that_touches_a_placeholder_without_losing_it():
    out, placed = nudge({"s": "Alice đã không <style id='2'>kịp</style> thấy con thỏ"},
                        [BrokenWord(1, "Alice đã không kịp t", "hấy con thỏ")])
    assert len(placed) == 1 and "<style id='2'>kịp</style>" in out["s"]


class LayoutEngine:
    """Behaves as BabelDOC 0.8.2 was measured: a newline is dropped with its space (words print glued);
    'thay' is cut after its first letter unless a wider gap precedes it; with `glues`, the first wider gap
    prints its word glued to the one before; 'quen' is always cut. The page footer says how many wider
    gaps the text it was rendered from holds."""
    def __init__(self, obeys=True, glues=False, pitch=14):
        self.obeys, self.glues, self.pitch = obeys, glues, pitch
        self.texts = []

    def render(self, pdf, translations, out_pdf, work, pages=None):
        text = next(iter(translations.values()))
        self.texts.append(text)
        glue_left = [self.glues]

        def place(m):
            if m.group(0).startswith(NUDGE) and glue_left[0]:
                glue_left[0] = False
                return "thay"
            if m.group(0).startswith(NUDGE) and self.obeys:
                return "\0thay"
            return m.group(0)[:-len("thay")] + "t\0hay"

        laid = re.sub(r"\s*\n\s*", "", text).replace("quen", "q\0uen")
        laid = re.sub(f"(?:{re.escape(NUDGE)})?thay", place, laid)
        pdf_with_lines(out_pdf, *[ln.strip(" \u00a0") for ln in laid.split("\0")], footer=f"gaps={text.count(NUDGE)}",
                       pitch=self.pitch)


def render(tmp_path, engine, text="mot hai ba thay bon nam"):
    src = pdf_with_lines(tmp_path / "b.pdf", "EN")
    book = bk.Book(src, tmp_path / "work", parse_pair("en-vi"))
    book.work.mkdir()
    (book.work / "translations.json").write_text(json.dumps({"EN": text}))
    out = bk.render_outputs(book, engine, tmp_path / "out", [])
    return json.loads((book.work / "layout-report.json").read_text()), out["full"]


def test_a_gap_that_cured_its_cut_stays_and_one_that_did_not_is_taken_out(tmp_path):
    engine = LayoutEngine()
    (tmp_path / "w").mkdir()
    src = pdf_with_lines(tmp_path / "b.pdf", "EN")
    book = bk.Book(src, tmp_path / "work", parse_pair("en-vi"))
    book.work.mkdir()
    (book.work / "translations.json").write_text(json.dumps({"EN": "mot hai ba thay bon nam sau sau sau quen cuoi"}))
    bk.render_outputs(book, engine, tmp_path / "out", [])
    report = json.loads((book.work / "layout-report.json").read_text())
    assert [b["before"].split()[-1] for b in report["broken_words"]] == ["q"] and report["wide_gaps"] == []
    assert engine.texts[1].count(NUDGE) == 2 and engine.texts[-1].count(NUDGE) == 1
    assert "sau quen" in engine.texts[-1] and f"ba{NUDGE}thay" in engine.texts[-1]
    assert "gaps=1" in pymupdf.open(tmp_path / "out" / "b.vi.pdf")[0].get_text()  # and that is the render kept


def test_a_gap_left_before_a_word_still_cut_after_the_last_render_is_listed(tmp_path, monkeypatch):
    monkeypatch.setattr(bk, "MAX_NUDGE_PASSES", 1)
    report, _ = render(tmp_path, LayoutEngine(), "mot hai ba thay bon nam sau sau sau quen cuoi")
    assert report["broken_word_render_passes"] == 1 and [b["before"].split()[-1] for b in report["broken_words"]] == ["q"]
    assert [g["text"] for g in report["wide_gaps"]] == ["bon nam sau sau sau    q"]


def test_a_cut_word_is_re_laid_and_the_report_is_clean(tmp_path):
    engine = LayoutEngine()
    report, full = render(tmp_path, engine)
    assert len(engine.texts) == 2 and "\n" not in engine.texts[1] and NUDGE in engine.texts[1]
    assert report["broken_words"] == [] and report["glued_words"] == [] and report["broken_word_render_passes"] == 1
    assert report["wide_gaps"] == []
    assert "mot hai ba" in pymupdf.open(full)[0].get_text()


def test_a_word_cut_between_two_text_blocks_is_re_laid(tmp_path):
    engine = LayoutEngine(pitch=18)
    report, full = render(tmp_path, engine)
    assert len(text_blocks(full)) == 3  # two lines in two blocks, and the footer
    assert len(engine.texts) == 2 and NUDGE in engine.texts[1]
    assert report["broken_words"] == [] and report["broken_word_render_passes"] == 1
    assert "mot hai ba" in pymupdf.open(full)[0].get_text()


class FixedLinesEngine:
    """Prints the same lines whatever text it is given, and counts its renders."""
    def __init__(self, *lines, pitch):
        self.lines, self.pitch, self.renders = lines, pitch, 0

    def render(self, pdf, translations, out_pdf, work, pages=None):
        self.renders += 1
        pdf_with_lines(out_pdf, *self.lines, pitch=self.pitch, size=9.6, vietnamese=True)


def test_a_line_ending_after_a_closing_mark_is_not_reported_and_costs_no_second_render(tmp_path):
    engine = FixedLinesEngine(*CLOSED_LINES, pitch=20)
    report, _ = render(tmp_path, engine, CLOSED_TRANSLATION)
    assert report["broken_words"] == [] and report["broken_word_render_passes"] == 0 and engine.renders == 1


def test_a_word_the_engine_keeps_cutting_is_listed_and_the_first_render_kept(tmp_path):
    engine = LayoutEngine(obeys=False)
    report, full = render(tmp_path, engine)
    assert report["broken_word_render_passes"] == 0
    assert [b["before"].split()[-1] for b in report["broken_words"]] == ["t"]
    assert not full.with_name(full.name + ".try").exists()


def test_a_render_that_glues_words_is_dropped_even_when_it_cures_more_than_it_glues(tmp_path):
    engine = LayoutEngine(glues=True)
    report, full = render(tmp_path, engine, "mot hai ba thay bon nam sau sau thay lam")
    assert len(engine.texts) == 2  # the gapped render was tried and dropped
    assert report["glued_words"] == [] and len(report["broken_words"]) == 2 and report["broken_word_render_passes"] == 0
    assert "gaps=0" in pymupdf.open(full)[0].get_text()  # the file kept is the first render


@pytest.mark.e2e
def test_real_babeldoc_render_of_alice_pages_reports_what_it_printed_and_glues_nothing(tmp_path):
    """Alice pages 7 and 35 with the stand-in's word-for-word text saved from a run.

    Released BabelDOC cut "v" / "ới." there and a second render cured it. The patched build keeps that word whole,
    so the one defect left is an opening quote at a line end, which a gap does not cure; the stand-in engines above
    own the cure, this owns the report agreeing with the printed pages.
    """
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
    assert cut_before and glued_before == []

    out = bk.render_outputs(book, engine, tmp_path / "out", [], "7,35")
    report = json.loads((book.work / "layout-report.json").read_text())
    cut_after, glued_after = find_line_defects(out["full"], translations)
    assert glued_after == [] and [vars(b) for b in cut_after] == report["broken_words"]
    assert [vars(g) for g in find_wide_gaps(out["full"])] == report["wide_gaps"]
    assert len(cut_after) <= len(cut_before)
