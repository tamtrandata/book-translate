"""Intent: a scanned English PDF is read on this Mac and translated like a book with text of its own (captain's
words: stop refusing picture PDFs, «Chỉ tiếng Anh thôi»; spec: the approved DISS-114 plan). The pages are the Alice
fixture turned into pictures; the words expected from them are the fixture's own text. tests/test_e2e.py runs
BabelDOC on the same scan."""
import json

import pymupdf
import pytest

from booktrans import scan, vision
from webfixtures import scan_of

ALICE = "tests/fixtures/alice-a5-p4-6.pdf"
needs_vision = pytest.mark.skipif(vision.unavailable_reason("en") is not None, reason="reads pages with Apple Vision")


def read(tmp_path, **kwargs):
    scan.ensure_readable(tmp_path / "scan.pdf", "one-file", tmp_path / "work", "en", **kwargs)
    return tmp_path / "work" / scan.READABLE


@needs_vision
def test_the_lines_beside_a_drop_capital_are_read_whole(tmp_path):
    """The plan's «báo giá, dịch thử, dịch được»: page 2 opens with a two-line drop capital, which a finer
    rendering made Vision join with both lines and garble."""
    scan_of(ALICE, tmp_path / "scan.pdf")
    with pymupdf.open(read(tmp_path)) as doc:
        words = " ".join(doc[1].get_text().split())
    assert "was beginning to get very tired of sitting by her sister on the bank" in words
    assert "of having nothing to do. Once or twice she had peeped into the" in words


@needs_vision
@pytest.mark.parametrize("turned", [(), (2,)], ids=["upright", "turned"])
def test_read_words_lie_where_they_are_printed(tmp_path, turned):
    """The plan asks for rotated pages: the translation is drawn where the hidden words are, so they must lie on
    the printed ones, whose places the fixture's own text layer gives."""
    scan_of(ALICE, tmp_path / "scan.pdf", turned)
    with pymupdf.open(read(tmp_path)) as readable, pymupdf.open(ALICE) as original:
        for word in ("waistcoat-pocket", "MARMALADE", "whiskers"):
            found, printed = readable[2].search_for(word), original[2].search_for(word)
            assert found and abs(found[0].y0 - printed[0].y0) < 6 and abs(found[0].x0 - printed[0].x0) < 25, word
        found, printed = readable[1].search_for("daisy-chain"), original[1].search_for("daisy-chain")
        assert found and abs(found[0].y0 - printed[0].y0) < 6 and abs(found[0].x0 - printed[0].x0) < 25


@needs_vision
def test_reading_goes_on_from_the_page_it_stopped_at(tmp_path, monkeypatch):
    """The plan's «Tạm dừng và chạy tiếp hoạt động như sách thường; trang đã đọc không đọc lại»."""
    scan_of(ALICE, tmp_path / "scan.pdf")
    reads, real = [], vision.read_lines
    monkeypatch.setattr(vision, "read_lines", lambda *picture: reads.append(1) or real(*picture))

    class Stop(Exception):
        pass

    def stop_after_the_first_page():
        if reads:
            raise Stop

    with pytest.raises(Stop):
        read(tmp_path, checkpoint=stop_after_the_first_page)
    assert len(reads) == 1 and list(json.loads((tmp_path / "work" / scan.STATE).read_text())["pages"]) == ["0"]
    reads.clear()
    readable = read(tmp_path)
    assert len(reads) == 2
    with pymupdf.open(readable) as doc:
        assert "Copyright" in doc[0].get_text() and "waistcoat" in doc[2].get_text()


def test_a_scan_off_macos_is_refused_saying_why(monkeypatch):
    """The plan's «không phải macOS ... từ chối bằng câu dễ hiểu»."""
    monkeypatch.setattr("sys.platform", "linux")
    with pytest.raises(scan.ScanRefused, match="scan.*macOS"):
        scan.check_readable("en")
