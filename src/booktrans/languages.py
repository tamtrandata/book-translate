"""Language catalog, pair checks and per-language style guidance.

The catalog holds only the five groups the project supports: Vietnamese, Latin-script languages,
Han (Chinese), Japanese and Korean. Every other language is absent and is refused before a book is
created, quoted or sent to a model.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Language:
    code: str
    vi: str  # short Vietnamese name shown in labels
    en: str
    group: str  # vi | latin | han | ja | ko

    @property
    def tier(self) -> str:
        if self.group == "vi":
            return "vi"
        if self.group == "latin":
            return "latin"
        return "cjk"


# Ordered so the catalog reads naturally in the picker list.
_ENTRIES = [
    ("vi", "Việt", "Vietnamese", "vi"),
    ("en", "Anh", "English", "latin"),
    ("fr", "Pháp", "French", "latin"),
    ("de", "Đức", "German", "latin"),
    ("es", "Tây Ban Nha", "Spanish", "latin"),
    ("it", "Ý", "Italian", "latin"),
    ("pt", "Bồ Đào Nha", "Portuguese", "latin"),
    ("nl", "Hà Lan", "Dutch", "latin"),
    ("sv", "Thụy Điển", "Swedish", "latin"),
    ("no", "Na Uy", "Norwegian", "latin"),
    ("da", "Đan Mạch", "Danish", "latin"),
    ("fi", "Phần Lan", "Finnish", "latin"),
    ("is", "Iceland", "Icelandic", "latin"),
    ("pl", "Ba Lan", "Polish", "latin"),
    ("cs", "Séc", "Czech", "latin"),
    ("sk", "Slovakia", "Slovak", "latin"),
    ("hu", "Hungary", "Hungarian", "latin"),
    ("ro", "Romania", "Romanian", "latin"),
    ("tr", "Thổ Nhĩ Kỳ", "Turkish", "latin"),
    ("hr", "Croatia", "Croatian", "latin"),
    ("sl", "Slovenia", "Slovenian", "latin"),
    ("bs", "Bosnia", "Bosnian", "latin"),
    ("sq", "Albania", "Albanian", "latin"),
    ("et", "Estonia", "Estonian", "latin"),
    ("lv", "Latvia", "Latvian", "latin"),
    ("lt", "Lithuania", "Lithuanian", "latin"),
    ("mt", "Malta", "Maltese", "latin"),
    ("ga", "Ireland", "Irish", "latin"),
    ("cy", "Wales", "Welsh", "latin"),
    ("eu", "Basque", "Basque", "latin"),
    ("ca", "Catalonia", "Catalan", "latin"),
    ("gl", "Galicia", "Galician", "latin"),
    ("la", "Latinh", "Latin", "latin"),
    ("eo", "Esperanto", "Esperanto", "latin"),
    ("lb", "Luxembourg", "Luxembourgish", "latin"),
    ("fo", "Faroe", "Faroese", "latin"),
    ("fy", "Frisia", "Frisian", "latin"),
    ("gd", "Scotland", "Scottish Gaelic", "latin"),
    ("af", "Afrikaans", "Afrikaans", "latin"),
    ("sw", "Swahili", "Swahili", "latin"),
    ("id", "Indonesia", "Indonesian", "latin"),
    ("ms", "Malaysia", "Malay", "latin"),
    ("tl", "Philippines", "Tagalog", "latin"),
    ("ht", "Haiti", "Haitian Creole", "latin"),
    ("mi", "Maori", "Maori", "latin"),
    ("sm", "Samoa", "Samoan", "latin"),
    ("to", "Tonga", "Tongan", "latin"),
    ("fj", "Fiji", "Fijian", "latin"),
    ("qu", "Quechua", "Quechua", "latin"),
    ("gn", "Guarani", "Guarani", "latin"),
    ("yo", "Yoruba", "Yoruba", "latin"),
    ("ig", "Igbo", "Igbo", "latin"),
    ("ha", "Hausa", "Hausa", "latin"),
    ("zu", "Zulu", "Zulu", "latin"),
    ("xh", "Xhosa", "Xhosa", "latin"),
    ("st", "Sesotho", "Sesotho", "latin"),
    ("tn", "Setswana", "Setswana", "latin"),
    ("sn", "Shona", "Shona", "latin"),
    ("so", "Somali", "Somali", "latin"),
    ("mg", "Malagasy", "Malagasy", "latin"),
    ("rw", "Kinyarwanda", "Kinyarwanda", "latin"),
    ("ny", "Chichewa", "Chichewa", "latin"),
    ("ln", "Lingala", "Lingala", "latin"),
    ("wo", "Wolof", "Wolof", "latin"),
    ("ff", "Fulah", "Fulah", "latin"),
    ("tk", "Turkmen", "Turkmen", "latin"),
    ("uz", "Uzbek", "Uzbek", "latin"),
    ("az", "Azerbaijan", "Azerbaijani", "latin"),
    ("zh", "Trung", "Chinese", "han"),
    ("ja", "Nhật", "Japanese", "ja"),
    ("ko", "Hàn", "Korean", "ko"),
]

LANGUAGES: dict[str, Language] = {e[0]: Language(*e) for e in _ENTRIES}
assert len(LANGUAGES) == len(_ENTRIES), "duplicate language code in catalog"
assert all(len(code) == 2 for code in LANGUAGES), "catalog codes are two-letter ISO 639-1 codes"

# Names beyond the short label; both are compared after normalization.
_ALIASES = {
    "vi": ("Việt Nam", "Vietnamese"),
    "zh": ("Trung Quốc", "Hán", "tiếng Trung Quốc", "Mandarin"),
    "ja": ("Nhật Bản", "tiếng Nhật"),
    "ko": ("Hàn Quốc", "tiếng Hàn"),
    "en": ("tiếng Anh",),
    "fr": ("tiếng Pháp",),
    "de": ("tiếng Đức",),
}

# English language name per catalog code, used in model prompts.
NAMES = {code: lang.en for code, lang in LANGUAGES.items()}

# Characters of target text per character of source text, used only as the centre
# of the length-ratio check. en->vi 0.93 was measured on 15 paragraphs of Alice (1916).
EXPECTED_LENGTH_RATIO = {
    ("en", "vi"): 0.93,
    ("zh", "vi"): 3.0,
    ("ja", "vi"): 2.2,
    ("vi", "en"): 1.05,
}

DEFAULT_PAIR = ("en", "vi")
# The pairs the web app offers as one-click choices; their existing behavior is kept.
QUICK_PAIRS = ("en-vi", "zh-vi", "ja-vi")
SUPPORTED_PAIRS = QUICK_PAIRS

# Picture-label OCR exists for these source languages only (Apple Vision requests).
OCR_SOURCE_CODES = ("en", "zh", "ja")
# CJK targets open only after one printed page proved the font and shaping work.
PRINT_CHECKED_TARGETS = frozenset({"zh", "ja", "ko"})

GENERAL_CHECK_NOTE = "Kiểm tra câu sót dùng luật chung, chưa có luật riêng cho cặp này."
NO_RATIO_NOTE = "Cặp này chưa đo tỉ lệ độ dài."


def _fold(text: str) -> str:
    """Lowercase, strip Vietnamese diacritics and đ, drop a leading «tiếng», collapse spaces."""
    s = unicodedata.normalize("NFD", text.strip().lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.replace("đ", "d")
    s = re.sub(r"\s+", " ", s).strip(" .,;:!?\"'()[]{}")
    s = re.sub(r"^tieng\s+", "", s)
    return s


def _exact(text: str) -> str:
    """Like _fold but keeps Vietnamese diacritics, so «Hán» and «Hàn» stay distinct."""
    s = unicodedata.normalize("NFC", text.strip().lower())
    s = re.sub(r"\s+", " ", s).strip(" .,;:!?\"'()[]{}")
    s = re.sub(r"^tiếng\s+", "", s)
    return s


def _name_index() -> dict[str, set[str]]:
    index: dict[str, set[str]] = {}
    for code, lang in LANGUAGES.items():
        for name in (code, lang.vi, lang.en, *_ALIASES.get(code, ())):
            key = _fold(name)
            if key:
                index.setdefault(key, set()).add(code)
    return index


def _exact_name_index() -> dict[str, set[str]]:
    index: dict[str, set[str]] = {}
    for code, lang in LANGUAGES.items():
        for name in (code, lang.vi, lang.en, *_ALIASES.get(code, ())):
            key = _exact(name)
            if key:
                index.setdefault(key, set()).add(code)
    return index


_INDEX = _name_index()
_EXACT_INDEX = _exact_name_index()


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

    @property
    def has_expected_ratio(self) -> bool:
        return (self.src, self.dst) in EXPECTED_LENGTH_RATIO

    def __str__(self) -> str:
        return f"{self.src}-{self.dst}"


def resolve_language(text: str) -> str | None:
    """A catalog code for a two-letter code, Vietnamese name or English name; None when outside the catalog."""
    if not text or not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw:
        return None
    exact_matches = _EXACT_INDEX.get(_exact(raw), set())
    if len(exact_matches) == 1:
        return next(iter(exact_matches))
    if len(exact_matches) > 1:
        return None
    key = _fold(raw)
    if len(key) == 2 and key in LANGUAGES and key == raw.strip().lower():
        return key
    matches = _INDEX.get(key, set())
    if len(matches) == 1:
        return next(iter(matches))
    # A folded key shared by two entries (for example unaccented «han») is refused, not guessed.
    return None


def suggest_language(text: str) -> list[str]:
    """Up to three catalog codes whose code, Vietnamese or English name is close to the typed text."""
    key = _fold(text or "")
    if not key:
        return []
    close = difflib.get_close_matches(key, list(_INDEX), n=3, cutoff=0.6)
    codes: list[str] = []
    for name in close:
        for code in sorted(_INDEX[name]):
            if code not in codes:
                codes.append(code)
    return codes[:3]


def _unknown_message(role: str, text: str) -> str:
    suggestions = suggest_language(text)
    hint = f" Ý bạn là {', '.join(f'{LANGUAGES[c].vi} ({c})' for c in suggestions)}?" if suggestions else ""
    shown = (text or "").strip()
    return (
        f"Ngôn ngữ {role} {shown!r} chưa có trong danh mục; chỉ nhận tiếng Việt, chữ Latin, Hán, Nhật, Hàn."
        + hint
    )


def resolve_pair(src_text: str, dst_text: str) -> Pair:
    """Resolve typed source and target (code, Vietnamese name or English name) to a canonical catalog pair."""
    if not (src_text or "").strip():
        raise ValueError("Hãy nhập ngôn ngữ nguồn.")
    if not (dst_text or "").strip():
        raise ValueError("Hãy nhập ngôn ngữ đích.")
    src = resolve_language(src_text)
    if src is None:
        raise ValueError(_unknown_message("nguồn", src_text))
    dst = resolve_language(dst_text)
    if dst is None:
        raise ValueError(_unknown_message("đích", dst_text))
    if src == dst:
        raise ValueError("Ngôn ngữ nguồn và ngôn ngữ đích đang giống nhau.")
    return Pair(src, dst)


def resolve_pair_text(text: str) -> Pair:
    """Resolve a single pair string such as «fr-vi», «Pháp-Việt» or «French → Vietnamese»."""
    raw = (text or "").strip()
    parts = re.split(r"\s*(?:->|→|–|—|-)\s*", raw, maxsplit=1)
    if len(parts) != 2:
        raise ValueError(f"Cặp ngôn ngữ phải có dạng nguồn-đích, ví dụ fr-vi; nhận được {text!r}.")
    return resolve_pair(parts[0], parts[1])


def parse_pair(text: str) -> Pair:
    """Canonical two-code pair («en-vi»); codes must be in the catalog and differ."""
    raw = (text or "").strip().lower()
    try:
        src, dst = raw.split("-")
    except ValueError:
        raise ValueError(f"language pair must look like en-vi, got {text!r}") from None
    for code in (src, dst):
        if code not in LANGUAGES:
            raise ValueError(_unknown_message("nguồn" if code == src else "đích", code))
    if src == dst:
        raise ValueError("source and target language are the same")
    return Pair(src, dst)


@dataclass(frozen=True)
class PairCheck:
    pair: Pair
    status: str  # ok | limited | blocked
    reasons: tuple[str, ...]  # blocking reasons when blocked; notes shown to the owner when limited

    @property
    def blocked(self) -> bool:
        return self.status == "blocked"


def pair_label(pair: Pair) -> str:
    src = LANGUAGES.get(pair.src)
    dst = LANGUAGES.get(pair.dst)
    return f"{src.vi if src else pair.src} → {dst.vi if dst else pair.dst}"


def ocr_source_reason(src: str) -> str | None:
    if src in OCR_SOURCE_CODES:
        return None
    lang = LANGUAGES.get(src)
    name = lang.vi if lang else src
    return f"Chưa đọc được chữ trong hình cho ngôn ngữ nguồn {name}: OCR chỉ có Anh, Trung, Nhật."


def ocr_target_reason(dst: str) -> str | None:
    lang = LANGUAGES.get(dst)
    if lang is None or lang.tier != "cjk":
        return None
    return f"Chưa dịch được chữ trong hình sang {lang.vi}: bộ chữ vẽ nhãn hình chỉ có chữ Latin."


def check_pair(pair: Pair) -> PairCheck:
    """Whether a catalog pair may be used: old three pairs ok, other open pairs limited, others blocked."""
    if pair.src not in LANGUAGES or pair.dst not in LANGUAGES:
        bad = pair.src if pair.src not in LANGUAGES else pair.dst
        return PairCheck(pair, "blocked", (_unknown_message("nguồn" if bad == pair.src else "đích", bad),))
    if pair.src == pair.dst:
        return PairCheck(pair, "blocked", ("Ngôn ngữ nguồn và ngôn ngữ đích đang giống nhau.",))
    dst = LANGUAGES[pair.dst]
    if dst.tier == "cjk" and pair.dst not in PRINT_CHECKED_TARGETS:
        return PairCheck(
            pair,
            "blocked",
            (f"Ngôn ngữ đích {dst.vi} chưa qua in thử một trang nên chưa mở.",),
        )
    if str(pair) in QUICK_PAIRS:
        return PairCheck(pair, "ok", ())
    notes = [GENERAL_CHECK_NOTE]
    if not pair.has_expected_ratio:
        notes.append(NO_RATIO_NOTE)
    source_reason = ocr_source_reason(pair.src)
    if source_reason:
        notes.append(source_reason)
    target_reason = ocr_target_reason(pair.dst)
    if target_reason:
        notes.append(target_reason)
    return PairCheck(pair, "limited", tuple(notes))


def catalog_json() -> list[dict[str, str]]:
    return [{"code": l.code, "vi": l.vi, "en": l.en, "group": l.group, "tier": l.tier}
            for l in LANGUAGES.values()]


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
