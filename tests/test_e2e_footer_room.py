"""Intent (DISS-83): "Chân trang và các mảnh hẹp của PDF tiếng Trung không bị bộ dàn trang ép xuống 3 đến 5 pt khi
bản dịch dài hơn nguồn". On the real page of the test book a footer line has a title at the left, a page number in
the middle and a school's name at the right. The layout model draws each as a box that fits its source text exactly,
and the Vietnamese of each is two to three times as wide, so the title was printed at 5 pt and the school's name at
3 pt (of 10), though about 140 pt of the line beside each box were free.
Intent (DISS-87): "Chữ dịch ở chân trái không còn bị ký hiệu Wingdings (bút chì) in chồng lên giữa dòng trên mọi
trang". The real left box also holds a pencil in a symbol font. The layout model draws the pencil as a region of its
own that is no text ("isolate_formula"), so BabelDOC does not hand it to the translation and prints it again where it
was, and the Vietnamese, longer than the source, ran through it.
Here a synthetic page has those boxes (the real ones, measured from the page) under a text column, and a Vietnamese
footer on each side that is longer than the room between the page number and the page's edge, so that the text must
also stop at the page number and not run over it. The pencil is a ZapfDingbats glyph, as the page's Wingdings font
cannot be shipped. The source text is the Daodejing, in the public domain; the Vietnamese is written for this test.
Run with: pytest -m e2e"""
import json
import os
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pymupdf
import pytest

from booktrans.book import Book, prepare
from booktrans.engine.babeldoc_engine import BabelDocEngine
from booktrans.engine.fonts import is_patched
from booktrans.languages import Pair
from booktrans.paragraphs import occurrence_key

try:
    from babeldoc.const import get_cache_file_path
    CJK_FONT = Path(get_cache_file_path("SourceHanSerifTW-Regular.ttf", "fonts"))
except ImportError:
    CJK_FONT = Path("missing")

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not is_patched(version("babeldoc")),
                       reason="the patched BabelDOC wheel is built for macOS on Apple Silicon only"),
    pytest.mark.skipif(not CJK_FONT.exists(), reason="BabelDOC's Source Han Serif font is not in its cache"),
]

PAGE_W, PAGE_H = 595.0, 842.0
BODY_SIZE, FOOTER_SIZE, BASELINE = 12.0, 10.0, 795.0
BODY = "道可道非常道名可名非常名無名天地之始有名萬物之母故常無欲以觀其妙常有欲以觀其徼此兩者同出而異名"
BODY_ANSWER = ("Đạo nói ra được thì chẳng phải đạo thường; tên gọi được thì chẳng phải tên thường. Không tên là khởi "
               "đầu của trời đất, có tên là mẹ của muôn vật.")
LEFT_WORDS, AFTER_PENCIL, RIGHT_WORDS = "閱讀地圖", "道德真經", "成功高中國文科"
LEFT_ANSWER = "Bản đồ đọc sách: Đạo Đức Kinh và những lời bàn của người xưa"
RIGHT_ANSWER = "Tổ Ngữ văn Trường Trung học Phổ thông Thành Công, Thành phố Hồ Chí Minh"
NUMBER = "- 3 -"
# The body of the real page prints at 0.7 of its source size; a footer is held to a little less than that.
MIN_FOOTER_RATIO = 0.6
# Layout model boxes of the real page's footer line, in the page's own coordinates (top left origin).
LEFT_BOX, NUMBER_BOX, RIGHT_BOX = [71.1, 785.8, 175.7, 797.2], [289.3, 784.6, 306.0, 794.6], [450.7, 788.4, 518.1, 796.3]
PENCIL_BOX, PENCIL_SIZE = [120.9, 783.3, 133.6, 798.8], 14.0
PLAIN, ISOLATED = 1, 8  # the layout model's classes "plain text" and "isolate_formula"


