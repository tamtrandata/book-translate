"""Intent (DISS-84): a hand edit is kept for the paragraph it was typed for, not for every paragraph with the same
source words, and the edit of a paragraph that a newer reading joins to the words after it (DISS-79) is not lost.

The fixture is real geometry from the DISS-76 PDF (tests/chinese_reader_fixture.py): the running title and the
footer that print on pages 4 and 5, and page 7, where one printed line is cut by the layout model in three pieces."""

import json
from dataclasses import asdict
from importlib.metadata import version

import pymupdf
import pytest

from chinese_reader_fixture import ROWS, pieces
from booktrans import book as bk, edits as hand_edits, review
from booktrans.languages import Pair
from booktrans.paragraphs import occurrence_key

PAGES_4_5 = [r for r in ROWS if r['page'] in (4, 5)]
TITLE = '閱讀地圖 城南舊事'
TITLE_KEY = {4: occurrence_key(4, 6, TITLE), 5: occurrence_key(5, 16, TITLE)}
TITLE_VI = 'Bản đồ đọc sách · Chuyện cũ Thành Nam'

PAGE_7 = [r for r in ROWS if r['page'] == 7]
LINE = [r for r in PAGE_7 if r['index'] in (28, 29, 30)]  # 鄉 是 | 一 | 個 人 童 年 的 搖 籃 …, one printed line
SMALL_PIECE, BIG_PIECE = 28, 30
WHOLE_LINE = ' '.join(r['text'] for r in LINE)
WHOLE_KEY = occurrence_key(7, 28, WHOLE_LINE)


def key(page, number):
    row = next(r for r in ROWS if (r['page'], r['index']) == (page, number))
    return occurrence_key(page, number, row['text'])


def read(book, rows):
    book.paragraphs_file.write_text(json.dumps(
        {'pdf': 'captured', 'reader': version('babeldoc'), 'paragraphs': [r['text'] for r in rows],
         'pieces': [asdict(p) for p in pieces(rows)]}, ensure_ascii=False))


def positioned_book(tmp_path, rows, translations=None):
    book = bk.Book(tmp_path / 'source.pdf', tmp_path / 'work', Pair('zh', 'vi'))
    book.work.mkdir(parents=True)
    with pymupdf.open() as doc:
        for _ in range(7):
            doc.new_page(width=595, height=842)
        doc.save(book.pdf)
    read(book, rows)
    if translations is not None:
        (book.work / 'translations.json').write_text(json.dumps(translations, ensure_ascii=False))
    return book


def stored_edits(book):
    return json.loads(book.edits_file.read_text())


def at(rows, page, number):
    return next(i for i, r in enumerate(rows) if (r['page'], r['index']) == (page, number))


def joined(rows):
    """Page 7 as BabelDOC now reads it: the three pieces of the line are one paragraph whose box holds all of
    them, and each paragraph after it is numbered two less."""
    boxes = [r['box'] for r in LINE]
    box = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
    out = []
    for r in rows:
        if r['page'] != 7 or r['index'] < 28:
            out.append(r)
        elif r['index'] == 28:
            out.append({**r, 'text': WHOLE_LINE, 'box': box})
        elif r['index'] > 30:
            out.append({**r, 'index': r['index'] - 2})
    return out


def cut_in_two(row):
    """The running title of `row` as a layout model that cut it at its space would have read it: two paragraphs of
    four characters each, the box of the title shared at its middle."""
    left, right = row['text'].split(' ')
    x0, y0, x1, y1 = row['box']
    middle = (x0 + x1) / 2
    return ({**row, 'text': left, 'shown': left, 'box': (x0, y0, middle, y1)},
            {**row, 'text': right, 'shown': right, 'box': (middle, y0, x1, y1), 'index': row['index'] + 1})


