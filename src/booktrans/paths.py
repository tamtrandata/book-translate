"""Where booktrans keeps its private state.

API keys live in the user's own config folder, never in the project or a book's
work folder, so a book folder can be shared or committed without leaking them.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def home() -> Path:
    override = os.environ.get("BOOKTRANS_HOME")
    if override:
        return Path(override)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "booktrans"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "booktrans"
