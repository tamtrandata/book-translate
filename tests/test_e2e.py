"""Intent: full journey on a real book PDF through real BabelDOC (captain's words: done when >=95% of
paragraphs are replaced, no text over text, bilingual print with the original on even pages).
Needs BabelDOC's model files and ~1.5 GB memory; run with: pytest -m e2e"""
import pymupdf
import pytest

from booktrans import book as bk
from booktrans.engine.babeldoc_engine import BabelDocEngine
from booktrans.languages import parse_pair
from booktrans.providers import DeepSeekProvider
from booktrans.verify import find_overlaps, leftover_source_lines

pytestmark = pytest.mark.e2e
FIXTURE = "tests/fixtures/alice-a5-p4-6.pdf"


def test_alice_pages_translate_keep_layout_and_export_print(standin, tmp_path):
    pair = parse_pair("en-vi")
    standin.keep_words = {"Alice", "ALICE", "Rabbit", "Duchess"}
    book = bk.Book(__import__("pathlib").Path(FIXTURE).resolve(), tmp_path / "work", pair)
    engine = BabelDocEngine(pair)
    paragraphs = bk.prepare(book, engine)
    assert len(paragraphs) >= 5

    provider = DeepSeekProvider(api_key="k", base_url=standin.url)
    result = bk.translate(book, provider, genre="children", workers=2, max_usd=None)
    assert result.replaced_ratio >= 0.95

    out = bk.render_outputs(book, engine, tmp_path / "out", ["print", "side-by-side"])
    # The fixture's own "[Pg 5]" page tag already overlaps text in the source; translating must add none.
    assert len(find_overlaps(out["full"])) <= len(find_overlaps(FIXTURE))
    assert leftover_source_lines(out["full"], pair) == []
    with pymupdf.open(out["full"]) as d, pymupdf.open(FIXTURE) as o:
        assert len(d) == len(o)
        assert len(d[1].get_images()) == len(o[1].get_images()) > 0  # illustrations kept
    with pymupdf.open(out["print"]) as d:
        assert len(d) % 2 == 0 and d[0].get_text().strip() == ""
