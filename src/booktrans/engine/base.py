"""The layout engine seam.

Everything that knows how a PDF page is read and rebuilt sits behind this interface.
The translation pipeline talks only to it, so BabelDOC (whose own Python API is
documented as internal and changes between releases) can be replaced by another core
without touching translation, checks, cache or export.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class LayoutEngine(ABC):
    name: str
    version: str

    @abstractmethod
    def extract(self, pdf: Path, work: Path, pages: str | None = None) -> list[str]:
        """Paragraph texts in reading order, exactly as the engine will ask for their translation."""

    @abstractmethod
    def render(self, pdf: Path, translations: dict[str, str], out_pdf: Path, work: Path,
               pages: str | None = None) -> None:
        """Rebuild the pages with each paragraph replaced by its translation (keyed by source text)."""

    def locate(self, pdf: Path, paragraphs: list[str]) -> list[tuple[int, tuple[float, float, float, float]] | None]:
        """Page (1-based) and box of each paragraph on the original, or None when unknown.

        The review screen marks paragraphs with it; an engine that cannot say leaves the screen without marks.
        """
        return [None] * len(paragraphs)
