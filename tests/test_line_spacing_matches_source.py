"""Intent: the captain's report on the attached sample (translated pages 2 and 4 have tighter line spacing
than the original pages and are hard to read) asks that translated line spacing match the source page's leading.
This checks the real local BabelDOC render: every multi-line source block keeps its own line pitch, even when
one source page uses two different pitches (the attached page 1 has a 9pt abstract at ~15pt and 11pt body at
~20pt). No translation service is called; a fixed local text map is used, as the reproduction brief allows.

Run: .venv/bin/python -m pytest -m e2e tests/test_line_spacing_matches_source.py -q
"""
from __future__ import annotations

import statistics

import pymupdf
import pytest

from booktrans.engine.babeldoc_engine import BabelDocEngine
from booktrans.languages import parse_pair
from pdf_samples import make_leading

pytestmark = pytest.mark.e2e
BASE_VI = ("Đây là văn bản dịch thử nghiệm dùng để đo độ giãn cách dòng trên trang giấy. "
           "Mỗi câu được viết thật bình thường và không nói về bất kỳ dữ kiện nào. ")
SHORT_VI = {
    "A Study of Line Spacing in Translated Documents": "Nghiên cứu khoảng cách dòng trong tài liệu dịch",
    "Key words: spacing; typography; translation.": "Từ khóa: khoảng cách; chữ nghĩa; dịch thuật.",
    "1. Introduction": "1. Giới thiệu",
}
TOLERANCE_PT = 1.0  # a line step may differ from the source by at most one point


def fake_vi(source: str, ratio: float = 0.72) -> str:
    if source in SHORT_VI:
        return SHORT_VI[source]
    if source.strip().isdigit():
        return source
    target = max(40, int(len(source) * ratio))
    out = ""
    while len(out) < target:
        out += BASE_VI
    out = out[:target]
    if " " in out:
        out = out.rsplit(" ", 1)[0]
    return out.rstrip(",.") + "."


def line_steps(pdf) -> dict[float, list[float]]:
    """Baseline steps between vertically consecutive same-size lines on each page, keyed by font size.

    Steps over 2.5 x font size are paragraph or heading gaps, not line spacing, and are left out.
    """
    table: dict[float, list[float]] = {}
    with pymupdf.open(pdf) as doc:
        rows = []
        for page in doc:
            for block in page.get_text("dict")["blocks"]:
                if block["type"] != 0:
                    continue
                for line in block.get("lines", []):
                    spans = [s for s in line["spans"] if s["text"].strip()]
                    if spans:
                        text = "".join(s["text"] for s in line["spans"]).strip()
                        if not text.isdigit():
                            rows.append((round(max(s["size"] for s in spans), 2),
                                         spans[0]["origin"][1], page.number))
        by_size: dict[float, list[tuple[int, float]]] = {}
        for size, baseline, page_no in rows:
            by_size.setdefault(size, []).append((page_no, baseline))
        for size, points in by_size.items():
            points.sort()
            steps = []
            for (page_a, y_a), (page_b, y_b) in zip(points, points[1:]):
                step = y_b - y_a
                if page_a == page_b and 0 < step <= 2.5 * size:
                    steps.append(round(step, 2))
            if steps:
                table[size] = steps
    return table


def median_step_for(table: dict[float, list[float]], size: float) -> float:
    nearest = min(table, key=lambda candidate: abs(candidate - size))
    assert abs(nearest - size) <= 0.75, f"no translated lines near {size}pt (have {sorted(table)})"
    steps = table[nearest]
    assert len(steps) >= 3, f"need three line steps near {size}pt, found {steps}"
    return statistics.median(steps)


def test_translated_line_spacing_matches_each_source_paragraph(tmp_path):
    # BabelDOC uses its local cache; no network access is needed for the fake translation map.
    source = tmp_path / "leading-source.pdf"
    manifest = make_leading(source)
    assert manifest["abstract_leading"] == 15 and manifest["body_leading"] == 20

    engine = BabelDocEngine(parse_pair("en-vi"))
    work = tmp_path / "work"
    paragraphs = engine.extract(source, work)
    out = tmp_path / "leading-translated.pdf"
    engine.render(source, {p: fake_vi(p) for p in paragraphs}, out, work)

    with pymupdf.open(out) as doc:
        text = "\n".join(page.get_text() for page in doc)
    assert "văn bản dịch thử nghiệm" in text
    assert "Assortment planning" not in text

    source_steps = line_steps(source)
    translated_steps = line_steps(out)
    source_long = {size: steps for size, steps in source_steps.items() if len(steps) >= 3}
    assert len(source_long) == 2, f"fixture should have two multi-line source pitches, got {source_long}"
    for size, steps in sorted(source_long.items()):
        expected = statistics.median(steps)
        actual = median_step_for(translated_steps, size)
        assert actual == pytest.approx(expected, abs=TOLERANCE_PT), (
            f"{size}pt lines are spaced {actual}pt in translation; source pitch is {expected}pt "
            f"(source steps {steps}, translated steps {translated_steps.get(size)})"
        )
