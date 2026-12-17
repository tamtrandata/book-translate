"""Prints translated labels over the pictures of a rendered translation."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

import pymupdf

from .figures import ZOOM, Box, Figure, Label, label_key
from .pdflock import one_at_a_time

MIN_SCALE = 0.7  # a label that fits only below this share of its own size stays in the source language
UNKNOWN_INK = (-0.08, 0.86)  # bottom and top of the ink, in ems, of letters the font cannot measure (CJK)
MAX_REACH = 40  # points searched for free background beyond each end of a label
MARK = 60  # summed RGB distance from the background at which a pixel counts as a drawn mark
INK = 120  # the same, at which a pixel inside the label counts as its ink
CLEARANCE = 1.5  # points kept between new text and the mark that ends its free space
FONT = "NotoSans-Regular.ttf"


def font_file() -> Path:
    """BabelDOC's NotoSans, which has every Vietnamese letter; fetched into BabelDOC's cache if it is not there."""
    from babeldoc.assets import assets

    from .engine import assets as whole_downloads

    whole_downloads.install()
    path, _ = assets.get_font_and_metadata(FONT)
    return Path(path)


class _Pixels:
    """The rendered picture, addressed in page points."""

    def __init__(self, page: pymupdf.Page, box: Box):
        clip = pymupdf.Rect(box) & page.rect
        self.pix = page.get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), clip=clip, alpha=False)

    def at(self, x: float, y: float) -> tuple[int, int, int] | None:
        px, py = int(x * ZOOM) - self.pix.x, int(y * ZOOM) - self.pix.y
        if 0 <= px < self.pix.width and 0 <= py < self.pix.height:
            return self.pix.pixel(px, py)[:3]
        return None


def _distance(a, b) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])


def _middle(colours: list[tuple[int, int, int]]) -> tuple[int, int, int]:
    return tuple(int(median(c[i] for c in colours)) for i in range(3))


def _ink_ems(text: str) -> tuple[float, float]:
    """Bottom and top of `text`'s ink above the baseline, in ems of a sans-serif.

    "tháng" is taller than "rest" at the same type size, so type size comes from the letters actually in the label.
    """
    letters = [c for c in text if c.isalnum()]
    if not letters or not all(c.isascii() for c in letters):
        return UNKNOWN_INK
    bottom = -0.22 if any(c in "gjpqyQJ" for c in letters) else 0.0
    tall = any(c.isupper() or c.isdigit() or c in "bdfhijklt" for c in letters)
    return bottom, 0.72 if tall else 0.54


def _ink_span(px: _Pixels, label: Label, background) -> tuple[float, float]:
    """How far the label's ink starts below the top of its box and ends above the box's bottom, in points.

    Measured from the pixels: OCR's box is anywhere from a tenth tighter to a third looser than the ink.
    """
    x0, y0, x1, y1 = label.box
    upright = label.angle in (90, 270)
    lo, hi = (x0, x1) if upright else (y0, y1)
    a, b = (y0, y1) if upright else (x0, x1)
    reach = (hi - lo) * 0.15
    step = 1 / ZOOM
    inked = []
    for k in range(int((hi - lo + 2 * reach) * ZOOM) + 1):
        c = lo - reach + k * step
        for j in range(int((b - a) * ZOOM) + 1):
            t = a + j * step
            colour = px.at(c, t) if upright else px.at(t, c)
            if colour is not None and _distance(colour, background) > INK:
                inked.append(c)
                break
    if not inked:
        return 0.0, 0.0
    first, last = inked[0], inked[-1] + step
    if label.angle in (0, 90):
        return first - lo, hi - last
    return hi - last, first - lo


@dataclass
class _Plan:
    label: Label
    text: str
    size: float  # of the original, estimated
    drop: float  # from the box's bottom up to the baseline
    background: tuple[int, int, int]
    ink: tuple[int, int, int]
    before: float  # free background before the label's start and after its end, in reading direction
    after: float
    fitted: float = 0.0
    lead: float = 0.0
    taken: Box = field(default=(0, 0, 0, 0))

    @property
    def upright(self) -> bool:
        return self.label.angle in (90, 270)

    @property
    def length(self) -> float:
        b = self.label.box
        return b[3] - b[1] if self.upright else b[2] - b[0]

    @property
    def cross(self) -> float:
        b = self.label.box
        return b[2] - b[0] if self.upright else b[3] - b[1]


def _colours(px: _Pixels, label: Label, pad: float) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    x0, y0, x1, y1 = label.box
    ring = []
    steps = 24
    for i in range(steps + 1):
        x, y = x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps
        ring += [px.at(x, y0 - pad), px.at(x, y1 + pad), px.at(x0 - pad, y), px.at(x1 + pad, y)]
    ring = [c for c in ring if c is not None]
    background = _middle(ring) if ring else (255, 255, 255)
    inside = [px.at(x0 + (x1 - x0) * i / 40, y0 + (y1 - y0) * j / 12) for i in range(41) for j in range(13)]
    strong = sorted((c for c in inside if c is not None and _distance(c, background) > INK),
                    key=lambda c: _distance(c, background), reverse=True)
    if strong:
        ink = _middle(strong[:max(1, len(strong) // 3)])  # the core of the strokes, not their soft edges
    else:
        ink = (25, 25, 25) if sum(background) > 380 else (240, 240, 240)
    return background, ink


def _free(px: _Pixels, label: Label, background, at_start: bool) -> float:
    """Points of plain background beyond one end of the label, up to the nearest drawn mark."""
    x0, y0, x1, y1 = label.box
    origin, (dx, dy) = {
        0: ((x0, None) if at_start else (x1, None), (1, 0)),
        180: ((x1, None) if at_start else (x0, None), (-1, 0)),
        90: ((None, y1) if at_start else (None, y0), (0, -1)),
        270: ((None, y0) if at_start else (None, y1), (0, 1)),
    }[label.angle]
    if at_start:
        dx, dy = -dx, -dy
    step = 1 / ZOOM
    k = 1
    while k * step <= MAX_REACH:
        offset = k * step
        for f in (0.2, 0.5, 0.8):
            if dx:
                colour = px.at(origin[0] + dx * offset, y0 + f * (y1 - y0))
            else:
                colour = px.at(x0 + f * (x1 - x0), origin[1] + dy * offset)
            if colour is None:
                return offset - step  # the picture's edge
            # The first point belongs to the soft edge of the label's own last letter.
            if offset > 1 and _distance(colour, background) > MARK:
                return max(0.0, offset - CLEARANCE)
        k += 1
    return float(MAX_REACH)


def _rows(plans: list[_Plan]) -> list[list[_Plan]]:
    rows: list[list[_Plan]] = []
    for plan in plans:
        b = plan.label.box
        middle = (b[0] + b[2]) / 2 if plan.upright else (b[1] + b[3]) / 2
        for row in rows:
            other = row[0]
            ob = other.label.box
            om = (ob[0] + ob[2]) / 2 if other.upright else (ob[1] + ob[3]) / 2
            if (other.label.angle == plan.label.angle and abs(om - middle) < 0.4 * other.cross
                    and 0.75 < plan.cross / other.cross < 1.33):
                row.append(plan)
                break
        else:
            rows.append([plan])
    return rows


def _place(plan: _Plan, width: float, size: float) -> Box:
    """The box the text takes at `size`: centred on the label where both sides are free, else pushed off the neighbour."""
    w = width * size
    grow = max(0.0, w - plan.length)
    plan.lead = min(plan.before, max(grow / 2, grow - plan.after)) if grow else -(plan.length - w) / 2
    x0, y0, x1, y1 = plan.label.box
    s = -plan.lead
    return {0: (x0 + s, y0, x0 + s + w, y1), 180: (x1 - s - w, y0, x1 - s, y1),
            90: (x0, y1 - s - w, x1, y1 - s), 270: (x0, y0 + s, x1, y0 + s + w)}[plan.label.angle]


def _meet(a: Box, b: Box) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > 0.5 and min(a[3], b[3]) - max(a[1], b[1]) > 0.5


def _draw(page: pymupdf.Page, plan: _Plan, fontfile: str) -> None:
    x0, y0, x1, y1 = plan.taken
    drop = plan.drop
    point = {0: (x0, y1 - drop), 180: (x1, y0 + drop), 90: (x1 - drop, y1), 270: (x0 + drop, y0)}[plan.label.angle]
    page.insert_text(point, plan.text, fontsize=plan.fitted, fontfile=fontfile, fontname="booktransfigure",
                     rotate=plan.label.angle, color=tuple(v / 255 for v in plan.ink))


def _wipe_pad(px: _Pixels, label: Label, background, pad: float, at_start: bool) -> float:
    """How far the wipe may reach beyond one end of the label: `pad`, or less where a mark of its own, such as a
    legend's swatch, begins closer. Ink that runs on from the box's edge is the label's own and is wiped."""
    x0, y0, x1, y1 = label.box
    low = at_start == (label.angle in (0, 270))  # this end is the box's smaller coordinate
    upright = label.angle in (90, 270)
    edge = (y0 if low else y1) if upright else (x0 if low else x1)
    sign = -1 if low else 1
    step = 1 / ZOOM
    allowed = pad
    for f in (0.2, 0.35, 0.5, 0.65, 0.8):
        seen_background = False
        for k in range(int(pad * ZOOM) + 2):
            at = edge + sign * (k + 0.5) * step
            colour = px.at(x0 + f * (x1 - x0), at) if upright else px.at(at, y0 + f * (y1 - y0))
            if colour is None:
                break
            if _distance(colour, background) <= MARK:
                seen_background = True
            elif seen_background:
                allowed = min(allowed, k * step)
                break
    return allowed


