"""PyMuPDF does not support use from several threads at once, and the web app works on several books in threads."""

from __future__ import annotations

import functools
import threading

_lock = threading.RLock()


def one_at_a_time(fn):
    @functools.wraps(fn)
    def locked(*args, **kwargs):
        with _lock:
            return fn(*args, **kwargs)

    return locked
