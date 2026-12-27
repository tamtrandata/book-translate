"""End-to-end flow for one book: prepare, quote, translate, export."""

from __future__ import annotations

import hashlib
import json
import shutil
from contextlib import AbstractContextManager, nullcontext
import time
from dataclasses import asdict, dataclass
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path
from typing import Callable

from . import contents, edits as hand_edits, figure_paint, figures as figs, scan
from .cache import Cache
from .control import RunControl
from .engine.base import LayoutEngine
from .export import export_print, export_side_by_side
from .glossary import Glossary, extract as extract_glossary
from .languages import Pair
from .paragraphs import Piece, piece_key
from .pdflock import one_at_a_time
from .linebreaks import BrokenWord, Gap, find_line_defects, find_wide_gaps, nudge
from .providers import make_provider
from .providers.base import Provider
from .quote import Quote
from .runlog import SILENT, RunLog, engine_run, size, READING_STAGES
from .translate import BookTranslator, Result
from .trial import TrialColumn, run_trial, write_report
from .verify import find_overlaps, font_shrinks, leftover_source_lines, missing_translations, strokes_over_text


class GlossaryNotApproved(RuntimeError):
    pass


MAX_NUDGE_PASSES = 2  # extra layout passes per book; a word still cut after them is listed, not hidden


@dataclass
class Book:
    pdf: Path
    work: Path
    pair: Pair

    @property
    def text_pdf(self) -> Path:
        """What the page text is read from: for a scan, the copy with its words written in; else the PDF itself."""
        readable = self.work / scan.READABLE
        return readable if readable.exists() else self.pdf

    @property
    def paragraphs_file(self) -> Path:
        return self.work / "paragraphs.json"

    @property
    def glossary_file(self) -> Path:
        return self.work / "glossary.json"

    def mono_path(self, out_dir: Path) -> Path:
        """The full translated book."""
        return out_dir / f"{self.pdf.stem}.{self.pair.dst}.pdf"

    def export_path(self, out_dir: Path, layout: str) -> Path:
        """A bilingual file; `layout` is print or side-by-side."""
        return out_dir / f"{self.pdf.stem}.{self.pair}.{layout}.pdf"

    @property
    def edits_file(self) -> Path:
        return self.work / "edits.json"

    @property
    def labels_file(self) -> Path:
        """What the next build prints into the pictures: label places, translations and flags. It exists only while
        the last completed translation had OCR on."""
        return self.work / "figure-translations.json"

    @property
    def figure_text_file(self) -> Path:
        """The same for the PDF that is in place. A build replaces or removes it together with that PDF, so a later
        run that is stopped, and a quote, leave a page rebuild and the review screen what they need."""
        return self.work / "figure-text.json"

    @property
    def cache(self) -> Cache:
        return Cache(self.work / "cache.sqlite")


def ensure_readable(book: Book, log: RunLog = SILENT, control: RunControl | None = None) -> None:
    """Read the pages of a scan, once per PDF; every step that needs the text of a page calls this first."""
    scan.ensure_readable(book.pdf, fingerprint(book.pdf), book.work, book.pair.src, log=log,
                         checkpoint=control.checkpoint if control else lambda: None,
                         holding=control.holding if control else lambda: False)


def prepare(book: Book, engine: LayoutEngine, pages: str | None = None, log: RunLog = SILENT,
            clock: Callable[[], float] = time.monotonic, control: RunControl | None = None) -> list[str]:
    ensure_readable(book, log, control)
    if log is not SILENT:
        log.line(f"Đọc sách · BabelDOC · {page_count(book.pdf)} trang", "head")
    with engine_run(log, "Đọc sách", READING_STAGES, clock=clock) as run:
        paragraphs = engine.extract(book.text_pdf, book.work, pages, **run.kwargs)
    log.line(f"Đọc xong · {len(paragraphs)} đoạn · {run.summary}")
    pieces = engine.read_pieces(book.text_pdf, paragraphs)
    book.work.mkdir(parents=True, exist_ok=True)
    carry_edits(book, paragraphs, pieces, log)
    (book.work / "locations.json").unlink(missing_ok=True)  # kept by review.locations; stale once the paragraphs change
    book.paragraphs_file.write_text(json.dumps(
        {"pages": pages, "pdf": fingerprint(book.pdf), "reader": version("babeldoc"), "contents": 1,
         "paragraphs": paragraphs,
         "pieces": [asdict(p) for p in pieces]},
        ensure_ascii=False))
    return paragraphs


