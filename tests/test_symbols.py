"""Intent (DISS-87): "Chữ dịch ở chân trái không còn bị ký hiệu Wingdings (bút chì) in chồng lên giữa dòng trên mọi
trang". In the test book each page has a pencil, a Wingdings glyph of 14 pt, in the middle of the left footer's title.
BabelDOC leaves it where it was, and the Vietnamese title, longer than the Chinese one, runs through it. The fix gives
up the pencil: after the render, a symbol that the translated text prints over, and that the source did not have
text over, is taken out of the page.
The pages are drawn here with PyMuPDF's own symbol font (ZapfDingbats) in place of Wingdings, which cannot be shipped,
and the translated page's content is written glyph by glyph in the two forms BabelDOC's writer was seen to use.
The footer's measures are those of the test book: the pencil's glyph starts at 120.9 pt, 795 pt down the page."""
import pymupdf
import pytest

from booktrans.engine.symbols import drop_overprinted_symbols

PAGE_W, PAGE_H = 595.0, 842.0
PENCIL = ("zadb", 14.0, 120.9, 795.0, '"')
SOURCE_FOOTER = [("helv", 10.0, 75.9, 795.0, "Map"), PENCIL, ("helv", 10.0, 136.0, 795.0, "Old Days")]
TRANSLATED_FOOTER = ("helv", 8.0, 76.8, 795.0, "Ban do doc sach: Chuyen cu o thanh Nam")
SHORT_FOOTER = ("helv", 8.0, 76.8, 795.0, "Ban do")
BODY = ("helv", 10.0, 71.0, 300.0, "The town library counted its visitors for one year.")


def source_pdf(path, pages):
    with pymupdf.open() as doc:
        for runs in pages:
            page = doc.new_page(width=PAGE_W, height=PAGE_H)
            for font, size, x, y, text in runs:
                page.insert_text((x, y), text, fontname=font, fontsize=size)
        doc.save(path)
    return path


def translated_pdf(path, pages, glyph_blocks):
    """A PDF whose pages carry each glyph as BabelDOC's writer puts it: `BT /F 14 Tf 1 0 0 1 x y Tm <22> Tj ET`
    for a glyph that the page passes through, or the same operators in a text object that holds a whole run."""
    with pymupdf.open() as doc:
        for runs in pages:
            page = doc.new_page(width=PAGE_W, height=PAGE_H)
            page.insert_font(fontname="helv")
            page.insert_font(fontname="zadb")
            operations = []
            for font, size, x, y, text in runs:
                for char in text:
                    operation = f"/{font} {size} Tf 1 0 0 1 {x:.4f} {PAGE_H - y:.4f} Tm <{ord(char):02X}> Tj"
                    operations.append(f"BT {operation} ET" if glyph_blocks else operation)
                    x += pymupdf.get_text_length(char, fontname=font, fontsize=size)
            content = "\n".join(operations) if glyph_blocks else "BT\n" + "\n".join(operations) + "\nET"
            stream = doc.get_new_xref()
            doc.update_object(stream, "<<>>")
            doc.update_stream(stream, content.encode("latin-1"))
            doc.xref_set_key(page.xref, "Contents", f"{stream} 0 R")
        doc.save(path)
    return path


def symbols(path, number=1):
    """[(x, y) of the origin of every glyph of a symbol font on the page, in the page's own coordinates]."""
    found = []
    with pymupdf.open(path) as doc:
        for block in doc[number - 1].get_text("rawdict")["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    if "Dingbats" in span["font"]:
                        found += [(round(c["origin"][0], 1), round(c["origin"][1], 1)) for c in span["chars"]]
    return found


def words(path, number=1):
    with pymupdf.open(path) as doc:
        return doc[number - 1].get_text("text").split()


@pytest.fixture(params=[True, False], ids=["one glyph a text object", "one run a text object"])
def glyph_blocks(request):
    return request.param


def test_a_symbol_that_the_translated_text_prints_over_is_dropped_and_the_text_stays(tmp_path, glyph_blocks):
    source = source_pdf(tmp_path / "book.pdf", [SOURCE_FOOTER])
    rendered = translated_pdf(tmp_path / "book.vi.pdf", [[TRANSLATED_FOOTER, PENCIL]], glyph_blocks)
    assert symbols(rendered) == [(120.9, 795.0)]

    assert drop_overprinted_symbols(source, rendered, [1]) == 1

    assert symbols(rendered) == []
    assert words(rendered) == ["Ban", "do", "doc", "sach:", "Chuyen", "cu", "o", "thanh", "Nam"]


def test_a_symbol_with_no_text_over_it_stays_and_the_file_is_not_rewritten(tmp_path, glyph_blocks):
    source = source_pdf(tmp_path / "book.pdf", [SOURCE_FOOTER])
    rendered = translated_pdf(tmp_path / "book.vi.pdf", [[SHORT_FOOTER, PENCIL]], glyph_blocks)
    saved = rendered.read_bytes()

    assert drop_overprinted_symbols(source, rendered, [1]) == 0

    assert symbols(rendered) == [(120.9, 795.0)]
    assert rendered.read_bytes() == saved


def test_a_symbol_that_the_source_already_had_text_over_stays(tmp_path, glyph_blocks):
    decorated = [("helv", 10.0, 100.0, 795.0, "Reading map and notes"), PENCIL]
    source = source_pdf(tmp_path / "book.pdf", [decorated])
    rendered = translated_pdf(tmp_path / "book.vi.pdf", [[TRANSLATED_FOOTER, PENCIL]], glyph_blocks)

    assert drop_overprinted_symbols(source, rendered, [1]) == 0

    assert symbols(rendered) == [(120.9, 795.0)]


def test_a_symbol_elsewhere_on_the_page_stays_when_another_one_is_dropped(tmp_path, glyph_blocks):
    bullet = ("zadb", 10.0, 300.0, 400.0, '"')
    source = source_pdf(tmp_path / "book.pdf", [SOURCE_FOOTER + [bullet]])
    rendered = translated_pdf(tmp_path / "book.vi.pdf", [[BODY, bullet, TRANSLATED_FOOTER, PENCIL]], glyph_blocks)
    assert sorted(symbols(rendered)) == [(120.9, 795.0), (300.0, 400.0)]

    assert drop_overprinted_symbols(source, rendered, [1]) == 1

    assert symbols(rendered) == [(300.0, 400.0)]


def test_a_letter_drawn_at_the_place_of_a_dropped_symbol_stays(tmp_path, glyph_blocks):
    letter = ("helv", 14.0, 120.9, 795.0, "Q")
    source = source_pdf(tmp_path / "book.pdf", [SOURCE_FOOTER])
    rendered = translated_pdf(tmp_path / "book.vi.pdf", [[TRANSLATED_FOOTER, PENCIL, letter]], glyph_blocks)
    assert "Q" in "".join(words(rendered))

    assert drop_overprinted_symbols(source, rendered, [1]) == 1

    assert symbols(rendered) == []
    assert "Q" in "".join(words(rendered))


def test_only_the_pages_asked_for_are_changed(tmp_path, glyph_blocks):
    source = source_pdf(tmp_path / "book.pdf", [SOURCE_FOOTER, SOURCE_FOOTER])
    rendered = translated_pdf(tmp_path / "book.vi.pdf",
                              [[TRANSLATED_FOOTER, PENCIL], [TRANSLATED_FOOTER, PENCIL]], glyph_blocks)

    assert drop_overprinted_symbols(source, rendered, [2]) == 1

    assert symbols(rendered, 1) == [(120.9, 795.0)]
    assert symbols(rendered, 2) == []
