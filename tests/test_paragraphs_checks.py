"""Intent: join paragraphs cut by layout, check translations (captain's words; DISS-3 spec)."""
import pytest

from alice_text import NUMBERS, P1, P2, SPLIT_A, SPLIT_B, SPLIT_B_LOWER
from booktrans.checks import check, has_error
from booktrans.glossary import Entry, Glossary
from booktrans.languages import parse_pair
from booktrans.paragraphs import group, split_translation

EN_VI = parse_pair("en-vi")


def test_sentence_cut_by_page_break_is_joined():
    units = group([P1, SPLIT_A, SPLIT_B_LOWER, P2])
    assert [len(u.parts) for u in units] == [1, 2, 1]


def test_complete_paragraphs_and_capital_starts_stay_separate():
    assert [len(u.parts) for u in group([P1, P2, SPLIT_A, SPLIT_B])] == [1, 1, 1, 1]


def test_finished_sentence_is_not_joined_even_when_the_next_line_starts_lowercase():
    """Verse and lists start lowercase after a full stop; only an unfinished sentence continues."""
    assert [len(u.parts) for u in group(["So ends the first chapter.", "and then the verse begins in lowercase"])] == [1, 1]


def test_unbalanced_style_fragment_is_not_joined():
    a = "She was going to say <style id='1'>something and"
    assert len(group([a, "then stopped"])) == 2


def test_split_translation_keeps_each_placeholder_with_its_owner():
    parts = ("Alice thought {v1} about it and", "then she ran after the {v2} rabbit.")
    translated = "Alice nghĩ {v1} về chuyện đó và sau đó cô chạy theo con thỏ {v2} kia."
    pieces = split_translation(translated, parts)
    assert pieces is not None and "{v1}" in pieces[0] and "{v2}" in pieces[1]
    assert " ".join(pieces) == translated


def test_split_translation_gives_up_when_placeholders_cannot_be_separated():
    parts = ("aaaa {v1} bbbb", "cccc {v2} dddd")
    assert split_translation("xxxx {v2} {v1} yyyy", parts) is None


def test_clean_translation_has_no_issues():
    vi = "Alice bắt đầu thấy rất chán khi phải ngồi bên chị trên bờ sông."
    assert check("Alice was beginning to get very tired of sitting by her sister.", vi, EN_VI) == []


def test_lost_number_and_changed_placeholder_are_errors():
    issues = check(NUMBERS + " {v1}", "Con Thỏ rút ra một chiếc đồng hồ lúc giờ và Alice rơi xuống hố.", EN_VI)
    kinds = {i.kind for i in issues}
    assert {"numbers", "placeholders"} <= kinds and has_error(issues)


def test_number_format_change_is_not_a_loss():
    assert not check("It cost 1,500 dollars in total today.", "Nó tốn 1.500 đô la tổng cộng hôm nay đó.", EN_VI)


def test_glossary_term_must_use_approved_spelling():
    g = Glossary(True, [Entry("White Rabbit", "Thỏ Trắng")])
    bad = check("The White Rabbit ran close by her.", "Con thỏ màu trắng chạy ngang qua cô.", EN_VI, g)
    ok = check("The White Rabbit ran close by her.", "Thỏ Trắng chạy ngang qua cô.", EN_VI, g)
    assert [i.kind for i in bad] == ["terms"] and ok == []


def test_sentence_left_in_english_is_flagged():
    issues = check(P2, "Cô đang suy nghĩ. When suddenly a White Rabbit with pink eyes ran close by her and the rest of it.", EN_VI)
    assert any(i.kind == "untranslated" for i in issues)


def test_empty_translation_is_an_error():
    assert check(P1, "  ", EN_VI)[0].kind == "empty"


def test_absurd_length_is_only_a_warning():
    issues = check(P1, "Có.", EN_VI)
    assert [(i.kind, i.severity) for i in issues] == [("length", "warn")]


def test_chinese_left_in_vietnamese_output_is_flagged():
    zh = parse_pair("zh-vi")
    assert any(i.kind == "untranslated" for i in check("他今天去了很远的地方。", "Anh ấy hôm nay đi. 他今天去了很远的地方。", zh))


def test_a_new_latin_pair_has_no_length_warning_and_keeps_number_checks():
    fr_vi = parse_pair("fr-vi")
    source = "Le petit prince regarda le coucher de soleil quarante-quatre fois ce jour-là."
    issues = check(source, "Có.", fr_vi)
    assert [i.kind for i in issues] == []
    # Same-script pairs have no leftover-sentence rule, so a full Vietnamese sentence is not flagged.
    assert not any(i.kind == "untranslated" for i in check(source, "Cậu bé nhìn mặt trời lặn.", fr_vi))
    lost = check("Il y avait 12 moutons dans la boîte.", "Có mười mấy con cừu.", fr_vi)
    assert any(i.kind == "numbers" for i in lost)