class Reading:
    """What the layout engine hands `prepare` after reading the PDF."""

    def __init__(self, rows):
        self.rows = rows

    def extract(self, pdf, work, pages=None, progress=None):
        return [r['text'] for r in self.rows]

    def read_pieces(self, pdf, paragraphs):
        return pieces(self.rows)


class Lines:
    def __init__(self):
        self.lines = []

    def line(self, text, level='info'):
        self.lines.append((text, level))


def test_an_edit_typed_for_the_title_of_one_page_changes_that_page_and_no_other(tmp_path):
    book = positioned_book(tmp_path, PAGES_4_5, {TITLE_KEY[4]: TITLE_VI, TITLE_KEY[5]: TITLE_VI})
    review.save_edit(book, TITLE, 'Bản đồ đọc sách: Chuyện xưa phố Nam', paragraph=at(PAGES_4_5, 5, 16))
    assert stored_edits(book) == {TITLE_KEY[5]: 'Bản đồ đọc sách: Chuyện xưa phố Nam'}
    assert bk.current_translations(book) == {TITLE_KEY[4]: TITLE_VI, TITLE_KEY[5]: 'Bản đồ đọc sách: Chuyện xưa phố Nam'}


def test_an_edit_that_does_not_say_which_page_prints_the_title_is_refused(tmp_path):
    book = positioned_book(tmp_path, PAGES_4_5)
    with pytest.raises(review.EditRefused, match='several places'):
        review.save_edit(book, TITLE, 'x')
    with pytest.raises(review.EditRefused, match='not in the book'):
        review.save_edit(book, TITLE, 'x', paragraph=at(PAGES_4_5, 4, 5))
    assert not book.edits_file.exists()


def test_a_paragraph_whose_words_print_nowhere_else_is_edited_without_its_number(tmp_path):
    book = positioned_book(tmp_path, PAGES_4_5)
    text = next(r['text'] for r in PAGES_4_5 if r['index'] == 5 and r['page'] == 4)
    review.save_edit(book, text, 'bản sửa')
    assert stored_edits(book) == {key(4, 5): 'bản sửa'}


def test_an_edit_stored_by_text_still_reaches_each_page_it_reached_and_is_rewritten_by_place(tmp_path):
    book = positioned_book(tmp_path, PAGES_4_5, {TITLE_KEY[4]: TITLE_VI, TITLE_KEY[5]: TITLE_VI})
    book.edits_file.write_text(json.dumps({TITLE: 'cũ'}, ensure_ascii=False))
    assert bk.current_translations(book) == {TITLE_KEY[4]: 'cũ', TITLE_KEY[5]: 'cũ'}
    review.save_edit(book, TITLE, 'mới', paragraph=at(PAGES_4_5, 5, 16))
    assert stored_edits(book) == {TITLE_KEY[4]: 'cũ', TITLE_KEY[5]: 'mới'}


def test_the_review_screen_shows_an_edit_on_the_page_it_was_typed_for_only(tmp_path):
    book = positioned_book(tmp_path, PAGES_4_5, {TITLE_KEY[4]: TITLE_VI, TITLE_KEY[5]: TITLE_VI})
    review.save_edit(book, TITLE, 'bản sửa', paragraph=at(PAGES_4_5, 5, 16))

    def title_on(page):
        shown = review.page_view(book, None, tmp_path / 'out', page)['paragraphs']
        return next((p['edited'], p['translation'], p['also_on']) for p in shown if p['source'] == TITLE)

    assert title_on(4) == (False, TITLE_VI, [])
    assert title_on(5) == (True, 'bản sửa', [])


def test_an_edit_of_the_long_piece_of_a_line_is_kept_for_the_paragraph_that_joins_the_pieces(tmp_path):
    book = positioned_book(tmp_path, PAGE_7)
    review.save_edit(book, LINE[2]['text'], 'bản sửa của dòng', paragraph=at(PAGE_7, 7, BIG_PIECE))
    bk.prepare(book, Reading(joined(PAGE_7)))
    assert stored_edits(book) == {WHOLE_KEY: 'bản sửa của dòng'}


