"""Intent: formulas print right (captain's words about DISS-19: 'chưa ưng lắm, nhất là khi làm với mấy công thức';
spec items 1-6 of its approved plan). The fixture is pages 20-21 of O'Reilly's Think Bayes, where the ( ) and |
of formulas are drawn strokes, not text."""
import json
from dataclasses import asdict
from pathlib import Path

import pymupdf
from booktrans import book as bk
from booktrans.cache import Cache
from booktrans.checks import check, has_error
from booktrans.engine.ordering import locate
from booktrans.formulas import erase, page_strokes, read
from booktrans.languages import parse_pair
from booktrans.paragraphs import Piece, group, keep_as_is, split_translation
from booktrans.providers import DeepSeekProvider
from booktrans.translate import BookTranslator
from booktrans.verify import strokes_over_text

FIXTURE = Path(__file__).parent / "fixtures" / "think-bayes-formulas-p20-21.pdf"
PAIR = parse_pair("en-vi")

NOTATION = ("The usual notation for conditional probability is p A B , which is the probability of A given that B is "
            "true. In this example, A represents the prediction that I will have a heart attack in the next year, "
            "and B is the set of conditions I listed.")
IN_GENERAL = "In general, the probability of a conjunction is"
FOR_ANY = ("for any A and B. So if the chance of rain on any given day is 0.5, the chance of rain on two consecutive "
           "days is not 0.25, but probably a bit higher.")
ALONE = "p vanilla Bowl {v1}/ 4"  # p(vanilla|Bowl 1) = 3/4 on a line of its own
SADLY = "Sadly, p A B is not the same as p B A , but there is a way to get from one to the other: Bayes’s theorem."
ASKED = [NOTATION, IN_GENERAL, FOR_ANY, ALONE, SADLY]


def pieces():
    found = locate(FIXTURE, ASKED)
    return found, read(FIXTURE, ASKED, found)


def test_drawn_brackets_and_bars_are_put_back_where_they_are_printed():
    _, printed = pieces()
    assert printed[0].text.startswith("The usual notation for conditional probability is p(A|B), which is")
    assert printed[0].formulas == ("p(A|B)",) and len(printed[0].strokes) == 3
    assert printed[4].formulas == ("p(A|B)", "p(B|A)")
    assert "p(A|B) is not the same as p(B|A), but" in printed[4].text


def test_text_without_drawn_strokes_is_left_alone():
    _, printed = pieces()
    assert printed[1].text is None and printed[1].strokes == () and printed[2].text is None


def test_a_formula_on_a_line_of_its_own_is_found_although_a_placeholder_hides_its_bracket():
    found, printed = pieces()
    assert found[3] is not None, "the words before {v1} locate the piece"
    assert printed[3].standalone == "formula" and printed[3].text == "p(vanilla|Bowl {v1})/ 4"


def test_a_sentence_with_a_formula_is_not_a_formula_on_its_own():
    _, printed = pieces()
    assert printed[0].standalone is None


def test_a_bracket_among_the_characters_of_a_placeholder_is_marked_inexact():
    _, printed = pieces()
    assert printed[3].inexact and not printed[0].inexact and not printed[4].inexact


def test_a_formula_printed_between_two_halves_of_a_sentence_is_noticed():
    found, _ = pieces()
    assert found[1].interrupted


def test_erasing_the_strokes_keeps_text_and_pictures(tmp_path):
    found, printed = pieces()
    boxes = {}
    for p in printed[:1]:
        for s in p.strokes:
            boxes.setdefault(s.page, []).append(s.rect)
    out = tmp_path / "erased.pdf"
    erase(FIXTURE, out, boxes)
    with pymupdf.open(FIXTURE) as a, pymupdf.open(out) as b:
        assert len(page_strokes(a[0])) - len(page_strokes(b[0])) == 3
        assert len(page_strokes(a[1])) == len(page_strokes(b[1]))  # untouched page keeps every stroke
        assert len(a[0].get_drawings()) - len(b[0].get_drawings()) == 3  # nothing painted over them
        assert a[0].get_text() == b[0].get_text()
        assert len(a[0].get_images()) == len(b[0].get_images())


