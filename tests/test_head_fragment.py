"""Intent (DISS-86): "Trang 1 và 2 của sách thử không còn chữ Trung hay dòng dịch in chồng lên nhau ở mảnh đầu đoạn
(林海, Lâm Hải), và không còn dòng 6 pt."

On the sample book the layout model cuts the first characters of a paragraph's first line (林海 of 林海音原名…) into a
box of its own and leaves the paragraph's box spanning the whole line. The fragment was then answered with its own
text (Chinese printed over the translation) or translated alone ("Lâm Hải" printed over the next line), and the
paragraph, squeezed around it, shrank to 6 pt. The fixture is the real reading of pages 1 and 2 of that book."""
from dataclasses import replace

import pytest

from head_fragment_fixture import ROWS
from booktrans.cache import Cache
from booktrans.glossary import Entry, Glossary
from booktrans.languages import Pair
from booktrans.paragraphs import Piece, group, occurrence_key
from booktrans.providers.base import Completion, Price, Provider
from booktrans.translate import BookTranslator

PAIR = Pair("zh", "vi")
# (page, the fragment's index on its page, the index of the paragraph whose first line it starts), read off the page.
PAIRS = [(1, 16, 18), (1, 17, 19), (2, 2, 7), (2, 3, 8), (2, 4, 9), (2, 5, 10), (2, 6, 11)]


def pieces(rows):
    return [Piece(page=r["page"], box=r["box"], order=r["order"], occurrence=r["index"], glyph_text=r["glyph_text"],
                  page_height=r["page_height"], start_anchor=r["start_anchor"], end_anchor=r["end_anchor"])
            for r in rows]


def row(page, index):
    return next(r for r in ROWS if (r["page"], r["index"]) == (page, index))


def key(page, index):
    return occurrence_key(page, index, row(page, index)["text"])


class Answers(Provider):
    """Answers each request from `answers` by the Chinese it holds; costs nothing."""
    name, model = "stand-in", "fixed"

    def __init__(self, answers):
        self.answers, self.requests = answers, []

    def complete(self, system, user):
        self.requests.append(user)
        text = user.split("<translate>")[1]
        return Completion(next((a for source, a in self.answers.items() if source in text), "Bản dịch."), 10, 10, 0.0)

    def price(self):
        return Price(0, 0)


def run(tmp_path, rows, answers, glossary=None):
    provider = Answers(answers)
    result = BookTranslator(provider, Cache(tmp_path / "cache.sqlite"), PAIR, workers=1, glossary=glossary).run(
        [r["text"] for r in rows], pieces=pieces(rows))
    return result, provider


def test_a_fragment_cut_from_a_first_line_is_one_unit_with_the_paragraph_it_starts():
    units = group([r["text"] for r in ROWS], pieces(ROWS))
    assert len(units) == len(ROWS) - len(PAIRS)
    for page, fragment, body in PAIRS:
        unit = next(u for u in units if u.keys[0] == key(page, fragment))
        assert unit.parts == (row(page, fragment)["text"], row(page, body)["text"])
        assert unit.keys == (key(page, fragment), key(page, body))
        assert unit.dropcap
    assert not any(u.keys[0] in {key(p, b) for p, _, b in PAIRS} for u in units)


def test_a_small_box_that_is_not_at_the_start_of_a_paragraph_stays_a_paragraph_of_its_own():
    rows = [dict(r) for r in ROWS]
    # The 林海 of page 2 moved to the middle of its paragraph's first line, and the 民國 under it.
    fragment = next(r for r in rows if (r["page"], r["index"]) == (2, 4))
    x0, y0, x1, y1 = fragment["box"]
    fragment["box"] = (x0 + 200, y0, x1 + 200, y1)
    below = next(r for r in rows if (r["page"], r["index"]) == (2, 3))
    x0, y0, x1, y1 = below["box"]
    below["box"] = (x0, y0 + 40, x1, y1 + 40)
    units = group([r["text"] for r in rows], pieces(rows))
    alone = {u.keys[0] for u in units if len(u.parts) == 1}
    assert {occurrence_key(2, 4, "林 海"), occurrence_key(2, 3, "民 國")} <= alone
    assert len(units) == len(ROWS) - (len(PAIRS) - 2)


def test_the_paragraph_carries_the_words_of_its_fragment_and_the_fragment_prints_nothing(tmp_path):
    rows = [r for r in ROWS if r["page"] == 2 and r["index"] in (6, 11)]
    result, provider = run(tmp_path, rows, {"林海音": "Lâm Hải Âm, ngay từ khi chào đời đã được báo trước một cuộc đời phi thường."})
    assert len(provider.requests) == 1
    assert "林海音,一生下來就預卜著不平凡的" in provider.requests[0]
    assert result.translations[key(2, 6)] == "​"
    assert result.translations[key(2, 11)].startswith("Lâm Hải Âm, ngay từ khi chào đời")
    assert result.total == 1 and result.replaced == 1


def test_a_number_in_the_fragment_must_still_be_in_the_translation(tmp_path):
    rows = [r for r in ROWS if r["page"] == 2 and r["index"] in (2, 7)]
    result, _ = run(tmp_path, rows, {"21 歲": "Năm hai mươi mốt tuổi, Lâm Hải Âm kết hôn với Hạ Thừa Doanh."})
    flagged = [(f.source, [i.kind for i in f.issues]) for f in result.flags]
    assert flagged == [(row(2, 7)["text"], ["numbers"])]


def test_a_name_that_the_cut_splits_is_still_found_by_the_glossary(tmp_path):
    rows = [r for r in ROWS if r["page"] == 2 and r["index"] in (6, 11)]
    glossary = Glossary(True, [Entry("林海音", "Lâm Hải Âm")])
    result, _ = run(tmp_path, rows, {"林海音": "Hải Âm, ngay từ khi chào đời đã được báo trước một cuộc đời phi thường."},
                    glossary)
    assert [(f.source, [i.kind for i in f.issues]) for f in result.flags] == [(row(2, 11)["text"], ["terms"])]
