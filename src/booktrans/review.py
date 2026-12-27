"""What the review screen needs: paragraphs by page with the checks' marks, hand edits, and one page rebuilt.

An edit is stored under the key of its paragraph, like every translation (see `edits`). A Chinese book keys by
place, so an edit changes only the paragraph it was typed for. Any other book keys by source text, so a paragraph
printed on several pages (a running title) changes on all of them the next time each is built; rebuilding a page
builds only that page, and `also_on` names the other pages that print the same text.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Callable

import pymupdf

from . import book as bk
from . import edits as hand_edits
from . import figures as figs
from .checks import check
from .control import RunControl
from .engine.base import LayoutEngine
from .export import export_print, export_side_by_side
from .glossary import Glossary
from .linebreaks import find_line_defects
from .paragraphs import group, key_source, keep_as_is, piece_key
from .pdflock import one_at_a_time
from .placeholders import strip_placeholders
from .translate import FATAL_KINDS, check_label


class EditRefused(ValueError):
    """The edit would leave the page unbuildable, so it is not stored."""


@dataclass(frozen=True)
class Store:
    """Where one build keeps its translations, flags, labels and PDF; the full book is the default,
    and a sample translates only pages 1..page_limit into its own work folder."""
    work: Path
    out_dir: Path
    translations: Path
    flags: Path
    labels: Path
    report: Path
    mono: Path
    original: Path
    page_limit: int | None
    exports: bool

    @classmethod
    def main(cls, book: bk.Book, out_dir: Path) -> "Store":
        return cls(book.work, out_dir, book.work / "translations.json", book.work / "flags.json",
                   book.figure_text_file, book.work / "layout-report.json", book.mono_path(out_dir),
                   book.pdf, None, True)


def _current_translations(book: bk.Book, store: Store, edits: dict[str, str] | None = None) -> dict[str, str]:
    """The stored translations with the owner's hand edits laid over them, as the review screen reads them."""
    translations = json.loads(store.translations.read_text()) if store.translations.exists() else {}
    edits = hand_edits.load(book) if edits is None else edits
    translations.update({k: v for k, v in edits.items() if not figs.is_label_key(k)})
    return translations


def locations(book: bk.Book, engine: LayoutEngine) -> list[tuple[int, tuple[float, float, float, float]] | None]:
    """Page and box per paragraph, found once per PDF and kept beside the paragraphs."""
    paragraphs = bk.load_paragraphs(book)
    cache = book.work / "locations.json"
    fingerprint = json.loads(book.paragraphs_file.read_text())["pdf"]
    if cache.exists():
        stored = json.loads(cache.read_text())
        if stored["pdf"] == fingerprint and len(stored["locations"]) == len(paragraphs):
            return [tuple(x) if x else None for x in stored["locations"]]
    pieces = bk.load_pieces(book)
    if pieces and len(pieces) == len(paragraphs) and all(p.page is not None and p.box is not None for p in pieces):
        found = [(p.page, p.box) for p in pieces]
    else:
        found = engine.locate(book.text_pdf, paragraphs)
    cache.write_text(json.dumps({"pdf": fingerprint, "locations": found}))
    return found


def _flags(book: bk.Book, store: Store) -> dict[str, dict]:
    flags = json.loads(store.flags.read_text()) if store.flags.exists() else []
    # A figure label's flags come with the PDF that prints it: flags.json is already the next run's before that run is built.
    flags = [f for f in flags if not figs.is_label_key(f["source"])]
    if store.labels.exists():
        flags += json.loads(store.labels.read_text())["flags"]
    return {f["source"]: f for f in flags}


def _formulas_of(book: bk.Book) -> dict[str, tuple[str, ...]]:
    """The formulas printed in each paragraph by its key, which an edited translation must still repeat."""
    pieces = bk.load_pieces(book) or []
    return {piece_key(text, piece): piece.formulas for text, piece in zip(bk.load_paragraphs(book), pieces)
            if piece.formulas}


def _marks(book: bk.Book, store: Store | None = None, edits: dict[str, str] | None = None) -> dict[str, dict]:
    """The checks' marks: flags by source text, and by the key of the paragraph for each one the owner edited.
    An edited paragraph is checked again on its edited text, so its marks always describe what is printed,
    whatever the last translation run flagged; read them with `_mark`."""
    store = store or Store.main(book, book.work)
    marks = _flags(book, store)
    edits = hand_edits.load(book) if edits is None else edits
    if edits:
        glossary = Glossary.load(book.glossary_file) if book.glossary_file.exists() else None
        formulas = _formulas_of(book)
        for key, text in edits.items():
            source = key_source(key)
            if figs.is_label_key(key):
                issues = check_label(figs.key_text(key), text, book.pair, glossary)
            else:
                issues = check(source, text, book.pair, glossary, formulas.get(key, ()))
            marks.pop(key, None)
            if issues:
                marks[key] = {"source": source, "kept_source": False, "issues": [asdict(i) for i in issues]}
    return marks