def carry_edits(book: Book, paragraphs: list[str], pieces: list[Piece], log: RunLog) -> None:
    """Before a new read replaces the paragraphs, put the hand edits under the keys of the new ones: an edit is
    stored by the place of its paragraph, and a read that cuts or joins paragraphs differently numbers them anew.
    Written before the paragraphs are, so a stop between the two leaves edits that the next read still places."""
    if not book.edits_file.exists() or not book.paragraphs_file.exists():
        return
    try:
        old = json.loads(book.paragraphs_file.read_text())
    except ValueError:
        return  # a half-written file has no places to go by
    carried = hand_edits.carry(hand_edits.read(book), old, paragraphs, pieces)
    if carried.edits != hand_edits.read(book):
        hand_edits.write(book, carried.edits)
    if carried.moved or carried.lost:
        log.line(f"Giữ sửa tay theo chỗ in · {carried.moved} đoạn"
                 + (f" · {carried.longer} đoạn nay dài hơn đoạn đã sửa, nên xem lại" if carried.longer else "")
                 + (f" · {carried.lost} sửa tay không còn đoạn nào ở chỗ cũ" if carried.lost else ""),
                 "warn" if carried.longer or carried.lost else "info")


@one_at_a_time
def page_count(pdf: Path) -> int:
    import pymupdf

    with pymupdf.open(pdf) as doc:
        return len(doc)


def fingerprint(pdf: Path) -> str:
    """Identifies the PDF's content, so a corrected file or another book with the same name is re-read."""
    return hashlib.sha256(pdf.read_bytes()).hexdigest()


@lru_cache(maxsize=64)
def _has_contents(pdf: Path, mtime_ns: int) -> bool:
    """Kept per file version: the web app asks often, and finding the rows reads every page."""
    return bool(contents.find(pdf))


def read_is_current(book: Book, stored: dict) -> bool:
    """False for a book with a contents page read before its rows were kept apart, and for a Chinese book read
    by another BabelDOC build: the paragraph finder decides what counts as one paragraph, and a Chinese page
    prints each translation at the paragraph's place in the page, so after the finder changed, the stored
    places no longer line up with the paragraphs the page now gives."""
    if ("contents" not in stored and contents.applies(book.pair) and book.pdf.exists()
            and _has_contents(book.pdf, book.pdf.stat().st_mtime_ns)):
        return False
    return book.pair.src != "zh" or stored.get("reader") == version("babeldoc")


def is_prepared(book: Book) -> bool:
    """True when the book was read with what the page says about each paragraph; a file written before
    that was read has no pieces and counts as not read, so it is read again."""
    if not book.paragraphs_file.exists():
        return False
    stored = json.loads(book.paragraphs_file.read_text())
    return "pieces" in stored and read_is_current(book, stored)


def ensure_prepared(book: Book, engine: LayoutEngine, pages: str | None, log: RunLog = SILENT,
                    clock: Callable[[], float] = time.monotonic, control: RunControl | None = None) -> list[str]:
    """Reuse the stored paragraphs only when they came from this PDF's content and the same pages."""
    ensure_readable(book, log, control)  # layout needs the copy of a scan even when the paragraphs are stored
    if book.paragraphs_file.exists():
        stored = json.loads(book.paragraphs_file.read_text())
        # A file written before pieces were read has none, and its paragraphs know nothing of drawn formulas.
        saved_pieces = stored.get("pieces", [])
        has_occurrences = book.pair.src != "zh" or (
            len(saved_pieces) == len(stored.get("paragraphs", [])) and all(
                p.get("page") is not None and p.get("box") is not None and p.get("occurrence") is not None
                for p in saved_pieces))
        if (stored.get("pages") == pages and stored.get("pdf") == fingerprint(book.pdf) and "pieces" in stored
                and has_occurrences and read_is_current(book, stored)):
            log.line(f"Sách đã đọc từ trước · {len(stored['paragraphs'])} đoạn")
            return stored["paragraphs"]
    return prepare(book, engine, pages, log, clock, control)


def load_paragraphs(book: Book) -> list[str]:
    return json.loads(book.paragraphs_file.read_text())["paragraphs"]


