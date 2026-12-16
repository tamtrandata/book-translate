"""Background work for the web app: one job at a time, with progress, a log and a stop button.

BabelDOC needs about 1.3 GB of memory per run, so jobs never overlap, whichever book they belong to.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Callable

from ..quote import OverCeiling
from ..runlog import RunLog, duration
from ..secrets import redact

MAX_LOG_LINES = 500


class Busy(RuntimeError):
    """Another job is running."""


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
        self.state = "running"  # running | done | error | stopped | cancelled
        self.stage = ""
        self.done = self.total = 0
        self.message = ""
        self.result: dict = {}
        self.started = time.time()
        self.finished: float | None = None
        self.cancel = threading.Event()
        self._log_lock = threading.Lock()
        self._lines: deque[dict] = deque(maxlen=MAX_LOG_LINES)
        self._count = 0  # lines ever added; also the number of the newest line
        self._seq = 0  # changes of any kind, so the page can tell an older answer from a newer one
        self._live: dict | None = None
        self._step: dict | None = None
        self._log_file = log_file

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

    def log_json(self) -> dict:
        with self._log_lock:
            lines = list(self._lines)
            return {"job": self.id, "started": self.started, "seq": self._seq,
                    "lines": _view(lines, self._count - len(lines)), "live": self._live}

    def to_json(self, log: bool = False) -> dict:
        # A job reads as running until `finished` is set, which happens after its last log line is in:
        # the page stops polling at the first other state.
        finished = self.finished
        out = {"id": self.id, "kind": self.kind, "book": self.book_id,
               "state": self.state if finished else "running", "stage": self.stage,
               "done": self.done, "total": self.total, "message": self.message, "result": self.result,
               "step": self._step, "seconds": round((finished or time.time()) - self.started, 1)}
        if log:
            out["log"] = self.log_json()
        return out


class Jobs:
    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._running: Job | None = None
        self._threads: list[threading.Thread] = []

    def start(self, kind: str, book_id: str | None, work: Callable[[Job], None],
              log_file: Path | None = None) -> Job:
        """Run `work` in the background. `log_file` is emptied now and receives the job's log lines."""
        with self._lock:
            if self._running is not None and self._running.state == "running":
                raise Busy("Đang có một việc khác chạy; hãy chờ nó xong hoặc dừng nó.")
            if log_file:
                log_file.parent.mkdir(parents=True, exist_ok=True)
                log_file.write_text("")
            job = Job(kind, book_id, log_file)
            self._jobs[job.id] = job
            self._running = job
        thread = threading.Thread(target=self._run, args=(job, work), daemon=True)
        self._threads.append(thread)
        thread.start()
        return job

    def _run(self, job: Job, work: Callable[[Job], None]) -> None:
        try:
            work(job)
            if job.state == "running":
                job.state = "done"
        except OverCeiling as exc:
            job.state = "stopped"
            job.message = (f"Báo giá ${exc.quote.usd:.4f}" + (f" cộng ${exc.spent:.4f} đã tốn cho cuốn này" if exc.spent else "")
                           + f" vượt trần ${exc.ceiling:.4f} cho cả cuốn; chưa gửi gì tới nhà cung cấp. "
                           "Nâng trần hoặc chọn model rẻ hơn.")
        except Exception as exc:  # a job's failure is shown to the owner, never lost with the thread
            job.state, job.message = "error", redact(str(exc) or exc.__class__.__name__)
        finally:
            try:
                if job.state == "done":
                    job.line(f"Xong · {duration(time.time() - job.started)}", "ok")
                elif job.state == "error":
                    job.line(f"Lỗi: {job.message}", "error")
                else:
                    job.line(job.message, "warn")
            finally:
                job.finished = time.time()

    def get(self, job_id: str) -> Job:
        return self._jobs[job_id]

    def running(self) -> Job | None:
        return self._running if self._running is not None and self._running.state == "running" else None

    def latest(self, book_id: str, kinds: tuple[str, ...] | None = None) -> Job | None:
        mine = [j for j in self._jobs.values() if j.book_id == book_id and (kinds is None or j.kind in kinds)]
        return max(mine, key=lambda j: j.started, default=None)

    def wait_idle(self, timeout: float = 60.0) -> None:
        for t in list(self._threads):
            t.join(timeout)
