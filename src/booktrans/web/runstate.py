"""The paused translation of a book, kept in its work folder so it is still paused after a server restart."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from ..glossary import Entry, Glossary

FILE = "run-state.json"


def load(work: Path) -> dict | None:
    try:
        return json.loads((work / FILE).read_text())
    except FileNotFoundError:
        return None


def save(work: Path, state: dict) -> None:
    tmp = work / (FILE + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    tmp.replace(work / FILE)


def clear(work: Path) -> None:
    (work / FILE).unlink(missing_ok=True)


def glossary_to_json(glossary: Glossary | None) -> dict | None:
    return None if glossary is None else {"approved": glossary.approved, "entries": [asdict(e) for e in glossary.entries]}


def glossary_from_json(data: dict | None) -> Glossary | None:
    return None if data is None else Glossary(data["approved"], [Entry(**e) for e in data["entries"]])
