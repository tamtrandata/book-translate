"""BabelDOC engine: runs `babeldoc_worker` in a subprocess and exchanges JSON files."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pymupdf

from ..languages import Pair
from .base import LayoutEngine, RenderReport
from .ordering import reading_order

PINNED_VERSION = "0.8.2"


class EngineError(RuntimeError):
    pass


class BabelDocEngine(LayoutEngine):
    name = "babeldoc"

    def __init__(self, pair: Pair, launcher: list[str] | None = None):
        self.pair = pair
        self.version = version("babeldoc")
        if self.version != PINNED_VERSION:
            raise EngineError(
                f"BabelDOC {self.version} is installed but booktrans is tested with {PINNED_VERSION}; "
                "BabelDOC's Python API is internal and changes between releases."
            )
        # `launcher` lets a caller wrap the process (for example in a resource reservation).
        self._launcher = launcher or []

    def _job(self, mode: str, pdf: Path, work: Path, pages: str | None, extra: dict) -> dict:
        work.mkdir(parents=True, exist_ok=True)
        job = {"mode": mode, "pdf": str(pdf), "pages": pages, "work": str(work / f"babeldoc-{mode}"),
               "out_dir": str(work / f"out-{mode}"), "result": str(work / f"result-{mode}.json"),
               "lang_in": self.pair.src, "lang_out": self.pair.dst, **extra}
        job_file = work / f"job-{mode}.json"
        job_file.write_text(json.dumps(job, ensure_ascii=False))
        Path(job["result"]).unlink(missing_ok=True)
        proc = subprocess.run(
            [*self._launcher, sys.executable, "-m", "booktrans.engine.babeldoc_worker", str(job_file)],
            capture_output=True, text=True,
        )
        if proc.returncode != 0 or not Path(job["result"]).exists():
            raise EngineError(f"BabelDOC worker failed ({proc.returncode}): {proc.stderr.strip()[-600:]}")
        return json.loads(Path(job["result"]).read_text())

    def extract(self, pdf: Path, work: Path, pages: str | None = None) -> list[str]:
        collected = self._job("collect", pdf, work, pages, {})["collected"]
        return reading_order(pdf, collected)

    def render(self, pdf: Path, translations: dict[str, str], out_pdf: Path, work: Path,
               pages: str | None = None) -> RenderReport:
        out = self._job("render", pdf, work, pages, {"translations": translations})
        mono = out["mono"]
        if not mono or not Path(mono).exists():
            raise EngineError("BabelDOC finished without writing a translated PDF")
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(mono, out_pdf)
        with pymupdf.open(out_pdf) as doc:
            n = len(doc)
        return RenderReport(out_pdf, n, out["seconds"], {"paragraphs_without_translation": len(out["missing"])})
