"""Background work for the web app: one job per book, books side by side, with progress, a log, and pause and stop.

What limits memory is not the number of jobs: a job takes a slot (slots.py) only while BabelDOC runs for it.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from ..control import Closing, RunControl, Stopped
from ..quote import OverCeiling
from ..runlog import RunLog, duration
from ..secrets import redact

MAX_LOG_LINES = 500

STOPPED_MESSAGES = {
    "prepare": "Đã dừng. Sách chưa đọc xong; bấm Đọc lại sách để làm lại.",
    "trial": "Đã dừng dịch thử.",
    "rebuild": "Đã dừng. Trang này chưa được dựng lại.",
    "sample": "Đã dừng dịch mẫu. Phần đã dịch được giữ trong bộ nhớ đệm; bấm Dịch mẫu lại để làm tiếp.",
    "glossary": "Đã dừng trích bảng tên.",
}


class Busy(RuntimeError):
    """The book already has a job, running or paused."""


def _clock() -> str:
    return time.strftime("%H:%M:%S")


def _view(lines: list[dict], dropped: int) -> list[dict]:
    if not dropped:
        return lines
    return [{"n": 0, "time": "", "level": "info", "text": f"… đã bỏ {dropped} dòng cũ"}, *lines]


def read_log_file(path: Path) -> list[dict]:
    """The lines a finished or interrupted run left in `path`, newest MAX_LOG_LINES of them."""
    lines: deque[dict] = deque(maxlen=MAX_LOG_LINES)
    total = 0
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                parts = raw.rstrip("\n").split("\t", 2)
                if len(parts) == 3:
                    total += 1
                    lines.append({"n": total, "time": parts[0], "level": parts[1], "text": parts[2]})
    except FileNotFoundError:
        return []
    return _view(list(lines), total - len(lines))


class Job(RunLog):
    def __init__(self, kind: str, book_id: str | None, log_file: Path | None = None):
        self.id = uuid.uuid4().hex[:10]
        self.kind, self.book_id = kind, book_id
        # done | error | stopped | cancelled once finished; before that the control says running, pausing or paused.
        self.state = "running"
        self.stage = ""
        self.done = self.total = 0
        self.message = ""
        self.result: dict = {}
        self.started = time.time()
        self.finished: float | None = None
        self.control = RunControl()
        self._t0 = self.control.clock()
        self._worked: float | None = None  # seconds of work, fixed when the job ends
        self.paused: dict | None = None  # when the run last settled: the time and the book's money spent
        self.queued: list[str] | None = None  # while the job waits for a BabelDOC slot: the books holding the slots
        self._log_lock = threading.Lock()
        self._lines: deque[dict] = deque(maxlen=MAX_LOG_LINES)
        self._count = 0  # lines ever added; also the number of the newest line
        self._seq = 0  # changes of any kind, so the page can tell an older answer from a newer one
        self._live: dict | None = None
        self._step: dict | None = None
        self._log_file = log_file

    def wait_for_slot(self, holders: list[str] | None) -> None:
        """Called again and again while the job waits for a BabelDOC slot, and with None once it no longer does."""
        if holders and self.queued is None and self.control.state == "running":
            names = ", ".join(f"«{name}»" for name in holders)
            self.line(f"Chờ lượt dựng PDF · {names} đang giữ suất")
        self.queued = holders

    def progress(self, done: int, total: int) -> None:
        self.done, self.total = done, total

    def line(self, text: str, level: str = "info") -> None:
        text = " ".join(redact(text).split())  # one line on screen and one row in the file
        with self._log_lock:
            self._count += 1
            self._seq += 1
            entry = {"n": self._count, "time": _clock(), "level": level, "text": text}
            self._lines.append(entry)
            if self._log_file:
                try:
                    with self._log_file.open("a", encoding="utf-8") as fh:
                        fh.write(f"{entry['time']}\t{level}\t{text}\n")
                except OSError:
                    self._log_file = None  # the run matters more than its saved log; the page still has the lines

    def live(self, text: str) -> None:
        with self._log_lock:
            self._seq += 1
            self._live = {"time": _clock(), "text": redact(text)} if text else None

    def step(self, text: str | None, done: int = 0, total: int = 0) -> None:
        with self._log_lock:
            self._step = {"text": text, "done": done, "total": total} if text else None

    def continue_log(self) -> None:
        """Start from the lines already in the log file, for a run that goes on after a server restart."""
        saved = [l for l in read_log_file(self._log_file) if l["n"]] if self._log_file else []
        with self._log_lock:
            self._lines.extend(saved)
            self._count = saved[-1]["n"] if saved else 0

    def log_json(self) -> dict:
        with self._log_lock:
            lines = list(self._lines)
            return {"job": self.id, "started": self.started, "seq": self._seq,
                    "lines": _view(lines, self._count - len(lines)), "live": self._live}

    def worked(self) -> float:
        """Seconds the job has worked, a pause not counted."""
        return self._worked if self._worked is not None else self.control.clock() - self._t0

    def to_json(self, log: bool = False) -> dict:
        # A job reads as running until `finished` is set, which happens after its last log line is in:
        # the page stops polling at the first other state.
        finished = self.finished
        out = {"id": self.id, "kind": self.kind, "book": self.book_id,
               "state": self.state if finished else self.control.state, "stage": self.stage,
               "waiting": self.control.units_in_flight, "paused": self.paused, "queued": self.queued,
               "done": self.done, "total": self.total, "message": self.message, "result": self.result,
               "step": self._step, "seconds": round(self.worked(), 1), "stopping": self.control.stopped and not finished}
        if log:
            out["log"] = self.log_json()
        return out


class BookWrites:
    def __init__(self):
        self._lock = threading.Lock()
        self._locks: dict[str, threading.RLock] = {}
        self._active: set[str] = set()

    @contextmanager
    def guard(self, book_id: str):
        book_id = book_id.split("~", 1)[0]
        with self._lock:
            lock = self._locks.setdefault(book_id, threading.RLock())
        with lock:
            yield

    def reserve(self, book_id: str) -> None:
        book_id = book_id.split("~", 1)[0]
        with self.guard(book_id):
            if book_id in self._active:
                raise Busy("Sách đang có việc chạy; hãy đợi việc đó kết thúc.")
            self._active.add(book_id)

    def release(self, book_id: str) -> None:
        book_id = book_id.split("~", 1)[0]
        with self.guard(book_id):
            self._active.remove(book_id)

    def busy(self, book_id: str) -> bool:
        book_id = book_id.split("~", 1)[0]
        with self.guard(book_id):
            return book_id in self._active


class Jobs:
    def __init__(self, writes: BookWrites | None = None):
        self.writes = writes or BookWrites()
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._closing = False
        self._threads: list[threading.Thread] = []

    def start(self, kind: str, book_id: str, work: Callable[[Job], None], log_file: Path | None = None,
              resume: bool = False, refuse: Callable[[], None] = lambda: None) -> Job:
        """Run `work` in the background, unless the book has a job already. `log_file` receives the job's log
        lines; it is emptied first unless the job resumes a paused run. `refuse` raises Busy for a reason this
        class cannot see."""
        with self.writes.guard(book_id):
            refuse()
            self.writes.reserve(book_id)
            job = None
            try:
                with self._lock:
                    # Before the log file is emptied: a refused job leaves the previous run's log as it was.
                    if self._closing:
                        raise Busy("Máy chủ đang tắt.")
                    if log_file and not resume:
                        log_file.parent.mkdir(parents=True, exist_ok=True)
                        log_file.write_text("")
                    job = Job(kind, book_id, log_file)
                    if resume:
                        job.continue_log()
                    thread = threading.Thread(target=self._run, args=(job, work), daemon=True)
                    self._jobs[job.id] = job
                    self._threads.append(thread)
                thread.start()
            except BaseException:
                with self._lock:
                    if job is not None:
                        self._jobs.pop(job.id, None)
                self.writes.release(book_id)
                raise
            return job

    def _run(self, job: Job, work: Callable[[Job], None]) -> None:
        try:
            work(job)
            if job.state == "running":
                job.state = "done"
        except Closing:
            pass
        except Stopped:
            job.state = "cancelled"
            job.message = STOPPED_MESSAGES.get(job.kind) or (
                "Đã dừng. Bản dịch mới chưa dựng PDF; bấm Bắt đầu dịch để dựng, không tốn tiền dịch."
                if job.stage == "Dựng PDF" else
                "Đã dừng. Phần đã dịch được giữ lại; bấm Bắt đầu dịch để làm tiếp.")
        except OverCeiling as exc:
            job.state = "stopped"
            job.message = (f"Báo giá ${exc.quote.usd:.4f}" + (f" cộng ${exc.spent:.4f} đã tốn cho cuốn này" if exc.spent else "")
                           + f" vượt trần ${exc.ceiling:.4f} cho cả cuốn; chưa gửi gì tới nhà cung cấp. "
                           "Nâng trần hoặc chọn model rẻ hơn.")
        except Exception as exc:  # a job's failure is shown to the owner, never lost with the thread
            job.state, job.message = "error", redact(str(exc) or exc.__class__.__name__)
        finally:
            try:
                if job.control.closing:
                    pass  # the server is going away: what the run left on disk is what the next server shows
                elif job.state == "done":
                    job.line(f"Xong · {duration(job.worked())}", "ok")
                elif job.state == "error":
                    job.line(f"Lỗi: {job.message}", "error")
                elif job.state == "cancelled":
                    job.line("Dừng hẳn · " + job.message.removeprefix("Đã dừng. "), "warn")
                else:
                    job.line(job.message, "warn")
            finally:
                try:
                    job._worked = job.worked()
                    job.finished = time.time()
                finally:
                    self.writes.release(job.book_id)

    def get(self, job_id: str) -> Job:
        return self._jobs[job_id]

    def running(self) -> list[Job]:
        """Every job that has not ended: working, waiting for a slot, pausing or paused."""
        with self._lock:
            return [job for job in self._jobs.values() if job.finished is None]

    def close(self) -> None:
        """End every job's BabelDOC process and release its waiting threads; no job starts after this."""
        with self._lock:
            self._closing = True
            jobs = list(self._jobs.values())
        for job in jobs:
            if job.finished is None:
                job.control.close()

    def writing(self, book_id: str) -> bool:
        return self.writes.busy(book_id)

    def forget(self, book_id: str) -> None:
        with self._lock:
            self._jobs = {key: job for key, job in self._jobs.items() if job.book_id != book_id}

    def latest(self, book_id: str, kinds: tuple[str, ...] | None = None) -> Job | None:
        with self._lock:
            mine = [j for j in self._jobs.values() if j.book_id == book_id and (kinds is None or j.kind in kinds)]
        return max(mine, key=lambda j: j.started, default=None)

    def wait_idle(self, timeout: float = 60.0) -> None:
        with self._lock:
            threads = list(self._threads)
        for t in threads:
            t.join(timeout)
