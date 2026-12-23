"""Intent (DISS-92): "Trang 7 của sách thử 城南舊事 không còn mảnh chữ Trung nào in cạnh chữ Việt do bị bỏ qua không gửi
cho mô hình."

On the sample book the layout model cuts a printed line of page 7 into several boxes, and the reader cannot match
three of them to glyphs: 在「快樂」 (line 2), and 智 and 慧, (line 12). Each of the three stood alone, was taken for
"lone letters" and answered with its own text, so 12 pt Chinese was printed on the Vietnamese page. The fixture is
the real reading of that page (tests/line_fragment_fixture.py)."""
import re

import pytest

from line_fragment_fixture import ROWS, pieces
from test_head_fragment import run
from booktrans.paragraphs import group, keep_as_is, occurrence_key

HAN = re.compile("[㐀-鿿]")
LINE_2, LINE_12 = (13, 14, 15, 16, 17), (35, 36, 37, 38, 39, 40, 41, 42)
QUOTE_2 = "2. “Tuổi trẻ” và “nỗ lực” luôn đứng về phía “niềm vui” này."
QUOTE_12 = "12. Trí tuệ con người bày ra những kiểu cách giả dối cho đời, nhưng ai cũng thấy thật đáng yêu."
# What the translator reads is the glyphs of a box where the reader has them, so the sources are matched without spaces.
ANSWERS = {
    "子,舊了": "Cũ rồi thì không sao, rách thì không hay.",
    "年輕": QUOTE_2,
    "記得有人": "3. Có người từng nói, hành trình đời người như leo núi, đi nhiều đường oan nhưng rồi cũng tới đỉnh.",
    "有人得意": "11. Người đắc ý nhìn bóng lưng là biết, người thất ý nghe tiếng bước chân là biết.",
    "人類": QUOTE_12,
    "更多資訊": "Thêm thông tin: triển lãm tưởng niệm bà Lâm Hải Âm tại Đại học Thành Công, http://www.lib.ncku.edu.tw/"
                "service/extend/activities/2002linexhibit/index.html",
}


def row(index):
    return next(r for r in ROWS if r["index"] == index)


def key(index):
    return occurrence_key(7, index, row(index)["text"])


def keys(*indexes):
    return tuple(key(i) for i in indexes)


def test_the_boxes_of_one_printed_line_are_one_unit_whether_or_not_each_has_glyphs_of_its_own():
    units = group([r["text"] for r in ROWS], pieces(ROWS))
    assert [u.keys for u in units] == [keys(12), keys(*LINE_2), keys(18), keys(34), keys(*LINE_12), keys(43)]


def test_no_box_of_the_two_lines_is_printed_with_its_own_chinese_and_each_line_is_sent_whole(tmp_path):
    result, provider = run(tmp_path, ROWS, ANSWERS)
    for r in ROWS:
        assert not HAN.search(result.translations[key(r["index"])]), r["text"]
    assert len(provider.requests) == 6  # one for each unit, none left out as "not worth sending"
    assert "快 樂" in next(q for q in provider.requests if "年輕" in q)
    assert "智慧" in next(q for q in provider.requests if "人類" in q)
    for line, quote in ((LINE_2, QUOTE_2), (LINE_12, QUOTE_12)):
        assert " ".join(result.translations[key(i)] for i in line) == quote  # the answer, cut in the order of the boxes


def line_2(moves):
    rows = [dict(row(i)) for i in LINE_2]
    for r in rows:
        if r["index"] in moves:
            dx, dy = moves[r["index"]]
            x0, y0, x1, y1 = r["box"]
            r["box"] = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
    return rows


@pytest.mark.parametrize("why, rows", [
    ("on the line below", line_2({15: (0, 40)})),
    ("beside the line but a gap apart", line_2({15: (40, 0)})),
])
def test_a_box_without_glyphs_that_is_not_where_the_line_goes_on_stays_a_box_of_its_own_and_is_still_sent(
        tmp_path, why, rows):
    units = group([r["text"] for r in rows], pieces(rows))
    assert [u.keys for u in units] == [keys(13, 14), keys(15), keys(16, 17)]
    result, _ = run(tmp_path, rows, {"年輕": QUOTE_2, "快 樂": "Niềm vui", "這一": QUOTE_2})
    assert result.translations[key(15)] == "Niềm vui"


def test_a_spaced_row_of_chinese_characters_is_not_a_formula_of_lone_letters():
    assert not keep_as_is(row(15)["text"])
