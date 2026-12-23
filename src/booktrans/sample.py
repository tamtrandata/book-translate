"""The sample translation: the first N pages through the book's own translator and cache,
kept apart from the full book's outputs until the owner accepts it."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict
from pathlib import Path

from . import book as bk
from . import figures as figs
from . import review
from .control import Closing, RunControl, Stopped
from .glossary import Glossary
from .providers.base import Provider
from .runlog import SILENT
from .secrets import redact
from .translate import BookTranslator

STATE_FILE = "state.json"
DEFAULT_PAGES = 5


class CannotAccept(RuntimeError):
    """The sample is missing, incomplete or no longer matches the book's current settings."""


def work_dir(book: bk.Book) -> Path:
    return book.work / "sample"


def out_dir(entry_dir: Path) -> Path:
    return entry_dir / "sample"


def pdf_path(book: bk.Book, out: Path) -> Path:
    return out / f"{book.pdf.stem}.{book.pair.dst}.pdf"


def store(book: bk.Book, out: Path) -> review.Store:
    state = read_state(book)
    limit = state.get("pages") if isinstance(state, dict) and isinstance(state.get("pages"), int) else None
    work = work_dir(book)
    return review.Store(work, out, work / "translations.json", work / "flags.json",
                        work / "figure-translations.json", work / "layout-report.json",
                        pdf_path(book, out), work / "original-slice.pdf", limit, False)


def resolve_pages(value, total: int) -> int:
    """The sample size asked for, defaulting to `min(5, total)`, refused outside 1..total."""
    if value is None or value == "":
        return min(DEFAULT_PAGES, total)
    if isinstance(value, bool):
        raise ValueError("Số trang mẫu phải là số nguyên.")
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError("Số trang mẫu phải là số nguyên.")
        value = int(value)
    try:
        pages = int(value)
    except (TypeError, ValueError):
        raise ValueError("Số trang mẫu phải là số nguyên.") from None
    if str(value).strip() != str(pages) and not isinstance(value, int):
        raise ValueError("Số trang mẫu phải là số nguyên.")
    if not 1 <= pages <= total:
        raise ValueError(f"Số trang mẫu phải từ 1 đến {total}.")
    return pages


def pdf_fingerprint(book: bk.Book) -> str:
    """The PDF's fingerprint as reading it recorded it, so polling the sample never re-hashes the file."""
    try:
        stored = json.loads(book.paragraphs_file.read_text())
        if stored.get("pdf"):
            return stored["pdf"]
    except (FileNotFoundError, ValueError, KeyError):
        pass
    return bk.fingerprint(book.pdf)


def _glossary_digest(glossary: Glossary | None) -> str | None:
    if glossary is None or not glossary.approved:
        return None
    payload = json.dumps([asdict(e) for e in glossary.entries], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def glossary_digest(book: bk.Book) -> str | None:
    if not book.glossary_file.exists():
        return None
    return _glossary_digest(Glossary.load(book.glossary_file))


def model_identity(spec: str) -> str:
    name, _, model = str(spec).partition(":")
    if not model:
        model = {"deepseek": "deepseek-flash", "claude": "sonnet"}.get(name, "")
    return f"{name}:{model}" if model else str(spec)


_CURRENT_GLOSSARY = object()


def fingerprint(book: bk.Book, settings: dict, pages: int, glossary=_CURRENT_GLOSSARY) -> str:
    """What must stay the same for an accepted sample to keep its word: model, language pair, genre,
    OCR, the approved glossary's content, the PDF and the sample size.

    A sample run passes the glossary snapshot it translated with, so approving or editing the glossary
    while the run is in flight cannot stamp the result with a glossary it never used.
    """
    payload = {
        "model": model_identity(settings.get("model", "")),
        "pair": str(book.pair),
        "genre": settings.get("genre"),
        "ocr": bool(settings.get("ocr")),
        "glossary": glossary_digest(book) if glossary is _CURRENT_GLOSSARY else _glossary_digest(glossary),
        "pdf": pdf_fingerprint(book),
        "pages": int(pages),
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _state_path(book: bk.Book) -> Path:
    return work_dir(book) / STATE_FILE


def has_record(book: bk.Book) -> bool:
    """Whether the book has a sample state file, corrupt included; only a book with no record at all
    keeps the old exemption for books translated before the sample flow existed."""
    return _state_path(book).exists()


def read_state(book: bk.Book) -> dict | None:
    try:
        data = json.loads(_state_path(book).read_text())
    except (FileNotFoundError, ValueError, OSError):
        return None
    return data if isinstance(data, dict) else None


def _state_corrupt(book: bk.Book) -> bool:
    path = _state_path(book)
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text())
    except (ValueError, OSError):
        return True
    return not isinstance(data, dict)


def write_state(book: bk.Book, state: dict) -> None:
    work = work_dir(book)
    work.mkdir(parents=True, exist_ok=True)
    path = work / STATE_FILE
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2))
    tmp.replace(path)


