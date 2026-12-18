"""The words printed inside a book's pictures: found with OCR, grouped into labels, kept in the work folder.

Boxes are in points on the page as it is displayed, so they hold for the original and for the rendered translation.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable

import pymupdf

from . import vision
from .pdflock import one_at_a_time
from .vision import Line, Word

FILE = "ocr.json"
MIN_AREA_SHARE = 0.02  # of the page; smaller pictures are icons and ornaments
ZOOM = 3
MIN_CONFIDENCE = 0.5
MIN_LETTERS = 2
MAX_TEXT_SHARE = 0.3  # a label more covered than this by the PDF's own words is that text, not the picture's
MAX_WORD_GAP = 1.5  # in line heights; Vision joins labels that merely share a baseline, such as axis ticks
SWATCH_MARKS = "-–—―－ー─━"  # what Vision reads a legend's stroke as; ー is a letter to str.isalpha
MIN_SWATCH_GAP = 0.25  # in line heights; a hyphen or 一 that belongs to the words stands closer to them

Box = tuple[float, float, float, float]
Reader = Callable[[bytes, int, int, str], list[Line]]


@dataclass(frozen=True)
class Label:
    text: str
    box: Box
    angle: int


@dataclass(frozen=True)
class Figure:
    page: int  # 1-based in the original PDF
    box: Box
    labels: tuple[Label, ...]


# A label's translation and its hand edits are stored under this key. It names the place as well as the text:
# the same word means different things in two figures, and must never be taken for a paragraph.
KEY_MARK = "\x1ffigure\x1f"


def label_key(page: int, label: Label) -> str:
    return f"{KEY_MARK}{page}\x1f{round(label.box[0])},{round(label.box[1])}\x1f{label.text}"


def is_label_key(source: str) -> bool:
    return source.startswith(KEY_MARK)


def key_page(key: str) -> int:
    return int(key[len(KEY_MARK):].split("\x1f", 1)[0])


def key_text(key: str) -> str:
    return key[len(KEY_MARK):].split("\x1f", 2)[2]


def _runs(line: Line, width: float, height: float) -> Iterable[list[Word]]:
    """The words of one line, cut at a word with no letter or digit (a legend's swatch) and at a wide gap.
    A dash set tight against a word with a digit is that word's minus sign and stays with it."""
    run: list[Word] = []
    glued = False  # the run is a minus sign so far: the word after it is measured from the word, not the sign
    for i, word in enumerate(line.words):
        if not any(c.isalnum() for c in word.text):
            if run:
                yield run
            run, glued = [], False
            after = line.words[i + 1] if i + 1 < len(line.words) else None
            if (after is not None and all(c in SWATCH_MARKS for c in word.text) and any(c.isdigit() for c in after.text)
                    and _gap(word, after, width, height, by=after) < MIN_SWATCH_GAP):
                run, glued = [word], True
            continue
        if run and not glued and _gap(run[-1], word, width, height) > MAX_WORD_GAP:
            yield run
            run = []
        glued = False
        run.append(word)
    if run:
        yield run


def _gap(a: Word, b: Word, width: float, height: float, by: Word | None = None) -> float:
    """The distance from `a` to `b` along the reading direction, in heights of `a` (of `by`, when given)."""
    by = by or a
    ax0, ay0, ax1, ay1 = a.box[0] * width, a.box[1] * height, a.box[2] * width, a.box[3] * height
    bx0, by0, bx1, by1 = b.box[0] * width, b.box[1] * height, b.box[2] * width, b.box[3] * height
    if a.angle in (90, 270):
        gap, size = (ay0 - by1 if a.angle == 90 else by0 - ay1), (by.box[2] - by.box[0]) * width
    else:
        gap, size = (bx0 - ax1 if a.angle == 0 else ax0 - bx1), (by.box[3] - by.box[1]) * height
    return gap / size if size > 0 else 0.0


def labels_from(lines: list[Line], box: Box) -> list[Label]:
    """The labels worth translating in what Vision read from the picture at `box`."""
    x, y, width, height = box[0], box[1], box[2] - box[0], box[3] - box[1]
    found = []
    for line in lines:
        if line.confidence < MIN_CONFIDENCE:
            continue
        for run in _runs(line, width, height):
            text = " ".join(w.text for w in run)
            if sum(c.isalpha() for c in text) < MIN_LETTERS:
                continue
            found.append(Label(text,
                               (round(x + min(w.box[0] for w in run) * width, 2),
                                round(y + min(w.box[1] for w in run) * height, 2),
                                round(x + max(w.box[2] for w in run) * width, 2),
                                round(y + max(w.box[3] for w in run) * height, 2)),
                               Counter(w.angle for w in run).most_common(1)[0][0]))
    return found


@one_at_a_time
def _past_swatch(png: bytes, line: Line, width: int, height: int) -> tuple[bytes, int, int, int, int] | None:
    """`line` cut out of the picture without the stroke it starts with: the PNG, its size, and where its top
    left corner lies in the picture. None when no stroke stands clear of the words."""
    x0 = max(0, int(min(w.box[0] for w in line.words) * width))
    y0 = max(0, int(min(w.box[1] for w in line.words) * height))
    x1 = min(width, int(max(w.box[2] for w in line.words) * width) + 1)
    y1 = min(height, int(max(w.box[3] for w in line.words) * height) + 1)
    picture = pymupdf.Pixmap(png)
    if picture.alpha:
        picture = pymupdf.Pixmap(picture, 0)
    paper = picture.pixel(x0, y0)

    def inked(x: int) -> bool:
        return any(sum(abs(a - b) for a, b in zip(picture.pixel(x, y), paper)) > 120 for y in range(y0, y1))

    columns = [inked(x) for x in range(x0, x1)]
    try:
        stroke = columns.index(True)
        gap = columns.index(False, stroke)
        words = columns.index(True, gap)
    except ValueError:
        return None
    if words - gap < MIN_SWATCH_GAP * (y1 - y0):
        return None
    cut, pad = x0 + (gap + words) // 2, (y1 - y0) // 2
    frame = pymupdf.IRect(cut - pad, y0 - pad, x1 + pad, y1 + pad)
    alone = pymupdf.Pixmap(picture.colorspace, frame, False)
    alone.set_rect(frame, paper)
    alone.copy(picture, pymupdf.IRect(cut, y0, x1, y1))
    alone.set_origin(0, 0)
    return alone.tobytes("png"), frame.width, frame.height, frame.x0, frame.y0


def _signed_number(line: Line) -> bool:
    """Whether the dash at the start of `line` is a minus or hyphen, one with a digit in the word after it."""
    rest = " ".join(w.text for w in line.words).lstrip(SWATCH_MARKS + " ")
    return any(c.isdigit() for c in rest.split(" ", 1)[0])


def _without_swatches(lines: list[Line], reader: Reader, picture: tuple[bytes, int, int, str],
                      checkpoint: Callable[[], None], holding: Callable[[], bool]) -> list[Line]:
    """`lines`, with each one that begins in a legend's stroke read again from its words alone. Vision joins
    the stroke to the label as a dash, which spoils the text and its box and can halve its confidence.
    Each reading takes its own turn: a stop pressed during the first ends the rest, and a pause holds the rest
    until the book goes on, with no turn held meanwhile."""
    png, width, height, src = picture
    out = []
    for line in lines:
        first = line.words[0] if line.words else None
        crop = None
        if first is not None and first.angle == 0 and first.text[:1] in SWATCH_MARKS and not _signed_number(line):
            crop = _past_swatch(png, line, width, height)
        again = []
        if crop is not None:
            cut, w, h, left, top = crop
            with vision.turn(checkpoint, holding):
                rereading = reader(cut, w, h, src)
            again = [Line(read.confidence, tuple(
                         Word(word.text, ((left + word.box[0] * w) / width, (top + word.box[1] * h) / height,
                                          (left + word.box[2] * w) / width, (top + word.box[3] * h) / height), word.angle)
                         for word in read.words))
                     for read in rereading if read.confidence >= MIN_CONFIDENCE]
        out.extend(again or [line])
    return out


def _covered(box: Box, others: Iterable[Box]) -> float:
    """The share of `box` that `others` cover, counting each of them separately."""
    area = (box[2] - box[0]) * (box[3] - box[1])
    if area <= 0:
        return 1.0
    shared = 0.0
    for o in others:
        w, h = min(box[2], o[2]) - max(box[0], o[0]), min(box[3], o[3]) - max(box[1], o[1])
        if w > 0 and h > 0:
            shared += w * h
    return shared / area


@one_at_a_time
def _pictures(pdf: Path, number: int) -> tuple[list[tuple[Box, bytes, int, int]], list[Box]]:
    """The pictures of page `number` large enough to read, rendered, and the boxes of the page's own words."""
    with pymupdf.open(pdf) as doc:
        page = doc[number - 1]
        if page.rotation:
            page.remove_rotation()
        whole = page.rect.get_area()
        boxes: list[pymupdf.Rect] = []
        for info in page.get_image_info():
            rect = pymupdf.Rect(info["bbox"]) & page.rect
            if rect.is_empty or rect.get_area() < MIN_AREA_SHARE * whole:
                continue
            if any((rect & seen).get_area() > 0.95 * max(rect.get_area(), seen.get_area()) for seen in boxes):
                continue  # one picture drawn twice, such as an image and its mask
            boxes.append(rect)
        out = []
        for rect in boxes:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), clip=rect)
            out.append((tuple(round(v, 2) for v in rect), pix.tobytes("png"), pix.width, pix.height))
        words = [tuple(w[:4]) for w in page.get_text("words")] if out else []
    return out, words


