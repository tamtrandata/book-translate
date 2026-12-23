"""Intent (DISS-79): "Chữ dịch trên trang 5 và 6 của PDF thử không co từ 12 pt xuống 4,8 pt". On the real page the
layout model's region for list item 6 let go of the tail of the item's last line; BabelDOC then made that tail a
paragraph of its own whose box lay over the item's second line, and the item's whole translation was squeezed into
one line. Here a synthetic Chinese list page has the same shape: 12 pt text at an 18 pt pitch, two lines per item,
and the layout model's answer replayed as one box per item (confidence .75 to .69) over one page-wide box (.40),
the way the model drew the real page. Item 2's last half line sits 4 pt lower, as the glyphs of a fallback font
did on the real page, so its characters cross the item's box and fall to the page-wide box. The source text is
the Daodejing, in the public domain; the Vietnamese is written for this test. Run with: pytest -m e2e"""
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

SIZE, PITCH, LEFT = 12.0, 18.0, 71.0
ITEMS = [
    "道可道非常道名可名非常名無名天地之始有名萬物之母故常無欲以觀其妙常有欲以觀其徼此兩者同出而異名",
    "天下皆知美之為美斯惡已皆知善之為善斯不善已有無相生難易相成長短相較高下相傾音聲相和前後相隨",
    "不尚賢使民不爭不貴難得之貨使民不為盜不見可欲使民心不亂是以聖人之治虛其心實其腹弱其志強其骨",
]
ANSWERS = [
    "Đạo nói ra được thì chẳng phải đạo thường; tên gọi được thì chẳng phải tên thường. Không tên là khởi đầu "
    "của trời đất, có tên là mẹ của muôn vật.",
    "Ai cũng biết cái đẹp là đẹp thì đã có cái xấu. Có và không sinh ra nhau, khó và dễ làm nên nhau, dài và "
    "ngắn so với nhau, cao và thấp tựa vào nhau.",
    "Không đề cao người hiền thì dân không tranh giành; không quý của khó kiếm thì dân không đi trộm; không "
    "phô bày điều đáng muốn thì lòng dân không loạn.",
]
LOWERED = 1  # the item whose last half line sits lower than the rest
LOWERED_BY = 4.0


def page_with_list(pdf: Path) -> list[list[float]]:
    """Draw the list and return the replayed layout boxes, in the order the model lists them."""
    boxes, top = [], 400.0
    with pymupdf.open() as doc:
        page = doc.new_page(width=595, height=842)
        page.insert_font(fontname="cjk", fontfile=str(CJK_FONT))
        for number, text in enumerate(ITEMS):
            first, second = f"{number + 1}. " + text[:33], text[33:61]
            baseline = top + SIZE
            page.insert_text((LEFT, baseline), first, fontname="cjk", fontsize=SIZE)
            page.insert_text((LEFT, baseline + PITCH), second[:10], fontname="cjk", fontsize=SIZE)
            drop = LOWERED_BY if number == LOWERED else 0.0
            page.insert_text((LEFT + SIZE * 10, baseline + PITCH + drop), second[10:], fontname="cjk", fontsize=SIZE)
            boxes.append([68.8, top - 1.5, 519.0, baseline + PITCH + 3.0, 0.75 - 0.03 * number])
            top += 45
        boxes.append([68.7, 399.0, 524.5, top, 0.40])
        doc.subset_fonts()
        doc.save(pdf)
    return boxes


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
    for number, answer in enumerate(ANSWERS, 1):
        if text.startswith(f"{number}."):
            return answer
    return "Âm thanh cùng hòa nhau."  # the tail of the lowered item, when it was read as a paragraph of its own


@pytest.fixture(scope="module")
def printed(tmp_path_factory):
    """(the paragraphs read from the page, [(text, size) of every printed line] after translating them)."""
    folder = tmp_path_factory.mktemp("split-region")
    pdf, layout = folder / "list.pdf", folder / "layout.json"
    boxes = page_with_list(pdf)
    layout.write_text(json.dumps({
        "names": {"0": "title", "1": "plain text", "2": "abandon"},
        "boxes": [{"xyxy": b[:4], "conf": b[4], "cls": 1} for b in boxes]}))
    engine = ReplayEngine(Pair("zh", "vi"))
    engine.layout = layout
    book = Book(pdf, folder / "work", Pair("zh", "vi"))
    paragraphs = prepare(book, engine)
    stored = json.loads(book.paragraphs_file.read_text())
    translations = {occurrence_key(piece["page"], piece["occurrence"], text): answer_for(text)
                    for text, piece in zip(paragraphs, stored["pieces"])}
    out = folder / "out.pdf"
    engine.render(pdf, translations, out, book.work)
    lines = []
    with pymupdf.open(out) as doc:
        for block in doc[0].get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if spans:
                    lines.append(("".join(s["text"] for s in line["spans"]), max(s["size"] for s in spans)))
    return paragraphs, lines


def test_a_line_cut_by_a_layout_region_stays_in_its_paragraph(printed):
    paragraphs, _ = printed
    assert len(paragraphs) == len(ITEMS)
    lowered = next(p for p in paragraphs if p.startswith(f"{LOWERED + 1}."))
    assert ITEMS[LOWERED][33:61][-8:] in lowered  # the end of its last line


def test_the_translation_of_such_a_paragraph_keeps_its_size(printed):
    _, lines = printed

    def printed_of(number):
        return [(text, size) for text, size in lines if text.strip() and text.strip() in ANSWERS[number]]

    own = printed_of(LOWERED)
    assert " ".join(text for text, _ in own).split() == ANSWERS[LOWERED].split()
    neighbours = [size for number in range(len(ANSWERS)) if number != LOWERED for _, size in printed_of(number)]
    assert min(size for _, size in own) >= min(neighbours) - 1.0
