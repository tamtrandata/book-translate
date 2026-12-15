"""Intent: context and cut-sentence joining need true reading order (captain's words: context of previous
paragraphs; join paragraphs cut by page). The fixture is the order real BabelDOC 0.8.2 asked in."""
import json

from booktrans.engine.ordering import reading_order
from booktrans.paragraphs import group

FIXTURE = "tests/fixtures/alice-a5-p4-6.pdf"
ASKED = json.load(open("tests/fixtures/alice-collected.json"))["paragraphs"]


def test_alice_pages_come_back_in_page_order_with_drop_cap_before_its_paragraph():
    ordered = reading_order(FIXTURE, ASKED)
    assert sorted(ordered) == sorted(ASKED)
    first_words = [p[:12] for p in ordered]
    assert first_words.index("Copyright, 1") < first_words.index("Alice in the") < first_words.index("lice was beg")
    assert first_words.index("lice was beg") < first_words.index("waistcoat-po") < first_words.index("Either the w")  # page 2 before page 3
    assert ordered[first_words.index("lice was beg") - 1] == "A"


def test_drop_cap_then_forms_one_unit_in_real_order():
    units = group(reading_order(FIXTURE, ASKED))
    assert any(u.dropcap and u.text.startswith("Alice was beginning") for u in units)


def test_lone_opening_quote_is_placed_and_joined_with_the_paragraph_it_opens(tmp_path):
    """Real case (Alice A5 page 9): BabelDOC lists the opening quote mark of '"Would it be of any use...'
    as a paragraph of its own, and the mark stayed on the page over the translated first line."""
    import pymupdf

    first = "She soon found out that the cause of this was the fan she was holding and dropped it hastily."
    quoted = ('"Would it be of any use, now," thought Alice, "to speak to this mouse? Everything is '
              'so out-of-the-way down here that I should think very likely it can talk."')
    d = pymupdf.open()
    page = d.new_page(width=420, height=595)
    page.insert_textbox(pymupdf.Rect(40, 40, 380, 120), first, fontsize=11)
    page.insert_textbox(pymupdf.Rect(40, 140, 380, 240), quoted, fontsize=11)
    d.save(tmp_path / "q.pdf")
    asked = ['"', quoted[1:], first]  # BabelDOC's order: out of page order, the quote loose

    ordered = reading_order(tmp_path / "q.pdf", asked)
    assert ordered == [first, '"', quoted[1:]]
    units = group(ordered)
    assert [u.text for u in units] == [first, quoted] and units[1].dropcap


FULL = "tests/fixtures/alice-a5-full.pdf"
FULL_ASKED = json.load(open("tests/fixtures/alice-full-collected.json"))["paragraphs"]  # BabelDOC's own order, 39 pages


def _after(ordered, start):
    return ordered[[p.startswith(start) for p in ordered].index(True) + 1]


def test_every_alice_chapter_opening_pairs_its_big_letter_even_beside_a_short_body():
    """Review finding: bodies of three lines or fewer start at the letter's right edge (pages 12, 22, 28, 36),
    and the chapter title was then joined with the body instead."""
    ordered = reading_order(FULL, FULL_ASKED)
    assert sorted(ordered) == sorted(FULL_ASKED)
    units = group(ordered)
    openings = [u.text[:12] for u in units if u.dropcap]
    assert len(openings) == 11  # ten chapter openings and the quoted one on page 9 ('"Would it be')
    for letter, body in [("T", "hey were indeed"), ("A", "t last the Caterpillar"), ("T", "here was a table"),
                         ('"H', 'ere!" cried Alice')]:
        assert any(p == letter and ordered[k + 1].startswith(body) for k, p in enumerate(ordered[:-1]))
    assert not any(u.text.startswith("III") and "hey were" in u.text for u in units)


def test_pieces_of_one_pdf_block_stay_together_and_in_order():
    """Review finding: BabelDOC cut '"Mine is a long and a sad tale!"' and '"Take some more tea,"' into pieces;
    the pieces were joined with unrelated text from other pages."""
    ordered = reading_order(FULL, FULL_ASKED)
    assert _after(ordered, '"Mine is a l').startswith("ong and a sad")
    assert _after(ordered, '"Ta').startswith("ke some more")


def test_opening_quote_goes_to_the_first_piece_of_its_block():
    """Real page 9: the loose quote mark belongs before 'Would it be of any use', not mid-sentence."""
    ordered = reading_order(FULL, FULL_ASKED)
    k = [p.startswith("Would it be of any use") for p in ordered].index(True)
    assert ordered[k - 1] == '"'


def test_each_alice_paragraph_is_located_on_its_page_with_the_box_of_its_text():
    """The review screen marks a paragraph on the original page; pages are the ones printed in the fixture."""
    from booktrans.engine.ordering import locate

    ordered = reading_order(FIXTURE, ASKED)
    where = {p[:12]: loc for p, loc in zip(ordered, locate(FIXTURE, ordered))}
    assert where["Copyright, 1"].page == 1 and where["Alice in the"].page == 1
    assert where["lice was beg"].page == 2 and where["waistcoat-po"].page == 3
    assert where["A"].page == 2 and where["A"].box == where["lice was beg"].box  # the drop cap sits with its paragraph
    x0, y0, x1, y1 = where["waistcoat-po"].box
    assert (round(x0), round(y0), round(x1), round(y1)) == (40, 41, 230, 167)
