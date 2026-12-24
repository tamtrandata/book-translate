"""Proper names, terms and forms of address extracted by the model for the owner to review.

The extracted file starts unapproved. A book is translated only after the owner
reviews and approves it (`booktrans glossary approve`), so one wrong guess about a
character's name or pronoun cannot be copied into every page.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .languages import Pair
from .providers.base import Provider

KINDS = ("name", "term", "address")

# The Chinese reader keeps a blank between characters where it cannot recover them from the page (a name such as
# 林 海 音), and Chinese has no blank between two ideographs, so one there is never part of an entry's source.
_BLANK_BETWEEN_IDEOGRAPHS = re.compile(r"(?<=[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff])\s+(?=[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff])")


def fold(text: str) -> str:
    """`text` as entries are compared with it: lower case, and no blank between two ideographs."""
    return _BLANK_BETWEEN_IDEOGRAPHS.sub("", text.lower())


@dataclass
class Entry:
    source: str
    target: str
    kind: str = "name"
    note: str = ""


@dataclass
class Glossary:
    approved: bool = False
    entries: list[Entry] = field(default_factory=list)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"approved": self.approved, "entries": [asdict(e) for e in self.entries]},
                                   ensure_ascii=False, indent=2))

    @classmethod
    def load(cls, path: Path) -> "Glossary":
        data = json.loads(path.read_text())
        return cls(bool(data.get("approved")), [Entry(**e) for e in data.get("entries", [])])

    def relevant(self, text: str) -> list[Entry]:
        """Entries whose source appears in `text`, plus every form of address (they are global)."""
        folded = fold(text)
        return [e for e in self.entries if e.kind == "address" or fold(e.source) in folded]


def _parse_entries(raw: str) -> list[Entry]:
    match = re.search(r"\{.*\}", raw, re.S)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return []
    out = []
    for item in data.get("entries", []):
        if not isinstance(item, dict):
            continue
        source, target = str(item.get("source", "")).strip(), str(item.get("target", "")).strip()
        kind = item.get("kind") if item.get("kind") in KINDS else "term"
        if source and target:
            out.append(Entry(source, target, kind, str(item.get("note", "")).strip()))
    return out


def chunk_text(paragraphs: list[str], max_chars: int = 12000, max_chunks: int = 8) -> list[str]:
    """Sample the book in up to `max_chunks` evenly spaced pieces so a long book costs a bounded amount."""
    chunks, cur = [], ""
    for p in paragraphs:
        if cur and len(cur) + len(p) > max_chars:
            chunks.append(cur)
            cur = ""
        cur += p + "\n\n"
    if cur:
        chunks.append(cur)
    if len(chunks) <= max_chunks:
        return chunks
    step = len(chunks) / max_chunks
    return [chunks[int(i * step)] for i in range(max_chunks)]


def extract(provider: Provider, paragraphs: list[str], pair: Pair,
            on_cost: Callable[[float], None] = lambda usd: None) -> Glossary:
    system = (
        f"You prepare a translation glossary for a book translated from {pair.src_name} to {pair.dst_name}. "
        "Answer with one JSON object only: "
        '{"entries":[{"source":"...","target":"...","kind":"name|term|address","note":"..."}]}. '
        "name = person, place or title; term = recurring special word; address = how one character "
        "addresses another (pronoun pair), written as source 'A to B' and target the chosen pronouns."
    )
    merged: dict[str, Entry] = {}
    for chunk in chunk_text(paragraphs):
        answer = provider.complete(system, f"Extract the glossary from this excerpt:\n\n{chunk}")
        on_cost(answer.cost_usd)
        for e in _parse_entries(answer.text):
            merged.setdefault(e.source.lower(), e)
    return Glossary(False, sorted(merged.values(), key=lambda e: (e.kind, e.source.lower())))
