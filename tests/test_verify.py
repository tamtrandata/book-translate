"""Intent: never auto-cut the meaning; shrink at most 15% else flag (captain's words / DISS-3 spec)."""
import pymupdf

from booktrans.verify import find_overlaps, font_shrinks, missing_translations

LINE = "Alice was beginning to get very tired of sitting by her sister"


def pdf(path, size, text=LINE, at=(50, 100)):
    d = pymupdf.open()
    d.new_page(width=420, height=595).insert_text(at, text, fontsize=size)
    d.save(path)
    return path


def test_shrink_over_15_percent_is_flagged_and_under_is_not(tmp_path):
    src = pdf(tmp_path / "s.pdf", 12)
    assert [round(s.ratio, 2) for s in font_shrinks(src, pdf(tmp_path / "a.pdf", 9.6))] == [0.2]
    assert font_shrinks(src, pdf(tmp_path / "b.pdf", 10.5)) == []  # 12.5% smaller is allowed


def test_overlapping_lines_from_different_blocks_are_found(tmp_path):
    d = pymupdf.open()
    p = d.new_page(width=420, height=595)
    p.insert_textbox(pymupdf.Rect(50, 100, 300, 160), "first paragraph of the book " * 2, fontsize=12)
    p.insert_textbox(pymupdf.Rect(60, 104, 310, 164), "second paragraph over it " * 2, fontsize=12)
    d.save(tmp_path / "o.pdf")
    assert find_overlaps(tmp_path / "o.pdf")


def test_text_cut_off_the_page_is_reported_missing(tmp_path):
    long = "Alice ran after the White Rabbit down the deep dark hole and fell for a very long time"
    p = pdf(tmp_path / "t.pdf", 7, long[:50])
    assert missing_translations(p, {"src": long}) == [long[-40:]]
    assert missing_translations(pdf(tmp_path / "u.pdf", 7, long), {"src": long}) == []
