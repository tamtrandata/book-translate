"""Pause and stop for one translation run, shared by its threads and the BabelDOC process it starts."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from contextlib import AbstractContextManager, contextmanager, nullcontext
from typing import Callable, Iterator, TypeVar

T = TypeVar("T")


class Stopped(Exception):
    """The owner stopped the run."""


class Closing(Stopped):
    """The server is shutting down: the run ends without being the owner's stop, so a pause on disk stays."""


class RunControl:
    """A run is settled ("paused") once a pause was asked for and none of its threads is doing work.

    The thread that owns the run counts as working from the start. It stops counting while it waits for
    translation workers or for BabelDOC; a worker counts while it holds a paragraph.
    """

    def __init__(self, on_paused: Callable[[], None] = lambda: None, on_resumed: Callable[[], None] = lambda: None):
        self.on_paused, self.on_resumed = on_paused, on_resumed
        self._cond = threading.Condition(threading.RLock())
        self._working = 1
        self._units = 0
        self._paused = self._settled = self._stopped = self._closing = False
        self._queued = False
        self._process: subprocess.Popen | None = None
        self._published = False
        self._idle_for = 0.0  # seconds spent paused or queued so far, without the stretch in progress
        self._idle_at = 0.0

    @property
    def stopped(self) -> bool:
        return self._stopped

    @property
    def closing(self) -> bool:
        return self._closing

    @property
    def state(self) -> str:
        with self._cond:
            if not self._paused:
                return "running"
            return "paused" if self._settled else "pausing"

    @property
    def units_in_flight(self) -> int:
        return self._units

    def clock(self) -> float:
        """Seconds of work: time.monotonic() with every pause and every wait for a turn taken out, for durations and estimates."""
        with self._cond:
            now = time.monotonic()
            return now - self._idle_for - ((now - self._idle_at) if self._paused or self._queued else 0.0)

    def _mark(self, *, paused: bool | None = None, queued: bool | None = None) -> None:
        # One stretch for both: a run paused while it is queued must not have that time taken out twice.
        was = self._paused or self._queued
        if paused is not None:
            self._paused = paused
        if queued is not None:
            self._queued = queued
        now = time.monotonic()
        if was and not (self._paused or self._queued):
            self._idle_for += now - self._idle_at
        elif not was and (self._paused or self._queued):
            self._idle_at = now

    def holding(self) -> bool:
        """True once a pause or a stop was asked for: nothing new may be sent, and a failed send is not retried."""
        return self._paused or self._stopped or self._closing

    def launch(self, start: Callable[[], T]) -> T | None:
        """What `start` returns, or None without calling it once a pause or a stop was asked for.

        Under the lock the presses take, so none can return between the check and the start. `start` must
        only start the work, not wait for it.
        """
        with self._cond:
            return None if self.holding() else start()

    def pause(self) -> bool:
        """False, changing nothing, once the run has put its result in place: no checkpoint is left to pause at."""
        with self._cond:
            if self._published:
                return False
            if not self.holding():
                self._mark(paused=True)
                self._signal(signal.SIGSTOP)
                self._settle()
            return True

    def resume(self) -> None:
        with self._cond:
            if not self._paused or self._stopped or self._closing:
                return
            was_settled = self._settled
            self._unpause()
            if was_settled:
                self.on_resumed()
            self._signal(signal.SIGCONT)
            self._cond.notify_all()

    def stop(self) -> bool:
        """False, changing nothing, once the run has put its result in place: it is too late to stop it."""
        with self._cond:
            if self._published:
                return False
            self._stopped = True  # first: a fault while signalling must not lose the press
            self._end()
            return True

    def publish(self, commit: Callable[[], None], reading: Callable[[], AbstractContextManager] = nullcontext) -> None:
        """Put the run's result in place with `commit`, unless a stop came first; a pause is waited out first.

        One step under the lock the presses take, so a stop either keeps the old result or is refused. `commit`
        must be short, such as renaming finished files. `reading` is held around it, so that whoever reads the
        result under that lock sees all of the old one or all of the new.
        """
        while True:
            self.checkpoint()
            # `reading` before the presses' lock, the order of a request that holds it and asks for this run's
            # state; and never held through a pause, or that request would wait for the pause to end.
            with reading(), self._cond:
                if self._paused:
                    continue
                self.checkpoint()
                self._published = True
                return commit()

    def close(self) -> None:
        with self._cond:
            self._closing = True
            self._end()

    def _unpause(self) -> None:
        self._mark(paused=False)  # a stop ends a pause too: it is not work time
        self._settled = False

    def _end(self) -> None:
        self._unpause()
        self._signal(signal.SIGKILL)
        self._cond.notify_all()

    def _signal(self, sig: int) -> None:
        proc = self._process
        if proc is not None and proc.returncode is None:
            try:
                os.killpg(proc.pid, sig)  # the group: BabelDOC starts processes of its own for some stages
            except (ProcessLookupError, PermissionError):
                pass  # macOS answers EPERM, not ESRCH, for a group whose only member has exited unreaped

    def _settle(self) -> None:
        if self._paused and not self._settled and self._working == 0:
            # Before the state reads "paused", so whoever sees it also finds what on_paused saved.
            self.on_paused()
            self._settled = True

    def _leave(self) -> None:
        self._working -= 1
        self._settle()

    def _wait_while_paused(self) -> None:
        while self._paused:
            self._cond.wait()

    def checkpoint(self) -> None:
        """Between two steps of the run: waits while paused, raises Stopped once the run is over."""
        with self._cond:
            if self._paused:
                self._leave()
                self._wait_while_paused()
                self._working += 1
            if self._closing:
                raise Closing()
            if self._stopped:
                raise Stopped()

    def take_unit(self) -> bool:
        """A worker asks to start a paragraph: waits while paused, False once the run is over."""
        with self._cond:
            self._wait_while_paused()
            if self._stopped or self._closing:
                return False
            self._working += 1
            self._units += 1
            return True

    def finish_unit(self) -> None:
        with self._cond:
            self._units -= 1
            self._leave()

    @contextmanager
    def waiting(self) -> Iterator[None]:
        """The owning thread only waits for others inside. It comes back once the run is not paused."""
        with self._cond:
            self._leave()
        try:
            yield
        finally:
            with self._cond:
                self._wait_while_paused()
                self._working += 1

    @contextmanager
    def queued(self) -> Iterator[None]:
        """Like `waiting`, for the owning thread while it waits its turn for a shared resource: not work time.

        Unlike `waiting` it comes back while the run is paused, so that the caller can give the turn back.
        """
        with self._cond:
            self._mark(queued=True)
            self._leave()
        try:
            yield
        finally:
            with self._cond:
                self._mark(queued=False)
                self._working += 1

    @contextmanager
    def process(self, proc: subprocess.Popen) -> Iterator[None]:
        """`proc` leads its own process group and is frozen, continued and killed with the run.

        Unlike `waiting` it comes back while the run is paused: a process that has ended is no reason to keep
        what was held for it, so the caller lets go and then waits out the pause at a checkpoint.
        """
        with self._cond:
            self.adopt(proc)
            self._leave()
        try:
            yield
        except BaseException:
            self._signal(signal.SIGKILL)
            raise
        finally:
            with self._cond:
                self._process = None
                self._working += 1

    def adopt(self, proc: subprocess.Popen) -> None:
        """From now on the run's presses reach `proc`. Called inside `launch`, no press can fall before it."""
        with self._cond:
            self._process = proc
            if self._stopped or self._closing:
                self._signal(signal.SIGKILL)
            elif self._paused:
                self._signal(signal.SIGSTOP)
