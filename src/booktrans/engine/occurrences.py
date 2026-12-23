"""Match BabelDOC fragments to the glyphs and locations that produced them."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path

import pymupdf

from ..pdflock import one_at_a_time
from ..paragraphs import occurrence_key


def _compact(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text) if not c.isspace())


@dataclass(frozen=True)
class Occurrence:
    text: str
    page: int
    box: tuple[float, float, float, float]
    order: int
    index: int
    shown: str | None
    page_height: float
    start_anchor: tuple[int, int, int] | None
    end_anchor: tuple[int, int, int] | None


def verify_render(expected: list[dict], observed: list[dict], pages: list[int],
                  translations: dict[str, str], edits: dict[str, str]) -> None:
    """Refuse publication unless each selected source region and its answer is unique and unchanged."""
    wanted = set(pages)
    actual: dict[tuple[int, int], list[dict]] = {}
    for row in observed:
        meta = row.get("occurrence") or {}
        if meta.get("booktrans_page_index") is None or meta.get("booktrans_paragraph_index") is None:
            raise ValueError("BabelDOC không trả vị trí cho một mảnh khi dựng.")
        key = (meta["booktrans_page_index"] + 1, meta["booktrans_paragraph_index"])
        if key[0] in wanted:
            actual.setdefault(key, []).append(row)
    issues = []
    expected_ids = set()
    for row in expected:
        page, index = row["page"], row["occurrence"]
        if page not in wanted:
            continue
        key = (page, index)
        matches = actual.get(key, [])
        mismatch = key in expected_ids or len(matches) != 1
        expected_ids.add(key)
        if not mismatch:
            found = matches[0]
            meta = found["occurrence"]
            raw_box = meta.get("booktrans_bounds")
            height = row["page_height"]
            box = (raw_box[0], height - raw_box[3], raw_box[2], height - raw_box[1]) if raw_box else None
            mismatch = (found["text"] != row["text"] or meta.get("booktrans_source_order") != row["order"]
                        or box is None or any(abs(a - b) > 0.001 for a, b in zip(box, row["box"])))
        answer = occurrence_key(page, index, row["text"])
        if mismatch or (answer not in translations and row["text"] not in edits):
            issues.append(f"trang {page}, vùng {row['box']}")
    if any(len(rows) != 1 or key not in expected_ids for key, rows in actual.items()):
        issues.append("có mảnh mới hoặc trùng")
    if issues:
        raise ValueError("Không thể dựng an toàn; thiếu hoặc mơ hồ: " + "; ".join(issues))


@one_at_a_time
def read_occurrences(pdf: Path, rows: list[dict]) -> list[Occurrence]:
    """Recover spaces only when the glyphs inside a fragment reproduce its entire text."""
    with pymupdf.open(pdf) as doc:
        seen = set()
        orders = set()
        for row in rows:
            meta = row.get("occurrence") or {}
            page, index, order, box = (meta.get(k) for k in ("booktrans_page_index", "booktrans_paragraph_index",
                                                              "booktrans_source_order", "booktrans_bounds"))
            if (not isinstance(page, int) or not 0 <= page < len(doc) or not isinstance(index, int)
                    or not isinstance(order, int) or not isinstance(box, (tuple, list)) or len(box) != 4
                    or (page, index) in seen or (page, order) in orders):
                raise ValueError("Thiếu hoặc trùng vị trí mảnh PDF; không thể đọc an toàn.")
            seen.add((page, index))
            orders.add((page, order))
        glyphs = []
        for page in doc:
            blocks = page.get_text("rawdict")["blocks"]
            glyphs.append([(bi, li, ci, c) for bi, block in enumerate(blocks) if block["type"] == 0
                           for li, line in enumerate(block["lines"])
                           for ci, c in enumerate(c for span in line["spans"] for c in span["chars"])])
        out = []
        owners: dict[tuple[int, int, int, int], list[int]] = {}
        for row in rows:
            meta = row["occurrence"]
            page = meta["booktrans_page_index"]
            x0, y0, x1, y1 = meta["booktrans_bounds"]
            height = doc[page].rect.height
            box = (x0, height - y1, x1, height - y0)
            hits = [(bi, li, ci, c) for bi, li, ci, c in glyphs[page]
                    if box[0] <= (c["bbox"][0] + c["bbox"][2]) / 2 <= box[2]
                    and box[1] <= (c["bbox"][1] + c["bbox"][3]) / 2 <= box[3]]
            for bi, li, ci, _ in hits:
                owners.setdefault((page, bi, li, ci), []).append(len(out))
            shown = unicodedata.normalize("NFKC", "".join(c["c"] for _, _, _, c in hits))
            if _compact(shown) != _compact(row["text"]):
                shown = None
            start = tuple(hits[0][:3]) if shown and hits else None
            end = tuple(hits[-1][:3]) if shown and hits else None
            out.append(Occurrence(row["text"], page + 1, box, meta["booktrans_source_order"],
                                  meta["booktrans_paragraph_index"], shown, height, start, end))
        ambiguous = {i for indexes in owners.values() if len(indexes) > 1 for i in indexes}
        out = [replace(o, shown=None, start_anchor=None, end_anchor=None) if i in ambiguous else o
               for i, o in enumerate(out)]
    return sorted(out, key=lambda o: (o.page, o.order))