def status(book: bk.Book, settings: dict, out: Path) -> dict:
    """What the app shows of the sample: its progress, cost, flags and whether it unlocks the full run."""
    state = read_state(book)
    pdf = pdf_path(book, out)
    has_pdf = pdf.exists()
    rev = pdf.stat().st_mtime_ns if has_pdf else 0
    if state is None:
        kind = "corrupt" if _state_corrupt(book) else "none"
        reason = ("Tệp trạng thái bản thử bị hỏng nên coi như chưa có bản thử. Hãy dịch mẫu lại."
                  if kind == "corrupt" else
                  "Chưa có bản thử. Hãy dịch mẫu các trang đầu rồi bấm Chấp nhận bản thử trước khi dịch toàn bộ.")
        return {"status": kind, "pages": None, "done": False, "valid": False, "accepted": False,
                "cost_usd": 0.0, "flagged": 0, "pdf": has_pdf, "rev": rev, "reason": reason}
    pages = state.get("pages") if isinstance(state.get("pages"), int) and not isinstance(state.get("pages"), bool) else None
    done = bool(state.get("done")) and state.get("status") == "done"
    current = fingerprint(book, settings, pages) if pages is not None else None
    valid = done and pages is not None and state.get("fingerprint") == current
    accepted = (valid and bool(state.get("accepted"))
                and state.get("accepted_fingerprint") == state.get("fingerprint")
                and has_pdf)
    st = state.get("status") if isinstance(state.get("status"), str) else "none"
    if accepted:
        reason = ""
    elif st in ("running", "pausing", "paused"):
        reason = "Bản thử đang chạy. Chờ bản thử xong rồi xem và chấp nhận trước khi dịch toàn bộ."
    elif st != "done":
        reason = "Bản thử chưa xong. Hãy dịch mẫu xong rồi bấm Chấp nhận bản thử trước khi dịch toàn bộ."
    elif not valid:
        reason = ("Cài đặt đã đổi kể từ bản thử (model, thể loại, bảng tên, OCR hoặc số trang mẫu). "
                  "Hãy dịch mẫu lại rồi bấm Chấp nhận bản thử trước khi dịch toàn bộ.")
    elif not has_pdf:
        reason = "Thiếu PDF bản thử. Hãy dịch mẫu lại rồi bấm Chấp nhận bản thử trước khi dịch toàn bộ."
    else:
        reason = "Bản thử đã xong nhưng chưa được chấp nhận. Hãy xem bản thử rồi bấm Chấp nhận bản thử trước khi dịch toàn bộ."
    return {"status": st, "pages": pages, "done": done, "valid": valid, "accepted": accepted,
            "cost_usd": float(state.get("cost_usd") or 0.0),
            "flagged": int(state.get("flagged") or 0), "pdf": has_pdf, "rev": rev,
            "accepted_at": state.get("accepted_at"), "reason": reason}


def accept(book: bk.Book, settings: dict, out: Path) -> dict:
    state = read_state(book)
    current = status(book, settings, out)
    if state is None or not current["done"]:
        raise CannotAccept("Chưa có bản thử hoàn tất để chấp nhận. Hãy dịch mẫu xong trước.")
    if not current["valid"]:
        raise CannotAccept("Cài đặt đã đổi kể từ bản thử. Hãy dịch mẫu lại rồi chấp nhận.")
    if not current["pdf"]:
        raise CannotAccept("Thiếu PDF bản thử. Hãy dịch mẫu lại rồi chấp nhận.")
    state.update(accepted=True, accepted_fingerprint=state["fingerprint"],
                 accepted_at=time.strftime("%Y-%m-%d %H:%M"))
    write_state(book, state)
    return status(book, settings, out)


def selected(book: bk.Book, engine, pages: int) -> tuple[list[str], list | None, list[tuple[int, str]]]:
    """The paragraphs that sit on pages 1..`pages`, with their pieces, chosen from the read book."""
    paragraphs = bk.load_paragraphs(book)
    pieces = bk.load_pieces(book)
    if book.pair.src == "zh" and (not pieces or len(pieces) != len(paragraphs)
                                   or any(p.page is None or p.box is None or p.occurrence is None for p in pieces)):
        raise ValueError("Thiếu nguồn trang từng mảnh; hãy đọc lại sách trước khi chọn mẫu.")
    places = review.locations(book, engine)
    chosen: list[int] = []
    pages_of: dict[int, int] = {}
    current = 0
    for i, _ in enumerate(paragraphs):
        if places[i]:
            current = places[i][0]
        pages_of[i] = current
        if current <= pages:
            chosen.append(i)
    texts = [paragraphs[i] for i in chosen]
    sel_pieces = [pieces[i] for i in chosen] if pieces is not None else None
    return texts, sel_pieces, [(i, pages_of[i]) for i in chosen]