def test_vietnamese_left_in_english_output_is_flagged():
    vi_en = parse_pair("vi-en")
    source = "Alice bắt đầu thấy rất chán khi phải ngồi bên chị trên bờ sông."
    left = check(source, "Alice began to feel very tired. Cô ấy ngồi bên chị trên bờ sông.", vi_en)
    assert any(i.kind == "untranslated" for i in left)
    clean = check(source, "Alice began to feel very tired of sitting by her sister on the bank.", vi_en)
    assert not any(i.kind == "untranslated" for i in clean)


def test_english_left_in_french_output_is_flagged():
    en_fr = parse_pair("en-fr")
    source = "The rabbit was late and she was very upset."
    left = check(source, "Le lapin était en retard. " + source, en_fr)
    assert any(i.kind == "untranslated" for i in left)
    clean = check(source, "Le lapin était en retard et elle était très contrariée.", en_fr)
    assert not any(i.kind == "untranslated" for i in clean)


def test_a_korean_sentence_left_in_vietnamese_output_is_flagged():
    ko_vi = parse_pair("ko-vi")
    translated = "Hôm nay trời đẹp. 안녕하세요 여러분 오늘은 좋은 날입니다."
    assert any(i.kind == "untranslated" for i in check("오늘 날씨가 좋네요.", translated, ko_vi))


def test_latin_text_left_in_a_cjk_target_is_flagged():
    for pair in (parse_pair("en-zh"), parse_pair("en-ko"), parse_pair("en-ja")):
        issues = check("The rabbit ran across the field quickly.",
                       "The rabbit ran across the field quickly.", pair)
        assert any(i.kind == "untranslated" for i in issues), pair


def test_han_left_in_a_korean_target_is_flagged_while_japanese_kanji_is_not_flagged_in_chinese():
    zh_ko = parse_pair("zh-ko")
    translated_ko = "오늘은 날씨가 좋습니다. 他今天去了很远的地方。"
    assert any(i.kind == "untranslated" for i in check("他今天去了很远的地方。", translated_ko, zh_ko))
    # Chinese output may keep Han characters; the old shared shape is not treated as a leftover for ja->zh.
    ja_zh = parse_pair("ja-zh")
    assert not any(i.kind == "untranslated" for i in check("東京大学に行きました。", "他在东京大学学习。", ja_zh))
    assert any(i.kind == "untranslated" for i in check("東京大学に行きました。", "他在大学学习。まだ日本語です。", ja_zh))


def test_han_left_in_a_latin_or_vietnamese_target_is_flagged():
    for pair in (parse_pair("zh-en"), parse_pair("zh-fr"), parse_pair("zh-vi")):
        issues = check("他今天去了很远的地方。", "He went far away today. 他今天去了很远的地方。", pair)
        assert any(i.kind == "untranslated" for i in issues), pair


def test_drop_cap_letter_and_its_paragraph_are_one_unit_with_the_letter_erased(standin=None):
    """Real case: Alice 1916 sets a large 'A' in its own box, then the paragraph starts 'lice was beginning'."""
    units = group(["I—DOWN THE RABBIT-HOLE", "A", "lice was beginning to get very tired of sitting by her sister on the bank,"])
    assert [u.parts for u in units][1] == ("A", "lice was beginning to get very tired of sitting by her sister on the bank,")
    assert units[1].text.startswith("Alice was beginning")
    assert split_translation("Alice bắt đầu thấy rất chán.", units[1].parts, units[1].dropcap) == ["\u200b", "Alice bắt đầu thấy rất chán."]


def test_page_tags_and_lone_letters_are_not_sent_to_a_model():
    from booktrans.paragraphs import keep_as_is
    assert keep_as_is("5") and keep_as_is("A") and keep_as_is("{v1}Pg {v2}")
    assert not keep_as_is("Oh dear!") and not keep_as_is("{v1} Alice was late")


def test_drop_cap_with_its_opening_quote_mark_joins_the_paragraph():
    """Real case: Alice chapter 2 opens with a big “C then 'uriouser and curiouser!'"""
    units = group(["II—THE POOL OF TEARS", '"C', "uriouser and curiouser!\" cried Alice (she was so much surprised)."])
    assert units[1].dropcap and units[1].text.startswith('"Curiouser')
