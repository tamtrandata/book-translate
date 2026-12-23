"""DISS-77: preserve real Chinese PDF fragment boundaries and source pages."""

import json
from dataclasses import asdict, replace
from importlib.metadata import version

import pytest

from chinese_reader_fixture import PROSE_GLYPHS, ROWS
from booktrans import book as bk, formulas, sample
from booktrans.engine import ordering
from booktrans.engine.babeldoc_engine import BabelDocEngine, EngineError
from booktrans.engine.occurrences import verify_render
from booktrans.languages import Pair
from booktrans.paragraphs import Piece, _geometry_join, group, occurrence_key, piece_key
from booktrans.translate import BookTranslator


def pieces(rows):
    return [Piece(page=r['page'], box=tuple(r['box']), order=r['order'], occurrence=r['index'],
                  glyph_text=r['shown'], page_height=r['page_height'], start_anchor=r['start_anchor'],
                  end_anchor=r['end_anchor']) for r in rows]


def test_pdf_compatibility_glyphs_match_real_aquarium_text(monkeypatch):
    source = '4. 我把鼻子頂著金魚缸向裡看，金魚一邊游一邊嘴巴一張張的喝水，我的嘴巴也不由'
    target = '4. 我把鼻子頂著金魚缸向裡看,金魚一邊游一邊嘴巴一張張的喝水,我的嘴巴也不由'
    block = ordering._Block(0, ordering._norm(source), 4, (71, 540, 525, 589), False)
    monkeypatch.setattr(ordering, '_blocks', lambda _: [block])
    found = ordering.locate('unused', [target])
    assert found[0].page == 5


def test_fixed_width_chinese_prose_is_not_classified_as_code():
    glyphs = [formulas._Char(char, box, mono) for char, box, mono in PROSE_GLYPHS]
    assert formulas._fixed_pitch(glyphs)
    assert not formulas._looks_like_code(glyphs, chinese=True)
    assert formulas._looks_like_code(glyphs, chinese=False)
    assert formulas._looks_like_code([replace(c, mono=True) for c in glyphs], chinese=True)


def test_real_fan_fragments_reach_request_without_inserted_spaces():
    rows = [r for r in ROWS if r['page'] == 7 and 8 <= r['index'] <= 12]
    units = group([r['text'] for r in rows], pieces(rows))
    assert len(units) == 1
    assert units[0].text == '1. 愛情像把扇子,舊了沒關係,撕破就不好。'
    assert units[0].keys == tuple(occurrence_key(7, r['index'], r['text']) for r in rows)

    class OfflineProvider:
        def identity(self):
            return 'offline:uncalled'

    request = BookTranslator(OfflineProvider(), None, Pair('zh', 'vi'))._request(units, 0)
    assert '愛情像把扇子' in request.user
    assert '扇 子' not in request.user


def test_fan_is_not_joined_without_proof_of_glyph_adjacency():
    rows = [r for r in ROWS if r['page'] == 7 and 8 <= r['index'] <= 12]
    known = pieces(rows)
    known[1] = replace(known[1], start_anchor=None)
    units = group([r['text'] for r in rows], known)
    assert units[0].parts == (rows[0]['text'],)


def test_cross_page_continuation_keeps_pages_and_leaves_repeated_footer_separate():
    rows = [r for r in ROWS if (r['page'] == 4 and r['index'] in (5, 6, 7))
            or (r['page'] == 5 and r['index'] in (0, 16, 17))]
    units = group([r['text'] for r in rows], pieces(rows))
    joined = next(u for u in units if '節奏快促的都市人' in u.text)
    assert joined.parts == (rows[0]['text'], rows[3]['text'])
    assert joined.keys == (occurrence_key(4, 5, rows[0]['text']), occurrence_key(5, 0, rows[3]['text']))
    assert all(len(u.parts) == 1 for u in units if any('閱讀地圖' in s or '成功高中' in s for s in u.parts))


def test_sample_selects_aquarium_page_not_page_six(tmp_path):
    rows = [r for r in ROWS if (r['page'], r['index']) in ((5, 10), (6, 0))]
    book = bk.Book(tmp_path / 'source.pdf', tmp_path, Pair('zh', 'vi'))
    book.paragraphs_file.write_text(json.dumps({'pdf': 'captured', 'paragraphs': [r['text'] for r in rows],
                                                 'pieces': [asdict(p) for p in pieces(rows)]}, ensure_ascii=False))
    selected, selected_pieces, indexes = sample.selected(book, None, 5)
    assert selected == [rows[0]['text']]
    assert selected_pieces[0].page == 5
    assert indexes == [(0, 5)]


def test_sample_refuses_old_chinese_reading_without_positions(tmp_path):
    row = next(r for r in ROWS if (r['page'], r['index']) == (5, 10))
    book = bk.Book(tmp_path / 'source.pdf', tmp_path, Pair('zh', 'vi'))
    book.paragraphs_file.write_text(json.dumps({'paragraphs': [row['text']], 'pieces': [asdict(Piece())]}))
    with pytest.raises(ValueError, match='Thiếu nguồn trang'):
        sample.selected(book, None, 5)


