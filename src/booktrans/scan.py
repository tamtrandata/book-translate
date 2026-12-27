"""Scanned books: pages that are only a picture are read with Apple Vision, and the words are written as invisible
text onto a copy of the PDF in the work folder. The layout engine reads and rebuilds that copy as it would any scan
that arrived with its own text layer; the owner's file is never changed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

import pymupdf

from . import vision
from .pdflock import one_at_a_time
from .runlog import SILENT, RunLog

MIN_TEXT_CHARS_PER_PAGE = 30  # a page of a book holds far more; a scanned page holds none
READABLE = "readable.pdf"
STATE = "scan.json"
SOURCES = ("en",)  # Vision reads more, but scanned books were only asked for in English
# 144 dpi. Finer is worse: from 180 dpi up, Vision joins a drop capital with the two lines beside it and garbles both.
ZOOM = 2.0
MAX_SIDE = 5000  # pixels; a poster-sized page would otherwise take gigabytes
FONT = "tiro"


class ScanRefused(ValueError):
    """A scanned PDF that cannot be read here; the message says why in the owner's words."""


def _bare(page: pymupdf.Page) -> bool:
    return len(page.get_text().strip()) < MIN_TEXT_CHARS_PER_PAGE


def _drawn(page: pymupdf.Page) -> bool:
    return bool(page.get_images() or page.get_drawings())


def sample_pages(total: int) -> list[int]:
    """Ten pages spread over the book, 0-based: enough to tell a scan without opening every page."""
    return sorted({round(i * (total - 1) / 9) for i in range(10)}) if total > 10 else list(range(total))


@one_at_a_time
def lacks_text(pdf: Path) -> bool:
    """True when the sampled pages hold, on average, less text than a page of a book."""
    with pymupdf.open(pdf) as doc:
        sample = sample_pages(len(doc))
        return sum(len(doc[i].get_text().strip()) for i in sample) < MIN_TEXT_CHARS_PER_PAGE * len(sample)


@one_at_a_time
def is_scan(pdf: Path) -> bool:
    """A book that is pictures of pages. A sparse PDF with nothing drawn on it is not one: there is nothing to read."""
    try:
        if not lacks_text(pdf):
            return False
    except (pymupdf.FileDataError, ValueError):
        return False  # a broken or locked file; the layout engine says what is wrong with it
    with pymupdf.open(pdf) as doc:
        return any(_bare(doc[i]) and _drawn(doc[i]) for i in sample_pages(len(doc)))


def check_readable(src: str) -> None:
    if src not in SOURCES:
        raise ScanRefused("PDF này là ảnh chụp (scan). Phần mềm chỉ đọc được sách scan tiếng Anh.")
    reason = vision.unavailable_reason(src)
    if reason:
        raise ScanRefused(f"PDF này là ảnh chụp (scan) nên chưa đọc được ở đây. {reason}")


NO_TEXT = "PDF này là ảnh chụp (scan) và không đọc được chữ nào trong đó, nên không có gì để dịch."


@one_at_a_time
def _picture(pdf: Path, index: int) -> tuple[bytes, int, int] | None:
    """The page as it is shown, for Vision; None for a page that needs no reading."""
    with pymupdf.open(pdf) as doc:
        page = doc[index]
        if not (_bare(page) and _drawn(page)):
            return None
        zoom = min(ZOOM, MAX_SIDE / max(page.rect.width, page.rect.height))
        pixels = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return pixels.tobytes("png"), pixels.width, pixels.height


def _read_page(pdf: Path, index: int, src: str, checkpoint: Callable[[], None],
               holding: Callable[[], bool]) -> list:
    """The page's lines as stored in the state file: [[words, boxes and reading angle], ...]."""
    picture = _picture(pdf, index)
    if picture is None:
        return []
    with vision.turn(checkpoint, holding):
        lines = vision.read_lines(*picture, src)
    return [[[w.text, list(w.box), w.angle] for w in line.words] for line in lines if line.words]


@one_at_a_time
def _page_total(pdf: Path) -> int:
    with pymupdf.open(pdf) as doc:
        return len(doc)


