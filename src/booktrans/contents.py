"""Keeps a table of contents as one: a row per entry, its dot leader and its page number in their columns.

BabelDOC reflows paragraphs, and it takes a contents page for one justified paragraph when the leader is
spaced (". . ."). A contents row is not text to reflow, so these rows are taken out of the pages BabelDOC
reads and printed back where they stood, with only the entry's title translated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from statistics import median

import pymupdf

from .languages import LANGUAGES, Pair
from .pdflock import one_at_a_time

MIN_ROWS = 3  # fewer rows with a leader on a page are a form's blanks or a stray line, not a contents page
MIN_DOTS = 3  # leader dots a long title still leaves before its page number; the title shrinks for them
COLUMN_GAP = 4.0  # in type sizes: a wider hole in a printed row separates two columns
DOT = ".․·…"
ROW = re.compile(
    rf"^(?P<title>.*?[^\s{DOT}](?:\.(?=\s))?)\s*(?P<leader>(?:[{DOT}]\s*){{4,}})(?P<number>\d{{1,4}}|[ivxlc]{{1,7}})\s*$")
LEADER = re.compile(rf"(?:[{DOT}]\s*){{4,}}")
FIGURE_SPACE = "\u2007"  # as wide as a digit


@dataclass(frozen=True)
class Row:
    page: int  # from 1
    title: str  # what is translated
    number: str
    box: tuple[float, float, float, float]
    baseline: float
    title_x: float
    leader_right: float
    pitch: float  # from one leader dot to the next
    number_right: float
    size: float
    colour: int
    flags: int  # PyMuPDF span flags: 2 italic, 4 serif, 16 bold
    padded: bool  # the source set two spaces before a one-digit number, to align it under two-digit ones


def applies(pair: Pair) -> bool:
    """Chinese pages are printed by the place of each BabelDOC paragraph, and the fonts here have no CJK."""
    return pair.src != "zh" and LANGUAGES[pair.dst].tier != "cjk"


def _printed_rows(page: pymupdf.Page) -> list[list[dict]]:
    """The page's horizontal characters as printed rows, left to right; a row ends at a column gap."""
    chars = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            if line["dir"] != (1.0, 0.0):
                continue
            for span in line["spans"]:
                chars += [{**c, "size": span["size"], "colour": span["color"], "flags": span["flags"]}
                          for c in span["chars"]]
    chars.sort(key=lambda c: c["origin"][1])
    lines: list[list[dict]] = []
    for c in chars:
        if lines and c["origin"][1] - lines[-1][0]["origin"][1] <= 0.3 * c["size"]:
            lines[-1].append(c)
        else:
            lines.append([c])
    rows = []
    for line in lines:
        line.sort(key=lambda c: c["origin"][0])
        row: list[dict] = []
        for c in (c for c in line if not c["c"].isspace()):
            if row and c["bbox"][0] - row[-1]["bbox"][2] > COLUMN_GAP * c["size"]:
                rows.append(row)
                row = []
            row.append(c)
        if row:
            rows.append(row)
    return rows


def _text(chars: list[dict]) -> tuple[str, list[dict | None]]:
    """The row's text with a space for each hole (two for a double one), and the character behind each letter."""
    text, at = "", []
    for previous, c in zip([None, *chars], chars):
        if previous:
            hole = c["bbox"][0] - previous["bbox"][2]
            spaces = 0 if hole <= 0.15 * c["size"] else 1 if hole <= 0.4 * c["size"] else 2
            text += " " * spaces
            at += [None] * spaces
        text += c["c"]
        at.append(c)
    return text, at


def _row(number: int, chars: list[dict]) -> Row | None:
    text, at = _text(chars)
    match = ROW.match(text)
    if not match or LEADER.search(match["title"]) or not any(ch.isalpha() for ch in match["title"]):
        return None
    title = " ".join(match["title"].split())
    dots = [c for c in at[match.start("leader"):match.end("leader")] if c]
    digits = [c for c in at[match.start("number"):match.end("number")] if c]
    steps = [b["origin"][0] - a["origin"][0] for a, b in zip(dots, dots[1:])]
    first = chars[0]
    return Row(
        page=number, title=title, number=match["number"],
        box=(min(c["bbox"][0] for c in chars), min(c["bbox"][1] for c in chars),
             max(c["bbox"][2] for c in chars), max(c["bbox"][3] for c in chars)),
        baseline=first["origin"][1], title_x=first["origin"][0], leader_right=dots[-1]["bbox"][2],
        pitch=median(steps), number_right=digits[-1]["bbox"][2], size=first["size"], colour=first["colour"],
        flags=first["flags"], padded=bool(re.match(r"\D*?\s{2}\d(?!\d)", match["title"])),
    )


