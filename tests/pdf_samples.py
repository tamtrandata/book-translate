"""Synthetic source PDFs with plain local text for the two spacing/outline checks.

leading-source.pdf: page 1 with 9pt abstract lines at 15pt leading and 11pt body lines at 20pt leading
(ratios 1.67 and 1.82, like the attached paper's original pages 1 and 3).
toc-source.pdf: 4 pages with a 4-entry outline tree (one level-2 entry) and a Contents page whose 3
entries are internal links to pages 2, 3 and 4.
"""
import json
import sys
from pathlib import Path

import pymupdf

FONT = "times-roman"
BOLD = "times-bold"


def wrap(text, fontname, fontsize, width):
    words = text.split()
    lines, current = [], ""
    for w in words:
        trial = (current + " " + w).strip()
        if pymupdf.get_text_length(trial, fontname=fontname, fontsize=fontsize) <= width or not current:
            current = trial
        else:
            lines.append(current)
            current = w
    if current:
        lines.append(current)
    return lines


def put_paragraph(page, x, y, text, fontname, fontsize, leading, width=468):
    lines = wrap(text, fontname, fontsize, width)
    for i, line in enumerate(lines):
        page.insert_text((x, y + i * leading), line, fontname=fontname, fontsize=fontsize)
    return len(lines), y + (len(lines) - 1) * leading


BODY_SOURCE = (
    "Assortment planning and pricing decisions jointly determine which products a retailer offers and "
    "what it charges for them, so the choice model at the core of these decisions shapes demand "
    "forecasts and long-run profit. This synthetic paragraph is written only to produce enough full "
    "lines for a spacing measurement, and each sentence is deliberately ordinary. A second sentence "
    "keeps every line nearly full so the layout model reads the whole block as one paragraph. A third "
    "sentence repeats the point without adding any specific claim about the model or the data. The final "
    "sentence closes the paragraph in plain wording so the block ends at a short last line."
)

ABSTRACT_SOURCE = (
    "In this synthetic abstract we describe the spacing experiment without making any factual claim. "
    "The lines are placed at a wider distance than the body text so that a translation can be measured "
    "against two different source leadings on the same page. Every line carries enough words to reach "
    "near the right edge of the text column, which helps the layout reader keep the lines together as one "
    "block. A second sentence adds a few more ordinary words to fill the column across several lines. "
    "A third sentence keeps the same rhythm and says nothing surprising at all. The closing sentence "
    "finishes the abstract in a short line."
)


def make_leading(path):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 120), "A Study of Line Spacing in Translated Documents", fontname=BOLD, fontsize=17)
    n_abs, last_abs = put_paragraph(page, 72, 175, ABSTRACT_SOURCE, FONT, 9, 15)
    page.insert_text((72, last_abs + 50), "Key words: spacing; typography; translation.", fontname=FONT, fontsize=9)
    page.insert_text((72, last_abs + 105), "1. Introduction", fontname=BOLD, fontsize=13)
    n_body, last_body = put_paragraph(page, 72, last_abs + 140, BODY_SOURCE, FONT, 11, 20)
    page.insert_text((303, 750), "1", fontname=FONT, fontsize=8)
    doc.save(path)
    doc.close()
    return {"abstract_lines": n_abs, "abstract_font": 9, "abstract_leading": 15,
            "body_lines": n_body, "body_font": 11, "body_leading": 20}


def make_toc(path):
    doc = pymupdf.open()
    entries = [
        ("Chapter 1 Introduction", 2),
        ("1.1 Background", 3),
        ("Chapter 2 Method", 4),
    ]
    # Create all four pages first so each internal link target already exists.
    for _ in range(4):
        doc.new_page(width=612, height=792)
    pages = [doc[i] for i in range(4)]
    # Page 1: Contents page with three clickable entries.
    page = pages[0]
    page.insert_text((72, 100), "Contents", fontname=BOLD, fontsize=18)
    y = 160
    for title, target in entries:
        page.insert_text((72, y), title, fontname=FONT, fontsize=12)
        width = pymupdf.get_text_length(title, fontname=FONT, fontsize=12)
        rect = pymupdf.Rect(72, y - 12, 72 + width, y + 4)
        page.insert_link({"kind": pymupdf.LINK_GOTO, "from": rect, "page": target - 1,
                          "to": pymupdf.Point(72, 90)})
        y += 32
    # Pages 2-4: one heading and one short body paragraph each.
    bodies = {
        2: ("Chapter 1 Introduction", "This chapter opens the synthetic booklet and explains its purpose in a few plain lines. The text is ordinary filler so the page has one translated block for the test. A third line completes the page's small paragraph."),
        3: ("1.1 Background", "This section gives background details in the same plain style. The lines are short and carry no claim about any real subject. A third line closes this paragraph as well."),
        4: ("Chapter 2 Method", "This chapter describes a simple method using a few ordinary sentences. Every line is synthetic filler created for this test. The final line ends the paragraph on page four."),
    }
    for pno in (2, 3, 4):
        page = pages[pno - 1]
        title, body = bodies[pno]
        page.insert_text((72, 110), title, fontname=BOLD, fontsize=18)
        put_paragraph(page, 72, 150, body, FONT, 11, 15)
        page.insert_text((303, 750), str(pno), fontname=FONT, fontsize=8)
    doc.set_toc([
        [1, "Contents", 1],
        [1, "Chapter 1 Introduction", 2],
        [2, "1.1 Background", 3],
        [1, "Chapter 2 Method", 4],
    ])
    doc.save(path)
    doc.close()
    with pymupdf.open(path) as d:
        links = []
        for i, pg in enumerate(d):
            for link in pg.get_links():
                if link.get("kind") == pymupdf.LINK_GOTO:
                    links.append({"from_page": i + 1, "to_page": link.get("page", -1) + 1,
                                  "rect": [round(v, 1) for v in link["from"]]})
        return {"toc": d.get_toc(), "links": links}


def main(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {
        "leading-source.pdf": make_leading(out / "leading-source.pdf"),
        "toc-source.pdf": make_toc(out / "toc-source.pdf"),
    }
    (out / "source-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
