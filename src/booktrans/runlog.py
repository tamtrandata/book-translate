"""The owner-facing log of a run: what each step says about itself while a book is read, translated and built.

The pipeline writes to a `RunLog`; the web app keeps the lines on its job and shows them, and the CLI passes none.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Callable, Iterator


class RunLog:
    """A log that keeps nothing. The web app's job overrides it."""

    def line(self, text: str, level: str = "info") -> None:
        """Add a line. Levels: info, head, warn, error, ok."""

    def live(self, text: str) -> None:
        """Show `text` as the last line, replacing the previous live line. It is never kept in the history."""

    def step(self, text: str | None, done: int = 0, total: int = 0) -> None:
        """What the status line says now, with a count for its bar; None hands it back to the job's own count."""


SILENT = RunLog()


def duration(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60} phút {s % 60} giây" if s >= 60 else f"{s} giây"


def size(n: int) -> str:
    if n < 1_000_000:
        return f"{max(1, round(n / 1000))} KB"
    mb = n / 1_000_000
    return f"{mb:.0f} MB" if mb >= 10 else f"{mb:.1f} MB".replace(".", ",")


# BabelDOC 0.8.2's TRANSLATE_STAGES: Vietnamese name and the unit of its count. An empty unit means the
# count is of BabelDOC's internals and says nothing to the owner, so only a percentage is shown.
STAGES: dict[str, tuple[str, str]] = {
    "Parse PDF and Create Intermediate Representation": ("Đọc cấu trúc PDF", "trang"),
    "DetectScannedFile": ("Kiểm tra trang scan", "trang"),
    "Parse Page Layout": ("Nhận dạng bố cục trang", ""),
    "Parse Table": ("Đọc bảng", ""),
    "Parse Paragraphs": ("Tách đoạn", "trang"),
    "Parse Formulas and Styles": ("Đọc công thức và kiểu chữ", "trang"),
    "Automatic Term Extraction": ("Trích thuật ngữ", ""),
    # booktrans has the translations before BabelDOC starts; in this stage BabelDOC only looks them up and places them.
    "Translate Paragraphs": ("Đặt bản dịch vào trang", "đoạn"),
    "Typesetting": ("Sắp chữ", "trang"),
    "Add Fonts": ("Thêm phông chữ", ""),
    "Generate drawing instructions": ("Tạo lệnh vẽ trang", "trang"),
    "Subset font": ("Rút gọn phông chữ", ""),
    "Save PDF": ("Lưu PDF", ""),
}
READING_STAGES = {"Translate Paragraphs": "Lấy chữ từng đoạn"}  # the same stage while a book is read


class EngineProgress:
    """Turns one BabelDOC run's progress events into the live counter line and the status line."""

    def __init__(self, log: RunLog, title: str, names: dict[str, str], clock: Callable[[], float]):
        self.log, self.title, self.names, self.clock = log, title, names, clock
        self._began: dict[str, float] = {}
        self.took: dict[str, float] = {}

    def _name(self, stage: str) -> str:
        return self.names.get(stage) or STAGES.get(stage, (stage, ""))[0]

    def __call__(self, event: dict) -> None:
        kind, stage = event.get("type"), event.get("stage")
        if kind not in ("progress_start", "progress_update", "progress_end") or not isinstance(stage, str):
            return
        now = self.clock()
        began = self._began.setdefault(stage, now)
        if kind == "progress_end":
            self.took[stage] = self.took.get(stage, 0) + now - began
            del self._began[stage]
        current, total = int(event.get("stage_current") or 0), int(event.get("stage_total") or 0)
        counter = ""
        if total > 2:
            unit = STAGES.get(stage, ("", ""))[1]
            percent = round(100 * current / total)
            counter = f"{current}/{total} {unit} ({percent}%)" if unit else f"{percent}%"
        name = self._name(stage)
        self.log.live(f"↻ {name} — {counter}" if counter else f"↻ {name}")
        self.log.step(f"{self.title} · {name} {counter}".rstrip(), current if counter else 0, total if counter else 0)

    def slowest(self) -> str:
        if not self.took:
            return ""
        stage = max(self.took, key=self.took.__getitem__)
        return f" · lâu nhất: {self._name(stage)} {duration(self.took[stage])}"


class EngineRun:
    """What `engine_run` hands to the engine call, and what the caller's closing line needs afterwards."""

    def __init__(self, progress: EngineProgress | None):
        self.kwargs = {"progress": progress} if progress else {}
        self.summary = ""


@contextmanager
def engine_run(log: RunLog, title: str, names: dict[str, str] | None = None,
               clock: Callable[[], float] = time.monotonic) -> Iterator[EngineRun]:
    """Time one BabelDOC run. `run.summary` is set on success to "<time> · lâu nhất: <stage> <time>".

    With the silent log the engine is called without a progress argument, so engines that report none keep working.
    """
    progress = None if log is SILENT else EngineProgress(log, title, names or {}, clock)
    run = EngineRun(progress)
    started = clock()
    log.step(title)
    try:
        yield run
        run.summary = duration(clock() - started) + (progress.slowest() if progress else "")
    finally:
        log.live("")
        log.step(None)
