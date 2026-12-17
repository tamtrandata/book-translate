"""Words cut or glued at a line end, found by comparing a rendered PDF with its translations.

BabelDOC's line breaker lives in its compiled library and sometimes splits a Vietnamese syllable
across two lines with no hyphen ("kịp t" / "hấy"). It cannot be corrected from here, so the
translation is nudged instead and the page rendered again. BabelDOC does not honour a newline
(it drops it together with the space, printing two words as one), so the nudge only widens the
space before the cut word; every re-render is judged by comparing the printed text with the
translations, never by guessing what a cut word looks like.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .pdflock import one_at_a_time
from .placeholders import PLACEHOLDER, strip_placeholders

NUDGE = "\u00a0 \u00a0 "  # two wider gaps move the break far enough on Alice; one cured fewer. A zero-width space glues words instead
_PUNCT = ".,;:!?\"'“”‘’()[]—–-"
_CONTEXT = (6, 4, 3, 2)  # printed words on each side used to find the one place a cut came from
_SEP = r"(?:\s|" + PLACEHOLDER.pattern + r")+"


@dataclass
class BrokenWord:
    page: int
    before: str  # last words of the line a cut word starts on, ending with its first piece
    after: str  # first words of the next line, starting with the rest of the word

    @property
    def key(self) -> tuple[str, str]:
        """The cut word and the word before it: stable when the page reflows."""
        before = self.before.split()
        return (before[-2] if len(before) > 1 else "", before[-1] + self.after.split()[0])


@dataclass
class Gap:
    """A fault inside a printed line: two translated words printed as one, or a wide hole between words."""
    page: int
    text: str


def _lines(pdf: Path) -> list[tuple[int, list[str]]]:
    """Per page and text block, the printed lines in order."""
    out = []
    with pymupdf.open(pdf) as doc:
        for pno, page in enumerate(doc, 1):
            for block in page.get_text("dict")["blocks"]:
                lines = ["".join(s["text"] for s in ln["spans"]).strip() for ln in block.get("lines", [])]
                out.append((pno, [ln for ln in lines if ln]))
    return out


@one_at_a_time
def find_line_defects(pdf: Path, translations: dict[str, str]) -> tuple[list[BrokenWord], list[Gap]]:
    """Words cut across a line end and words glued together, judged against the translations.

    A line end is a cut when its last word joined to the first word of the next line is a word of
    the translations and the two words side by side are never. Two words are glued when a printed
    word is not a word of any translation but is two of them run together.
    """
    words: set[str] = set()
    pairs: set[tuple[str, str]] = set()
    for text in translations.values():
        tokens = strip_placeholders(text).split()
        words.update(tokens)
        pairs.update(zip(tokens, tokens[1:]))
    vocabulary = {w.strip(_PUNCT) for w in words}
    cut: list[BrokenWord] = []
    glued: list[Gap] = []
    for pno, lines in _lines(pdf):
        for a, b in zip(lines, lines[1:]):
            last, first = a.split()[-1], b.split()[0]
            if last.endswith(("-", "—", "–")):
                continue  # a break after a dash is ordinary
            if last + first in words and (last, first) not in pairs:
                cut.append(BrokenWord(pno, " ".join(a.split()[-_CONTEXT[0]:]), " ".join(b.split()[:_CONTEXT[0]])))
        for line in lines:
            for word in line.split():
                w = word.strip(_PUNCT)
                if w and w not in vocabulary and any(
                        w[:i] in vocabulary and w[i:] in vocabulary for i in range(1, len(w))):
                    glued.append(Gap(pno, word))
    return cut, glued


@one_at_a_time
def find_wide_gaps(pdf: Path) -> list[Gap]:
    """Runs of two or more spaces inside a printed line, with the words around them.

    A widened gap whose word moved to the next line sits at the end of a line and prints as nothing;
    one whose word did not move prints as a hole.
    """
    return [Gap(pno, line[max(0, m.start() - 20):m.end() + 20].strip())
            for pno, lines in _lines(pdf) for line in lines for m in re.finditer(r"[ \u00a0]{2,}", line)]


def _gap_pattern(before: list[str], after: list[str]) -> re.Pattern:
    """Matches the printed words around a cut, with a gap group before the cut word."""
    word = before[-1] + after[0]
    lead = _SEP.join(re.escape(w) for w in before[:-1])
    tail = _SEP.join(re.escape(w) for w in [word] + after[1:])
    return re.compile(f"{lead}(?:{PLACEHOLDER.pattern})*(?P<gap>[ \u00a0]+){tail}")


def nudge(translations: dict[str, str], cuts: list[BrokenWord]) -> tuple[dict[str, str], list[BrokenWord]]:
    """Copy of the translations with a wider gap before each cut word; and the cuts that got one.

    A gap is placed only where the printed words around the cut match exactly one place in all the
    translations (the widest context that still matches, down to two words each side); a phrase
    that occurs twice is left alone, and so is a full stop or closing mark that starts a line.
    """
    out = dict(translations)
    placed: list[BrokenWord] = []
    for cut in cuts:
        before, after = cut.before.split(), cut.after.split()
        if len(before) < 2 or not any(c.isalnum() for c in after[0]):
            continue
        for k in _CONTEXT:
            pattern = _gap_pattern(before[-k:], after[:k])
            hits = [(src, m) for src, dst in out.items() for m in pattern.finditer(dst)]
            if len(hits) == 1:
                src, m = hits[0]
                out[src] = out[src][:m.start("gap")] + NUDGE + out[src][m.end("gap"):]
                placed.append(cut)
                break
            if len(hits) > 1:
                break
    return out, placed
