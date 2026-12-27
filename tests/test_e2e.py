"""Intent: full journey on a real book PDF through real BabelDOC (captain's words: done when >=95% of
paragraphs are replaced, no text over text, bilingual print: original page, then its translation).
Needs BabelDOC's model files and ~1.5 GB memory; run with: pytest -m e2e"""
import json

import pymupdf
import pytest

from booktrans import book as bk
from booktrans import cli, vision
from booktrans.engine.babeldoc_engine import BabelDocEngine
from booktrans.languages import parse_pair
from booktrans.providers import DeepSeekProvider
from booktrans.verify import find_overlaps, leftover_source_lines
from webfixtures import scan_of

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


def test_babeldoc_reports_each_of_its_stages_while_it_reads_and_builds(tmp_path):
    """Approved plan DISS-26: the run log counts BabelDOC's sub-steps live, so BabelDOC's own events must come
    out of the worker process. The eleven names are the stages BabelDOC 0.8.2 runs with booktrans's settings."""
    from pathlib import Path

    stages = {
        "Parse PDF and Create Intermediate Representation", "DetectScannedFile", "Parse Page Layout",
        "Parse Paragraphs", "Parse Formulas and Styles", "Translate Paragraphs", "Typesetting", "Add Fonts",
        "Generate drawing instructions", "Subset font", "Save PDF",
    }
    engine = BabelDocEngine(parse_pair("en-vi"))
    pdf = Path(FIXTURE).resolve()
    reading, building = [], []
    paragraphs = engine.extract(pdf, tmp_path / "work", progress=reading.append)
    assert len(paragraphs) >= 5
    assert "Translate Paragraphs" in {e["stage"] for e in reading if e["type"] == "progress_end"}

    out = tmp_path / "out.pdf"
    engine.render(pdf, {p: p for p in paragraphs}, out, tmp_path / "work", progress=building.append)
    assert {e["stage"] for e in building if e["type"] == "progress_start"} == stages
    assert {e["stage"] for e in building if e["type"] == "progress_end"} == stages
    with pymupdf.open(out) as d:
        assert len(d) == 3


@pytest.mark.skipif(vision.unavailable_reason("en") is not None, reason="reads pages with Apple Vision")
def test_a_scanned_book_translates_from_the_command_line_with_no_source_left(standin, tmp_path, monkeypatch, capsys):
    """Approved DISS-114 plan: the command line labels a scan, translates it with no source text showing through,
    and the layout report raises no false «cut off» on a rebuilt scan page. Page 2 is stored sideways."""
    standin.keep_words = {"Alice", "ALICE", "Rabbit", "Duchess"}
    monkeypatch.setenv("BOOKTRANS_DEEPSEEK_URL", standin.url)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "stand-in")
    scan = scan_of(FIXTURE, tmp_path / "alice-scan.pdf", turned=(2,))
    assert cli.main(["translate", str(scan), "--work", str(tmp_path / "work"), "--out", str(tmp_path / "out"),
                     "--max-usd", "1"]) == 0
    assert "Sách scan" in capsys.readouterr().out
    report = json.loads((tmp_path / "work" / "layout-report.json").read_text())
    assert report["cut_off"] == [] and report["source_left"] == []
    with pymupdf.open(tmp_path / "out" / "alice-scan.vi.pdf") as doc:
        assert len(doc) == 3 and all(page.get_images() for page in doc)
