"""Intent: the captain asked to type source and target languages by hand for many languages, narrowed to
Vietnamese, Latin script, Han, Japanese and Korean only; these tests hold that catalog and its pair checks."""
import pytest

from booktrans import languages
from booktrans.languages import (
    LANGUAGES, NAMES, Pair, check_pair, ocr_source_reason, ocr_target_reason, pair_label, parse_pair,
    resolve_language, resolve_pair, resolve_pair_text,
)


def test_catalog_contains_exactly_the_five_supported_groups():
    assert {lang.group for lang in LANGUAGES.values()} == {"vi", "latin", "han", "ja", "ko"}
    assert {"vi", "en", "fr", "de", "es", "zh", "ja", "ko"} <= set(LANGUAGES)
    for excluded in ("ar", "ru", "uk", "hi", "th", "el", "he", "fa", "vi-x"):
        assert excluded not in LANGUAGES
    assert all(len(code) == 2 for code in LANGUAGES)
    assert NAMES["en"] == "English" and NAMES["vi"] == "Vietnamese" and NAMES["fr"] == "French" and NAMES["ko"] == "Korean"


@pytest.mark.parametrize("typed,expected", [
    ("en", "en"), ("EN", "en"), ("Anh", "en"), ("tiếng Anh", "en"), ("English", "en"), ("England", None),
    ("Pháp", "fr"), ("phap", "fr"), ("French", "fr"), ("Tiếng Pháp", "fr"),
    ("Trung", "zh"), ("Trung Quốc", "zh"), ("Chinese", "zh"), ("zh", "zh"),
    ("Hán", "zh"), ("tiếng Hán", "zh"),
    ("Nhật", "ja"), ("Nhật Bản", "ja"), ("Japanese", "ja"),
    ("Hàn", "ko"), ("Hàn Quốc", "ko"), ("tiếng Hàn", "ko"), ("Korean", "ko"),
    ("Việt", "vi"), ("tiếng Việt", "vi"), ("Viet Nam", "vi"), ("vietnamese", "vi"),
    ("Tây Ban Nha", "es"), ("español", None),
])
def test_typed_language_resolves_by_code_vietnamese_name_or_english_name(typed, expected):
    assert resolve_language(typed) == expected


def test_unknown_language_suggests_a_close_catalog_name():
    assert resolve_language("ar") is None
    assert resolve_language("Klingon") is None
    with pytest.raises(ValueError) as exc:
        resolve_pair("frnch", "Việt")
    assert "chưa có trong danh mục" in str(exc.value) and "Pháp (fr)" in str(exc.value)


def test_accented_han_and_han_resolve_distinctly_and_unaccented_tie_is_refused():
    assert resolve_language("Hán") == "zh" and resolve_pair("Hán", "Việt") == Pair("zh", "vi")
    assert resolve_language("Hàn") == "ko" and resolve_pair("Hàn", "Việt") == Pair("ko", "vi")
    assert resolve_language("HAN") is None
    with pytest.raises(ValueError) as exc:
        resolve_pair("han", "vi")
    message = str(exc.value)
    assert "chưa có trong danh mục" in message and "Hàn (ko)" in message and "Trung (zh)" in message


def test_resolve_pair_accepts_names_and_codes_and_refuses_the_same_language():
    assert resolve_pair("Pháp", "tiếng Việt") == Pair("fr", "vi")
    assert resolve_pair_text("fr-vi") == Pair("fr", "vi")
    assert resolve_pair_text("Pháp - Việt") == Pair("fr", "vi")
    assert resolve_pair_text("French → Vietnamese") == Pair("fr", "vi")
    with pytest.raises(ValueError, match="giống nhau"):
        resolve_pair("Việt", "vi")
    with pytest.raises(ValueError, match="Hãy nhập ngôn ngữ nguồn"):
        resolve_pair("", "vi")


def test_parse_pair_reads_only_canonical_catalog_codes():
    assert parse_pair("fr-vi") == Pair("fr", "vi")
    with pytest.raises(ValueError, match="chưa có trong danh mục"):
        parse_pair("ar-vi")
    with pytest.raises(ValueError, match="same"):
        parse_pair("vi-vi")


def test_the_old_three_pairs_remain_ok_and_new_open_pairs_are_limited():
    for text in ("en-vi", "zh-vi", "ja-vi"):
        chk = check_pair(parse_pair(text))
        assert chk.status == "ok" and chk.reasons == ()
    fr = check_pair(parse_pair("fr-vi"))
    assert fr.status == "limited"
    assert (languages.GENERAL_CHECK_NOTE in fr.reasons and languages.NO_RATIO_NOTE in fr.reasons
            and ocr_source_reason("fr") in fr.reasons)
    vi_en = check_pair(parse_pair("vi-en"))
    assert vi_en.status == "limited" and languages.GENERAL_CHECK_NOTE in vi_en.reasons
    assert not any("chưa đo tỉ lệ" in note for note in vi_en.reasons)
    en_zh = check_pair(parse_pair("en-zh"))
    assert en_zh.status == "limited" and ocr_target_reason("zh") in en_zh.reasons
    assert check_pair(parse_pair("en-ko")).status == "limited"
    assert pair_label(parse_pair("fr-vi")) == "Pháp → Việt"


def test_a_cjk_target_opens_only_after_its_print_check(monkeypatch):
    monkeypatch.setattr(languages, "PRINT_CHECKED_TARGETS", frozenset({"ja", "ko"}))
    zh = check_pair(parse_pair("en-zh"))
    assert zh.status == "blocked" and "in thử một trang" in zh.reasons[0]
    assert check_pair(parse_pair("en-ja")).status == "limited"


def test_unknown_or_same_language_pairs_are_blocked():
    assert check_pair(Pair("ar", "vi")).status == "blocked"
    assert check_pair(Pair("en", "ru")).status == "blocked"
    assert check_pair(Pair("vi", "vi")).status == "blocked"


def test_ocr_reasons_name_the_source_and_target_limits():
    assert ocr_source_reason("en") is None and ocr_source_reason("zh") is None and ocr_source_reason("ja") is None
    assert "nguồn Pháp" in ocr_source_reason("fr") and "OCR chỉ có Anh, Trung, Nhật" in ocr_source_reason("fr")
    assert ocr_target_reason("vi") is None and ocr_target_reason("fr") is None
    for dst in ("zh", "ja", "ko"):
        assert "bộ chữ vẽ nhãn hình" in ocr_target_reason(dst)
    assert parse_pair("en-vi").expected_ratio == 0.93 and parse_pair("en-vi").has_expected_ratio
    assert not parse_pair("fr-vi").has_expected_ratio