def test_a_stroke_over_a_letter_is_counted_and_the_printed_page_has_none(tmp_path):
    assert strokes_over_text(FIXTURE) == []
    with pymupdf.open(FIXTURE) as doc:
        stroke = page_strokes(doc[0])[0]
        doc[0].insert_text((stroke.rect[0] - 1, stroke.rect[3] - 2), "Xyz", fontsize=10)
        doc.save(tmp_path / "over.pdf")
    assert [o.char for o in strokes_over_text(tmp_path / "over.pdf")][:1] == [stroke.char]


# ---- joining, cutting and what is sent

def test_a_sentence_cut_by_a_formula_no_paragraph_holds_is_cut_at_a_marker():
    units = group([IN_GENERAL, FOR_ANY], [Piece(interrupted=True), Piece()])
    assert len(units) == 1 and units[0].seams == ("{cut1}",)
    assert units[0].text == IN_GENERAL + " {cut1} " + FOR_ANY


def test_a_formula_paragraph_between_two_halves_is_not_sent_and_leaves_a_marker():
    units = group([IN_GENERAL, "p D H", FOR_ANY], [Piece(), Piece(standalone="formula"), Piece()])
    assert [(u.parts, u.verbatim) for u in units] == [((IN_GENERAL, FOR_ANY), False), (("p D H",), True)]
    assert units[0].seams == ("{cut1}",)


def test_a_code_block_between_two_halves_is_a_cut_point_but_is_sent_on_its_own_as_before():
    units = group(["The result we get", "x = 1\ny = 2", "is the same as before."],
                  [Piece(), Piece(standalone="code"), Piece()])
    assert units[0].seams == ("{cut1}",) and not units[1].verbatim and units[1].parts == ("x = 1\ny = 2",)


def test_a_paragraph_the_page_could_not_place_is_never_joined_to_the_sentence_before():
    """Before: 'p vanilla Bowl {v1}/ 4' was filed after 'In general ... is' and joined to it."""
    units = group([IN_GENERAL, ALONE, FOR_ANY], [Piece(), Piece(located=False), Piece()])
    assert [u.parts for u in units] == [(IN_GENERAL,), (ALONE,), (FOR_ANY,)]


def test_without_page_information_neighbours_join_as_before():
    assert [len(u.parts) for u in group([IN_GENERAL, FOR_ANY])] == [2]
    assert group([IN_GENERAL, FOR_ANY])[0].seams is None


def test_the_translation_is_cut_exactly_at_the_marker_not_by_length():
    parts = ("Putting it together, we have", "which reduces to 3/5.")
    pieces_ = split_translation("Ghép lại, ta có {cut1} rút gọn còn 3/5.", parts, False, ("{cut1}",))
    assert pieces_ == ["Ghép lại, ta có", "rút gọn còn 3/5."]
    assert split_translation("Ghép lại, ta có { cut 1 } rút gọn còn 3/5.", parts, False, ("{cut1}",)) == pieces_


def test_a_lost_or_doubled_marker_gives_no_cut():
    parts = ("Putting it together, we have", "which reduces to 3/5.")
    assert split_translation("Ghép lại, ta có rút gọn còn 3/5.", parts, False, ("{cut1}",)) is None
    assert split_translation("Ghép {cut1} lại {cut1} rút gọn.", parts, False, ("{cut1}",)) is None


def test_lone_letters_read_as_a_formula_and_words_do_not():
    assert keep_as_is("p D H") and keep_as_is("p H p D H")
    assert not keep_as_is("I am") and not keep_as_is("Prior") and not keep_as_is("a b c d e f g")


# ---- the check and the translator

FORMULA = "p(A|B)"


def test_a_translation_must_hold_every_formula_exactly_but_may_space_it():
    src = "Ký hiệu là p(A|B) và p(B|A)."
    assert not check("x", src, PAIR, formulas=("p(A|B)", "p(B|A)"))
    assert not check("x", "Ký hiệu là p (A | B) và p(B|A).", PAIR, formulas=("p(A|B)", "p(B|A)"))
    issues = check("x", "Ký hiệu là p(A và B) và p(B|A).", PAIR, formulas=("p(A|B)", "p(B|A)"))
    assert [i.kind for i in issues] == ["formulas"] and has_error(issues) and "p(A|B)" in issues[0].detail
    assert not check("x", "Ký hiệu là p(A và B).", PAIR)  # a paragraph without formulas is never flagged for them


