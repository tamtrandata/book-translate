"""Placeholders BabelDOC puts in paragraph text for formulas and styled runs.

Two shapes exist in BabelDOC 0.8.x: `{v1}` for non-text objects and
`<style id='2'>...</style>` around runs that carry their own font style. They must
survive translation exactly, or the page rebuild loses the object they stand for.
`{cut1}` is booktrans's own: it marks where a formula or block of code on a line of its own
interrupts a sentence, and the translation is cut there.
"""

from __future__ import annotations

import re
from collections import Counter

PLACEHOLDER = re.compile(r"\{\s*(?:v|cut)\s*\d+\s*\}|<\s*style\s+id\s*=\s*'\s*\d+\s*'\s*>|<\s*/\s*style\s*>")
OPEN_STYLE = re.compile(r"<\s*style\s+id\s*=\s*'\s*\d+\s*'\s*>")
CLOSE_STYLE = re.compile(r"<\s*/\s*style\s*>")


def _norm(token: str) -> str:
    return re.sub(r"\s+", "", token)


def placeholder_counts(text: str) -> Counter:
    return Counter(_norm(m.group(0)) for m in PLACEHOLDER.finditer(text))


def is_balanced(text: str) -> bool:
    return len(OPEN_STYLE.findall(text)) == len(CLOSE_STYLE.findall(text))


def strip_placeholders(text: str) -> str:
    return PLACEHOLDER.sub(" ", text)