def test_old_chinese_reading_cannot_overwrite_a_pdf_without_positions(tmp_path):
    output = tmp_path / 'existing.pdf'
    output.write_bytes(b'existing PDF remains untouched')
    engine = BabelDocEngine(Pair('zh', 'vi'))
    with pytest.raises(EngineError, match='Thiếu vị trí mảnh'):
        engine.render(tmp_path / 'source.pdf', {}, output, tmp_path)
    assert output.read_bytes() == b'existing PDF remains untouched'


def test_distinct_columns_and_numbered_sentences_do_not_join():
    left = Piece(page=3, box=(55.439998626708984, 598.5291748046875, 272.28338623046875, 624.432373046875),
                 glyph_text='3. The Zero-Shot Machine-Generated Text Detection Problem')
    right = Piece(page=3, box=(332.4329833984375, 605.4024047851562, 542.107421875, 619.3405151367188),
                  glyph_text='d (x, pθ, q) ≜log pθ(x) −E˜x∼q(·|x) log pθ(˜x)')
    assert not _geometry_join(left, right, left.glyph_text, right.glyph_text)
    rows = [r for r in ROWS if (r['page'] == 1 and r['index'] in (0, 1, 2))
            or (r['page'] == 7 and r['index'] in (12, 13, 18))]
    units = group([r['text'] for r in rows], pieces(rows))
    assert [u.parts for u in units] == [(r['text'],) for r in rows]


def _expected(rows):
    return [{'text': r['text'], 'page': r['page'], 'occurrence': r['index'], 'box': r['box'],
             'order': r['order'], 'page_height': r['page_height']} for r in rows]


def _observed(rows):
    out = []
    for r in rows:
        x0, y0, x1, y1 = r['box']
        out.append({'text': r['text'], 'occurrence': {'booktrans_page_index': r['page'] - 1,
                    'booktrans_paragraph_index': r['index'], 'booktrans_source_order': r['order'],
                    'booktrans_bounds': (x0, r['page_height'] - y1, x1, r['page_height'] - y0)}})
    return out


def test_three_identical_characters_need_separate_answers_and_positions():
    rows = [r for r in ROWS if r['page'] == 7 and r['index'] in (16, 20, 46)]
    assert [r['text'] for r in rows] == ['這', '這', '這']
    translations = {piece_key(r['text'], p): answer for r, p, answer in zip(rows, pieces(rows),
                                                                           ['này', 'thế', 'đó'])}
    verify_render(_expected(rows), _observed(rows), [7], translations, {})
    missing = dict(translations)
    del missing[piece_key(rows[1]['text'], pieces(rows)[1])]
    with pytest.raises(ValueError, match='trang 7, vùng'):
        verify_render(_expected(rows), _observed(rows), [7], missing, {})
    verify_render(_expected(rows), _observed(rows), [7], {}, {'這': 'bản sửa'})  # a hand edit answers every identical source
    duplicate = _observed(rows) + _observed(rows[:1])
    with pytest.raises(ValueError, match='trang 7, vùng'):
        verify_render(_expected(rows), duplicate, [7], translations, {})


def test_three_to_one_resegmentation_is_refused_not_reassigned():
    rows = [r for r in ROWS if r['page'] == 7 and r['index'] in (28, 29, 30)]
    translations = {piece_key(r['text'], p): 'đoạn dịch' for r, p in zip(rows, pieces(rows))}
    changed = _observed(rows[:1])
    changed[0]['text'] = '鄉 是 一 個 人 童 年 的 搖 籃 , 壯年 的 撲 滿 , 晚 年 的'
    with pytest.raises(ValueError, match='trang 7, vùng'):
        verify_render(_expected(rows), changed, [7], translations, {})


def test_a_chinese_book_read_by_an_earlier_babeldoc_build_is_read_again(tmp_path):
    """DISS-79: BabelDOC now rejoins a line the layout model cut, so a read made before it numbers a page's paragraphs
    differently, and a stored translation would be printed at another paragraph's place."""
    row = next(r for r in ROWS if (r['page'], r['index']) == (5, 10))

    def stored(pair, reader):
        book = bk.Book(tmp_path / 'source.pdf', tmp_path / f'{pair.src}-{reader}', pair)
        book.work.mkdir(parents=True)
        data = {'paragraphs': [row['text']], 'pieces': [asdict(p) for p in pieces([row])]}
        book.paragraphs_file.write_text(json.dumps(data if reader is None else {**data, 'reader': reader}))
        return book

    assert bk.is_prepared(stored(Pair('zh', 'vi'), version('babeldoc')))
    assert not bk.is_prepared(stored(Pair('zh', 'vi'), '0.8.2+booktrans.3'))
    assert not bk.is_prepared(stored(Pair('zh', 'vi'), None))
    assert bk.is_prepared(stored(Pair('en', 'vi'), '0.8.2+booktrans.3'))