def run(standin, tmp_path, **kw):
    provider = DeepSeekProvider(api_key="k", base_url=standin.url)
    bt = BookTranslator(provider, Cache(tmp_path / "c.sqlite"), PAIR, workers=1, **kw)
    found, printed = pieces()
    ps = [Piece(True, p.text, p.formulas, p.standalone, interrupted=loc.interrupted) for p, loc in zip(printed, found)]
    return bt.run(ASKED, pieces=ps)


def test_the_model_sees_the_formula_as_printed_and_is_told_to_copy_it(standin, tmp_path):
    result = run(standin, tmp_path)
    notation = next(r["body"]["messages"][1]["content"] for r in standin.chat_requests() if "usual notation" in r["body"]["messages"][1]["content"])
    assert "p(A|B), which is" in notation and "exactly as printed" in notation and "p(A|B)" in notation.split("<formulas>")[1]
    assert "p(A|B)" in result.translations[NOTATION] and not result.flags


def test_a_formula_alone_on_its_line_is_answered_with_itself_and_costs_no_request(standin, tmp_path):
    result = run(standin, tmp_path)
    assert result.translations[ALONE] == ALONE
    sent = [r["body"]["messages"][1]["content"].split("<translate>")[1] for r in standin.chat_requests()]
    assert not any("p(vanilla" in t for t in sent)


def test_a_paragraph_without_formulas_or_marker_gets_the_same_request_as_before(standin, tmp_path):
    provider = DeepSeekProvider(api_key="k", base_url=standin.url)
    BookTranslator(provider, Cache(tmp_path / "c.sqlite"), PAIR, workers=1).run(
        ["The bowls hold fifty vanilla cookies and thirty chocolate cookies between them."], pieces=[Piece()])
    (request,) = standin.chat_requests()
    assert "<formulas>" not in request["body"]["messages"][1]["content"]
    assert "<markers>" not in request["body"]["messages"][1]["content"]


def test_a_bracket_that_went_past_a_placeholder_is_flagged_when_the_paragraph_is_translated(standin, tmp_path):
    provider = DeepSeekProvider(api_key="k", base_url=standin.url)
    text = "The bowls hold fifty vanilla cookies, so p B {v1}/2 is what we assume."
    bt = BookTranslator(provider, Cache(tmp_path / "c.sqlite"), PAIR, workers=1)
    result = bt.run([text], pieces=[Piece(shown="The bowls hold fifty vanilla cookies, so p(B{v1})/2 is what we assume.",
                                         formulas=("p(B{v1})",), inexact=True)])
    (flag,) = result.flags
    assert [(i.kind, i.severity) for i in flag.issues] == [("formulas", "warn")] and "p(B{v1})" in flag.issues[0].detail


def test_a_model_that_rewrites_a_formula_gets_one_retry_and_a_good_second_answer_is_not_flagged(standin, tmp_path):
    standin.rewrite_formulas = 1
    result = run(standin, tmp_path)
    assert len([r for r in standin.chat_requests() if "<translate>\nThe usual notation" in r["body"]["messages"][1]["content"]
                and "previous answer had problems" in r["body"]["messages"][1]["content"]]) == 1
    assert not [f for f in result.flags if f.source == NOTATION]


def test_a_formula_still_rewritten_after_the_retry_is_flagged_and_the_translation_kept(standin, tmp_path):
    standin.rewrite_formulas = 99
    result = run(standin, tmp_path)
    flag = next(f for f in result.flags if f.source == NOTATION)
    assert [i.kind for i in flag.issues] == ["formulas"] and not flag.kept_source
    assert result.translations[NOTATION] == flag.translation
    tried = [r for r in standin.chat_requests() if "<translate>\nThe usual notation" in r["body"]["messages"][1]["content"]]
    assert len(tried) == 2