def load_pieces(book: Book) -> list[Piece] | None:
    """What the page tells about each paragraph; None for a work folder prepared without it."""
    stored = json.loads(book.paragraphs_file.read_text()).get("pieces") if book.paragraphs_file.exists() else None
    if stored is None:
        return None
    return [Piece.from_stored(p) for p in stored]


def strokes_to_erase(book: Book, translations: dict[str, str]) -> dict[int, list[tuple[float, float, float, float]]]:
    """Drawn strokes of the paragraphs that are translated, by page: their text carries the brackets now.

    A paragraph kept as it is (a formula on a line of its own, a table cell) keeps its drawing.
    """
    pieces = load_pieces(book)
    if pieces is None:
        return {}
    out: dict[int, list[tuple[float, float, float, float]]] = {}
    for source, piece in zip(load_paragraphs(book), pieces):
        if piece.strokes and translations.get(source, translations.get(piece_key(source, piece), source)) != source:
            for page, *box in piece.strokes:
                out.setdefault(page, []).append(tuple(box))
    return out


def build_glossary(book: Book, provider: Provider) -> tuple[Glossary, float]:
    """The glossary and what extracting it cost; the cost counts toward the book's money ceiling."""
    cache = book.cache
    spent = [0.0]

    def pay(usd: float) -> None:
        spent[0] += usd
        cache.add_spend(usd)

    try:
        g = extract_glossary(provider, load_paragraphs(book), book.pair, pay)
    finally:
        cache.close()
    g.save(book.glossary_file)
    return g, spent[0]


def approved_glossary(book: Book) -> Glossary | None:
    """None when the owner has no glossary; refuses a glossary still waiting for review."""
    if not book.glossary_file.exists():
        return None
    g = Glossary.load(book.glossary_file)
    if not g.approved:
        raise GlossaryNotApproved(
            f"{book.glossary_file} is waiting for your review. Edit it, then run: booktrans glossary approve"
        )
    return g


@dataclass(frozen=True)
class FigureLookup:
    pdf: str
    pages: list[int]
    found: list[figs.Figure] | None  # None: OCR has not read these pages of this PDF


def look_up_figures(book: Book, pages: str | None = None) -> FigureLookup:
    numbers = page_numbers(pages, page_count(book.pdf))
    pdf = fingerprint(book.pdf)
    return FigureLookup(pdf, numbers, figs.load(book.work, pdf, book.pair.src, numbers))


def read_figures(book: Book, pages: str | None = None, log: RunLog = SILENT, control: RunControl | None = None,
                 lookup: FigureLookup | None = None) -> list[figs.Figure]:
    """The book's pictures with the words OCR finds in them; read once per PDF and page choice, then taken from ocr.json.

    `lookup` is the caller's own look at ocr.json for these pages, when it has already taken one.
    """
    lookup = lookup or look_up_figures(book, pages)
    pdf, numbers, found = lookup.pdf, lookup.pages, lookup.found
    if found is None:
        def progress(done: int, total: int) -> None:
            log.step(f"Đọc chữ trong hình · trang {done}/{total}", done, total)

        try:
            found = figs.read(book.text_pdf, book.pair.src, numbers, progress=progress,
                              checkpoint=control.checkpoint if control else lambda: None,
                              holding=control.holding if control else lambda: False)
        finally:
            log.step(None)
        figs.save(book.work, pdf, book.pair.src, numbers, found)
    log.line(f"Đọc chữ trong hình · {len(found)} hình · {sum(len(f.labels) for f in found)} nhãn")
    return found


def quote(book: Book, provider: Provider, genre: str | None, figures: list[figs.Figure] | None = None) -> Quote:
    cache = book.cache
    try:
        return BookTranslator(provider, cache, book.pair, genre=genre, glossary=approved_glossary(book)).quote(
            load_paragraphs(book), load_pieces(book), figures or ())
    finally:
        cache.close()


