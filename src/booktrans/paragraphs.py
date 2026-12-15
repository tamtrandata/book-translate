"""Joining paragraphs that the page layout cut in two, and splitting the translation back.

A paragraph that continues across a page break, a column break or around an
illustration reaches the translator as two fragments. Translating the fragments
alone gives broken sentences, so adjacent fragments are joined when the first does
not end a sentence and the second does not start one, translated together, then cut
back at a point that keeps every placeholder with the fragment that owned it.
"""

from __future__ import annotations

from dataclasses import dataclass

from .placeholders import is_balanced, placeholder_counts

TERMINAL = tuple('.!?…:;"”’\'»)]。！？」』）')
MAX_UNIT_CHARS = 3000


@dataclass(frozen=True)
class Unit:
    parts: tuple[str, ...]

    @property
    def text(self) -> str:
        return " ".join(self.parts)


def _ends_sentence(text: str) -> bool:
    t = text.rstrip()
    return not t or t.endswith(TERMINAL)


def _starts_continuation(text: str) -> bool:
    t = text.lstrip()
    return bool(t) and t[0].isalpha() and t[0].islower()


def _cjk(text: str) -> bool:
    return any("぀" <= ch <= "鿿" for ch in text[:20])


def _can_join(prev: str, nxt: str, current_len: int) -> bool:
    if current_len + len(nxt) > MAX_UNIT_CHARS:
        return False
    if not (is_balanced(prev) and is_balanced(nxt)):
        return False
    if _ends_sentence(prev):
        return False
    if _cjk(nxt):
        return True
    return _starts_continuation(nxt)


def group(paragraphs: list[str]) -> list[Unit]:
    units: list[list[str]] = []
    for text in paragraphs:
        if units and _can_join(units[-1][-1], text, sum(len(p) for p in units[-1])):
            units[-1].append(text)
        else:
            units.append([text])
    return [Unit(tuple(u)) for u in units]


def split_translation(translated: str, parts: tuple[str, ...]) -> list[str] | None:
    """Cut `translated` into len(parts) pieces, or None when no safe cut exists.

    A cut is safe when each piece holds exactly the placeholders its source part held.
    Candidates are word boundaries ordered by distance from the length-proportional point,
    so sentence-level text lands near where the source fragment ended.
    """
    if len(parts) == 1:
        return [translated.strip()]
    pieces: list[str] = []
    rest = translated.strip()
    for i, part in enumerate(parts[:-1]):
        want = placeholder_counts(part)
        target = int(len(rest) * len(part) / max(1, sum(len(p) for p in parts[i:])))
        boundaries = [j for j in range(1, len(rest)) if rest[j - 1] == " " or rest[j] == " "]
        boundaries.sort(key=lambda j: abs(j - target))
        cut = next((j for j in boundaries if placeholder_counts(rest[:j]) == want), None)
        if cut is None:
            return None
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if placeholder_counts(rest) != placeholder_counts(parts[-1]) or any(not p for p in pieces + [rest]):
        return None
    pieces.append(rest)
    return pieces
