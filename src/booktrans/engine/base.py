"""The layout engine seam.

Everything that knows how a PDF page is read and rebuilt sits behind this interface.
The translation pipeline talks only to it, so BabelDOC (whose own Python API is
documented as internal and changes between releases) can be replaced by another core
without touching translation, checks, cache or export.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class RenderReport:
    output: Path
    pages: int
    seconds: float
    details: dict = field(default_factory=dict)


class LayoutEngine(ABC):
    name: str
    version: str

    @abstractmethod
    def extract(self, pdf: Path, work: Path, pages: str | None = None) -> list[str]:
        """Paragraph texts in reading order, exactly as the engine will ask for their translation."""

    @abstractmethod
    def render(self, pdf: Path, translations: dict[str, str], out_pdf: Path, work: Path,
               pages: str | None = None) -> RenderReport:
        """Rebuild the pages with each paragraph replaced by its translation (keyed by source text)."""
