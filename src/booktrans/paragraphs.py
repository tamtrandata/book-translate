"""Joining paragraphs that the page layout cut in two, and splitting the translation back.

A paragraph that continues across a page break, a column break or around an
illustration reaches the translator as two fragments. Translating the fragments
alone gives broken sentences, so adjacent fragments are joined when the first does
not end a sentence and the second does not start one, translated together, then cut
back at a point that keeps every placeholder with the fragment that owned it.
"""

from __future__ import annotations

import json
import re
import unicodedata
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
    page: int | None = None
    box: tuple[float, float, float, float] | None = None
    order: int | None = None
    occurrence: int | None = None
    glyph_text: str | None = None
    page_height: float | None = None
    start_anchor: tuple[int, int, int] | None = None
    end_anchor: tuple[int, int, int] | None = None

    @classmethod
    def from_stored(cls, p: dict) -> "Piece":
        """The piece as `paragraphs.json` keeps it (`dataclasses.asdict`, with tuples read back as lists)."""
        return cls(p["located"], p["shown"], tuple(p["formulas"]), p["standalone"],
                   tuple(tuple(s) for s in p["strokes"]), p["inexact"], p["interrupted"],
                   p.get("page"), tuple(p["box"]) if p.get("box") is not None else None,
                   p.get("order"), p.get("occurrence"), p.get("glyph_text"), p.get("page_height"),
                   tuple(p["start_anchor"]) if p.get("start_anchor") else None,
                   tuple(p["end_anchor"]) if p.get("end_anchor") else None)


def compact(text: str) -> str:
    """The text as the page spells it, without the spaces the readers add or drop."""
    return "".join(c for c in unicodedata.normalize("NFKC", text) if not c.isspace())


OCCURRENCE_MARK = "@booktrans-occurrence:"


def occurrence_key(page: int, index: int, source: str) -> str:
    return OCCURRENCE_MARK + json.dumps([page, index, source], ensure_ascii=False, separators=(",", ":"))


def piece_key(source: str, piece: Piece | None) -> str:
    if piece is None or piece.page is None or piece.occurrence is None:
        return source
    return occurrence_key(piece.page, piece.occurrence, source)


def key_source(key: str) -> str:
    """The source text a translation key stands for: the text itself, or the one inside an occurrence key."""
    return json.loads(key[len(OCCURRENCE_MARK):])[2] if key.startswith(OCCURRENCE_MARK) else key


@dataclass(frozen=True)
class Unit:
    parts: tuple[str, ...]  # the paragraphs as BabelDOC asks for them: the keys of the translations
    dropcap: bool = False  # parts == (what is printed apart from the paragraph's start, the paragraph): the first is blanked
    shown: tuple[str, ...] | None = None  # what the translator reads for each part; the parts when None
    seams: tuple[str | None, ...] | None = None  # between parts: a cut marker, or None for a plain join
    formulas: tuple[tuple[str, ...], ...] | None = None  # the formulas of each part
    verbatim: bool = False  # a formula or code on a line of its own: never sent, answered with itself
    joins: tuple[str, ...] | None = None
    keys: tuple[str, ...] | None = None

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
        seams = self.seams or (None,) * (len(parts) - 1)
        joins = self.joins or (" ",) * (len(parts) - 1)
        for seam, join, part in zip(seams, joins, parts[1:]):
            out += (f" {seam} " if seam else join) + part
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
    # Lone letters in a row ("p D H", "p H") are a formula whose brackets were drawn, not printed. The reader
    # also spaces Chinese characters apart ("在 「 快 樂 」"), where each one is a word, not a lone letter.
    return letters <= 6 and not _cjk(plain) and all(len(w) == 1 for w in re.findall(r"[^\W\d_]+", plain))


def _ends_sentence(text: str, quote_ends: bool = True) -> bool:
    """`quote_ends` False: a closing 」 or 』 ends the sentence only after a stop, as in 。」, not after a quoted word."""
    t = text.rstrip()
    if not quote_ends:
        t = t.rstrip("」』")
    return not t or t.endswith(TERMINAL)


def _starts_continuation(text: str) -> bool:
    t = text.lstrip()
    return bool(t) and t[0].isalpha() and t[0].islower()


def _cjk(text: str) -> bool:
    return any("぀" <= ch <= "鿿" for ch in text[:20])


def _can_join(prev: str, nxt: str, current_len: int, quote_ends: bool = True) -> bool:
    if current_len + len(nxt) > MAX_UNIT_CHARS:
        return False
    if not (is_balanced(prev) and is_balanced(nxt)):
        return False
    if _ends_sentence(prev, quote_ends):
        return False
    if _cjk(nxt):
        return True
    return _starts_continuation(nxt)


