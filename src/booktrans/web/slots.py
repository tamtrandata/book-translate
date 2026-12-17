"""How many BabelDOC processes may run at once, and the engine wrapper that waits for one of those slots."""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Iterator

from ..control import Closing, Stopped
from ..engine.base import LayoutEngine
from ..turns import Turns

if TYPE_CHECKING:
    from .jobs import Job

MAX_SLOTS = 3


def slots_for(memory_bytes: int) -> int:
    """A BabelDOC run holds about 1.5 GB, so one slot per 8 GB of memory, between 1 and MAX_SLOTS."""
    return max(1, min(MAX_SLOTS, memory_bytes // (8 * 1024**3)))


def physical_memory() -> int:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


class SlottedEngine(LayoutEngine):
    """`inner` with a slot held for the length of each call that starts BabelDOC."""

    def __init__(self, inner: LayoutEngine, slots: Turns, book_name: str, job: Job):
        self.inner, self.slots, self.book_name, self.job = inner, slots, book_name, job
        self.control = job.control

    @property
    def control(self):
        return self.inner.control

    @control.setter
    def control(self, value) -> None:
        self.inner.control = value

    @contextmanager
    def _slot(self) -> Iterator[None]:
        control = self.job.control

        def check() -> None:
            if control.closing:
                raise Closing()
            if control.stopped:
                raise Stopped()

        held = self.slots.held(self.book_name, check=check, ready=lambda: control.state == "running",
                               queued=self.job.wait_for_slot)
        control.checkpoint()
        with control.queued():
            held.__enter__()
        try:
            control.checkpoint()
            yield
        finally:
            held.__exit__(None, None, None)

    def extract(self, *args, **kwargs) -> list[str]:
        with self._slot():
            return self.inner.extract(*args, **kwargs)

    def render(self, *args, **kwargs) -> None:
        with self._slot():
            self.inner.render(*args, **kwargs)

    def read_pieces(self, pdf: Path, paragraphs: list[str]):
        return self.inner.read_pieces(pdf, paragraphs)

    def locate(self, pdf: Path, paragraphs: list[str]):
        return self.inner.locate(pdf, paragraphs)
