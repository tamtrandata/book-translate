"""Intent: full journey on a real book PDF through real BabelDOC (captain's words: done when >=95% of
paragraphs are replaced, no text over text, bilingual print: original page, then its translation).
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
        assert len(d) == 2 * len(pymupdf.open(FIXTURE)) and d[0].get_text().strip() != ""


def test_one_edited_paragraph_rebuilds_only_its_page_with_the_real_engine(standin, tmp_path):
    """Captain's words: edit one paragraph, then rebuild exactly that page. Real BabelDOC on Alice A5 pages 4-6."""
    from pathlib import Path

    from booktrans import review

    pair = parse_pair("en-vi")
    standin.keep_words = {"Alice", "ALICE", "Rabbit", "Duchess"}
    book = bk.Book(Path(FIXTURE).resolve(), tmp_path / "work", pair)
    engine = BabelDocEngine(pair)
    bk.prepare(book, engine)
    bk.translate(book, DeepSeekProvider(api_key="k", base_url=standin.url), genre="children", workers=2, max_usd=None)
    out = bk.render_outputs(book, engine, tmp_path / "out", ["print"])

    def texts():
        with pymupdf.open(out["full"]) as d:
            return [p.get_text() for p in d]

    before = texts()
    view = review.page_view(book, engine, tmp_path / "out", 3)
    target = next(p for p in view["paragraphs"] if len(p["source"]) > 80)
    assert view["paragraphs"] and all(p["box"] for p in view["paragraphs"] if p["translation"])
    review.save_edit(book, target["source"], "Thử sửa tay một đoạn trên trang ba.")
    review.rebuild_page(book, engine, tmp_path / "out", 3)
    after = texts()
    assert "Thử sửa tay một đoạn" in " ".join(after[2].split())
    assert after[0] == before[0] and after[1] == before[1] and len(after) == 3
    with pymupdf.open(out["print"]) as d:  # the bilingual file was rebuilt from the changed translation
        assert any("Thử sửa tay một đoạn" in " ".join(p.get_text().split()) for p in d)
    assert len(pymupdf.open(out["full"])[2].get_images()) == len(pymupdf.open(FIXTURE)[2].get_images())
