"""What the review screen needs: paragraphs by page with the checks' marks, hand edits, and one page rebuilt.

An edit is stored by source text, like every translation, so a paragraph printed on several pages
(a running title) changes on all of them the next time each is built; rebuilding a page builds only
that page, and `also_on` names the other pages that print the same text.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Callable

import pymupdf

from . import book as bk
from . import figures as figs
from .checks import check
from .control import RunControl
from .engine.base import LayoutEngine
from .export import export_print, export_side_by_side
from .glossary import Glossary
from .linebreaks import find_line_defects
from .paragraphs import keep_as_is
from .pdflock import one_at_a_time
from .placeholders import strip_placeholders
from .translate import FATAL_KINDS, check_label


class EditRefused(ValueError):
    """The edit would leave the page unbuildable, so it is not stored."""


def locations(book: bk.Book, engine: LayoutEngine) -> list[tuple[int, tuple[float, float, float, float]] | None]:
    """Page and box per paragraph, found once per PDF and kept beside the paragraphs."""
    paragraphs = bk.load_paragraphs(book)
    cache = book.work / "locations.json"
    fingerprint = json.loads(book.paragraphs_file.read_text())["pdf"]
    if cache.exists():
        stored = json.loads(cache.read_text())
        if stored["pdf"] == fingerprint and len(stored["locations"]) == len(paragraphs):
            return [tuple(x) if x else None for x in stored["locations"]]
    found = engine.locate(book.pdf, paragraphs)
    cache.write_text(json.dumps({"pdf": fingerprint, "locations": found}))
    return found


def _flags(book: bk.Book) -> dict[str, dict]:
    path = book.work / "flags.json"
    flags = json.loads(path.read_text()) if path.exists() else []
    # A figure label's flags come with the PDF that prints it: flags.json is already the next run's before that run is built.
    flags = [f for f in flags if not figs.is_label_key(f["source"])]
    if book.figure_text_file.exists():
        flags += json.loads(book.figure_text_file.read_text())["flags"]
    return {f["source"]: f for f in flags}


def _formulas_of(book: bk.Book) -> dict[str, tuple[str, ...]]:
    """The formulas printed in each paragraph, which an edited translation must still repeat."""
    pieces = bk.load_pieces(book) or []
    return {text: piece.formulas for text, piece in zip(bk.load_paragraphs(book), pieces) if piece.formulas}


def _marks(book: bk.Book) -> dict[str, dict]:
    """The checks' marks per source text. A paragraph the owner edited is checked again on its edited text,
    so its marks always describe what is printed, whatever the last translation run flagged."""
    marks = _flags(book)
    if book.edits_file.exists():
        glossary = Glossary.load(book.glossary_file) if book.glossary_file.exists() else None
        formulas = _formulas_of(book)
        for source, text in json.loads(book.edits_file.read_text()).items():
            if figs.is_label_key(source):
                issues = check_label(figs.key_text(source), text, book.pair, glossary)
            else:
                issues = check(source, text, book.pair, glossary, formulas.get(source, ()))
            marks.pop(source, None)
            if issues:
                marks[source] = {"source": source, "kept_source": False, "issues": [asdict(i) for i in issues]}
    return marks


def _rows(book: bk.Book, engine: LayoutEngine):
    """(index, text, page, box) per paragraph, and the pages each text is printed on. A paragraph the engine
    could not place takes the page of the one before it."""
    paragraphs = bk.load_paragraphs(book)
    places = locations(book, engine)
    pages_of: dict[str, set[int]] = {}
    rows, current = [], 0
    for i, text in enumerate(paragraphs):
        if places[i]:
            current = places[i][0]
        pages_of.setdefault(text, set()).add(current)
        rows.append((i, text, current, places[i][1] if places[i] else None))
    return rows, pages_of


def _layout_marks(book: bk.Book, pages_of: dict[str, set[int]], translations: dict[str, str]) -> list[dict]:
    """What the measurement of the built PDF found, per page: text over text, text cut off, type shrunk over 15%,
    source-language lines left, words cut or glued at a line end, wide gaps."""
    path = book.work / "layout-report.json"
    if not path.exists():
        return []
    report = json.loads(path.read_text())
    out = [{"page": o["page"], "kind": "overlap", "detail": f'{o["a"]} / {o["b"]}'} for o in report["overlaps"]]
    out += [{"page": x["page"], "kind": "shrunk", "detail": f'{x["text"][:60]} (nhỏ hơn {x["ratio"]:.0%})'}
            for x in report["shrunk_over_15_percent"]]
    out += [{"page": x["page"], "kind": "cut_word", "detail": f'{x["before"]} | {x["after"]}'} for x in report["broken_words"]]
    out += [{"page": x["page"], "kind": "glued", "detail": x["text"]} for x in report["glued_words"]]
    out += [{"page": x["page"], "kind": "wide_gap", "detail": x["text"]} for x in report["wide_gaps"]]
    out += [{"page": x["page"], "kind": "source_left", "detail": x["text"]} for x in report["source_left"]]
    out += [{"page": x["page"], "kind": "label_fit", "detail": x["text"]} for x in report.get("figure_text", [])]
    for tail in report["cut_off"]:
        for source, text in translations.items():
            if tail in text:
                out += [{"page": pg, "kind": "cut_off", "detail": "…" + tail} for pg in sorted(pages_of.get(source, ()))]
    return out


def _labels_on(book: bk.Book, page: int, marks: dict[str, dict], edits: dict[str, str]) -> list[dict]:
    """The figure labels of `page`, as the review screen lists them; none unless the translation has figure text."""
    labels = bk.current_labels(book)
    if not labels:
        return []
    report_file = book.work / "layout-report.json"
    report = json.loads(report_file.read_text()) if report_file.exists() else {}
    left = {(x["key"], x["translation"]) for x in report.get("figure_text", [])}
    out = []
    for key, translation in labels.items():
        if figs.key_page(key) != page:
            continue
        flag = marks.get(key)
        text = figs.key_text(key)
        out.append({"key": key, "source": text, "translation": translation, "edited": key in edits,
                    "kept_source": bool(flag and flag["kept_source"]), "issues": flag["issues"] if flag else [],
                    "does_not_fit": (key, " ".join(translation.split())) in left})
    return out


def _highlights(translated: pymupdf.Page, text: str) -> list[list[float]]:
    """Where a translation starts on the rebuilt page, found by its first words; empty when not found."""
    words = strip_placeholders(text).split()
    for n in (6, 4, 2):
        if len(words) >= n:
            hits = translated.search_for(" ".join(words[:n]))
            if hits:
                return [list(hits[0])]
    return []


@one_at_a_time
def page_view(book: bk.Book, engine: LayoutEngine, out_dir: Path, page: int) -> dict:
    """Everything the review screen draws for one page."""
    rows, pages_of = _rows(book, engine)
    translations = bk.current_translations(book) if (book.work / "translations.json").exists() else {}
    edits = json.loads(book.edits_file.read_text()) if book.edits_file.exists() else {}
    marks = _marks(book)
    mono = book.mono_path(out_dir)
    with pymupdf.open(book.pdf) as orig:
        total = len(orig)
        if not 1 <= page <= total:
            raise ValueError(f"page {page} is outside the book's {total} pages")
        size = [orig[page - 1].rect.width, orig[page - 1].rect.height]
    translated_page = pymupdf.open(mono) if mono.exists() else None
    try:
        out = []
        for i, text, at, box in rows:
            if at != page or keep_as_is(text):
                continue
            flag = marks.get(text)
            translation = translations.get(text)
            out.append({
                "id": i, "source": text, "translation": translation, "edited": text in edits,
                "box": box, "kept_source": bool(flag and flag["kept_source"]),
                "issues": flag["issues"] if flag else [],
                "also_on": sorted(pages_of[text] - {page}),
                "found_on_translation": (_highlights(translated_page[page - 1], translation)
                                         if translated_page is not None and translation and page <= len(translated_page) else []),
            })
    finally:
        if translated_page is not None:
            translated_page.close()
    layout = [{"kind": m["kind"], "detail": m["detail"]} for m in _layout_marks(book, pages_of, translations) if m["page"] == page]
    return {"page": page, "pages": total, "size": size, "paragraphs": out, "labels": _labels_on(book, page, marks, edits),
            "layout": layout, "translated": mono.exists()}


def flagged_pages(book: bk.Book, engine: LayoutEngine) -> list[dict]:
    """Pages with a paragraph the checks marked or a fault measured in the built PDF, worst level first on each page."""
    marks = _marks(book)
    rows, pages_of = _rows(book, engine)
    worst: dict[int, str] = {}

    def note(page: int, level: str) -> None:
        worst[page] = "error" if "error" in (level, worst.get(page)) else "warn"

    for _, text, page, _ in rows:
        flag = marks.get(text)
        if flag and (flag["issues"] or flag["kept_source"]):
            note(page, "error" if flag["kept_source"] or any(x["severity"] == "error" for x in flag["issues"]) else "warn")
    labels = bk.current_labels(book) or {}
    for key, flag in marks.items():
        if key in labels and (flag["issues"] or flag["kept_source"]):
            note(figs.key_page(key), "error" if flag["kept_source"] or any(x["severity"] == "error" for x in flag["issues"]) else "warn")
    translations = bk.current_translations(book) if (book.work / "translations.json").exists() else {}
    for m in _layout_marks(book, pages_of, translations):
        note(m["page"], "warn")
    return [{"page": p, "level": lv} for p, lv in sorted(worst.items())]


def save_edit(book: bk.Book, source: str, text: str) -> list[dict]:
    """Store the owner's translation of `source` and re-run the checks on it; returns the issues left.

    Placeholders must survive and the text must not be empty, or the page could not be built. Every
    other finding is kept as a mark on the paragraph: the owner has the last word on wording.
    """
    glossary = Glossary.load(book.glossary_file) if book.glossary_file.exists() else None
    if figs.is_label_key(source):
        if source not in (bk.current_labels(book) or {}):
            raise EditRefused("this figure label is not in the book")
        issues = check_label(figs.key_text(source), text, book.pair, glossary)
    else:
        if source not in set(bk.load_paragraphs(book)):
            raise EditRefused("this paragraph is not in the book")
        issues = check(source, text, book.pair, glossary, _formulas_of(book).get(source, ()))
    fatal = [i for i in issues if i.severity == "error" and i.kind in FATAL_KINDS]
    if fatal:
        raise EditRefused("; ".join(i.detail for i in fatal))
    edits = json.loads(book.edits_file.read_text()) if book.edits_file.exists() else {}
    edits[source] = text
    book.edits_file.write_text(json.dumps(edits, ensure_ascii=False))
    return [asdict(i) for i in issues]


def rebuild_page(book: bk.Book, engine: LayoutEngine, out_dir: Path, page: int,
                 control: RunControl | None = None,
                 reading: Callable[[], AbstractContextManager] = nullcontext) -> dict[str, Path]:
    """Build page `page` again from the current translations, put it into the full translation in place,
    and rebuild the bilingual files that already exist from the changed PDF."""
    mono = book.mono_path(out_dir)
    if not mono.exists():
        raise ValueError("the book has not been translated and exported yet")
    translations = bk.current_translations(book)
    one = book.work / "page-rebuild.pdf"
    broken, glued, passes = bk.render_with_gaps(book, engine, translations, one, str(page), control=control)
    figure_text = bk.paint_figures(book, one, str(page), book.figure_text_file)
    if figure_text is not None:
        # The report describes the whole book: the other pages keep what their own build found.
        report_file = book.work / "layout-report.json"
        before = json.loads(report_file.read_text()).get("figure_text", []) if report_file.exists() else []
        figure_text = sorted([x for x in before if x["page"] != page] + figure_text, key=lambda x: x["page"])
    staged = {mono: _splice(mono, one, page)}

    def stage(final: Path) -> Path:
        staged[final] = final.with_name(final.name + ".new")
        return staged[final]

    def put_in_place() -> None:
        for final, made in staged.items():
            made.replace(final)

    # As in a whole render: everything is made beside the files it replaces and renamed in under `reading`, so readers
    # never see the new page with the old report or bilingual files. A stop or a failure before the renames leaves the
    # previous set; the renames are one after another and a failure between two is not undone.
    built = staged[mono]
    outputs = {"full": mono}
    try:
        one.unlink(missing_ok=True)
        broken, glued = find_line_defects(built, translations)  # the whole book's lines, not only this page's
        bk.write_layout_report(book, book.pdf, built, translations, broken, glued, passes,
                               dest=stage(book.work / "layout-report.json"), figure_text=figure_text)
        for name, export in (("print", export_print), ("side-by-side", export_side_by_side)):
            target = book.export_path(out_dir, name)
            if target.exists():
                export(book.pdf, built, stage(target))
                outputs[name] = target
        # Published outside the PyMuPDF lock: the wait for that lock can be long, and a stop during it must win.
        control.publish(put_in_place, reading) if control else put_in_place()
    finally:
        for made in staged.values():
            made.unlink(missing_ok=True)
    return outputs


@one_at_a_time
def _splice(mono: Path, one: Path, page: int) -> Path:
    """`mono` with page `page` replaced by `one`, written beside it."""
    spliced = mono.with_name(mono.name + ".new")
    with pymupdf.open(mono) as full, pymupdf.open(one) as built:
        if len(built) != 1 or not 1 <= page <= len(full):
            raise RuntimeError(f"the engine returned {len(built)} pages for page {page} of {len(full)}")
        full.delete_page(page - 1)
        full.insert_pdf(built, from_page=0, to_page=0, start_at=page - 1)
        full.save(spliced, garbage=3, deflate=True)
    return spliced


@one_at_a_time
def page_png(pdf: Path, page: int, dpi: int = 100) -> bytes:
    with pymupdf.open(pdf) as doc:
        if not 1 <= page <= len(doc):
            raise ValueError(f"page {page} is outside the book's {len(doc)} pages")
        return doc[page - 1].get_pixmap(dpi=dpi).tobytes("png")
