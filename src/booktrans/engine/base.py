"""The layout engine seam.

Everything that knows how a PDF page is read and rebuilt sits behind this interface.
The translation pipeline talks only to it, so BabelDOC (whose own Python API is
documented as internal and changes between releases) can be replaced by another core
without touching translation, checks, cache or export.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Callable

Progress = Callable[[dict], None]  # receives the engine's progress events while a call runs

from ..control import RunControl
from ..paragraphs import Piece


class LayoutEngine(ABC):
    name: str
    version: str
    # Set by a server whose books share BabelDOC slots: a context manager factory. An engine with takes_slot holds it
    # while each worker process lives; for any other engine the server holds it around the whole call.
    takes_slot = False
    slot: Callable[[], AbstractContextManager] = nullcontext
    control: RunControl | None = None  # set for a run the owner can pause or stop

    @abstractmethod
    def extract(self, pdf: Path, work: Path, pages: str | None = None,
                progress: Progress | None = None) -> list[str]:
        """Paragraph texts in reading order, exactly as the engine will ask for their translation."""

    @abstractmethod
    def render(self, pdf: Path, translations: dict[str, str], out_pdf: Path, work: Path,
               pages: str | None = None, erase: dict[int, list[tuple[float, float, float, float]]] | None = None,
               progress: Progress | None = None) -> None:
        """Rebuild the pages with each paragraph replaced by its translation (keyed by source text).

        `erase` lists drawn strokes (page from 0 -> boxes) to take off the pages first; the engine reads a copy.
        """

    def read_pieces(self, pdf: Path, paragraphs: list[str]) -> list[Piece]:
        """What the page tells about each paragraph beyond its text: whether it was found, the formulas it
        prints with drawn brackets and bars, and whether it stands alone as a formula or block of code."""
        return [Piece() for _ in paragraphs]

    def locate(self, pdf: Path, paragraphs: list[str]) -> list[tuple[int, tuple[float, float, float, float]] | None]:
        """Page (1-based) and box of each paragraph on the original, or None when unknown.

        The review screen marks paragraphs with it; an engine that cannot say leaves the screen without marks.
        """
        return [None] * len(paragraphs)
