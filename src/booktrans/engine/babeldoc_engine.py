"""BabelDOC engine: runs `babeldoc_worker` in a subprocess and exchanges JSON files."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path


from .. import contents, formulas
from ..languages import Pair
from ..paragraphs import Piece
from .base import LayoutEngine, Progress
from .fonts import is_patched
from .ordering import locate, reading_order
from .occurrences import read_occurrences
from .symbols import drop_overprinted_symbols

PINNED_VERSION = "0.8.2"
PID_FILE = "babeldoc.pid"  # in the book's work folder while a pausable BabelDOC run is alive


class EngineError(RuntimeError):
    pass


class BabelDocEngine(LayoutEngine):
    name = "babeldoc"
    takes_slot = True

    def __init__(self, pair: Pair):
        self.pair = pair
        self._occurrences = None
        self.version = version("babeldoc")
        public = self.version.split("+")[0]
        if public != PINNED_VERSION or (self.version != public and not is_patched(self.version)):
            raise EngineError(
                f"BabelDOC {self.version} is installed but booktrans is tested with {PINNED_VERSION}; "
                "BabelDOC's Python API is internal and changes between releases."
            )

    def _job(self, mode: str, pdf: Path, work: Path, pages: str | None, extra: dict,
             progress: Progress | None = None) -> dict:
        work.mkdir(parents=True, exist_ok=True)
        job = {"mode": mode, "pdf": str(pdf), "pages": pages, "work": str(work / f"babeldoc-{mode}"),
               "out_dir": str(work / f"out-{mode}"), "result": str(work / f"result-{mode}.json"),
               "lang_in": self.pair.src, "lang_out": self.pair.dst, **extra}
        job_file = work / f"job-{mode}.json"
        job_file.write_text(json.dumps(job, ensure_ascii=False))
        Path(job["result"]).unlink(missing_ok=True)
        errors = work / f"stderr-{mode}.log"
        code = self._run_worker(job_file, errors, progress)
        if code != 0 or not Path(job["result"]).exists():
            tail = errors.read_text(errors="replace").strip()[-600:]
            raise EngineError(f"BabelDOC worker failed ({code}): {tail}")
        return json.loads(Path(job["result"]).read_text())

    def _run_worker(self, job_file: Path, errors: Path, progress: Progress | None) -> int:
        # Only stdout is a pipe, and it is read until it closes. stderr goes to a file: a second pipe that
        # nobody reads while stdout is being read would fill up and block the worker for good.
        command = [sys.executable, "-m", "booktrans.engine.babeldoc_worker", str(job_file)]
        control = self.control
        if control is None:
            with errors.open("wb") as err, subprocess.Popen(command, stdout=subprocess.PIPE, stderr=err) as proc:
                try:
                    self._drain(proc, progress)
                except BaseException:
                    proc.kill()
                    raise
            return proc.returncode
        pid_file = job_file.parent / PID_FILE
        code = None
        while code is None:
            control.checkpoint()  # a pause is waited out here, without a slot
            with self.slot(), errors.open("wb") as err:
                code = self._run_controlled(command, err, pid_file, progress)
        control.checkpoint()  # a killed worker is the owner's stop, not a BabelDOC failure
        return code

    def _run_controlled(self, command: list[str], err, pid_file: Path, progress: Progress | None) -> int | None:
        """The worker's exit code; None when a pause or stop came first and no worker was started."""
        control = self.control
        # Its own process group, so one signal reaches it and whatever BabelDOC starts.

        def start() -> subprocess.Popen:
            # In one step with the launch: a server that closes right after must find the worker to kill it,
            # and one that dies must have left the pid for the next server.
            proc = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err, process_group=0,
            )
            control.adopt(proc)
            try:
                pid_file.write_text(str(proc.pid))
            except BaseException:
                with proc:
                    proc.kill()
                raise
            return proc

        proc = control.launch(start)
        if proc is None:
            return None
        with proc:
            try:
                with control.process(proc):
                    self._drain(proc, progress)
                    proc.wait()
            finally:
                if proc.poll() is not None:
                    pid_file.unlink(missing_ok=True)
        return proc.returncode

    @staticmethod
    def _drain(proc: subprocess.Popen, progress: Progress | None) -> None:
        for raw in proc.stdout:
            if progress is None:
                continue  # still drained, or the worker would block on a full pipe
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            try:
                progress(event)
            except Exception:  # progress is only for display; a fault in it must not lose the build
                progress = None

    def extract(self, pdf: Path, work: Path, pages: str | None = None,
                progress: Progress | None = None) -> list[str]:
        entries = self._contents_rows(pdf, pages)
        seen = self._without_contents(pdf, work, pdf, entries)
        result = self._job("collect", seen, work, pages, {}, progress)
        collected = result["collected"]
        rows = result.get("occurrences", [])
        self._occurrences = None
        if self.pair.src == "zh":
            if len(rows) != len(collected) or (collected and not rows):
                raise EngineError("BabelDOC không trả vị trí từng mảnh; không thể đọc tiếng Trung an toàn.")
            if rows:
                found = read_occurrences(pdf, rows)
                self._occurrences = (pdf, found)
                return [o.text for o in found]
        return self._with_titles(seen, reading_order(seen, collected), entries)

    def _contents_rows(self, pdf: Path, pages: str | None) -> list[contents.Row]:
        from ..book import page_count, page_numbers

        if not contents.applies(self.pair):
            return []
        return contents.find(pdf, None if pages is None else page_numbers(pages, page_count(pdf)))

    @staticmethod
    def _without_contents(source: Path, work: Path, pdf: Path, rows: list[contents.Row]) -> Path:
        """What BabelDOC is given: `pdf` itself, or a copy without the contents rows found in `source`."""
        if not rows:
            return pdf
        key = hashlib.sha256(json.dumps([str(pdf), pdf.stat().st_mtime_ns, str(source),
                                         [r.box for r in rows]]).encode()).hexdigest()[:16]
        copy = work / f"contents-{key}.pdf"
        if not copy.exists():
            work.mkdir(parents=True, exist_ok=True)
            contents.strip(pdf, copy, rows)
        return copy

    @staticmethod
    def _with_titles(pdf: Path, paragraphs: list[str], rows: list[contents.Row]) -> list[str]:
        """`paragraphs` with the title of each contents row put where the row is printed."""
        if not rows:
            return paragraphs
        places = locate(pdf, paragraphs)
        out, waiting = [], list(rows)
        for text, place in zip(paragraphs, places):
            while place and waiting and (waiting[0].page, waiting[0].box[1]) < (place.page, place.box[1]):
                out.append(waiting.pop(0).title)
            out.append(text)
        return out + [row.title for row in waiting]

    def render(self, pdf: Path, translations: dict[str, str], out_pdf: Path, work: Path,
               pages: str | None = None, erase=None, progress: Progress | None = None) -> None:
        from ..book import page_count, page_numbers

        expected = None
        read_with_contents = True
        prepared = work / "paragraphs.json"
        if prepared.exists():
            stored = json.loads(prepared.read_text())
            pieces = stored.get("pieces") or []
            # A book read before contents rows were kept apart has its contents page inside one paragraph.
            read_with_contents = "contents" in stored
            if any(p.get("occurrence") is not None for p in pieces):
                if stored.get("pdf") != hashlib.sha256(pdf.read_bytes()).hexdigest():
                    raise EngineError("PDF đã thay đổi; hãy đọc lại trước khi dựng.")
                paragraphs = stored.get("paragraphs", [])
                if len(pieces) != len(paragraphs) or any(
                        any(p.get(k) is None for k in ("page", "box", "order", "occurrence", "page_height"))
                        for p in pieces):
                    raise EngineError("Thiếu vị trí mảnh; không thể dựng an toàn.")
                expected = [{"text": text, **{k: p[k] for k in ("page", "box", "order", "occurrence", "page_height")}}
                            for text, p in zip(paragraphs, pieces)]
        if self.pair.src == "zh" and expected is None:
            raise EngineError("Thiếu vị trí mảnh tiếng Trung; hãy đọc lại sách trước khi dựng.")
        selected = page_numbers(pages, page_count(pdf)) if expected is not None else []
        source = pdf
        if erase:
            pdf = self._erased_copy(pdf, work, erase)
        rows = self._contents_rows(source, pages) if read_with_contents else []
        pdf = self._without_contents(source, work, pdf, rows)
        extra = {"translations": translations}
        if expected is not None:
            extra.update(expected_occurrences=expected, selected_pages=selected)
        out = self._job("render", pdf, work, None if expected is not None else pages, extra, progress)
        mono = out["mono"]
        if not mono or not Path(mono).exists():
            raise EngineError("BabelDOC finished without writing a translated PDF")
        if rows:
            contents.paint(source, Path(mono), rows, translations, self.pair,
                           page_numbers(pages, page_count(source)))
        if expected is not None:  # only here does mono hold every page of the source, so page numbers match
            drop_overprinted_symbols(source, Path(mono), selected)
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        if expected is not None and pages is not None:
            self._slice_render(Path(mono), out_pdf, selected)
        else:
            shutil.copyfile(mono, out_pdf)

    @staticmethod
    def _slice_render(mono: Path, out_pdf: Path, pages: list[int]) -> None:
        import pymupdf
        from ..pdflock import one_at_a_time

        @one_at_a_time
        def make_slice():
            with pymupdf.open(mono) as source, pymupdf.open() as result:
                for page in pages:
                    result.insert_pdf(source, from_page=page - 1, to_page=page - 1)
                result.save(out_pdf)
        make_slice()

    def _erased_copy(self, pdf: Path, work: Path, erase) -> Path:
        """A copy of the PDF without the strokes; named by what it holds, so re-renders reuse it."""
        key = hashlib.sha256(json.dumps([str(pdf), pdf.stat().st_mtime_ns, sorted(erase.items())]).encode()).hexdigest()[:16]
        copy = work / f"erased-{key}.pdf"
        if not copy.exists():
            work.mkdir(parents=True, exist_ok=True)
            formulas.erase(pdf, copy, erase)
        return copy

    def read_pieces(self, pdf: Path, paragraphs: list[str]) -> list[Piece]:
        located = locate(pdf, paragraphs)
        read = formulas.read(pdf, paragraphs, located, chinese=self.pair.src == "zh")
        result = [Piece(False) if p is None else
                  Piece(True, p.text, p.formulas, p.standalone, tuple((s.page, *s.rect) for s in p.strokes),
                        p.inexact, loc.interrupted)
                  for p, loc in zip(read, located)]
        from dataclasses import replace

        # A contents title is an entry of its own: it is never one sentence with what stands beside it.
        titles = {row.title for row in self._contents_rows(pdf, None)}
        for i, text in enumerate(paragraphs):
            if text in titles:
                for j in {max(i - 1, 0), i}:
                    result[j] = replace(result[j], interrupted=True)
        if self._occurrences and self._occurrences[0] == pdf:
            occurrences = self._occurrences[1]
            if [o.text for o in occurrences] == paragraphs:
                result = [replace(piece, located=True, page=o.page, box=o.box, order=o.order,
                                  occurrence=o.index, glyph_text=o.shown, page_height=o.page_height,
                                  start_anchor=o.start_anchor, end_anchor=o.end_anchor)
                          for piece, o in zip(result, occurrences)]
        return result

    def locate(self, pdf: Path, paragraphs: list[str]):
        if self._occurrences and self._occurrences[0] == pdf:
            found = self._occurrences[1]
            if [o.text for o in found] == paragraphs:
                return [(o.page, o.box) for o in found]
        return [(loc.page, loc.box) if loc else None for loc in locate(pdf, paragraphs)]
