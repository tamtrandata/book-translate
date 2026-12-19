"""Intent: how translated pages are typeset (patched BabelDOC 0.8.2): Vietnamese in Crimson Pro, each paragraph
spaced like its source lines, a short line's box widens right to the column edge before any shrinking, and no box
grows downwards. Real BabelDOC on page 23 of Alice (1916); run with: pytest -m e2e"""
from importlib.metadata import version
from pathlib import Path

import pymupdf
import pytest

from booktrans.engine.babeldoc_engine import BabelDocEngine
from booktrans.engine.fonts import is_patched
from booktrans.languages import parse_pair

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not is_patched(version("babeldoc")),
                       reason="the patched BabelDOC wheel is built for macOS on Apple Silicon only"),
]
BOOK = Path("tests/fixtures/alice-a5-full.pdf").resolve()
SIZE = 11.0  # body size of the source page, in points
COLUMN_RIGHT = 380.0  # right edge of the source page's full-width lines

SHORT_SOURCE = '"Why?" said the Caterpillar.'
SHORT = "Sâu Bướm hỏi vặn lại: “Tại sao lại thế?”"
WRAPPED_SOURCE = ('"I can\'t explain myself, I\'m afraid, sir," said Alice, "because I\'m not myself, you see—being so '
                  'many different sizes in a day is very confusing." She drew herself up and said very gravely, '
                  '"I think you ought to tell me who you are, first."')
WRAPPED = ("Alice đáp: “Thưa ông, cháu e là cháu không tự giải thích được, vì cháu không còn là cháu nữa. Một ngày "
           "mà đổi bao nhiêu cỡ thì rối lắm. Cháu nghĩ ông nên nói trước cho cháu biết ông là ai.”")
CRAMPED_SOURCE = ('"Of the mushroom," said the Caterpillar, just as if she had asked it aloud; and in another moment, it '
                  "was out of sight.")
CRAMPED = " ".join(["Sâu Bướm trả lời rất chậm rãi rằng đó là cây nấm, đúng là cây nấm ấy, như thể cô bé vừa hỏi thành "
                    "tiếng, và chỉ một lát sau nó đã khuất dạng."] * 4)


@pytest.fixture(scope="module")
def lines(tmp_path_factory):
    """(text, font, size, rect, baseline) of every printed line of the rendered page."""
    work = tmp_path_factory.mktemp("typeset")
    out = work / "out.pdf"
    BabelDocEngine(parse_pair("en-vi")).render(
        BOOK, {SHORT_SOURCE: SHORT, WRAPPED_SOURCE: WRAPPED, CRAMPED_SOURCE: CRAMPED}, out, work, "23")
    with pymupdf.open(out) as doc:
        assert len(doc) == 1
        found = []
        for block in doc[0].get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if spans:
                    found.append(("".join(s["text"] for s in line["spans"]), spans[0]["font"],
                                  max(s["size"] for s in spans), pymupdf.Rect(line["bbox"]), spans[0]["origin"][1]))
    return sorted(found, key=lambda line: line[4])


def source_line(text):
    with pymupdf.open(BOOK) as doc:
        return doc[22].search_for(text)[0]


def test_a_short_line_widens_to_keep_the_original_size(lines):
    line = next(l for l in lines if "vặn lại" in l[0])
    assert line[0].strip() == SHORT
    assert line[2] == pytest.approx(SIZE, abs=0.1)
    source = source_line(SHORT_SOURCE)
    assert source.x1 + 20 < line[3].x1 <= COLUMN_RIGHT + 1


def test_vietnamese_is_printed_in_crimson_pro(lines):
    for word in ("vặn lại", "tự giải thích", "chậm rãi"):
        assert "CrimsonPro" in next(l for l in lines if word in l[0])[1].replace(" ", "")


def test_latin_lines_follow_the_source_line_pitch(lines):
    start = next(i for i, l in enumerate(lines) if "tự giải thích" in l[0] or "Alice đáp" in l[0])
    first, second = lines[start], lines[start + 1]
    assert first[2] == pytest.approx(SIZE, abs=0.1)
    with pymupdf.open(BOOK) as doc:
        page = doc[22]
        first_source = page.search_for('"I can\'t explain myself')[0]
        next_source = page.search_for("you see—being so many")[0]
    source_pitch = next_source.y0 - first_source.y0
    assert second[4] - first[4] == pytest.approx(source_pitch, abs=0.4)


def test_text_that_cannot_fit_shrinks_inside_the_column_and_does_not_grow_downwards(lines):
    cramped = [l for l in lines if any(w in l[0] for w in ("chậm rãi", "thành tiếng", "khuất dạng", "cây nấm"))]
    assert cramped and all(l[2] < SIZE * 0.85 for l in cramped)
    last_source_line = source_line("out of sight.")
    assert all(l[3].x1 <= COLUMN_RIGHT + 1 for l in cramped)
    assert all(l[4] <= last_source_line.y1 + 1 for l in cramped)
