"""Builds the exact request for one paragraph unit; quoting and translating share this code."""

from __future__ import annotations

import re

from .glossary import Glossary
from .languages import DST_STYLE, GENRES, Pair

CONTEXT_PARAGRAPHS = 3
MAX_CONTEXT_CHARS = 1500


def system_prompt(pair: Pair, genre: str | None) -> str:
    kind = GENRES.get(genre or "", "a book")
    return (
        f"You are a professional book translator. Translate {pair.src_name} to {pair.dst_name}. "
        f"The text is from {kind}.\n"
        f"{DST_STYLE.get(pair.dst, '')}\n"
        "Rules:\n"
        "- Answer with the translation of the text inside <translate> only: no notes, no quotes around it, no tags.\n"
        "- Keep every placeholder such as {v1}, <style id='2'> and </style> exactly as written, "
        "the same number of times, placed where the matching words are in your translation.\n"
        "- Never change numbers. Never leave a sentence untranslated. Never shorten or skip anything.\n"
        "- Use the glossary spellings exactly. <context> is only for understanding: do not translate it."
    )


def user_prompt(text: str, context: list[str], glossary: Glossary | None,
                formulas: tuple[str, ...] = (), marked: bool = False) -> str:
    parts: list[str] = []
    if formulas:
        # Only asked of paragraphs that have formulas, so every other request, and its cache entry, is unchanged.
        parts.append("<formulas>\nCopy these formulas into your translation exactly as printed, character by "
                     "character, including the words and spaces inside the brackets: "
                     + ", ".join(formulas) + "\n</formulas>")
    if marked:
        parts.append("<markers>\nA marker such as {cut1} stands where a displayed formula or block of code "
                     "interrupts the sentence. Keep each marker exactly once, at the matching point of your translation.\n</markers>")
    entries = glossary.relevant(text + "\n" + "\n".join(context)) if glossary else []
    if entries:
        lines = "\n".join(f"{e.source} => {e.target}" + (f"  ({e.note})" if e.note else "") for e in entries[:60])
        parts.append(f"<glossary>\n{lines}\n</glossary>")
    if context:
        body = "\n".join(context)[-MAX_CONTEXT_CHARS:]
        parts.append(f"<context>\n{body}\n</context>")
    parts.append(f"<translate>\n{text}\n</translate>")
    return "\n\n".join(parts)


def clean_answer(raw: str) -> str:
    t = raw.strip()
    if t.startswith("<translate>"):
        t = t[len("<translate>"):]
    if t.endswith("</translate>"):
        t = t[: -len("</translate>")]
    return t.strip()


def figure_system_prompt(pair: Pair, genre: str | None) -> str:
    kind = GENRES.get(genre or "", "a book")
    return (
        f"You are a professional book translator. Translate {pair.src_name} to {pair.dst_name}. "
        f"The text inside <labels> is every label of one figure from {kind}: axis titles, legends, ticks, "
        "boxes of a diagram or words of a screenshot, read by OCR. Read them together to understand each one.\n"
        f"{DST_STYLE.get(pair.dst, '')}\n"
        "Rules:\n"
        "- Answer with the same numbered list and nothing else: one line per label, `<number>. <translation>`.\n"
        "- Keep every number of the list; never merge, split, add or drop a label.\n"
        "- A translation is printed in the room of its label, so keep it about as short.\n"
        "- Keep proper names, numbers, units, code and variable names exactly as written.\n"
        "- Use the glossary spellings exactly."
    )


def figure_user_prompt(labels: list[str], glossary: Glossary | None) -> str:
    parts: list[str] = []
    entries = glossary.relevant("\n".join(labels)) if glossary else []
    if entries:
        lines = "\n".join(f"{e.source} => {e.target}" + (f"  ({e.note})" if e.note else "") for e in entries[:60])
        parts.append(f"<glossary>\n{lines}\n</glossary>")
    numbered = "\n".join(f"{n}. {text}" for n, text in enumerate(labels, 1))
    parts.append(f"<labels>\n{numbered}\n</labels>")
    return "\n\n".join(parts)


def parse_labels(answer: str, count: int) -> list[str] | None:
    """The `count` translations of a numbered answer, or None when any number is missing, repeated or empty."""
    found: dict[int, str] = {}
    for line in answer.splitlines():
        m = re.fullmatch(r"\s*(\d+)\s*[.)]\s*(.*?)\s*", line)
        if not m:
            if line.strip() and not re.fullmatch(r"\s*</?labels>\s*|\s*```\w*\s*", line):
                return None
            continue
        number = int(m.group(1))
        if number in found or not m.group(2):
            return None
        found[number] = m.group(2)
    if sorted(found) != list(range(1, count + 1)):
        return None
    return [found[n] for n in range(1, count + 1)]