def test_the_edit_of_a_small_piece_does_not_become_the_translation_of_the_whole_line(tmp_path):
    book = positioned_book(tmp_path, PAGE_7)
    review.save_edit(book, LINE[0]['text'], 'quê là', paragraph=at(PAGE_7, 7, SMALL_PIECE))
    bk.prepare(book, Reading(joined(PAGE_7)))
    assert stored_edits(book) == {key(7, SMALL_PIECE): 'quê là'}


def test_when_both_halves_of_a_title_were_edited_the_first_half_gives_the_joined_paragraph_its_edit(tmp_path):
    first, second = cut_in_two(next(r for r in PAGES_4_5 if (r['page'], r['index']) == (4, 6)))
    cut = [r for r in PAGES_4_5 if (r['page'], r['index']) < (4, 6)] + [first, second] + [
        {**r, 'index': r['index'] + 1} if r['page'] == 4 else r for r in PAGES_4_5 if (r['page'], r['index']) > (4, 6)]
    old = json.loads(positioned_book(tmp_path, cut).paragraphs_file.read_text())
    first_key, second_key = (occurrence_key(4, r['index'], r['text']) for r in (first, second))
    carried = hand_edits.carry({first_key: 'nửa đầu', second_key: 'nửa sau'}, old,
                               [r['text'] for r in PAGES_4_5], pieces(PAGES_4_5))
    assert carried.edits == {TITLE_KEY[4]: 'nửa đầu', second_key: 'nửa sau'}
    assert (carried.moved, carried.longer, carried.lost) == (1, 1, 1)


def test_an_edit_follows_its_paragraph_when_a_new_reading_numbers_the_paragraphs_anew(tmp_path):
    book = positioned_book(tmp_path, PAGE_7)
    review.save_edit(book, '這', 'nay', paragraph=at(PAGE_7, 7, 46))
    bk.prepare(book, Reading(joined(PAGE_7)))
    assert stored_edits(book) == {occurrence_key(7, 44, '這'): 'nay'}


def test_an_edit_does_not_move_to_a_paragraph_that_sits_elsewhere_on_the_page(tmp_path):
    book = positioned_book(tmp_path, PAGE_7)
    review.save_edit(book, LINE[2]['text'], 'bản sửa của dòng', paragraph=at(PAGE_7, 7, BIG_PIECE))
    bk.prepare(book, Reading([r for r in PAGE_7 if r not in LINE]))
    assert stored_edits(book) == {key(7, BIG_PIECE): 'bản sửa của dòng'}


def test_an_edit_stored_by_text_stays_and_reaches_the_paragraphs_of_a_new_reading_by_place(tmp_path):
    book = positioned_book(tmp_path, PAGE_7)
    book.edits_file.write_text(json.dumps({'這': 'cũ'}, ensure_ascii=False))
    bk.prepare(book, Reading(joined(PAGE_7)))
    assert stored_edits(book) == {'這': 'cũ', key(7, 16): 'cũ', key(7, 20): 'cũ', occurrence_key(7, 44, '這'): 'cũ'}


def test_a_new_reading_tells_the_owner_how_many_edits_were_kept_and_which_need_a_look(tmp_path):
    book = positioned_book(tmp_path, PAGE_7)
    book.edits_file.write_text(json.dumps(
        {key(7, BIG_PIECE): 'bản sửa của dòng', key(7, SMALL_PIECE): 'quê là'}, ensure_ascii=False))
    after = joined(PAGE_7)
    log = Lines()
    bk.carry_edits(book, [r['text'] for r in after], pieces(after), log)
    assert log.lines == [('Giữ sửa tay theo chỗ in · 1 đoạn · 1 đoạn nay dài hơn đoạn đã sửa, nên xem lại'
                          ' · 1 sửa tay không còn đoạn nào ở chỗ cũ', 'warn')]