def translate(book: Book, provider: Provider, *, genre: str | None, workers: int,
              max_usd: float | None, progress=None, control: RunControl | None = None, log: RunLog = SILENT,
              glossary: Callable[[], Glossary | None] | None = None,
              figures: list[figs.Figure] | None = None) -> Result:
    """`glossary` supplies the table the run started with; without it the book's approved table is read now.

    `figures` is given when OCR is on for this run; None translates the paragraphs only.
    """
    cache = book.cache
    glossary = glossary() if glossary else approved_glossary(book)
    log.line(f"Dùng bảng tên đã duyệt · {len(glossary.entries)} mục" if glossary else "Không có bảng tên cho cuốn này")
    bt = BookTranslator(provider, cache, book.pair, genre=genre, glossary=glossary,
                        workers=workers, max_usd=max_usd, control=control, log=log)
    try:
        result = bt.run(load_paragraphs(book), progress, load_pieces(book), figures or ())
    finally:
        cache.close()
    if result.cancelled or result.stopped_by_ceiling:
        # Only the paragraphs reached are in `result`; written over the files of an earlier complete run they would
        # leave the review screen and a page rebuild with source text for every paragraph not reached.
        return result
    (book.work / "translations.json").write_text(json.dumps(result.translations, ensure_ascii=False))
    if figures is None:
        book.labels_file.unlink(missing_ok=True)
    else:
        book.labels_file.write_text(json.dumps({
            "figures": figs.to_json(figures), "labels": result.labels,
            "flags": [asdict(f) for f in result.flags if figs.is_label_key(f.source)]}, ensure_ascii=False))
    (book.work / "flags.json").write_text(json.dumps(
        [{"source": f.source, "translation": f.translation, "kept_source": f.kept_source,
          "issues": [vars(i) for i in f.issues]} for f in result.flags], ensure_ascii=False, indent=2))
    return result


def trial(book: Book, engine: LayoutEngine, specs: list[str], pages: str, genre: str | None,
          provider_for: Callable[[str], Provider] = make_provider,
          control: RunControl | None = None) -> list[TrialColumn]:
    """Translate `pages` with each model, side by side; the money spent counts toward the book's ceiling."""
    ensure_readable(book, control=control)
    paragraphs = engine.extract(book.text_pdf, book.work, pages)
    ledger = book.cache
    try:
        # Charged model by model: a trial that is stopped has still paid for the answers it got.
        columns = run_trial(paragraphs, [provider_for(s) for s in specs], book.pair, book.work, genre=genre,
                            pieces=engine.read_pieces(book.text_pdf, paragraphs), control=control,
                            charge=ledger.add_spend)
    finally:
        ledger.close()
    write_report(paragraphs, columns, book.work / "trial.html")
    return columns


def current_translations(book: Book) -> dict[str, str]:
    """What the render uses: the model's translations, with the owner's hand edits over them."""
    translations = json.loads((book.work / "translations.json").read_text())
    translations.update({k: v for k, v in hand_edits.load(book).items() if not figs.is_label_key(k)})
    return translations


def current_labels(book: Book, stored: Path | None = None) -> dict[str, str] | None:
    """The figure labels as they are printed, hand edits included; None when there is no figure text.

    Without `stored` these are the labels of the PDF that is in place.
    """
    stored = stored or book.figure_text_file
    if not stored.exists():
        return None
    labels = json.loads(stored.read_text())["labels"]
    labels.update({k: v for k, v in hand_edits.read(book).items() if k in labels})
    return labels


def paint_figures(book: Book, rendered: Path, pages: str | None, stored: Path,
                  log: RunLog = SILENT) -> list[dict] | None:
    """Print the figure labels that `stored` holds into `rendered`, a render of `pages`.

    Returns the labels left in the source language because they do not fit, or None when there is no figure text to print.
    """
    labels = current_labels(book, stored)
    if labels is None:
        return None
    found = figs.from_json(json.loads(stored.read_text())["figures"])
    if not labels:
        return []
    log.step("Dựng PDF · in chữ Việt lên hình")
    printed, left = figure_paint.paint(rendered, found, labels, page_numbers(pages, page_count(book.pdf)),
                                       figure_paint.font_file())
    kept = f" · {len(left)} nhãn giữ chữ gốc vì không vừa chỗ" if left else ""
    log.line(f"In chữ trong hình · {printed} nhãn{kept}")
    return left


