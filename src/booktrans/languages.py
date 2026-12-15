"""Language pairs and per-language style guidance."""

from __future__ import annotations

from dataclasses import dataclass

NAMES = {
    "en": "English",
    "vi": "Vietnamese",
    "zh": "Chinese",
    "ja": "Japanese",
    "fr": "French",
    "de": "German",
    "es": "Spanish",
    "ko": "Korean",
}

# Characters of target text per character of source text, used only as the centre
# of the length-ratio check. en->vi 0.93 was measured on 15 paragraphs of Alice (1916).
EXPECTED_LENGTH_RATIO = {
    ("en", "vi"): 0.93,
    ("zh", "vi"): 3.0,
    ("ja", "vi"): 2.2,
    ("vi", "en"): 1.05,
}

DEFAULT_PAIR = ("en", "vi")
# The pairs the web app offers: the ones the captain chose for the first version.
SUPPORTED_PAIRS = ("en-vi", "zh-vi", "ja-vi")


@dataclass(frozen=True)
class Pair:
    src: str
    dst: str

    @property
    def src_name(self) -> str:
        return NAMES[self.src]

    @property
    def dst_name(self) -> str:
        return NAMES[self.dst]

    @property
    def expected_ratio(self) -> float:
        return EXPECTED_LENGTH_RATIO.get((self.src, self.dst), 1.0)

    def __str__(self) -> str:
        return f"{self.src}-{self.dst}"


def parse_pair(text: str) -> Pair:
    try:
        src, dst = text.lower().split("-")
    except ValueError:
        raise ValueError(f"language pair must look like en-vi, got {text!r}") from None
    for code in (src, dst):
        if code not in NAMES:
            raise ValueError(f"unknown language {code!r}; known: {', '.join(NAMES)}")
    if src == dst:
        raise ValueError("source and target language are the same")
    return Pair(src, dst)


GENRES = {
    "children": "a children's story: simple warm wording, keep the playful tone, short sentences",
    "novel": "a novel: literary voice, keep the narrator's tone and each character's manner of speaking",
    "self-help": "a self-help book: clear, direct, motivating prose",
    "textbook": "a textbook: precise terminology, neutral register",
}

DST_STYLE = {
    "vi": (
        "Write natural Vietnamese, not word-for-word. Keep each character's form of address "
        "(anh/em, cậu/tớ, ...) consistent with the glossary. Use Vietnamese quotation and "
        "punctuation conventions."
    ),
    "en": "Write natural, idiomatic English.",
}
