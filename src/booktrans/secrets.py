"""API key storage and log redaction.

Keys are stored in one JSON file with owner-only permissions. The only way a
key leaves this module is `get_key`; nothing here logs a value.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

from .paths import home

PROVIDERS_WITH_KEYS = ("deepseek", "openrouter")


def _keys_file() -> Path:
    return home() / "keys.json"


def _read() -> dict[str, str]:
    path = _keys_file()
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def set_key(provider: str, key: str) -> Path:
    if provider not in PROVIDERS_WITH_KEYS:
        raise ValueError(f"provider {provider!r} does not use an API key")
    key = key.strip()
    if not key:
        raise ValueError("empty key")
    data = _read()
    data[provider] = key
    path = _keys_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Create with 0600 from the start so the key is never world-readable, even briefly.
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)
    return path


def get_key(provider: str) -> str | None:
    env = os.environ.get(f"{provider.upper()}_API_KEY")
    return env or _read().get(provider)


def delete_key(provider: str) -> None:
    data = _read()
    data.pop(provider, None)
    path = _keys_file()
    if path.exists():
        path.write_text(json.dumps(data))
        path.chmod(0o600)


_KEY_SHAPES = re.compile(r"(sk-[A-Za-z0-9_\-]{8,}|Bearer\s+[A-Za-z0-9_\-\.]{8,})")


def redact(text: str) -> str:
    """Remove anything shaped like a key, plus every key currently stored."""
    for value in list(_read().values()) + [
        os.environ.get(f"{p.upper()}_API_KEY", "") for p in PROVIDERS_WITH_KEYS
    ]:
        if value:
            text = text.replace(value, "[redacted]")
    return _KEY_SHAPES.sub("[redacted]", text)


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


def install_log_redaction() -> None:
    f = RedactingFilter()
    root = logging.getLogger()
    root.addFilter(f)
    for handler in root.handlers:
        handler.addFilter(f)
