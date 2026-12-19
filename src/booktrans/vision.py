"""Text recognition with Apple's Vision framework.

Nothing here loads Vision until `read_lines` is called: a book without OCR must not pay for it, and other
systems do not have it at all.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable, Iterator

LANGUAGES = {"en": ["en-US"], "zh": ["zh-Hans", "zh-Hant"], "ja": ["ja-JP"]}

# One request at a time for the whole process: each holds a few hundred MB, and several books may read at once.
_lock = threading.Lock()


@contextmanager
def turn(checkpoint: Callable[[], None], holding: Callable[[], bool]) -> Iterator[None]:
    """Vision to oneself. `checkpoint` waits out a pause and raises on a stop; it is called only while the lock
    is not held, so a paused book never keeps another from reading, and `holding` catches a press that came
    while the lock was being waited for."""
    while True:
        checkpoint()
        if _lock.acquire(timeout=0.1):
            if not holding():
                break
            _lock.release()
    try:
        yield
    finally:
        _lock.release()


class OcrUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class Word:
    text: str
    box: tuple[float, float, float, float]  # fractions of the image, origin top left
    angle: int  # reading direction, counter-clockwise: 0 left to right, 90 bottom to top, 270 top to bottom


@dataclass(frozen=True)
class Line:
    confidence: float
    words: tuple[Word, ...]


def unavailable_reason(src: str | None = None) -> str | None:
    """Why figure text cannot be read here, in the owner's words; None when it can. Loads nothing."""
    if sys.platform != "darwin":
        return "Chỉ dùng được trên macOS: tính năng này đọc chữ bằng Apple Vision của máy Mac."
    if importlib.util.find_spec("Vision") is None:
        return "Thiếu gói pyobjc-framework-Vision: chạy «uv sync» trong thư mục booktrans rồi mở lại app."
    if src is not None and src not in LANGUAGES:
        return f"Chưa đọc được chữ trong hình cho ngôn ngữ {src}."
    return None


def unavailable_for_pair(src: str, dst: str) -> str | None:
    """Why figure text cannot be translated for this pair: host support, source OCR language, or target font."""
    from .languages import ocr_source_reason, ocr_target_reason

    reason = unavailable_reason()
    if reason:
        return reason
    return ocr_source_reason(src) or ocr_target_reason(dst)


def read_lines(png: bytes, width: int, height: int, src: str) -> list[Line]:
    """The text lines Vision finds in a `width` x `height` PNG, each with its words and their boxes. Called in a `turn`."""
    reason = unavailable_reason(src)
    if reason:
        raise OcrUnavailable(reason)
    import objc
    import Vision
    from Foundation import NSData, NSMakeRange

    with objc.autorelease_pool():
        data = NSData.dataWithBytes_length_(png, len(png))
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setRecognitionLanguages_(LANGUAGES[src])
        request.setUsesLanguageCorrection_(True)
        ok, error = handler.performRequests_error_([request], None)
        if not ok:
            raise RuntimeError(f"Apple Vision could not read a figure: {error}")
        lines = []
        for observation in request.results() or []:
            candidate = observation.topCandidates_(1)[0]
            text = str(candidate.string())
            words = []
            for m in re.finditer(r"\S+", text):
                # NSRange counts UTF-16 units; Python counts code points, which differ for rarer CJK characters.
                start = len(text[:m.start()].encode("utf-16-le")) // 2
                length = len(m.group().encode("utf-16-le")) // 2
                found, _ = candidate.boundingBoxForRange_error_(NSMakeRange(start, length), None)
                if found is None:
                    continue
                bb = found.boundingBox()
                tl, tr = found.topLeft(), found.topRight()
                words.append(Word(m.group(), (float(bb.origin.x), float(1 - bb.origin.y - bb.size.height),
                                              float(bb.origin.x + bb.size.width), float(1 - bb.origin.y)),
                                  _angle((tr.x - tl.x) * width, (tr.y - tl.y) * height)))
            lines.append(Line(float(candidate.confidence()), tuple(words)))
        return lines


def _angle(dx: float, dy: float) -> int:
    """The nearest right angle of a reading direction; `dy` points up, as in Vision's coordinates."""
    if abs(dx) >= abs(dy):
        return 0 if dx >= 0 else 180
    return 90 if dy > 0 else 270