def page_with_footer(pdf: Path) -> list[list[float]]:
    """Draw the page and return the replayed layout boxes, in the order the model lists them."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_font(fontname="cjk", fontfile=str(CJK_FONT))
        page.insert_text((71.0, 132.0), BODY[:38], fontname="cjk", fontsize=BODY_SIZE)
        page.insert_text((71.0, 150.0), BODY[38:], fontname="cjk", fontsize=BODY_SIZE)
        page.insert_text((75.9, BASELINE), LEFT_WORDS, fontname="cjk", fontsize=FOOTER_SIZE)
        page.insert_text((PENCIL_BOX[0], BASELINE), '"', fontname="zadb", fontsize=PENCIL_SIZE)
        page.insert_text((136.0, BASELINE), AFTER_PENCIL, fontname="cjk", fontsize=FOOTER_SIZE)
        page.insert_text((289.3, BASELINE), NUMBER, fontname="cjk", fontsize=FOOTER_SIZE)
        page.insert_text((450.7, BASELINE), RIGHT_WORDS, fontname="cjk", fontsize=FOOTER_SIZE)
        doc.subset_fonts()
        doc.save(pdf)
    return [[68.8, 119.0, 524.5, 155.0, 0.80, PLAIN], LEFT_BOX + [0.70, PLAIN], RIGHT_BOX + [0.65, PLAIN],
            NUMBER_BOX + [0.60, PLAIN], PENCIL_BOX + [0.55, ISOLATED]]


class ReplayEngine(BabelDocEngine):
    """BabelDocEngine whose worker takes the layout model's answer from `layout` instead of running the model."""

    layout: Path

    def _run_worker(self, job_file, errors, progress):
        script = Path(__file__).with_name("layout_replay_worker.py")
        env = {**os.environ, "BOOKTRANS_LAYOUT_REPLAY": str(self.layout)}
        with errors.open("wb") as err:
            return subprocess.run([sys.executable, str(script), str(job_file)], env=env,
                                  stdout=subprocess.DEVNULL, stderr=err).returncode


def answer_for(text: str) -> str:
    if text.startswith(BODY[:6]):
        return BODY_ANSWER
    if RIGHT_WORDS in text:
        return RIGHT_ANSWER
    if LEFT_WORDS in text:
        return LEFT_ANSWER
    return text


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    """The translated page, as a PDF."""
    folder = tmp_path_factory.mktemp("footer-room")
    pdf, layout = folder / "page.pdf", folder / "layout.json"
    boxes = page_with_footer(pdf)
    layout.write_text(json.dumps({
        "names": {"0": "title", "1": "plain text", "2": "abandon", "8": "isolate_formula"},
        "boxes": [{"xyxy": b[:4], "conf": b[4], "cls": b[5]} for b in boxes]}))
    engine = ReplayEngine(Pair("zh", "vi"))
    engine.layout = layout
    book = Book(pdf, folder / "work", Pair("zh", "vi"))
    paragraphs = prepare(book, engine)
    stored = json.loads(book.paragraphs_file.read_text())
    translations = {occurrence_key(piece["page"], piece["occurrence"], text): answer_for(text)
                    for text, piece in zip(paragraphs, stored["pieces"])}
    out = folder / "out.pdf"
    engine.render(pdf, translations, out, book.work)
    return out


def spans_of(out: Path):
    """[(text, size, x0, x1, y0) of every run of text printed on the page, in reading order]."""
    spans = []
    with pymupdf.open(out) as doc:
        for block in doc[0].get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    if span["text"].strip():
                        x0, y0, x1, _ = span["bbox"]
                        spans.append((span["text"].strip(), span["size"], x0, x1, y0))
    return spans


@pytest.fixture(scope="module")
def printed(rendered):
    """[(text, size, x0, x1) of every run of text printed on the page, in reading order]."""
    return [run[:4] for run in spans_of(rendered)]


@pytest.fixture(scope="module")
def footer_line(rendered):
    """[(text, x0, x1) of every run printed in the band of the footer line, symbols included]."""
    return [(text, x0, x1) for text, _, x0, x1, y0 in spans_of(rendered) if y0 > 770]


def footer_lines(runs, answer):
    """The runs of text that are part of `answer`. A footer shares its line with the page number, so it is found by
    its words, not by its place."""
    return [run for run in runs if run[0] in answer]


def page_number(runs):
    """BabelDOC prints the page number's hyphens and spaces as non-breaking ones, so it is found by its digit."""
    return [run for run in runs if "3" in run[0] and len(run[0]) <= 5]


def test_a_footer_longer_than_its_source_is_not_squeezed_to_a_few_points(printed):
    for answer in (LEFT_ANSWER, RIGHT_ANSWER):
        own = footer_lines(printed, answer)
        assert " ".join(text for text, *_ in own).split() == answer.split()
        assert min(size for _, size, _, _ in own) / FOOTER_SIZE >= MIN_FOOTER_RATIO, (answer, own)


def test_the_footers_and_the_page_number_between_them_do_not_touch(printed):
    left = footer_lines(printed, LEFT_ANSWER)
    right = footer_lines(printed, RIGHT_ANSWER)
    number = page_number(printed)
    assert number, "the page number was lost"
    assert max(x1 for *_, x1 in left) < number[0][2] - 4
    assert number[0][3] + 4 < min(x0 for _, _, x0, _ in right)
    assert max(x1 for *_, x1 in right) <= 531


def test_no_symbol_or_word_of_the_footer_line_is_printed_over_another(footer_line):
    """DISS-87: the translated left footer ran through the pencil, which printed over its words."""
    assert len(footer_line) >= 3
    ordered = sorted(footer_line, key=lambda run: run[1])
    for (text, _, end), (next_text, start, _) in zip(ordered, ordered[1:]):
        assert end <= start + 0.5, (text, next_text)