def has_readable_text(pdf: Path, src: str) -> bool:
    """A quick look at import: does Vision find any words on the sampled pages? Stops at the first page that has some."""
    return any(_read_page(pdf, i, src, lambda: None, lambda: False) for i in sample_pages(_page_total(pdf)))


def ensure_readable(pdf: Path, digest: str, work: Path, src: str, *, log: RunLog = SILENT,
                    checkpoint: Callable[[], None] = lambda: None,
                    holding: Callable[[], bool] = lambda: False) -> None:
    """For a scan, leave `work`/readable.pdf: `pdf` with its words written under the pictures. `digest` identifies
    the content of `pdf`. Each page's words are saved as soon as they are read, so a run that is paused, stopped or
    killed goes on from there instead of reading the page again. A book with text of its own gets no copy.
    """
    readable, state_file = work / READABLE, work / STATE
    if not is_scan(pdf):
        readable.unlink(missing_ok=True)
        return
    try:
        state = json.loads(state_file.read_text())
    except (FileNotFoundError, ValueError):
        state = {}
    if state.get("pdf") != digest:
        state = {"pdf": digest, "pages": {}}
        readable.unlink(missing_ok=True)
    if readable.exists():
        return
    check_readable(src)
    work.mkdir(parents=True, exist_ok=True)
    total = _page_total(pdf)
    for i in range(total):
        if str(i) in state["pages"]:
            continue
        log.step(f"Đọc chữ trong trang scan · trang {i + 1}/{total}", i + 1, total)
        state["pages"][str(i)] = _read_page(pdf, i, src, checkpoint, holding)
        _replace(state_file, json.dumps(state, ensure_ascii=False))
    log.step(None)
    found = {int(i): lines for i, lines in state["pages"].items() if lines}
    if not found:
        raise ScanRefused(NO_TEXT)
    _write_layer(pdf, found, readable)
    log.line(f"Sách scan · đã đọc chữ trên {len(found)}/{total} trang")


def _replace(path: Path, text: str) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


@one_at_a_time
def _write_layer(pdf: Path, found: dict[int, list], out: Path) -> None:
    font = pymupdf.Font(FONT)
    temporary = out.with_name(out.name + ".tmp")
    with pymupdf.open(pdf) as doc:
        for index, lines in sorted(found.items()):
            page = doc[index]
            # Vision saw the page as it is shown; turning the page's content that way makes its places ours.
            if page.rotation:
                page.remove_rotation()
            own = [pymupdf.Rect(w[:4]) for w in page.get_text("words")]
            page.wrap_contents()  # an unbalanced transform left by the page would move the inserted text
            # Embedded rather than the built-in Times, which has no curly quotes or dashes.
            page.insert_font(fontname="scan", fontbuffer=font.buffer)
            for words in lines:
                _write_line(page, font, words, own)
        doc.save(temporary, garbage=3, deflate=True)
    os.replace(temporary, out)


def _write_line(page: pymupdf.Page, font: pymupdf.Font, words: list, own: list[pymupdf.Rect]) -> None:
    width, height = page.rect.width, page.rect.height
    boxes = [pymupdf.Rect(b[0] * width, b[1] * height, b[2] * width, b[3] * height) for _, b, _ in words]
    # A scanned page may carry a little text already, such as a stamped number; it must not be there twice.
    if any(box.intersects(other) for box in boxes for other in own):
        return
    text, angle = " ".join(t for t, _, _ in words), words[0][2]
    r = pymupdf.Rect(boxes[0])
    for box in boxes[1:]:
        r |= box
    along, across = (r.width, r.height) if angle in (0, 180) else (r.height, r.width)
    unit = font.text_length(text, 1)
    if along <= 0 or unit <= 0:
        return
    rise = across * 0.22  # the baseline sits about this far above the bottom of a line's box
    origin = {0: (r.x0, r.y1 - rise), 90: (r.x1 - rise, r.y1),
              180: (r.x1, r.y0 + rise), 270: (r.x0 + rise, r.y0)}[angle]
    page.insert_text(origin, text, fontname="scan", fontsize=along / unit, rotate=angle, render_mode=3)