def _seam(n: int) -> str:
    return "{cut%d}" % n


def _continues_line(line: list[Piece], b: Piece) -> bool:
    """`b` sits where the printed line that `line` makes goes on. Used when either box has no glyphs of its own, so
    where the glyphs lie says nothing.

    Measured on the sample book: a box the layout model cut out of a line is 0 to 6.5 pt from the next one (a
    full-width 」 or ， leaves half its width empty) or overlaps it by 1.1 pt. The boxes of 智 and 慧 are 9.5 and
    6.9 pt high in a 12 pt line, one lying lower than its glyph and one higher, so they do not overlap each other
    (2 pt apart) but each overlaps the band of the boxes around them; hence the band of the whole of `line`, not
    the last box alone. The limits are a little wider than those measures."""
    a = line[-1]
    if not (a.box and b.box and a.page and a.page == b.page):
        return False
    top = min(p.box[1] for p in line if p.box and p.page == b.page)
    bottom = max(p.box[3] for p in line if p.box and p.page == b.page)
    return (-3 <= b.box[0] - a.box[2] <= 8
            and min(bottom, b.box[3]) - max(top, b.box[1]) >= 0.45 * (b.box[3] - b.box[1]))


def _geometry_join(a: Piece, b: Piece, before: str, after: str, line: list[Piece] | None = None) -> bool:
    if not (a.box and b.box and a.page and b.page):
        return False
    unanchored = a.glyph_text is None or b.glyph_text is None
    if unanchored and not (line and _continues_line(line, b)):
        return False
    if not _can_join(before, after, len(before), quote_ends=not unanchored):
        return False
    if re.match(r"\s*(?:\d+[.、]|[一二三四五六七八九十]+[.、])", after):
        return False
    if unanchored:
        return True
    ax, ay, aX, aY = a.box
    bx, by, bX, bY = b.box
    if a.page == b.page:
        overlap = min(aY, bY) - max(ay, by)
        adjacent = (a.end_anchor is not None and b.start_anchor is not None
                    and a.end_anchor[:2] == b.start_anchor[:2]
                    and a.end_anchor[2] + 1 == b.start_anchor[2])
        return adjacent and 0 <= bx - aX <= 5 and overlap >= 0.45 * min(aY - ay, bY - by)
    return bool(b.page == a.page + 1 and a.page_height and b.page_height
                and aY >= 0.85 * a.page_height and by <= 0.15 * b.page_height
                and abs(ax - bx) <= 15 and abs(aX - bX) <= 15)


def _starts_inside(fragment: Piece, body: Piece) -> bool:
    """The layout model cut `fragment` from the start of the first line of `body`, whose box still spans the line.

    Measured on the sample book: a fragment is 25 pt wide and 11 to 15 pt high; its left edge is 1 to 5 pt right
    of the body's, its top 0 to 3 pt below it. The margins leave room for the next book's rounding."""
    if not (fragment.box and body.box and fragment.page == body.page):
        return False
    fx, fy, fX, fY = fragment.box
    bx, by, bX, bY = body.box
    return (bx - 3 <= fx <= bx + 8 and by - 3 <= fy <= by + 5 and fX <= bX and fY <= bY + 3
            and fX - fx <= 0.3 * (bX - bx))


_SECTION_NUMBER = re.compile(r"\s*[一二三四五六七八九十]{1,3}、\s*")


def _numbers(number: Piece, title: Piece) -> bool:
    """The layout model cut a heading's number (一、) from its title (必讀理由) into a box of its own, on the same line.

    Measured on the sample book: the number's box ends 6.2 pt before the title's, and is the shorter of the two
    (6.5 pt against 12.3), so it overlaps the title's line by all of its height. The margins leave room for the
    next book's rounding."""
    if not (number.box and title.box and number.page == title.page):
        return False
    nx, ny, nX, nY = number.box
    tx, ty, tX, tY = title.box
    return 0 <= tx - nX <= 12 and min(nY, tY) - max(ny, ty) >= 0.45 * min(nY - ny, tY - ty)