def render_with_gaps(book: Book, engine: LayoutEngine, translations: dict[str, str], mono: Path,
                      pages: str | None, log: RunLog = SILENT,
                      control: RunControl | None = None) -> tuple[list[BrokenWord], list[Gap], int]:
    """Render `mono`, then re-render up to MAX_NUDGE_PASSES times with wider gaps before words cut at a line end."""
    erase = strokes_to_erase(book, translations)
    extra = {"erase": erase} if erase else {}
    builds = 0

    def build(texts: dict[str, str], out: Path) -> None:
        nonlocal builds
        if control:
            control.checkpoint()
        builds += 1
        count = "" if log is SILENT else f" · {page_count(book.pdf)} trang" if pages is None else f" · trang {pages}"
        log.line(f"Dựng PDF lần {builds} · BabelDOC{count}", "head")
        with engine_run(log, f"Dựng PDF lần {builds}", clock=control.clock if control else time.monotonic) as run:
            engine.render(book.text_pdf, texts, out, book.work, pages, **extra, **run.kwargs)
        log.line(f"Dựng lần {builds} xong · {run.summary}")
        log.step("Dựng PDF · kiểm tra cuối dòng")

    def found(cut: list, stuck: list) -> str:
        return f"Kiểm tra cuối dòng: {len(cut)} từ bị cắt, {len(stuck)} từ dính"

    build(translations, mono)
    broken, glued = find_line_defects(mono, translations)
    nudge_passes, gapped = 0, []  # gapped: cuts that have a wider gap in the render on disk
    if not broken or MAX_NUDGE_PASSES == 0:
        log.line(f"{found(broken, glued)} · giữ bản dựng lần 1")
    while broken and nudge_passes < MAX_NUDGE_PASSES:
        # A gap that cured its cut stays; one that did not is taken out, so a cut that is still listed
        # prints with its ordinary space; every cut not yet tried gets a gap.
        still_cut = {c.key for c in broken}
        tried = {c.key for c in gapped}
        wanted = [c for c in gapped if c.key not in still_cut] + [c for c in broken if c.key not in tried]
        current, placed = nudge(translations, wanted)
        if not placed:
            log.line(f"{found(broken, glued)} · không còn chỗ nới, giữ bản dựng lần {builds}")
            break
        counts = f"{found(broken, glued)} " if builds == 1 else ""  # a later build's counts are in the line that kept it
        log.line(f"{counts}→ dựng lại, nới khoảng trước {len(placed)} từ")
        trial = mono.with_name(mono.name + ".try")
        build(current, trial)
        trial_broken, trial_glued = find_line_defects(trial, translations)
        # BabelDOC may print two words as one after a nudge; a render is kept only if it has fewer defects,
        # or as many with fewer gaps, and no more glued words.
        before, after = len(broken) + len(glued), len(trial_broken) + len(trial_glued)
        if len(trial_glued) > len(glued) or after > before or (after == before and len(placed) >= len(gapped)):
            trial.unlink()
            log.line(f"{found(trial_broken, trial_glued)} · không tốt hơn, bỏ bản dựng lần {builds}")
            break
        trial.replace(mono)
        broken, glued, gapped, nudge_passes = trial_broken, trial_glued, placed, nudge_passes + 1
        log.line(f"{found(broken, glued)} · giữ bản dựng lần {builds}")
    return broken, glued, nudge_passes


def render_outputs(book: Book, engine: LayoutEngine, out_dir: Path, formats: list[str],
                   pages: str | None = None, log: RunLog = SILENT, control: RunControl | None = None,
                   reading: Callable[[], AbstractContextManager] = nullcontext) -> dict[str, Path]:
    """`reading` is the lock that readers of the book's outputs hold; the finished files are put in place under it."""
    check = control.checkpoint if control else lambda: None
    if control:
        engine.control = control
    translations = current_translations(book)
    out_dir.mkdir(parents=True, exist_ok=True)
    mono = book.mono_path(out_dir)
    staged: dict[Path, Path] = {}

    def stage(final: Path) -> Path:
        staged[final] = final.with_name(final.name + ".new")
        return staged[final]

    def exported(name: str, label: str) -> None:
        log.line(f"Xuất {label} · {outputs[name].name} · {size(staged[outputs[name]].stat().st_size)}")

    # Everything is made beside the files it replaces and moved in at the end, so a run that is stopped or fails
    # before that leaves the previous PDFs and their layout report as they were. The renames are one after another
    # and a failure between two is not undone.
    built = stage(mono)
    try:
        broken, glued, nudge_passes = render_with_gaps(book, engine, translations, built, pages, log, control)
        check()
        figure_text = paint_figures(book, built, pages, book.labels_file, log)
        if figure_text is not None:
            shutil.copyfile(book.labels_file, stage(book.figure_text_file))
        outputs = {"full": mono}
        original = book.pdf if pages is None else _slice(book, pages)
        check()
        log.step("Dựng PDF · đo bố cục")
        report = write_layout_report(book, original, built, translations, broken, glued, nudge_passes,
                                     dest=stage(book.work / "layout-report.json"), figure_text=figure_text)
        log.line(f"Đo bố cục: {len(report['overlaps'])} chỗ chữ đè chữ · {len(report['cut_off'])} đoạn bị cắt · "
                 f"{len(report['shrunk_over_15_percent'])} đoạn nhỏ hơn 15% · {len(report['source_left'])} dòng còn tiếng gốc")
        exported("full", "bản dịch đầy đủ")
        if "print" in formats:
            check()
            log.step("Dựng PDF · xuất sách in song ngữ")
            outputs["print"] = book.export_path(out_dir, "print")
            export_print(original, built, stage(outputs["print"]))
            exported("print", "sách in song ngữ")
        if "side-by-side" in formats:
            check()
            log.step("Dựng PDF · xuất hai trang ngang")
            outputs["side-by-side"] = book.export_path(out_dir, "side-by-side")
            export_side_by_side(original, built, stage(outputs["side-by-side"]))
            exported("side-by-side", "hai trang ngang")
        def put_in_place() -> None:
            for final, made in staged.items():
                made.replace(final)
            if figure_text is None:
                book.figure_text_file.unlink(missing_ok=True)

        control.publish(put_in_place, reading) if control else put_in_place()
    finally:
        for made in [*staged.values(), built.with_name(built.name + ".try")]:
            made.unlink(missing_ok=True)
    log.step(None)
    return outputs


