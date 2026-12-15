"""Words cut in half at a line end, found in a rendered PDF, and a nudge that moves the cut.

BabelDOC's line breaker lives in its compiled library and sometimes splits a Vietnamese syllable
across two lines with no hyphen ("kịp t" / "hấy"). It cannot be corrected from here, so the
translation is nudged instead: a forced line break goes just before the cut word and the page is
rendered again.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf

# A Vietnamese syllable always holds a vowel, so a lowercase run of consonants that ends a line
# can only be the front of a word. A fragment that ends in a vowel ("ngườ" / "i") is not detected.
_VOWELS = set("aeiouyàáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹ")
_OPENING_QUOTES = {'"', "“", "‘"}


@dataclass
class BrokenWord:
    page: int
    before: str  # words of the line the cut word starts on, ending with its first piece
    after: str  # start of the next line, which holds the rest


def _is_front_of_word(token: str) -> bool:
    return token.isalpha() and token.islower() and not any(c in _VOWELS for c in token)


def find_broken_words(pdf: Path) -> list[BrokenWord]:
    """Lines that end with the front of a word, or with an opening quote mark left alone."""
    found: list[BrokenWord] = []
    with pymupdf.open(pdf) as doc:
        for pno, page in enumerate(doc, 1):
            for block in page.get_text("dict")["blocks"]:
                lines = ["".join(s["text"] for s in ln["spans"]).strip() for ln in block.get("lines", [])]
                lines = [ln for ln in lines if ln]
                for a, b in zip(lines, lines[1:]):
                    last = a.split()[-1]
                    if _is_front_of_word(last) or last in _OPENING_QUOTES:
                        found.append(BrokenWord(pno, a[-40:], b[:40]))
    return found


def nudge(translations: dict[str, str], broken: list[BrokenWord]) -> tuple[dict[str, str], int]:
    """Copy of the translations with a line break placed before each cut word; and how many were placed.

    The cut word is located by the three words before it plus its joined pieces, so a word that occurs
    in many paragraphs is changed only where the page showed the cut.
    """
    out = dict(translations)
    placed = 0
    for b in broken:
        tokens = b.before.split()
        front = tokens[-1]
        rest = re.match(r"[^\W\d_]*", b.after).group(0)
        before = " ".join(tokens[-4:-1])
        if not before or not (rest or front in _OPENING_QUOTES):
            continue
        word = front + rest
        pattern = re.compile(r"\s+".join(re.escape(w) for w in f"{before} {word}".split()))
        for src, dst in out.items():
            if pattern.search(dst):
                out[src] = pattern.sub(f"{before}\n{word}", dst, count=1)
                placed += 1
                break
    return out, placed