def _head_fragments(paragraphs: list[str], pieces: list[Piece], skip: set[int]) -> dict[int, int]:
    """body index -> index of the few characters the layout model cut from the start of its first line.

    BabelDOC prints each as a paragraph of its own, so the fragment stays in Chinese over the translated line,
    or is translated alone ("Lâm Hải" over the Vietnamese). Geometry finds the pair: the fragments are not
    next to their bodies in the list, and the page's glyphs do not say which paragraph holds them.
    A heading's number cut from its title beside it is such a fragment too, though no box covers both: the box
    of the title does not span the number, so `_starts_inside` cannot see it."""
    by_page: dict[int | None, list[int]] = {}
    for i, pc in enumerate(pieces):
        if i not in skip and not pc.standalone and pc.occurrence is not None:
            by_page.setdefault(pc.page, []).append(i)
    heads: dict[int, int] = {}
    taken: set[int] = set()
    for f, fragment in enumerate(pieces):
        if (f in skip or f in heads or fragment.standalone or fragment.occurrence is None
                or not _cjk(paragraphs[f]) or len("".join(paragraphs[f].split())) > 8):
            continue
        numbered = _SECTION_NUMBER.fullmatch(paragraphs[f]) is not None
        found = [b for b in by_page.get(fragment.page, ()) if b != f and b not in heads and b not in taken
                 and (_starts_inside(fragment, pieces[b]) or (numbered and _numbers(fragment, pieces[b])))]
        if found:
            body = min(found, key=lambda b: (pieces[b].box[2] - pieces[b].box[0]) * (pieces[b].box[3] - pieces[b].box[1]))
            heads[body] = f
            taken.add(f)
    return heads


def _group_located(paragraphs: list[str], pieces: list[Piece]) -> list[Unit]:
    pages: dict[str, set[int]] = {}
    for text, pc in zip(paragraphs, pieces):
        pages.setdefault("".join(text.split()), set()).add(pc.page)

    def footer(i: int) -> bool:
        pc, text = pieces[i], paragraphs[i]
        return bool(pc.box and pc.page_height and pc.box[1] >= 0.91 * pc.page_height
                    and (len(pages["".join(text.split())]) > 1 or re.fullmatch(r"\s*-?\s*\d+\s*-?\s*", text)))

    head_of = _head_fragments(paragraphs, pieces, {i for i in range(len(pieces)) if footer(i)})
    fragments = set(head_of.values())
    groups: list[list[int]] = []
    active: int | None = None
    for i, pc in enumerate(pieces):
        if i in fragments:
            continue  # grouped with the body it starts, where that comes
        if footer(i):
            groups.append([i])
            continue
        if i in head_of:
            groups.append([head_of[i], i])  # `active` stays: the sentence before may still go on after it
            continue
        prev = groups[active][-1] if active is not None else None
        if (prev is not None and not pc.standalone and not pieces[prev].standalone
                and _geometry_join(pieces[prev], pc, pieces[prev].glyph_text or paragraphs[prev],
                                   pc.glyph_text or paragraphs[i], [pieces[k] for k in groups[active]])
                and sum(len(paragraphs[k]) for k in groups[active]) + len(paragraphs[i]) <= MAX_UNIT_CHARS):
            groups[active].append(i)
        else:
            groups.append([i])
            active = len(groups) - 1

    result = []
    for indexes in groups:
        parts = tuple(paragraphs[i] for i in indexes)
        shown = tuple(pieces[i].shown or pieces[i].glyph_text or paragraphs[i] for i in indexes)
        formulas = tuple(pieces[i].formulas for i in indexes)
        joins = tuple("" if left and right and _cjk(left[-1]) and _cjk(right[0]) else " "
                      for left, right in zip(shown, shown[1:]))
        result.append(Unit(parts, dropcap=len(indexes) == 2 and indexes[1] in head_of,
                           shown=shown if shown != parts else None,
                           formulas=formulas if any(formulas) else None,
                           verbatim=len(indexes) == 1 and pieces[indexes[0]].standalone == "formula",
                           joins=joins if joins and any(join != " " for join in joins) else None,
                           keys=tuple(piece_key(paragraphs[i], pieces[i]) for i in indexes)))
    return result


def group(paragraphs: list[str], pieces: list[Piece | None] | None = None) -> list[Unit]:
    """Units to translate, in reading order.

    `pieces` says what the page tells about each paragraph. A formula or block of code on a line of its
    own is a unit that is not sent. A sentence it interrupts is one unit with a marker at the interruption,
    so its translation is cut exactly there; so is a sentence that goes on after a formula or code block
    that no paragraph holds. A paragraph the page could not place is never joined to the
    sentence before it.
    """
    pieces = pieces if pieces is not None else [None] * len(paragraphs)
    if (pieces and len(pieces) == len(paragraphs) and all(pc is not None and pc.page is not None for pc in pieces)
            and any(_cjk(text) for text in paragraphs)):
        return _group_located(paragraphs, pieces)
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
        # the letter start at the margin), or over the fragment cut from its first line, so that part
        # is blanked and the body carries its words.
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
