"""Joining paragraphs that the page layout cut in two, and splitting the translation back.

A paragraph that continues across a page break, a column break or around an
illustration reaches the translator as two fragments. Translating the fragments
alone gives broken sentences, so adjacent fragments are joined when the first does
not end a sentence and the second does not start one, translated together, then cut
back at a point that keeps every placeholder with the fragment that owned it.
"""

from __future__ import annotations

from dataclasses import dataclass

from .placeholders import is_balanced, placeholder_counts, strip_placeholders

TERMINAL = tuple('.!?…:;"”’\'»)]。！？」』）')
MAX_UNIT_CHARS = 3000


@dataclass(frozen=True)
class Unit:
    parts: tuple[str, ...]
    dropcap: bool = False  # parts == (capital letter, rest of the first word onward)

    @property
    def text(self) -> str:
        return "".join(self.parts) if self.dropcap else " ".join(self.parts)


OPENING_QUOTES = ('"', "“", "‘", "'")


def is_dropcap_pair(letter: str, rest: str) -> bool:
    """A large first letter is its own text box; the paragraph after it starts mid-word in lowercase.

    BabelDOC also hands a paragraph's opening quote mark over as a box of its own; that mark and the
    paragraph after it are one unit too, or the mark is drawn over the translated first line."""
    l = letter.strip().lstrip("“\"‘'")  # a big letter may carry its opening quote mark
    if not l:
        return (letter.strip() in OPENING_QUOTES and rest.lstrip()[:1].isalpha()
                and sum(ch.isalpha() for ch in rest) >= 3)
    return len(l) == 1 and l.isalpha() and l.isupper() and _starts_continuation(rest)


def keep_as_is(text: str) -> bool:
    """Text a model should not touch: no letters (page numbers, rules), one stray letter, or a
    short label next to a placeholder such as a printed page tag."""
    plain = strip_placeholders(text)
    letters = sum(ch.isalpha() for ch in plain)
    if letters <= 1:
        return True
    return letters <= 3 and bool(placeholder_counts(text))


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
    dropcaps: set[int] = set()
    for text in paragraphs:
        if units and len(units[-1]) == 1 and is_dropcap_pair(units[-1][0], text):
            units[-1].append(text)
            dropcaps.add(len(units) - 1)
        elif units and (len(units) - 1) not in dropcaps and _can_join(units[-1][-1], text, sum(len(p) for p in units[-1])):
            units[-1].append(text)
        else:
            units.append([text])
    return [Unit(tuple(u), i in dropcaps) for i, u in enumerate(units)]


def split_translation(translated: str, parts: tuple[str, ...], dropcap: bool = False) -> list[str] | None:
    """Cut `translated` into len(parts) pieces, or None when no safe cut exists.

    A cut is safe when each piece holds exactly the placeholders its source part held.
    Candidates are word boundaries ordered by distance from the length-proportional point,
    so sentence-level text lands near where the source fragment ended.
    """
    if len(parts) == 1:
        return [translated.strip()]
    if dropcap:
        # BabelDOC would draw the translated paragraph over the printed big letter (its lines beside
        # the letter start at the margin), so the big letter is blanked and the body carries the word.
        # BabelDOC treats an empty or ordinary-space translation as "no translation" and keeps the
        # letter; a zero-width space is accepted and draws nothing.
        return ["\u200b", translated.strip()]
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