def _mark(marks: dict[str, dict], edits: dict[str, str], key: str, text: str) -> dict | None:
    """The mark of one paragraph. Its edit was checked under its own key; the flag of its source text describes
    the model's translation, which the edit replaced."""
    return marks.get(key) if key in edits else marks.get(text)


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


def _layout_marks(book: bk.Book, store: Store, pages_of: dict[str, set[int]],
                  translations: dict[str, str]) -> list[dict]:
    """What the measurement of the built PDF found, per page: text over text, text cut off, type shrunk over 15%,
    source-language lines left, words cut or glued at a line end, wide gaps."""
    if not store.report.exists():
        return []
    report = json.loads(store.report.read_text())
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


def _labels_on(book: bk.Book, store: Store, page: int, marks: dict[str, dict], edits: dict[str, str]) -> list[dict]:
    """The figure labels of `page`, as the review screen lists them; none unless the translation has figure text."""
    labels = bk.current_labels(book, store.labels)
    if not labels:
        return []
    report = json.loads(store.report.read_text()) if store.report.exists() else {}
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


def _blanked_fragments(paragraphs: list[str], pieces) -> set[str]:
    """Keys of fragments cut from a paragraph's first line: translated with that paragraph, printed blank."""
    if not pieces or len(pieces) != len(paragraphs):
        return set()
    return {unit.keys[0] for unit in group(paragraphs, pieces) if unit.dropcap and unit.keys}


@one_at_a_time
def page_view(book: bk.Book, engine: LayoutEngine, out_dir: Path, page: int,
              store: Store | None = None) -> dict:
    """Everything the review screen draws for one page."""
    store = store or Store.main(book, out_dir)
    rows, pages_of = _rows(book, engine)
    pieces = bk.load_pieces(book)
    sources = [text for _, text, _, _ in rows]
    edits = hand_edits.load(book, sources, pieces)
    blanked = _blanked_fragments(sources, pieces)
    translations = _current_translations(book, store, edits)
    marks = _marks(book, store, edits)
    mono = store.mono
    with pymupdf.open(book.pdf) as orig:
        total = len(orig)
        limit = store.page_limit or total
        if not 1 <= page <= limit:
            raise ValueError(f"page {page} is outside the book's {limit} pages")
        size = [orig[page - 1].rect.width, orig[page - 1].rect.height]
    translated_page = pymupdf.open(mono) if mono.exists() else None
    try:
        out = []
        for i, text, at, box in rows:
            if at != page or keep_as_is(text):
                continue
            key = piece_key(text, pieces[i] if pieces else None)
            # An edit still prints over the paragraph's first line, so its owner keeps seeing the row.
            if key in blanked and key not in edits:
                continue
            flag = _mark(marks, edits, key, text)
            translation = translations.get(key, translations.get(text))
            out.append({
                "id": i, "source": text, "translation": translation, "edited": key in edits,
                "box": box, "kept_source": bool(flag and flag["kept_source"]),
                "issues": flag["issues"] if flag else [],
                # A keyed-by-place edit changes this paragraph only; the other pages keep what they print.
                "also_on": sorted(pages_of[text] - {page}) if key == text else [],
                "found_on_translation": (_highlights(translated_page[page - 1], translation)
                                         if translated_page is not None and translation and page <= len(translated_page) else []),
            })
    finally:
        if translated_page is not None:
            translated_page.close()
    layout = [{"kind": m["kind"], "detail": m["detail"]}
              for m in _layout_marks(book, store, pages_of, translations) if m["page"] == page]
    return {"page": page, "pages": limit, "size": size, "paragraphs": out,
            "labels": _labels_on(book, store, page, marks, edits),
            "layout": layout, "translated": mono.exists()}