def page_numbers(pages: str | None, total: int) -> list[int]:
    """The 1-based pages that `pages` (BabelDOC syntax like 5-7) selects from a book of `total` pages; all for None.

    BabelDOC writes each selected page once, in book order, whatever order or repeats the list has,
    and ignores page numbers past the end; the same set is taken here.
    """
    if pages is None:
        return list(range(1, total + 1))
    wanted: set[int] = set()
    for part in pages.split(","):
        a, _, b = part.strip().partition("-")
        lo, hi = (int(a or 1), int(b or total)) if "-" in part else (int(a), int(a))
        wanted.update(range(lo, hi + 1))
    return sorted(n for n in wanted if 1 <= n <= total)


@one_at_a_time
def _slice(book: Book, pages: str, dest: Path | None = None) -> Path:
    """Original restricted to `pages`, so it lines up with a partial render."""
    import pymupdf

    with pymupdf.open(book.pdf) as src:
        out = dest or book.work / "original-slice.pdf"
        with pymupdf.open() as doc:
            for p in page_numbers(pages, len(src)):
                doc.insert_pdf(src, from_page=p - 1, to_page=p - 1)
            doc.save(out)
    return out


def write_layout_report(book: Book, original: Path, translated: Path, translations: dict[str, str],
                        broken: list[BrokenWord], glued: list[Gap], nudge_passes: int,
                        dest: Path | None = None, figure_text: list[dict] | None = None,
                        flags_file: Path | None = None) -> dict:
    """Measure the rendered book: text over text, drawn brackets over text, text cut off, words cut or glued at a line end, wide holes
    in a line, font shrink above 15%, source left behind.

    BabelDOC's own typesetter picks sizes, so the 15% limit is checked here after the render and the
    paragraphs beyond it are listed for the owner, never silently accepted. `original` holds exactly the
    rendered pages (the page slice), so page numbers in the report count from the first rendered page.
    """
    flags_path = flags_file or book.work / "flags.json"
    flags = json.loads(flags_path.read_text()) if flags_path.exists() else []
    report = {
        "blanked_lone_letters": [f["source"] for f in flags if any(i["kind"] == "blanked" for i in f["issues"])],
        "overlaps": [vars(o) for o in find_overlaps(translated)],
        "strokes_over_text": [vars(o) for o in strokes_over_text(translated)],
        "cut_off": missing_translations(translated, translations),
        "shrunk_over_15_percent": [vars(s) for s in font_shrinks(original, translated)],
        "broken_words": [vars(b) for b in broken],
        "glued_words": [vars(g) for g in glued],
        "wide_gaps": [vars(g) for g in find_wide_gaps(translated)],
        "broken_word_render_passes": nudge_passes,
        "source_left": [{"page": p, "text": t[:80]} for p, t in leftover_source_lines(translated, book.pair)],
    }
    if figure_text is not None:
        report["figure_text"] = figure_text
    (dest or book.work / "layout-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    return report
