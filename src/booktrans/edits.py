"""The owner's hand edits, kept in `edits.json` beside the translations.

An edit is stored under the key its translation has, so it changes exactly the paragraph it was typed for: a
paragraph of a book whose pages say where each paragraph sits (a Chinese book) by page, number and text, so a
running title that prints on forty pages is edited one page at a time; any other paragraph by its text, because its
translations are matched by text and the engine cannot tell two identical paragraphs apart; a figure label by its
own label key.

A file written before this holds plain text for a paragraph of a positioned book. Such an entry was printed on
every paragraph with that text, so it is read as one edit per such paragraph, and the next save writes them out.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

from . import figures as figs
from .paragraphs import OCCURRENCE_MARK, Piece, compact, piece_key

# A paragraph found again after a re-read must cover at least this much of the box the edit was made on; a joined
# paragraph's box holds the old one whole, so this only turns away paragraphs that sit next to the old place.
MIN_COVERED = 0.5
# When the words differ too (the reader spells a paragraph another way), the box alone must be the same box.
SAME_BOX = 0.8
# One paragraph holds the words of the other only if the shorter has at least this share of the longer: the edit
# of a one-word tail must not become the translation of the whole line it was joined to.
MIN_SHARE = 0.5


def _is_text_key(key: str) -> bool:
    return not figs.is_label_key(key) and not key.startswith(OCCURRENCE_MARK)


def read(book) -> dict[str, str]:
    """`edits.json` as it is stored."""
    return json.loads(book.edits_file.read_text()) if book.edits_file.exists() else {}


def write(book, edits: dict[str, str]) -> None:
    """Put `edits` in place at once: a stop in the middle leaves the edits as they were."""
    book.work.mkdir(parents=True, exist_ok=True)
    staged = book.edits_file.with_name(book.edits_file.name + ".new")
    staged.write_text(json.dumps(edits, ensure_ascii=False))
    os.replace(staged, book.edits_file)


def keyed(stored: dict[str, str], paragraphs: list[str], pieces: list[Piece] | None) -> dict[str, str]:
    """`stored` with every paragraph edit under the key of each paragraph it applies to. An edit made for one
    paragraph wins over an older entry for its text."""
    if pieces is not None and len(pieces) != len(paragraphs):
        pieces = None
    out = {k: v for k, v in stored.items() if not _is_text_key(k)}
    for text, value in stored.items():
        if _is_text_key(text):
            # A text no paragraph has now stays as it was written: the paragraphs may come back with a re-read.
            for key in {paragraph_key(paragraphs, pieces, i) for i, t in enumerate(paragraphs) if t == text} or {text}:
                out.setdefault(key, value)
    return out


def paragraph_key(paragraphs: list[str], pieces: list[Piece] | None, index: int) -> str:
    return piece_key(paragraphs[index], pieces[index] if pieces else None)


def load(book, paragraphs: list[str] | None = None, pieces: list[Piece] | None = None) -> dict[str, str]:
    """The book's hand edits, each under the key of the paragraph (or figure label) it changes."""
    stored = read(book)
    if not any(_is_text_key(k) for k in stored) or not book.paragraphs_file.exists():
        return stored
    if paragraphs is None:
        file = json.loads(book.paragraphs_file.read_text())
        paragraphs = file["paragraphs"]
        pieces = [Piece.from_stored(p) for p in file["pieces"]] if "pieces" in file else None
    return keyed(stored, paragraphs, pieces)


@dataclass(frozen=True)
class Carried:
    edits: dict[str, str]
    moved: int  # edits now under the key of the paragraph that sits where they were made
    longer: int  # of those, paragraphs that now hold other words than the ones the edit was made for
    lost: int  # edits whose place no paragraph holds now; they stay in the file under the key they had


def carry(stored: dict[str, str], old: dict, paragraphs: list[str], pieces: list[Piece]) -> Carried:
    """Move the edits of the paragraphs `old` (the stored `paragraphs.json` of the earlier read) onto the paragraphs
    of a new read of the same PDF, by where each sits on its page.

    A paragraph the finder now joins to the words after it covers the old box, so a hand edit of the first part
    is kept for the joined paragraph; it holds a translation of only that part, and `longer` counts those. The edit
    of a small part joined to a larger one stays under the key it had: it would replace the larger one.
    An entry that is plain text stays as it is, for the paragraphs that still have exactly those words; the
    places it was printed on are added beside it.
    """
    old_paragraphs = old.get("paragraphs") or []
    old_pieces = [Piece.from_stored(p) for p in old.get("pieces") or []]
    if len(old_pieces) != len(old_paragraphs):
        old_pieces = None
    plain = {k for k in stored if _is_text_key(k)}
    placed = {paragraph_key(old_paragraphs, old_pieces, i): i for i, p in enumerate(old_pieces or [])
              if p.page is not None and p.box is not None and p.occurrence is not None}
    candidates: dict[int, list[tuple[str, tuple, str]]] = {}
    for i, piece in enumerate(pieces):
        if piece.page is not None and piece.box is not None and piece.occurrence is not None:
            candidates.setdefault(piece.page, []).append((paragraph_key(paragraphs, pieces, i), piece.box, paragraphs[i]))
    out = {k: v for k, v in stored.items() if k in plain}
    lost = 0
    onto: dict[str, list[tuple[int, str, str, str]]] = {}  # new key -> (old number, old key, edit, old text) per edit
    for key, value in keyed(stored, old_paragraphs, old_pieces).items():
        i = placed.get(key)
        found = _find(old_pieces[i].box, old_paragraphs[i], candidates.get(old_pieces[i].page, ())) if i is not None else None
        if found is not None:
            onto.setdefault(found, []).append((i, key, value, old_paragraphs[i]))
        elif key in stored:
            lost += i is not None
            out[key] = value
    new_text = {key: text for items in candidates.values() for key, _, text in items}
    longer = 0
    for found, group in onto.items():
        # A part under MIN_SHARE of the paragraph's words never gets here, so these are near-equal parts of one line
        # and nothing tells which edit is the better: the first in reading order is kept.
        _, kept, value, was = min(group, key=lambda g: g[0])
        for _, key, other, _ in group:
            if key != kept and key in stored:
                out.setdefault(key, other)
                lost += 1
        out[found] = value
        longer += compact(new_text[found]) != compact(was)
    return Carried(out, len(onto), longer, lost)


def _area(box: tuple[float, float, float, float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _shared(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    width, height = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    return width * height if width > 0 and height > 0 else 0.0


def _find(box: tuple[float, float, float, float], text: str, candidates) -> str | None:
    """The key of the paragraph that now sits where `box` was: the one covering most of it."""
    best, best_covered = None, 0.0
    for key, new_box, new_text in candidates:
        shared = _shared(box, new_box)
        covered = shared / _area(box) if _area(box) else 0.0
        if covered < MIN_COVERED or covered <= best_covered:
            continue
        old, new = compact(text), compact(new_text)
        same_words = (old in new or new in old) and min(len(old), len(new)) >= MIN_SHARE * max(len(old), len(new))
        same_box = shared / (_area(box) + _area(new_box) - shared) >= SAME_BOX
        if same_words or same_box:
            best, best_covered = key, covered
    return best
