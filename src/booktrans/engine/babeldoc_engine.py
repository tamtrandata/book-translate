"""BabelDOC engine: runs `babeldoc_worker` in a subprocess and exchanges JSON files."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path


from .. import formulas
from ..languages import Pair
from ..paragraphs import Piece
from .base import LayoutEngine, Progress
from .fonts import is_patched
from .ordering import locate, reading_order

PINNED_VERSION = "0.8.2"
PID_FILE = "babeldoc.pid"  # in the book's work folder while a pausable BabelDOC run is alive


class EngineError(RuntimeError):
    pass


class BabelDocEngine(LayoutEngine):
    name = "babeldoc"
    takes_slot = True

    def __init__(self, pair: Pair):
        self.pair = pair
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
        collected = self._job("collect", pdf, work, pages, {}, progress)["collected"]
        return reading_order(pdf, collected)

    def render(self, pdf: Path, translations: dict[str, str], out_pdf: Path, work: Path,
               pages: str | None = None, erase=None, progress: Progress | None = None) -> None:
        if erase:
            pdf = self._erased_copy(pdf, work, erase)
        out = self._job("render", pdf, work, pages, {"translations": translations}, progress)
        mono = out["mono"]
        if not mono or not Path(mono).exists():
            raise EngineError("BabelDOC finished without writing a translated PDF")
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(mono, out_pdf)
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
        read = formulas.read(pdf, paragraphs, located)
        return [Piece(False) if p is None else
                Piece(True, p.text, p.formulas, p.standalone, tuple((s.page, *s.rect) for s in p.strokes),
                      p.inexact, loc.interrupted)
                for p, loc in zip(read, located)]

    def locate(self, pdf: Path, paragraphs: list[str]):
        return [(loc.page, loc.box) if loc else None for loc in locate(pdf, paragraphs)]
