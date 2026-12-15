"""Background work for the web app: one job at a time, with progress and a stop button.

BabelDOC needs about 1.3 GB of memory per run, so jobs never overlap, whichever book they belong to.
"""

from __future__ import annotations

import threading
import time
import uuid
from typing import Callable

from ..quote import OverCeiling
from ..secrets import redact


class Busy(RuntimeError):
    """Another job is running."""


class Job:
    def __init__(self, kind: str, book_id: str | None):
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

    def progress(self, done: int, total: int) -> None:
        self.done, self.total = done, total

    def to_json(self) -> dict:
        return {"id": self.id, "kind": self.kind, "book": self.book_id, "state": self.state, "stage": self.stage,
                "done": self.done, "total": self.total, "message": self.message, "result": self.result,
                "seconds": round((self.finished or time.time()) - self.started, 1)}


class Jobs:
    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._running: Job | None = None
        self._threads: list[threading.Thread] = []

    def start(self, kind: str, book_id: str | None, work: Callable[[Job], None]) -> Job:
        with self._lock:
            if self._running is not None and self._running.state == "running":
                raise Busy("Đang có một việc khác chạy; hãy chờ nó xong hoặc dừng nó.")
            job = Job(kind, book_id)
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
            job.finished = time.time()

    def get(self, job_id: str) -> Job:
        return self._jobs[job_id]

    def running(self) -> Job | None:
        return self._running if self._running is not None and self._running.state == "running" else None

    def latest(self, book_id: str) -> Job | None:
        mine = [j for j in self._jobs.values() if j.book_id == book_id]
        return max(mine, key=lambda j: j.started, default=None)

    def wait_idle(self, timeout: float = 60.0) -> None:
        for t in list(self._threads):
            t.join(timeout)
