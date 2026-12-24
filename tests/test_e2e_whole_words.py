"""Intent (DISS-95): "Khi một dòng dịch đầy, bộ dàn trang ngắt trước cả từ tiếng Việt có dấu, không ngắt giữa từ
(như 't/ên' hay 'là/m')". Released BabelDOC tests whether a word still fits at every letter of it, and counts the
letter it stands on twice, so a word that fits whole is cut where a wide letter follows a narrow one: on this page
"liên t" ends a line and "ục" starts the next, with room left for the whole word. Real BabelDOC on page 23 of Alice
(1916) with every paragraph answered in Vietnamese (written for this test); run with: pytest -m e2e"""
import re
from importlib.metadata import version
from pathlib import Path

import pymupdf
import pytest

from booktrans.engine.babeldoc_engine import BabelDocEngine
from booktrans.engine.fonts import is_patched
from booktrans.languages import parse_pair

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not is_patched(version("babeldoc")),
                       reason="the patched BabelDOC wheel is built for macOS on Apple Silicon only"),
]
BOOK = Path("tests/fixtures/alice-a5-full.pdf").resolve()
ANSWERS = [
    "Sâu Bướm hỏi bằng giọng nghiêm khắc: “Ý cô là gì? Hãy giải thích về bản thân cô đi!”",
    "Alice đáp: “Thưa ông, cháu e rằng cháu không tự giải thích được, vì cháu không còn là chính cháu nữa, ông thấy "
    "đấy. Một ngày mà đổi bao nhiêu cỡ khác nhau thì rối lắm.” Rồi cô bé đứng thẳng người lên và nói rất nghiêm "
    "trang: “Cháu nghĩ trước hết ông nên cho cháu biết ông là ai.”",
    "Sâu Bướm hỏi vặn lại: “Tại sao lại thế?”",
    "Alice không nghĩ ra được lý do nào hợp lý, mà Sâu Bướm thì có vẻ đang rất khó chịu trong lòng, nên cô bé quay "
    "đi chỗ khác.",
    "Sâu Bướm gọi với theo: “Quay lại đây! Tôi có chuyện quan trọng muốn nói với cô!” Alice liền quay lại và bước "
    "về chỗ cũ.",
    "Sâu Bướm nói: “Hãy giữ bình tĩnh.”",
    "Alice hỏi, cố nuốt cơn giận xuống hết mức có thể: “Chỉ có thế thôi sao?”",
    "Sâu Bướm đáp: “Không.”",
    "Nó buông hai cánh tay ra, lấy ống điếu khỏi miệng một lần nữa, rồi nói: “Vậy cô nghĩ là mình đã thay đổi, "
    "phải không?”",
    "Alice đáp: “Cháu e là đúng thế, thưa ông. Cháu không nhớ được những điều cháu từng biết, và cháu không giữ "
    "nguyên một cỡ nào quá mười phút liền!”",
    "Sâu Bướm hỏi: “Cô muốn cao bao nhiêu?”",
    "Alice vội đáp: “Ồ, cháu không kén chọn gì về cỡ người đâu ạ, chỉ là đổi liên tục như vậy thì khó chịu lắm, ông "
    "biết đấy. Cháu muốn cao hơn một chút, thưa ông, nếu ông không phiền. Ba phân rưỡi là một chiều cao thảm hại.”",
    "Sâu Bướm giận dữ nói, vừa nói vừa vươn thẳng người lên: “Đó là một chiều cao rất đẹp đấy chứ!” (nó cao đúng ba "
    "phân rưỡi).",
    "Chỉ một hai phút sau, Sâu Bướm tụt xuống khỏi cây nấm và bò vào đám cỏ, vừa đi vừa nói: “Một bên sẽ làm cô cao "
    "lên, còn bên kia sẽ làm cô thấp đi.”",
    "Alice tự nhủ: “Một bên của cái gì? Bên kia của cái gì?”",
    "Sâu Bướm đáp: “Của cây nấm”, cứ như thể cô bé vừa hỏi thành tiếng; và chỉ một lát sau nó đã khuất dạng.",
]


def test_a_full_line_breaks_before_a_whole_word_never_inside_one(tmp_path):
    with pymupdf.open(BOOK) as doc:
        sources = [re.sub(r"\s+", " ", block[4]).strip() for block in doc[22].get_text("blocks")]
    assert len(sources) == len(ANSWERS), "page 23 of the fixture no longer has the paragraphs the answers were written for"
    out = tmp_path / "out.pdf"
    BabelDocEngine(parse_pair("en-vi")).render(BOOK, dict(zip(sources, ANSWERS)), out, tmp_path, "23")
    lines = []
    with pymupdf.open(out) as doc:
        for block in doc[0].get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if spans:
                    lines.append(("".join(s["text"] for s in spans).strip(), spans[0]["origin"][1]))
    printed = " ".join(text for text, _ in sorted(lines, key=lambda line: line[1])).split()
    answered = " ".join(ANSWERS).split()
    first = next((i for i, (a, b) in enumerate(zip(printed, answered)) if a != b), min(len(printed), len(answered)))
    assert printed == answered, f"printed {printed[first:first + 3]} where it answered {answered[first:first + 3]}"