@one_at_a_time
def find(pdf: Path, pages: list[int] | None = None) -> list[Row]:
    """The contents rows of the given pages (from 1; all for None), in reading order."""
    out: list[Row] = []
    with pymupdf.open(pdf) as doc:
        for number in pages or range(1, len(doc) + 1):
            page = doc[number - 1]
            if page.rotation:
                continue
            rows = [r for r in (_row(number, chars) for chars in _printed_rows(page)) if r]
            if len(rows) >= MIN_ROWS:
                out += rows
    return out


@one_at_a_time
def strip(pdf: Path, out: Path, rows: list[Row]) -> None:
    """Copy `pdf` to `out` without the text of `rows`."""
    with pymupdf.open(pdf) as doc:
        for number in sorted({r.page for r in rows}):
            page = doc[number - 1]
            for r in (r for r in rows if r.page == number):
                x0, y0, x1, y1 = r.box
                # Only the middle of the row: the boxes of neighbouring rows touch or overlap.
                page.add_redact_annot(pymupdf.Rect(x0, y0 + 0.4 * (y1 - y0), x1, y1 - 0.4 * (y1 - y0)), fill=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        doc.save(out, garbage=3, deflate=True)


def _fonts(pair: Pair):
    """A function giving the face for a row; Vietnamese serif rows use the face the rest of the book is set in."""
    from .engine.fonts import FONT_DIR
    from .figure_paint import font_file

    loaded: dict[str, pymupdf.Font] = {}

    def face(row: Row) -> pymupdf.Font:
        if pair.dst == "vi" and row.flags & 4:
            style = {0: "Regular", 2: "Italic", 16: "Bold", 18: "BoldItalic"}[row.flags & 18]
            path = FONT_DIR / f"CrimsonPro-{style}.ttf"
        else:
            path = font_file()
        if str(path) not in loaded:
            loaded[str(path)] = pymupdf.Font(fontfile=str(path))
        return loaded[str(path)]

    return face


def _draw(page: pymupdf.Page, row: Row, text: str, font: pymupdf.Font) -> None:
    writer = pymupdf.TextWriter(page.rect, color=pymupdf.sRGB_to_pdf(row.colour))
    if row.padded:
        text = re.sub(r"^(\D*? )(\d)(?!\d)", rf"\g<1>{FIGURE_SPACE}\g<2>", text)
    room = row.leader_right - row.title_x - (MIN_DOTS + 1) * row.pitch  # one step more for the hole before the first
    size = min(row.size, room / font.text_length(text, fontsize=1))
    writer.append((row.title_x, row.baseline), text, font=font, fontsize=size)
    end = row.title_x + font.text_length(text, fontsize=size)
    # Dots are counted from the right, so those of every row stand under each other.
    x = row.leader_right - font.text_length(".", fontsize=row.size)
    while x >= end + 0.5 * row.pitch:
        writer.append((x, row.baseline), ".", font=font, fontsize=row.size)
        x -= row.pitch
    number_x = row.number_right - font.text_length(row.number, fontsize=row.size)
    writer.write_text(page)
    # A writer of its own: MuPDF places each piece relative to the one before it, and the rounding adds up
    # along a long leader to a page number a point out of its column.
    number = pymupdf.TextWriter(page.rect, color=writer.color)
    number.append((number_x, row.baseline), row.number, font=font, fontsize=row.size)
    number.write_text(page)


@one_at_a_time
def paint(source: Path, rendered: Path, rows: list[Row], translations: dict[str, str], pair: Pair,
          pages: list[int]) -> None:
    """Print `rows` into `rendered`, whose pages are `pages` of `source`, and put back the links they carried."""
    face = _fonts(pair)
    with pymupdf.open(source) as original, pymupdf.open(rendered) as doc:
        for index, number in enumerate(pages):
            on_page = [r for r in rows if r.page == number]
            if not on_page:
                continue
            page = doc[index]
            for row in on_page:
                _draw(page, row, " ".join(translations.get(row.title, row.title).split()), face(row))
            kept = [link["from"] for link in page.get_links()]
            for link in original[number - 1].get_links():
                area = link["from"]
                if not any(area.intersects(pymupdf.Rect(r.box)) for r in on_page) or area in kept:
                    continue
                if link["kind"] == pymupdf.LINK_URI:
                    page.insert_link({"kind": link["kind"], "from": area, "uri": link["uri"]})
                elif link["kind"] == pymupdf.LINK_GOTO and len(doc) == len(original):
                    page.insert_link({"kind": link["kind"], "from": area, "page": link["page"], "to": link["to"]})
        copy = rendered.with_name(rendered.name + ".tmp")
        doc.save(copy, deflate=True)
    copy.replace(rendered)
