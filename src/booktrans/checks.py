"""Per-paragraph checks on a translation, after the ideas in rosettex's checks.py.

Five families: placeholders, numbers and formulas as printed must survive, approved glossary terms must be
used, no sentence may be left in the source language, and the length must be plausible
for the language pair. An `error` makes the pipeline retry once, then flag the paragraph
for the owner; a `warn` is only listed in the report.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from collections import Counter

from .glossary import Glossary
from .languages import LANGUAGES, QUICK_PAIRS, Pair
from .placeholders import placeholder_counts, strip_placeholders

EN_STOPWORDS = frozenset(
    "the and of to a in that it was is she he her his they with for as on at but not you i be had have "
    "this by from or an are were which said all would there their what so up out if about who".split()
)
VI_DIACRITICS = re.compile("[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ]", re.I)
CJK = re.compile("[぀-ヿ㐀-鿿]")
HAN = re.compile("[㐀-鿿]")
KANA = re.compile("[぀-ヿ]")
HANGUL = re.compile("[가-힯ᄀ-ᇿ㄰-㆏]")
# Latin letters including Vietnamese diacritics; used only for new cross-script pairs.
LATIN_WORDS = re.compile("[A-Za-zÀ-ɏḀ-ỿ]+")
NUMBER = re.compile(r"\d[\d.,]*\d|\d")
SENTENCE = re.compile(r"(?<=[.!?。！？])\s+")
MIN_RATIO_CHARS = 25  # shorter paragraphs (headings, one-liners) vary too much to judge by length
RATIO_BAND = (0.5, 2.0)


@dataclass(frozen=True)
class Issue:
    kind: str  # placeholders | numbers | terms | formulas | untranslated | length | empty | provider | blanked
    severity: str  # error | warn
    detail: str


def _digits(text: str) -> Counter:
    return Counter(re.sub(r"[.,]", "", m.group(0)) for m in NUMBER.finditer(strip_placeholders(text)))


def _sentence_untranslated(sentence: str, pair: Pair) -> bool:
    cjk = len(CJK.findall(sentence))
    if str(pair) in QUICK_PAIRS:
        # The three original pairs keep their tuned rules; changing them would change their behavior.
        if pair.src in ("zh", "ja") and pair.dst not in ("zh", "ja"):
            return cjk >= 4  # CJK has no spaces, so word counts do not apply
        words = re.findall(r"[^\W\d_]+", sentence)
        if len(words) < 5:
            return False
        if pair.src == "en" and pair.dst != "en":
            hits = sum(1 for w in words if w.lower() in EN_STOPWORDS)
            return hits >= 3 and hits / len(words) >= 0.25 and not (pair.dst == "vi" and VI_DIACRITICS.search(sentence))
        return False
    src = LANGUAGES.get(pair.src)
    dst = LANGUAGES.get(pair.dst)
    if src is None or dst is None:
        return False
    words = re.findall(r"[^\W\d_]+", sentence)
    # The original English rules still apply to every other Latin-direction pair they used to cover.
    if len(words) >= 5:
        if pair.src == "en" and pair.dst != "en":
            hits = sum(1 for w in words if w.lower() in EN_STOPWORDS)
            if hits >= 3 and hits / len(words) >= 0.25 and not (pair.dst == "vi" and VI_DIACRITICS.search(sentence)):
                return True
        if pair.dst == "en" and (VI_DIACRITICS.search(sentence) or cjk >= 4):
            return True
    src_group, dst_group = src.group, dst.group
    # New pairs have no tuned per-language rule: only a different script can prove a sentence was left over.
    if src_group in ("vi", "latin"):
        if dst_group in ("vi", "latin"):
            return False
        return len(LATIN_WORDS.findall(sentence)) >= 4
    if src_group == "han":
        # Japanese and Chinese share Han characters, so Han text in Japanese is not proof of a leftover.
        return dst_group not in ("han", "ja") and len(HAN.findall(sentence)) >= 4
    if src_group == "ja":
        kana = len(KANA.findall(sentence))
        han = len(HAN.findall(sentence))
        return (kana >= 4) if dst_group == "han" else (kana + han >= 4)
    if src_group == "ko":
        return len(HANGUL.findall(sentence)) >= 4
    return False


def _missing_formulas(formulas: tuple[str, ...], translated: str) -> list[str]:
    """Formulas not repeated character for character; blanks do not count, since a model may space them."""
    flat = "".join(translated.split())
    return [f for f in formulas if "".join(f.split()) not in flat]


def check(source: str, translated: str, pair: Pair, glossary: Glossary | None = None,
          formulas: tuple[str, ...] = ()) -> list[Issue]:
    issues: list[Issue] = []
    if not translated.strip():
        return [Issue("empty", "error", "translation is empty")]
    if placeholder_counts(source) != placeholder_counts(translated):
        issues.append(Issue("placeholders", "error", "formula or style placeholders changed"))
    lost = _missing_formulas(formulas, translated)
    if lost:
        issues.append(Issue("formulas", "error", "formulas not kept exactly as printed: " + ", ".join(lost)))
    missing = _digits(source) - _digits(translated)
    if missing:
        issues.append(Issue("numbers", "error", "numbers lost: " + ", ".join(sorted(missing))))
    if glossary:
        low = translated.lower()
        for e in glossary.relevant(source):
            if e.kind != "address" and e.source.lower() in source.lower() and e.target.lower() not in low:
                issues.append(Issue("terms", "error", f"{e.source!r} should be {e.target!r}"))
    left = [s for s in SENTENCE.split(strip_placeholders(translated)) if _sentence_untranslated(s, pair)]
    if left:
        issues.append(Issue("untranslated", "error", f"{len(left)} sentence(s) still in the source language: {left[0][:60]!r}"))
    src_len = len(strip_placeholders(source).strip())
    if src_len >= MIN_RATIO_CHARS and pair.has_expected_ratio:
        ratio = len(strip_placeholders(translated).strip()) / src_len
        lo, hi = (pair.expected_ratio * f for f in RATIO_BAND)
        if not lo <= ratio <= hi:
            issues.append(Issue("length", "warn", f"length ratio {ratio:.2f}, expected {lo:.2f}-{hi:.2f}"))
    return issues


def has_error(issues: list[Issue]) -> bool:
    return any(i.severity == "error" for i in issues)
