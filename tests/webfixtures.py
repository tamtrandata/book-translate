"""A book PDF with a text layer and a layout engine stand-in that works on it.

The engine reads the PDF's own text blocks as paragraphs and draws translations into the blocks' places,
so the web app's flows (read, translate, review, rebuild one page, export) run through the real code with
output a test can read. It stands in for BabelDOC, which tests/test_e2e.py and the journey run for real.
"""
from __future__ import annotations

import pymupdf

from alice_text import P1, P2
from booktrans import book as bk
from booktrans import sample
from booktrans.engine.base import LayoutEngine
from booktrans.pdflock import one_at_a_time

PAGE_TEXTS = [
    ["CHAPTER I. Down the Rabbit-Hole", P1],
    [P2, "The Rabbit pulled out a watch at 4 o'clock and Alice fell down a hole 3 feet wide and 100 feet deep."],
    ["There was nothing so very remarkable in that; nor did Alice think it so very much out of the way to hear the Rabbit say to itself, Oh dear! I shall be late!"],
]


# Books run in parallel threads and PyMuPDF is not thread-safe, so every use of it here takes the app's lock.
@one_at_a_time
def make_pdf(path, pages=PAGE_TEXTS):
    with pymupdf.open() as doc:
        for blocks in pages:
            page = doc.new_page(width=420, height=595)
            y = 50
            for text in blocks:
                page.insert_textbox(pymupdf.Rect(40, y, 380, y + 120), text, fontsize=10)
                y += 150
        doc.save(path)
    return path


@one_at_a_time
def make_scan_pdf(path):
    """A page that is only a picture: no text layer."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=420, height=595)
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50), False)
        pix.clear_with(200)
        page.insert_image(pymupdf.Rect(0, 0, 420, 595), pixmap=pix)
        doc.save(path)
    return path


@one_at_a_time
def _blocks(pdf):
    with pymupdf.open(pdf) as doc:
        return [(number, tuple(b[:4]), " ".join(b[4].split()))
                for number, page in enumerate(doc, 1) for b in page.get_text("blocks") if b[6] == 0]


def _wanted(pages):
    if pages is None:
        return None
    return {n for part in str(pages).split(",") for n in range(int(part.split("-")[0]), int(part.split("-")[-1]) + 1)}


@one_at_a_time
def _draw(pdf, translations, out_pdf, wanted):
    with pymupdf.open() as doc:
        with pymupdf.open(pdf) as src:
            for number, page in enumerate(src, 1):
                if wanted is not None and number not in wanted:
                    continue
                new = doc.new_page(width=page.rect.width, height=page.rect.height)
                for n, box, text in _blocks(pdf):
                    if n == number:
                        new.insert_textbox(pymupdf.Rect(*box) + (0, 0, 0, 40), translations.get(text, text), fontsize=8)
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        doc.save(out_pdf)


def _emit(progress, stages):
    """Sends `stages` (name, total) to `progress` in the shape babeldoc_worker prints: start, one update, end."""
    for stage, total in stages if progress else ():
        for kind, current in (("progress_start", 0), ("progress_update", total // 2), ("progress_end", total)):
            progress({"type": kind, "stage": stage, "stage_current": current, "stage_total": total})


class FakeEngine(LayoutEngine):
    renders: list = []
    read_stages: list = []  # progress events extract sends, as (stage, total)
    render_stages: list = []  # the same for render

    def __init__(self, pair):
        self.pair = pair

    def extract(self, pdf, work, pages=None, progress=None):
        _emit(progress, FakeEngine.read_stages)
        wanted = None if pages is None else {int(x) for part in pages.split(",") for x in
                                              range(int(part.split("-")[0]), int(part.split("-")[-1]) + 1)}
        return [t for n, _, t in _blocks(pdf) if wanted is None or n in wanted]

    def locate(self, pdf, paragraphs):
        places = {t: (n, box) for n, box, t in _blocks(pdf)}
        return [places.get(p) for p in paragraphs]

    def render(self, pdf, translations, out_pdf, work, pages=None, progress=None):
        _emit(progress, FakeEngine.render_stages)
        FakeEngine.renders.append(pages)
        _draw(pdf, translations, out_pdf, _wanted(pages))


def seed_accepted_sample(web, book):
    """Marks one page as an already accepted sample without a model call or cache entry.

    For tests of later flows (pause, stop, run log, several books at once) that need the gate open
    and must see the full run send every paragraph; the sample's own flow is covered in test_sample.py.
    """
    entry = web.server.app.library.get(book)
    pages = 1
    out = sample.out_dir(entry.dir)
    out.mkdir(parents=True, exist_ok=True)
    bk._slice(entry.book, str(pages), sample.pdf_path(entry.book, out))
    fp = sample.fingerprint(entry.book, entry.meta["settings"], pages)
    sample.write_state(entry.book, {
        "pages": pages, "status": "done", "done": True, "accepted": True,
        "fingerprint": fp, "accepted_fingerprint": fp, "cost_usd": 0.0, "flagged": 0,
    })


def sample_and_accept(web, book, pages=None, accept=True):
    """Runs the sample on the stand-in engine, asserts it finished cleanly, and optionally accepts it."""
    body = {} if pages is None else {"pages": pages}
    job = web.ok("POST", f"books/{book}/sample", body)
    web.server.app.jobs.wait_idle()
    done = web.ok("GET", f"jobs/{job['id']}")
    assert done["state"] == "done", done
    if accept:
        web.ok("POST", f"books/{book}/sample/accept", {})
    return done
