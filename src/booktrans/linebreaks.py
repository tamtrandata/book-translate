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

NUDGE = "\u00a0 "  # a wider gap before the cut word moves where BabelDOC breaks; a zero-width space glues words instead
_PUNCT = ".,;:!?\"'“”‘’()[]—–-"


@dataclass
class BrokenWord:
    page: int
    before: str  # last words of the line a cut word starts on, ending with its first piece
    after: str  # first words of the next line, starting with the rest of the word


@dataclass
class Gap:
    """Two translated words printed as one."""
    page: int
    text: str


def _flat(texts) -> str:
    return "\n".join(re.sub(r"\s+", " ", t) for t in texts)


def _has(text: str, phrase: str) -> bool:
    return re.search(r"(?<!\S)" + re.escape(phrase), text) is not None


def _lines(pdf: Path) -> list[tuple[int, list[str]]]:
    """Per page and text block, the printed lines in order."""
    out = []
    with pymupdf.open(pdf) as doc:
        for pno, page in enumerate(doc, 1):
            for block in page.get_text("dict")["blocks"]:
                lines = ["".join(s["text"] for s in ln["spans"]).strip() for ln in block.get("lines", [])]
                out.append((pno, [ln for ln in lines if ln]))
    return out


def find_line_defects(pdf: Path, translations: dict[str, str]) -> tuple[list[BrokenWord], list[Gap]]:
    """Words cut across a line end and words glued together, judged against the translations.

    A word is cut when the end of one line joined to the start of the next, with no space, is in a
    translation and the same two with a space are not. Two words are glued when a printed word is
    not a word of any translation but is two of them run together.
    """
    text = _flat(translations.values())
    vocabulary = {w.strip(_PUNCT) for w in text.split()}
    cut: list[BrokenWord] = []
    glued: list[Gap] = []
    for pno, lines in _lines(pdf):
        for a, b in zip(lines, lines[1:]):
            left, right = a.split()[-3:], b.split()[0]
            if left[-1].endswith(("-", "—", "–")):
                continue  # a break after a dash is ordinary
            joined, spaced = "".join(left[-1:]) + right, " ".join(left[-1:]) + " " + right
            if _has(text, joined) and not _has(text, spaced):
                cut.append(BrokenWord(pno, " ".join(left), " ".join(b.split()[:3])))
        for line in lines:
            for word in line.split():
                w = word.strip(_PUNCT)
                if w and w not in vocabulary and any(
                        w[:i] in vocabulary and w[i:] in vocabulary for i in range(1, len(w))):
                    glued.append(Gap(pno, word))
    return cut, glued


def nudge(translations: dict[str, str], broken: list[BrokenWord], strength: int = 1) -> tuple[dict[str, str], int]:
    """Copy of the translations with a wider gap before each cut word; and how many were placed.

    The cut word is located by the words around it, so a phrase that occurs in several paragraphs
    is changed only in the one the page showed.
    """
    out = dict(translations)
    placed = 0
    for b in broken:
        before, after = b.before.split(), b.after.split()
        word = before[-1] + after[0]
        words = before[:-1] + [word] + after[1:]
        if len(before) < 2:
            continue
        pattern = re.compile(r"\s+".join(re.escape(w) for w in words))
        lead = " ".join(before[:-1])
        for src, dst in out.items():
            if pattern.search(dst):
                tail = " ".join([word] + after[1:])
                out[src] = pattern.sub(lambda _: f"{lead}{NUDGE * strength}{tail}", dst, count=1)
                placed += 1
                break
    return out, placed