def read(pdf: Path, src: str, pages: list[int], *, checkpoint: Callable[[], None] = lambda: None,
         holding: Callable[[], bool] = lambda: False,
         progress: Callable[[int, int], None] = lambda done, total: None,
         reader: Reader | None = None) -> list[Figure]:
    reader = reader or vision.read_lines
    figures = []
    for done, number in enumerate(pages):
        checkpoint()
        progress(done, len(pages))
        pictures, words = _pictures(pdf, number)
        taken: list[Box] = []  # pictures can overlap, and a label in both is one label
        for box, png, width, height in pictures:
            with vision.turn(checkpoint, holding):
                lines = reader(png, width, height, src)
            lines = _without_swatches(lines, reader, (png, width, height, src), checkpoint, holding)
            labels = []
            for label in labels_from(lines, box):
                if _covered(label.box, words) > MAX_TEXT_SHARE or _covered(label.box, taken) > 0.5:
                    continue
                taken.append(label.box)
                labels.append(label)
            figures.append(Figure(number, box, tuple(labels)))
    return figures


def to_json(figures: Iterable[Figure]) -> list[dict]:
    return [asdict(f) for f in figures]


def from_json(stored: list[dict]) -> list[Figure]:
    return [Figure(f["page"], tuple(f["box"]),
                   tuple(Label(l["text"], tuple(l["box"]), l["angle"]) for l in f["labels"])) for f in stored]


def save(work: Path, fingerprint: str, src: str, pages: list[int], figures: list[Figure]) -> None:
    work.mkdir(parents=True, exist_ok=True)
    tmp = work / (FILE + ".tmp")
    tmp.write_text(json.dumps({"pdf": fingerprint, "src": src, "pages": pages,
                               "figures": to_json(figures)}, ensure_ascii=False))
    tmp.replace(work / FILE)


def load(work: Path, fingerprint: str, src: str, pages: list[int] | None = None) -> list[Figure] | None:
    """The stored figures of this PDF, or None when there are none for it; with `pages`, only if exactly those were read."""
    try:
        stored = json.loads((work / FILE).read_text())
    except FileNotFoundError:
        return None
    if stored["pdf"] != fingerprint or stored["src"] != src or (pages is not None and stored["pages"] != pages):
        return None
    return from_json(stored["figures"])
