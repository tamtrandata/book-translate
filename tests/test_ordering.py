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
