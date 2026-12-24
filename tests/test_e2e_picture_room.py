"""Intent (DISS-89): "Đoạn cuối trang 1 của sách thử in từ 7 pt trở lên, vì bộ dàn trang thử khoảng cách dòng chặt hơn
trước khi thu chữ". With lines held closer, the text of the whole sample book prints near its source size, and a short
line beside the cover picture on page 1 no longer fitted in its own box at that size: the typesetter widened the box
to the right edge of the text column and the line ran over the picture, which only the smaller text of the old build
had kept clear of.
Here a synthetic page has a full-width line, which gives the text column its edge, and under it a short line with a
small picture to its right and a Vietnamese translation too long for the room between them at the page's size. The
text must stay left of the picture. The source text is the Daodejing, in the public domain; the Vietnamese is written
for this test. Run with: pytest -m e2e"""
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
SIZE = 12.0
WIDE = "道可道非常道名可名非常名無名天地之始有名萬物之母故常無欲以觀其妙常有欲"
SHORT = "天下皆知美之為美斯惡已"
WIDE_ANSWER = "Đạo nói ra được thì không còn là đạo thường hằng, tên gọi ra được thì không còn là tên thường hằng."
SHORT_ANSWER = "Cả thiên hạ đều biết cái đẹp là đẹp thì đã có cái xấu; biết điều thiện là thiện thì đã có điều chẳng thiện."
PICTURE = pymupdf.Rect(350, 250, 500, 400)
# The layout model's boxes, in the page's own coordinates (top left origin): the full-width line and the short one.
BOXES = [[70.9, 88.0, 490.9, 102.5, 0.80], [70.9, 288.0, 202.9, 302.5, 0.80]]


def page_with_picture(pdf: Path) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_font(fontname="cjk", fontfile=str(CJK_FONT))
        page.insert_text((70.9, 100.0), WIDE, fontname="cjk", fontsize=SIZE)
        page.insert_text((70.9, 300.0), SHORT, fontname="cjk", fontsize=SIZE)
        grey = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 30, 30), False)
        grey.clear_with(180)
        page.insert_image(PICTURE, pixmap=grey)
        doc.subset_fonts()
        doc.save(pdf)


@pytest.fixture(scope="module")
def printed(tmp_path_factory):
    """[(text, top, x1) of every run of text printed on the page, in reading order]."""
    folder = tmp_path_factory.mktemp("picture-room")
    pdf, layout = folder / "page.pdf", folder / "layout.json"
    page_with_picture(pdf)
    layout.write_text(json.dumps({
        "names": {"0": "title", "1": "plain text", "2": "abandon"},
        "boxes": [{"xyxy": b[:4], "conf": b[4], "cls": 1} for b in BOXES]}))
    engine = ReplayEngine(Pair("zh", "vi"))
    engine.layout = layout
    book = Book(pdf, folder / "work", Pair("zh", "vi"))
    paragraphs = prepare(book, engine)
    assert len(paragraphs) == 2, paragraphs
    stored = json.loads(book.paragraphs_file.read_text())
    translations = {occurrence_key(piece["page"], piece["occurrence"], text):
                    WIDE_ANSWER if text.startswith(WIDE[:4]) else SHORT_ANSWER
                    for text, piece in zip(paragraphs, stored["pieces"])}
    out = folder / "out.pdf"
    engine.render(pdf, translations, out, book.work)
    runs = []
    with pymupdf.open(out) as doc:
        for block in doc[0].get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    if span["text"].strip():
                        runs.append((span["text"].strip(), span["bbox"][1], span["bbox"][2]))
    return runs


def test_a_short_line_beside_a_picture_does_not_print_over_it(printed):
    own = [run for run in printed if run[1] > 200]
    assert " ".join(text for text, *_ in own).split() == SHORT_ANSWER.split()
    assert max(x1 for *_, x1 in own) <= PICTURE.x0, printed
