"""Intent: the captain asked to type the source and target languages by hand and the approved plan requires one
one-page print check for each new script target (Han, Japanese, Korean) plus the limited French to Vietnamese pair;
real BabelDOC on page 23 of Alice (1916); run with: pytest -m e2e"""
from importlib.metadata import version
from pathlib import Path

import pymupdf
import pytest

from booktrans.engine.babeldoc_engine import BabelDocEngine
from booktrans.engine.fonts import is_patched
from booktrans.languages import parse_pair

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not is_patched(version("babeldoc")),
                       reason="the patched BabelDOC wheel is built for macOS on Apple Silicon only"),
]
BOOK = Path("tests/fixtures/alice-a5-full.pdf").resolve()
TARGETS = [
    ("zh", "爱丽丝坐在河岸上，开始觉得非常无聊。她偷偷看了一眼姐姐正在读的书，可是书上既没有图画，也没有对话。"),
    ("ja", "アリスは川のほとりに座って、とても退屈してきました。お姉さんが読んでいる本をちらりと見ましたが、絵も会話もありませんでした。"),
    ("ko", "앨리스는 강가에 앉아서 몹시 지루해지기 시작했습니다. 언니가 읽고 있는 책을 슬쩍 보았지만 그림도 대화도 없었습니다."),
]


@pytest.mark.parametrize("dst,phrase", TARGETS, ids=[t[0] for t in TARGETS])
def test_one_page_print_check_for_each_new_target_script(dst, phrase, tmp_path):
    pair = parse_pair(f"en-{dst}")
    engine = BabelDocEngine(pair)
    work = tmp_path / "work"
    paragraphs = engine.extract(BOOK, work, "23")
    assert paragraphs
    out = tmp_path / f"out-{dst}.pdf"
    engine.render(BOOK, {p: phrase for p in paragraphs}, out, work, "23")
    with pymupdf.open(out) as doc:
        assert len(doc) == 1
        text = " ".join(doc[0].get_text().split())
    assert phrase in text
    assert "\ufffd" not in text and "□" not in text


def test_one_page_french_to_vietnamese_with_real_babeldoc(tmp_path):
    source = tmp_path / "fr.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=420, height=595)
        page.insert_textbox(pymupdf.Rect(40, 50, 380, 180),
                            "Le petit prince regarda le coucher de soleil. Il aimait cette lumière douce sur sa planète.",
                            fontsize=10)
        doc.save(source)
    pair = parse_pair("fr-vi")
    engine = BabelDocEngine(pair)
    work = tmp_path / "work"
    paragraphs = engine.extract(source, work)
    assert paragraphs
    vi = "Hoàng tử bé ngắm ánh hoàng hôn. Cậu thích ánh sáng dịu dàng ấy trên hành tinh của mình."
    out = tmp_path / "out.pdf"
    engine.render(source, {p: vi for p in paragraphs}, out, work)
    with pymupdf.open(out) as doc:
        assert len(doc) == 1
        text = " ".join(doc[0].get_text().split())
    assert "Hoàng tử bé ngắm ánh hoàng hôn" in text
    assert "\ufffd" not in text
