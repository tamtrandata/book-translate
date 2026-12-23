"""Intent (DISS-89): "Đoạn cuối trang 1 của sách thử in từ 7 pt trở lên, vì bộ dàn trang thử khoảng cách dòng chặt hơn
trước khi thu chữ". On the real page the last paragraph sits in a layout box 55 pt high that holds three source lines
18 pt apart; its Vietnamese is 469 characters, which needs four or more lines at any size above 6 pt, and the
typesetter kept the source's 18 pt between lines, so it shrank the text to 6 pt, until three lines fitted.
Here a synthetic page has the same shape: three lines of 12 pt Chinese, 18 pt apart, in a box of the real one's
size and place, and a Vietnamese translation of exactly 469 characters. The source text is the Daodejing, in the
public domain; the Vietnamese is written for this test. Run with: pytest -m e2e"""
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
SOURCE_SIZE, SOURCE_PITCH = 12.0, 18.0
# The layout model's box of the real paragraph (top left origin) and the baselines of its three source lines.
BOX = [70.1, 710.1, 524.0, 765.1, 0.80]
BASELINES = [723.1, 741.1, 759.1]
SOURCE = ("道可道非常道名可名非常名無名天地之始有名萬物之母故常無欲以觀其妙常有欲以觀其徼此兩者同出而異名"
          "同謂之玄玄之又玄衆妙之門天下皆知美之為美斯惡已皆知善之為善斯不善已有無相生難易相成")
ANSWER = ("Đạo nói ra được thì không còn là đạo thường hằng, tên gọi ra được thì không còn là tên thường hằng. "
          "Không tên là khởi đầu của trời đất, có tên là mẹ của muôn vật. Người thường không ham muốn thì thấy được chỗ "
          "huyền diệu, thường ham muốn thì chỉ thấy được chỗ biểu hiện. Hai điều ấy cùng một gốc mà khác tên, đều gọi là "
          "huyền; huyền rồi lại huyền, ấy là cửa của mọi điều nhiệm mầu. Ai cũng biết đẹp là đẹp thì đã có xấu; có và "
          "không sinh ra nhau, khó và dễ làm nên nhau.")
MIN_SIZE = 7.0


def page_with_three_lines(pdf: Path) -> None:
    third = len(SOURCE) // 3
    with pymupdf.open() as doc:
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_font(fontname="cjk", fontfile=str(CJK_FONT))
        for number, baseline in enumerate(BASELINES):
            line = SOURCE[number * third:] if number == 2 else SOURCE[number * third:(number + 1) * third]
            page.insert_text((70.9, baseline), line, fontname="cjk", fontsize=SOURCE_SIZE)
        doc.subset_fonts()
        doc.save(pdf)


@pytest.fixture(scope="module")
def printed(tmp_path_factory):
    """[(text, size, baseline) of every line printed on the page, top to bottom]."""
    folder = tmp_path_factory.mktemp("tight-lines")
    pdf, layout = folder / "page.pdf", folder / "layout.json"
    page_with_three_lines(pdf)
    layout.write_text(json.dumps({
        "names": {"0": "title", "1": "plain text", "2": "abandon"},
        "boxes": [{"xyxy": BOX[:4], "conf": BOX[4], "cls": 1}]}))
    engine = ReplayEngine(Pair("zh", "vi"))
    engine.layout = layout
    book = Book(pdf, folder / "work", Pair("zh", "vi"))
    paragraphs = prepare(book, engine)
    assert len(paragraphs) == 1, paragraphs
    stored = json.loads(book.paragraphs_file.read_text())
    piece = stored["pieces"][0]
    out = folder / "out.pdf"
    engine.render(pdf, {occurrence_key(piece["page"], piece["occurrence"], paragraphs[0]): ANSWER}, out, book.work)
    lines = []
    with pymupdf.open(out) as doc:
        for block in doc[0].get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if spans:
                    lines.append(("".join(s["text"] for s in spans).strip(), max(s["size"] for s in spans),
                                  spans[0]["origin"][1]))
    return sorted(lines, key=lambda line: line[2])


def test_a_paragraph_whose_source_lines_are_far_apart_is_not_shrunk_to_6_pt(printed):
    assert " ".join(text for text, *_ in printed).split() == ANSWER.split()
    assert min(size for _, size, _ in printed) >= MIN_SIZE, printed
