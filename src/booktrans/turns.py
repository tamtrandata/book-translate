"""A fair limit on how many holders may do something at once, shared by the books a server works on."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable, Iterator

RECHECK_SECONDS = 0.1  # pause and stop are flags on a run's control, which does not notify this queue


@dataclass(eq=False)  # callers share names and `ready`: a ticket removed by value could be another caller's
class _Ticket:
    name: str
    ready: Callable[[], bool]


class Turns:
    """At most `limit` holders at a time, served in the order they asked."""

    def __init__(self, limit: int):
        self.limit = limit
        self._cond = threading.Condition()
        self._waiting: list[_Ticket] = []
        self._holders: list[_Ticket] = []

    @contextmanager
    def held(self, name: str = "", *, check: Callable[[], None] = lambda: None,
             ready: Callable[[], bool] = lambda: True,
             queued: Callable[[list[str] | None], None] = lambda holders: None) -> Iterator[None]:
        """Hold one turn for the length of the block.

        While waiting, `check` may raise to give the place up, and a caller that is not `ready` (a paused run)
        keeps its place but lets the ones behind it go first. `queued` hears the holders' names while the
        caller waits and None once it no longer does. None of the three may block: they run under the lock.
        """
        ticket = _Ticket(name, ready)
        with self._cond:
            self._waiting.append(ticket)
            try:
                while True:
                    check()
                    first = next((t for t in self._waiting if t.ready()), None)
                    if first is ticket and len(self._holders) < self.limit:
                        break
                    queued([t.name for t in self._holders])
                    self._cond.wait(RECHECK_SECONDS)
                self._holders.append(ticket)
            finally:
                self._waiting.remove(ticket)
                queued(None)
                self._cond.notify_all()
        try:
            yield
        finally:
            with self._cond:
                self._holders.remove(ticket)
                self._cond.notify_all()