def _reads_figures(book: bk.Book, pages: int, log, control: RunControl | None) -> list[figs.Figure]:
    work = work_dir(book)
    numbers = list(range(1, pages + 1))
    fp = pdf_fingerprint(book)
    found = figs.load(work, fp, book.pair.src, numbers)
    if found is not None:
        log.line(f"Đã đọc nhãn hình của {pages} trang mẫu từ lần trước")
        return found

    def progress(done: int, total: int) -> None:
        log.step(f"Đọc chữ trong hình · {done}/{total} trang", done, total)

    try:
        found = figs.read(book.pdf, book.pair.src, numbers,
                          checkpoint=control.checkpoint if control else lambda: None,
                          holding=control.holding if control else lambda: False,
                          progress=progress)
    finally:
        log.step(None)
    figs.save(work, fp, book.pair.src, numbers, found)
    log.line(f"Đã đọc {sum(len(f.labels) for f in found)} nhãn hình trên {pages} trang mẫu")
    return found


def _pages_arg(pages: int) -> str:
    return f"1-{pages}" if pages > 1 else "1"


def run(book: bk.Book, engine, settings: dict, pages: int, provider: Provider, glossary: Glossary,
        out: Path, *, log=SILENT, control: RunControl | None = None, progress=None):
    """Translate pages 1..`pages` into the book's shared cache and build the sample PDF in `out`.

    State is written before any send and only marked done after the PDF is in place; a stop, a
    ceiling or any error leaves it unaccepted, so the full run stays locked."""
    work = work_dir(book)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    fp = fingerprint(book, settings, pages, glossary=glossary)
    base = {"pages": pages, "done": False, "accepted": False,
            "started_at": time.strftime("%Y-%m-%d %H:%M")}
    write_state(book, {**base, "status": "running"})
    try:
        paragraphs, pieces, chosen = selected(book, engine, pages)
        log.line(f"Dịch mẫu {pages} trang đầu · {len(paragraphs)} đoạn")
        figures: tuple = ()
        if settings.get("ocr"):
            figures = tuple(_reads_figures(book, pages, log, control))
        cache = book.cache
        try:
            translator = BookTranslator(provider, cache, book.pair, genre=settings.get("genre"),
                                        glossary=glossary, max_usd=settings.get("max_usd"),
                                        control=control, log=log)
            result = translator.run(paragraphs, progress=progress, pieces=pieces, figures=figures)
        finally:
            cache.close()
        if result.cancelled:
            write_state(book, {**base, "status": "failed", "error": "stopped"})
            raise Closing() if control and control.closing else Stopped()
        if result.stopped_by_ceiling:
            write_state(book, {**base, "status": "failed", "error": "ceiling"})
            return result
        labels = result.labels if figures else None
        (work / "translations.json").write_text(json.dumps(result.translations, ensure_ascii=False))
        (work / "flags.json").write_text(json.dumps([asdict(f) for f in result.flags if not figs.is_label_key(f.source)],
                                                    ensure_ascii=False))
        (work / "figure-translations.json").unlink(missing_ok=True)
        if labels is not None:
            (work / "figure-translations.json").write_text(json.dumps({
                "figures": figs.to_json(figures), "labels": labels,
                "flags": [asdict(f) for f in result.flags if figs.is_label_key(f.source)]}, ensure_ascii=False))
        log.step("Dựng PDF bản thử")
        pages_arg = _pages_arg(pages)
        original = bk._slice(book, pages_arg, work / "original-slice.pdf")
        final = pdf_path(book, out)
        built = final.with_name(final.name + ".new")
        try:
            translations = review._current_translations(book, store(book, out))
            broken, glued, passes = bk.render_with_gaps(book, engine, translations, built, pages_arg, control=control)
            figure_text = None
            if labels is not None:
                figure_text = bk.paint_figures(book, built, pages_arg, work / "figure-translations.json")
            bk.write_layout_report(book, original, built, translations, broken, glued, passes,
                                   dest=work / "layout-report.json", figure_text=figure_text,
                                   flags_file=work / "flags.json")
            if control:
                control.checkpoint()
            built.replace(final)
        finally:
            built.unlink(missing_ok=True)
            log.step(None)
        flagged = len([f for f in result.flags if not figs.is_label_key(f.source)])
        state = {**base, "status": "done", "done": True,
                 "fingerprint": fp,
                 "model": model_identity(settings.get("model", "")),
                 "cost_usd": result.cost_usd, "spent_usd": result.book_cost_usd,
                 "requests": result.requests, "cache_hits": result.cache_hits,
                 "flagged": flagged, "finished_at": time.strftime("%Y-%m-%d %H:%M")}
        write_state(book, state)
        log.line(f"Xong bản thử · {result.requests} yêu cầu · ${result.cost_usd:.4f} · {flagged} đoạn bị đánh dấu", "ok")
        return result
    except BaseException as exc:
        current = read_state(book)
        if current is None or current.get("status") == "running":
            error = "stopped" if isinstance(exc, (Stopped, Closing)) else redact(str(exc) or exc.__class__.__name__)
            write_state(book, {**base, "status": "failed", "error": error})
        raise