def flagged_pages(book: bk.Book, engine: LayoutEngine, store: Store | None = None) -> list[dict]:
    """Pages with a paragraph the checks marked or a fault measured in the built PDF, worst level first on each page."""
    store = store or Store.main(book, book.work)
    rows, pages_of = _rows(book, engine)
    pieces = bk.load_pieces(book)
    edits = hand_edits.load(book, [text for _, text, _, _ in rows], pieces)
    marks = _marks(book, store, edits)
    worst: dict[int, str] = {}

    def note(page: int, level: str) -> None:
        worst[page] = "error" if "error" in (level, worst.get(page)) else "warn"

    limit = store.page_limit
    for i, text, page, _ in rows:
        if limit is not None and page > limit:
            continue
        flag = _mark(marks, edits, piece_key(text, pieces[i] if pieces else None), text)
        if flag and (flag["issues"] or flag["kept_source"]):
            note(page, "error" if flag["kept_source"] or any(x["severity"] == "error" for x in flag["issues"]) else "warn")
    labels = bk.current_labels(book, store.labels) or {}
    for key, flag in marks.items():
        if key in labels and (flag["issues"] or flag["kept_source"]):
            page = figs.key_page(key)
            if limit is not None and page > limit:
                continue
            note(page, "error" if flag["kept_source"] or any(x["severity"] == "error" for x in flag["issues"]) else "warn")
    translations = _current_translations(book, store, edits)
    for m in _layout_marks(book, store, pages_of, translations):
        if limit is None or m["page"] <= limit:
            note(m["page"], "warn")
    return [{"page": p, "level": lv} for p, lv in sorted(worst.items())]


def save_edit(book: bk.Book, source: str, text: str, labels: dict[str, str] | None = None,
              paragraph: int | None = None) -> list[dict]:
    """Store the owner's translation of `source` and re-run the checks on it; returns the issues left.

    `paragraph` is the number the review screen gave the paragraph. A book that keeps its edits by place needs
    it when `source` prints in more than one place; without it the edit would change them all.

    Placeholders must survive and the text must not be empty, or the page could not be built. Every
    other finding is kept as a mark on the paragraph: the owner has the last word on wording.
    """
    glossary = Glossary.load(book.glossary_file) if book.glossary_file.exists() else None
    paragraphs = pieces = None
    if figs.is_label_key(source):
        known = dict(bk.current_labels(book) or {})
        if labels:
            known.update(labels)
        if source not in known:
            raise EditRefused("this figure label is not in the book")
        issues = check_label(figs.key_text(source), text, book.pair, glossary)
        key = source
    else:
        paragraphs, pieces = bk.load_paragraphs(book), bk.load_pieces(book)
        if pieces is not None and len(pieces) != len(paragraphs):
            pieces = None  # a file that was changed by hand: nothing says where its paragraphs sit
        at = _paragraph_at(paragraphs, pieces, source, paragraph)
        issues = check(source, text, book.pair, glossary, pieces[at].formulas if pieces else ())
        key = hand_edits.paragraph_key(paragraphs, pieces, at)
    fatal = [i for i in issues if i.severity == "error" and i.kind in FATAL_KINDS]
    if fatal:
        raise EditRefused("; ".join(i.detail for i in fatal))
    edits = hand_edits.load(book, paragraphs, pieces)
    edits[key] = text
    hand_edits.write(book, edits)
    return [asdict(i) for i in issues]


def _paragraph_at(paragraphs: list[str], pieces: list | None, source: str, number: int | None) -> int:
    """The paragraph an edit is for. A paragraph that prints in several places is named by its number."""
    if number is not None:
        if not 0 <= number < len(paragraphs) or paragraphs[number] != source:
            raise EditRefused("this paragraph is not in the book")
        return number
    same = [i for i, text in enumerate(paragraphs) if text == source]
    if not same:
        raise EditRefused("this paragraph is not in the book")
    if len({hand_edits.paragraph_key(paragraphs, pieces, i) for i in same}) > 1:
        raise EditRefused("this paragraph prints in several places; say which one")
    return same[0]


def rebuild_page(book: bk.Book, engine: LayoutEngine, out_dir: Path, page: int,
                 control: RunControl | None = None,
                 reading: Callable[[], AbstractContextManager] = nullcontext,
                 store: Store | None = None) -> dict[str, Path]:
    """Build page `page` again from the current translations, put it into that build's PDF in place,
    and rebuild the bilingual files that already exist from the changed PDF."""
    store = store or Store.main(book, out_dir)
    mono = store.mono
    if not mono.exists():
        raise ValueError("the book has not been translated and exported yet")
    translations = _current_translations(book, store)
    one = store.work / "page-rebuild.pdf"
    broken, glued, passes = bk.render_with_gaps(book, engine, translations, one, str(page), control=control)
    figure_text = bk.paint_figures(book, one, str(page), store.labels)
    if figure_text is not None:
        # The report describes that build: the other pages keep what their own build found.
        before = json.loads(store.report.read_text()).get("figure_text", []) if store.report.exists() else []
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
        bk.write_layout_report(book, store.original, built, translations, broken, glued, passes,
                               dest=stage(store.report), figure_text=figure_text, flags_file=store.flags)
        if store.exports:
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
