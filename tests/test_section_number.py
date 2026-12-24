"""Intent: "Tiêu đề trang 1 đọc 'I. Lý do nhất định phải đọc' hoặc tương đương, không còn ký tự Trung '一、'
đứng cạnh chữ Việt."

On the sample book the layout model cuts the heading 一、必讀理由 into two boxes side by side: 一、 and 必讀理由. The title
was translated, but 一、 is too short to send to the translator, so it printed in Chinese beside the Vietnamese. The fixture
is the real reading of pages 1 and 2 of that book (tests/head_fragment_fixture.py); that one unit is also counted in
test_head_fragment.py."""
import pytest

from head_fragment_fixture import ROWS, pieces
from test_head_fragment import key, run
from booktrans.paragraphs import group

HEADINGS = [r for r in ROWS if r["page"] == 1 and r["index"] in (5, 6, 15)]


def test_the_number_of_a_heading_is_translated_with_its_title_and_its_own_box_prints_nothing(tmp_path):
    result, provider = run(tmp_path, HEADINGS, {"一、必讀理由": "I. Lý do nhất định phải đọc",
                                                "二、作者簡介": "II. Giới thiệu tác giả"})
    assert len(provider.requests) == 2  # the heading with its number, and the heading that is one box
    assert result.translations[key(1, 5)] == "​"
    assert result.translations[key(1, 6)] == "I. Lý do nhất định phải đọc"
    assert result.translations[key(1, 15)] == "II. Giới thiệu tác giả"


def moved(number_box):
    rows = [dict(r) for r in HEADINGS]
    rows[0]["box"] = number_box(rows[0]["box"])
    return rows


ALONE = [((r["text"],), False) for r in HEADINGS]
# Beside the title, in one line with it, a box that is no number is still a part of that line (DISS-92), but is not
# blanked as a number's box is.
NOT_A_NUMBER = [{**HEADINGS[0], "text": "前言", "glyph_text": "前言"}, *HEADINGS[1:]]


@pytest.mark.parametrize("why, rows, shape", [
    ("on another line", moved(lambda b: (b[0], b[1] + 40, b[2], b[3] + 40)), ALONE),
    ("far from the title", moved(lambda b: (b[0] - 40, b[1], b[2] - 40, b[3])), ALONE),
    ("not a number", NOT_A_NUMBER, [(("前言", "必讀理由"), False), (("二、作者簡介",), False)]),
])
def test_a_box_that_is_not_the_number_of_the_title_beside_it_is_not_blanked_like_one(why, rows, shape):
    units = group([r["text"] for r in rows], pieces(rows))
    assert [(u.parts, u.dropcap) for u in units] == shape
