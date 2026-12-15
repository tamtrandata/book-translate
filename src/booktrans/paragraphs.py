"""Joining paragraphs that the page layout cut in two, and splitting the translation back.

A paragraph that continues across a page break, a column break or around an
illustration reaches the translator as two fragments. Translating the fragments
alone gives broken sentences, so adjacent fragments are joined when the first does
not end a sentence and the second does not start one, translated together, then cut
back at a point that keeps every placeholder with the fragment that owned it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .placeholders import is_balanced, placeholder_counts, strip_placeholders

TERMINAL = tuple('.!?…:;"”’\'»)]。！？」』）')
MAX_UNIT_CHARS = 3000


@dataclass(frozen=True)
class Piece:
    """What the page says about one paragraph, beyond its text."""
    located: bool = True  # the paragraph was found in the PDF's own text; where it sits is known
    shown: str | None = None  # its text with drawn brackets and bars put back, e.g. p(A|B); None if none were
    formulas: tuple[str, ...] = ()  # each formula as printed, which the translation must repeat exactly
    standalone: str | None = None  # "formula" for a formula on a line of its own, "code" for a block of code
    strokes: tuple[tuple[int, float, float, float, float], ...] = ()  # (page from 0, box) of the strokes in `shown`
    inexact: bool = False  # a drawn bracket had to go after a placeholder: a formula may not print as it was
    interrupted: bool = False  # something printed that no paragraph holds lies between it and the next paragraph


@dataclass(frozen=True)
class Unit:
    parts: tuple[str, ...]  # the paragraphs as BabelDOC asks for them: the keys of the translations
    dropcap: bool = False  # parts == (capital letter, rest of the first word onward)
    shown: tuple[str, ...] | None = None  # what the translator reads for each part; the parts when None
    seams: tuple[str | None, ...] | None = None  # between parts: a cut marker, or None for a plain join
    formulas: tuple[tuple[str, ...], ...] | None = None  # the formulas of each part
    verbatim: bool = False  # a formula or code on a line of its own: never sent, answered with itself

    @property
    def shown_parts(self) -> tuple[str, ...]:
        return self.shown if self.shown is not None else self.parts

    @property
    def part_formulas(self) -> tuple[tuple[str, ...], ...]:
        return self.formulas if self.formulas is not None else tuple(() for _ in self.parts)

    @property
    def text(self) -> str:
        parts = self.shown_parts
        if self.dropcap:
            return "".join(parts)
        out = parts[0]
        for seam, part in zip(self.seams or (None,) * (len(parts) - 1), parts[1:]):
            out += (f" {seam} " if seam else " ") + part
        return out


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
    short label next to a placeholder such as a printed page tag, or a few lone letters."""
    plain = strip_placeholders(text)
    letters = sum(ch.isalpha() for ch in plain)
    if letters <= 1:
        return True
    if letters <= 3 and bool(placeholder_counts(text)):
        return True
    # Lone letters in a row ("p D H", "p H") are a formula whose brackets were drawn, not printed.
    return letters <= 6 and all(len(w) == 1 for w in re.findall(r"[^\W\d_]+", plain))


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


def _seam(n: int) -> str:
    return "{cut%d}" % n


def group(paragraphs: list[str], pieces: list[Piece | None] | None = None) -> list[Unit]:
    """Units to translate, in reading order.

    `pieces` says what the page tells about each paragraph. A formula or block of code on a line of its
    own is a unit that is not sent. A sentence it interrupts is one unit with a marker at the interruption,
    so its translation is cut exactly there; so is a sentence that goes on after a formula or code block
    that no paragraph holds. A paragraph the page could not place is never joined to the
    sentence before it.
    """
    pieces = pieces if pieces is not None else [None] * len(paragraphs)
    shown = [pc.shown if pc is not None and pc.shown else p for p, pc in zip(paragraphs, pieces)]
    units: list[dict] = []
    open_unit: int | None = None  # the unit whose sentence may still go on, after the pieces between
    between = False  # standalone pieces came since the open unit's last paragraph

    for i, text in enumerate(paragraphs):
        pc = pieces[i]
        located = pc is None or pc.located
        if pc is not None and pc.standalone and located:
            units.append({"idx": [i], "seams": [], "dropcap": False, "verbatim": pc.standalone == "formula"})
            between = open_unit is not None
            continue
        last = units[-1] if units else None
        if (last is not None and not last["verbatim"] and len(last["idx"]) == 1 and located
                and open_unit == len(units) - 1 and not between
                and is_dropcap_pair(paragraphs[last["idx"][0]], text)):
            last["idx"].append(i)
            last["dropcap"] = True
            open_unit = None
            continue
        if open_unit is not None and located:
            target = units[open_unit]
            prev = shown[target["idx"][-1]]
            if (not target["dropcap"] and _can_join(prev, shown[i], sum(len(shown[k]) for k in target["idx"]))):
                prev_idx = target["idx"][-1]
                target["idx"].append(i)
                cut = between or (pieces[prev_idx] is not None and pieces[prev_idx].interrupted and i == prev_idx + 1)
                target["seams"].append(_seam(sum(1 for s in target["seams"] if s) + 1) if cut else None)
                between = False
                continue
        units.append({"idx": [i], "seams": [], "dropcap": False, "verbatim": False})
        open_unit, between = (len(units) - 1, False) if located else (None, False)

    out = []
    for u in units:
        idx = u["idx"]
        parts = tuple(paragraphs[k] for k in idx)
        seen = tuple(shown[k] for k in idx)
        formulas = tuple(pieces[k].formulas if pieces[k] is not None else () for k in idx)
        out.append(Unit(parts, u["dropcap"], seen if seen != parts else None,
                        tuple(u["seams"]) if any(u["seams"]) else None,
                        formulas if any(formulas) else None, u["verbatim"]))
    return out


def _marker(seam: str) -> re.Pattern:
    """The marker as a translator may have spaced it: {cut1}, { cut 1 }."""
    return re.compile(r"\{\s*cut\s*" + re.escape(seam[4:-1]) + r"\s*\}")


def split_translation(translated: str, parts: tuple[str, ...], dropcap: bool = False,
                      seams: tuple[str | None, ...] | None = None) -> list[str] | None:
    """Cut `translated` into len(parts) pieces, or None when no safe cut exists.

    A cut at a marker is made exactly there. Any other cut is safe when each piece holds exactly the
    placeholders its source part held, among word boundaries ordered by distance from the
    length-proportional point, so sentence-level text lands near where the source fragment ended.
    """
    if len(parts) == 1:
        return [translated.strip()]
    if dropcap:
        # BabelDOC would draw the translated paragraph over the printed big letter (its lines beside
        # the letter start at the margin), so the big letter is blanked and the body carries the word.
        # BabelDOC treats an empty or ordinary-space translation as "no translation" and keeps the
        # letter; a zero-width space is accepted and draws nothing.
        return ["\u200b", translated.strip()]
    seams = seams or (None,) * (len(parts) - 1)
    pieces: list[str] = []
    rest = translated.strip()
    for i, part in enumerate(parts[:-1]):
        want = placeholder_counts(part)
        if seams[i]:
            found = list(_marker(seams[i]).finditer(rest))
            if len(found) != 1:
                return None  # the translator dropped or repeated the marker
            piece, rest = rest[:found[0].start()].strip(), rest[found[0].end():].strip()
            if placeholder_counts(piece) != want:
                return None
            pieces.append(piece)
            continue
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
