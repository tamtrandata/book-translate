"""Intent: names and terms of the Chinese book stay right (the owner asked to review proper names and word senses,
e.g. 拐 translated as "ngoặt" where the story means "dụ"). Texts are paragraphs as the reader hands them to the
translator from the seven-page sample book: where it cannot recover the printed characters it keeps its own blanks
between them."""
import pytest

from booktrans.checks import check
from booktrans.glossary import Entry, Glossary
from booktrans.languages import parse_pair
from booktrans.prompts import user_prompt

ZH_VI = parse_pair("zh-vi")

# The author's name has a blank inside it, once.
AUTHOR_SPLIT = '時,林海 音 和 夏 承 楹 結 婚,當時 是北 京 文 化 界 的 大 事,他和 夏 承 楹 一 共 孕 育 四 個 孩 子'
# The author and the book title have a blank between every character.
TITLE_SPLIT = '民 國 49 年,林 海 音 最 著 名 的 小 說 集《 城 南 舊 事》 出 版 , 這 本 小 說 後 來 還 被 改 編 成 電 影'
# Names whole: the blank is elsewhere, in a place where the reader kept one.
CLEAN = '林海音以她超逸的文字風格,富有魔力的文筆,透過主角英子童稚的雙眼,觀看大 人世界的喜怒哀樂、悲歡離合'

GLOSSARY = Glossary(True, [Entry("林海音", "Lâm Hải Âm"), Entry("城南舊事", "Chuyện cũ thành Nam"),
                           Entry("英子", "Anh Tử")])

# The owner's example: the story says someone lured two children away, and 拐 was translated as turning a corner.
LURED = '12. 「可也真怪事,她怎麼一拐能拐了倆孩子走?咱們要是晚回來一步,咱們英子就追 上去了,唉!越想越怕人,乖乖巧巧的妞兒!'
TURNED = '12. "Thật cũng lạ, sao nó chỉ ngoặt một cái mà ngoặt được cả hai đứa trẻ đi? Chúng ta mà về chậm một bước, Anh Tử nhà ta đã đuổi theo kịp rồi, ôi!"'
LURING = '12. "Thật cũng lạ, sao nó chỉ dụ một cái mà dụ được cả hai đứa trẻ đi? Chúng ta mà về chậm một bước, Anh Tử nhà ta đã đuổi theo kịp rồi, ôi!"'
SENSE = Glossary(True, [Entry("拐了", "dụ", "term", "Dụ dỗ, bắt cóc trẻ con đi; không phải rẽ, ngoặt.")])


@pytest.mark.parametrize("text, expected", [
    (AUTHOR_SPLIT, ["林海音"]),
    (TITLE_SPLIT, ["林海音", "城南舊事"]),
    (CLEAN, ["林海音", "英子"]),
])
def test_entries_are_found_where_the_reader_left_blanks_between_characters(text, expected):
    assert [e.source for e in GLOSSARY.relevant(text)] == expected


def test_the_request_gives_the_model_the_name_the_reader_split():
    prompt = user_prompt(AUTHOR_SPLIT, [], GLOSSARY)
    assert "林海音 => Lâm Hải Âm" in prompt


def test_a_wrong_name_in_a_split_paragraph_is_flagged():
    wrong = "Năm Dân Quốc 49, Lâm Hải Hâm cùng chồng làm biên tập, tập truyện của bà ra mắt."
    issues = check(TITLE_SPLIT, wrong, ZH_VI, GLOSSARY)
    assert {(i.kind, i.detail) for i in issues if i.kind == "terms"} == {
        ("terms", "'林海音' should be 'Lâm Hải Âm'"), ("terms", "'城南舊事' should be 'Chuyện cũ thành Nam'")}


def test_a_blank_that_separates_real_words_is_not_removed():
    g = Glossary(True, [Entry("White Rabbit", "Thỏ Trắng")])
    assert g.relevant("The WhiteRabbit ran.") == []
    assert [e.source for e in g.relevant("The White Rabbit ran.")] == ["White Rabbit"]


def test_the_sense_the_story_needs_is_asked_for_and_the_wrong_one_is_flagged():
    assert "拐了 => dụ" in user_prompt(LURED, [], SENSE)
    assert [i.detail for i in check(LURED, TURNED, ZH_VI, SENSE) if i.kind == "terms"] == ["'拐了' should be 'dụ'"]
    assert [i for i in check(LURED, LURING, ZH_VI, SENSE) if i.kind == "terms"] == []