def test_a_paragraph_with_a_lost_formula_and_a_moved_bracket_has_one_flag_holding_both_issues(standin, tmp_path):
    standin.rewrite_formulas = 99
    provider = DeepSeekProvider(api_key="k", base_url=standin.url)
    bt = BookTranslator(provider, Cache(tmp_path / "c.sqlite"), PAIR, workers=1)
    result = bt.run([NOTATION], pieces=[Piece(shown=NOTATION.replace("p A B", "p(A|B)"), formulas=("p(A|B)",), inexact=True)])
    (flag,) = result.flags
    assert [(i.kind, i.severity) for i in flag.issues] == [("formulas", "error"), ("formulas", "warn")]


def test_the_two_halves_of_a_sentence_are_sent_once_together_never_alone(standin, tmp_path):
    result = run(standin, tmp_path)
    assert "{cut1}" not in result.translations[IN_GENERAL] + result.translations[FOR_ANY]
    sent = [r["body"]["messages"][1]["content"].split("<translate>\n")[1] for r in standin.chat_requests()]
    assert len([t for t in sent if "{cut1}" in t]) == 1
    assert not [t for t in sent if (IN_GENERAL in t or FOR_ANY in t) and "{cut1}" not in t]


# ---- the page: which strokes go

def test_strokes_are_erased_only_for_translated_paragraphs(tmp_path):
    found, printed = pieces()
    book = bk.Book(FIXTURE, tmp_path / "work", PAIR)
    book.work.mkdir(parents=True)
    stored = [Piece(True, p.text, p.formulas, p.standalone, tuple((s.page, *s.rect) for s in p.strokes)) for p in printed]
    book.paragraphs_file.write_text(json.dumps({"paragraphs": ASKED, "pieces": [asdict(p) for p in stored]}))
    translations = {NOTATION: "Ký hiệu p(A|B) ...", ALONE: ALONE, SADLY: SADLY}
    erase_map = bk.strokes_to_erase(book, translations)
    assert sum(len(v) for v in erase_map.values()) == 3  # NOTATION's three; the kept ones keep their drawing
    assert bk.strokes_to_erase(book, {NOTATION: NOTATION}) == {}


# ---- a book read before pieces existed, and a hand edit

def _book(tmp_path, with_pieces=True):
    book = bk.Book(FIXTURE, tmp_path / "work", PAIR)
    book.work.mkdir(parents=True)
    data = {"paragraphs": ASKED}
    if with_pieces:
        data["pieces"] = [asdict(Piece(formulas=("p(A|B)",) if t == NOTATION else ())) for t in ASKED]
    book.paragraphs_file.write_text(json.dumps(data))
    return book


def test_a_book_read_before_pieces_existed_counts_as_not_read(tmp_path):
    assert not bk.is_prepared(_book(tmp_path / "old", with_pieces=False))
    assert bk.is_prepared(_book(tmp_path / "new"))


def test_an_edit_that_loses_a_formula_keeps_its_formulas_mark(tmp_path):
    from booktrans import review
    book = _book(tmp_path)
    lost = ("Ký hiệu thông thường của xác suất có điều kiện là p(A và B), là xác suất của A khi biết B đúng. Trong ví dụ "
            "này, A là dự đoán rằng tôi sẽ bị đau tim trong năm tới, còn B là tập các điều kiện tôi đã liệt kê.")
    assert [i["kind"] for i in review.save_edit(book, NOTATION, lost)] == ["formulas"]
    assert review.save_edit(book, NOTATION, lost.replace("p(A và B)", "p(A|B)")) == []


def test_the_marks_of_an_edited_paragraph_keep_its_formulas_check(tmp_path):
    from booktrans import review
    book = _book(tmp_path)
    book.edits_file.write_text(json.dumps({NOTATION: "Ký hiệu thông thường của xác suất có điều kiện là p(A và B), là xác suất "
        "của A khi biết B đúng. Trong ví dụ này, A là dự đoán rằng tôi sẽ bị đau tim trong năm tới, còn B là tập các điều kiện "
        "tôi đã liệt kê."}))
    assert [i["kind"] for i in review._marks(book)[NOTATION]["issues"]] == ["formulas"]
