"""End-to-end flow for one book: prepare, quote, translate, export."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from .cache import Cache
from .engine.base import LayoutEngine
from .export import export_print, export_side_by_side
from .glossary import Glossary, extract as extract_glossary
from .languages import Pair
from .providers.base import Provider
from .quote import Quote
from .translate import BookTranslator, Result


class GlossaryNotApproved(RuntimeError):
    pass


@dataclass
class Book:
    pdf: Path
    work: Path
    pair: Pair

    @property
    def paragraphs_file(self) -> Path:
        return self.work / "paragraphs.json"

    @property
    def glossary_file(self) -> Path:
        return self.work / "glossary.json"

    @property
    def cache(self) -> Cache:
        return Cache(self.work / "cache.sqlite")


def prepare(book: Book, engine: LayoutEngine, pages: str | None = None) -> list[str]:
    paragraphs = engine.extract(book.pdf, book.work, pages)
    book.work.mkdir(parents=True, exist_ok=True)
    book.paragraphs_file.write_text(json.dumps({"pages": pages, "paragraphs": paragraphs}, ensure_ascii=False))
    return paragraphs


def load_paragraphs(book: Book) -> list[str]:
    return json.loads(book.paragraphs_file.read_text())["paragraphs"]


def build_glossary(book: Book, provider: Provider) -> Glossary:
    g = extract_glossary(provider, load_paragraphs(book), book.pair)
    g.save(book.glossary_file)
    return g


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


def quote(book: Book, provider: Provider, genre: str | None) -> Quote:
    bt = BookTranslator(provider, book.cache, book.pair, genre=genre, glossary=approved_glossary(book))
    return bt.quote(load_paragraphs(book))


def translate(book: Book, provider: Provider, *, genre: str | None, workers: int,
              max_usd: float | None, progress=None) -> Result:
    cache = book.cache
    bt = BookTranslator(provider, cache, book.pair, genre=genre, glossary=approved_glossary(book),
                        workers=workers, max_usd=max_usd)
    result = bt.run(load_paragraphs(book), progress)
    (book.work / "translations.json").write_text(json.dumps(result.translations, ensure_ascii=False))
    (book.work / "flags.json").write_text(json.dumps(
        [{"source": f.source, "translation": f.translation, "kept_source": f.kept_source,
          "issues": [vars(i) for i in f.issues]} for f in result.flags], ensure_ascii=False, indent=2))
    cache.close()
    return result


def render_outputs(book: Book, engine: LayoutEngine, out_dir: Path, formats: list[str],
                   pages: str | None = None) -> dict[str, Path]:
    translations = json.loads((book.work / "translations.json").read_text())
    stem = book.pdf.stem
    mono = out_dir / f"{stem}.{book.pair.dst}.pdf"
    started = time.time()
    engine.render(book.pdf, translations, mono, book.work, pages)
    outputs = {"full": mono}
    if "print" in formats:
        outputs["print"] = out_dir / f"{stem}.{book.pair}.print.pdf"
        export_print(book.pdf if pages is None else _slice(book, pages), mono, outputs["print"])
    if "side-by-side" in formats:
        outputs["side-by-side"] = out_dir / f"{stem}.{book.pair}.side-by-side.pdf"
        export_side_by_side(book.pdf if pages is None else _slice(book, pages), mono, outputs["side-by-side"])
    outputs["_seconds"] = Path(str(round(time.time() - started, 1)))
    return outputs


def _slice(book: Book, pages: str) -> Path:
    """Original restricted to `pages` (BabelDOC syntax like 5-7), so it lines up with a partial render."""
    import pymupdf

    wanted: list[int] = []
    with pymupdf.open(book.pdf) as src:
        for part in pages.split(","):
            a, _, b = part.partition("-")
            lo, hi = int(a or 1), int(b or len(src)) if "-" in part else int(a)
            wanted += list(range(lo - 1, hi))
        out = book.work / "original-slice.pdf"
        with pymupdf.open() as doc:
            for p in wanted:
                doc.insert_pdf(src, from_page=p, to_page=p)
            doc.save(out)
    return out
