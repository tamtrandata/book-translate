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