def _fit_rows(plans: list[_Plan], widths: dict[int, float]) -> tuple[list[_Plan], list[_Plan]]:
    """Give every row one size, and split off the plans that would print below MIN_SCALE of their own size."""
    kept, out = [], []
    for row in _rows(plans):
        fitting = []
        for plan in row:
            plan.fitted = (plan.length + plan.before + plan.after) / widths[id(plan)]
            (fitting if plan.fitted >= MIN_SCALE * plan.size else out).append(plan)
        while fitting:
            size = min(median(p.size for p in fitting), min(p.fitted for p in fitting))
            if all(size >= MIN_SCALE * p.size for p in fitting):
                break
            # The one with the least room is what pulls the row below a larger neighbour's floor.
            tightest = min(fitting, key=lambda p: p.fitted)
            fitting.remove(tightest)
            out.append(tightest)
        for plan in fitting:
            plan.fitted = size
        kept += fitting
    return kept, out


def _paint_figure(page: pymupdf.Page, figure: Figure, translations: dict[str, str], font: pymupdf.Font,
                  fontfile: str) -> tuple[int, list[dict]]:
    px = _Pixels(page, figure.box)
    plans = []
    for label in figure.labels:
        text = " ".join(translations.get(label_key(figure.page, label), "").split())
        if not text or text == label.text:
            continue  # untranslated, or a name kept as it is: the picture stays untouched
        cross = label.box[2] - label.box[0] if label.angle in (90, 270) else label.box[3] - label.box[1]
        background, ink = _colours(px, label, _pad(cross))
        bottom, top = _ink_ems(label.text)
        above, below = _ink_span(px, label, background)
        size = (cross - above - below) / (top - bottom)
        drop = below - bottom * size
        plans.append(_Plan(label, text, size, drop, background, ink,
                           _free(px, label, background, True), _free(px, label, background, False)))
    widths = {id(p): font.text_length(p.text, fontsize=1) for p in plans}
    left: list[_Plan] = []
    while True:
        placed, out = _fit_rows(plans, widths)
        clash = None
        for index, plan in enumerate(placed):
            plan.taken = _place(plan, widths[id(plan)], plan.fitted)
            if any(_meet(plan.taken, other.taken) for other in placed[:index]):
                clash = plan
                break
        left += out
        plans = [p for p in plans if not any(p is o for o in out)]
        if clash is None:
            break
        # Two labels measure the same gap between them as free. The second to take it gives its share back, and
        # the rows are sized again so it still prints at its row's size; with no share left it stays as it is.
        if clash.before or clash.after:
            clash.before = clash.after = 0.0
        else:
            left.append(clash)
            plans = [p for p in plans if p is not clash]
    # Every label is wiped before any text goes down, or a later wipe would take off an earlier label's text.
    for plan in placed:
        pad = _pad(plan.cross)
        start, end = (_wipe_pad(px, plan.label, plan.background, pad, at) for at in (True, False))
        x0, y0, x1, y1 = plan.label.box
        area = {0: (x0 - start, y0 - pad, x1 + end, y1 + pad), 180: (x0 - end, y0 - pad, x1 + start, y1 + pad),
                90: (x0 - pad, y0 - end, x1 + pad, y1 + start), 270: (x0 - pad, y0 - start, x1 + pad, y1 + end)}[plan.label.angle]
        page.draw_rect(pymupdf.Rect(area), color=None, fill=tuple(v / 255 for v in plan.background), overlay=True)
    for plan in placed:
        _draw(page, plan, fontfile)
    return len(placed), [{"key": label_key(figure.page, p.label), "page": figure.page, "text": p.label.text,
                          "translation": p.text} for p in left]


def _pad(cross: float) -> float:
    return max(0.6, cross * 0.12)


@one_at_a_time
def paint(pdf: Path, figures: list[Figure], translations: dict[str, str], pages: list[int],
          fontfile: Path) -> tuple[int, list[dict]]:
    """Print the labels of `figures` into `pdf`, whose pages are the original's pages `pages`, in that order.

    Returns how many labels were printed and the ones left in the source language because they do not fit.
    """
    printed, left = 0, []
    font = pymupdf.Font(fontfile=str(fontfile))
    painted = pdf.with_name(pdf.name + ".painted")
    with pymupdf.open(pdf) as doc:
        for index, number in enumerate(pages[:len(doc)]):
            here = [f for f in figures if f.page == number and f.labels]
            if not here:
                continue
            page = doc[index]
            if page.rotation:
                page.remove_rotation()
            page.wrap_contents()  # a content stream that leaves a transform set would move what is drawn after it
            for figure in here:
                n, missed = _paint_figure(page, figure, translations, font, str(fontfile))
                printed += n
                left += missed
        if not printed:
            return 0, left
        try:
            doc.save(painted, garbage=3, deflate=True)
            painted.replace(pdf)
        finally:
            painted.unlink(missing_ok=True)
    return printed, left
