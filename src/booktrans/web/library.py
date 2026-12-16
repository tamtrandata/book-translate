"""The owner's books on this computer: each has its own folder with the PDF, notes, cache and outputs.

The folder lives in booktrans's private home, so a book can be uploaded from anywhere and the project
folder never holds a book or a key.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .. import book as bk
from ..languages import SUPPORTED_PAIRS, parse_pair
from ..paths import home
from .trash import move_to_trash

MAX_PDF_BYTES = 400 * 1024 * 1024
MIN_TEXT_CHARS_PER_PAGE = 30  # a page of a book holds far more; scans hold none

DEFAULT_SETTINGS = {
    "model": "deepseek:deepseek-flash",
    "genre": None,
    "mode": "bilingual",  # "full": the translated book only; "bilingual": original and translation together
    "layout": "print",  # bilingual only: "print" (left original, right translation) or "side-by-side"
    "max_usd": 3.0,
}


class BookRefused(ValueError):
    """The file cannot be translated by this version; the message says why in the owner's words."""


class Settings:
    MODES = ("full", "bilingual")
    LAYOUTS = ("print", "side-by-side")

    @classmethod
    def clean(cls, data: dict) -> dict:
        out = dict(DEFAULT_SETTINGS)
        out.update({k: data[k] for k in DEFAULT_SETTINGS if k in data})
        if out["mode"] not in cls.MODES or out["layout"] not in cls.LAYOUTS:
            raise ValueError("mode must be full or bilingual; layout print or side-by-side")
        if out["max_usd"] is not None:
            out["max_usd"] = float(out["max_usd"])
            if out["max_usd"] < 0:
                raise ValueError("the ceiling cannot be negative")
        return out


@dataclass
class Entry:
    id: str
    dir: Path
    meta: dict

    @property
    def pdf(self) -> Path:
        return self.dir / self.meta["file"]

    @property
    def out(self) -> Path:
        return self.dir / "out"

    @property
    def book(self) -> bk.Book:
        return bk.Book(self.pdf, self.dir / "work", parse_pair(self.meta["pair"]))

    def save(self) -> None:
        (self.dir / "meta.json").write_text(json.dumps(self.meta, ensure_ascii=False, indent=1))


def _slug(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(name).stem).strip("-._")[:60]
    return stem or "book"


def check_text_layer(path: Path) -> int:
    """Page count of a PDF with selectable text; raises BookRefused for anything else."""
    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # pymupdf raises its own types for every kind of broken file
        raise BookRefused("Tệp này không phải PDF đọc được.") from exc
    with doc:
        if doc.needs_pass:
            raise BookRefused("PDF có mật khẩu; hãy bỏ mật khẩu rồi mở lại.")
        n = len(doc)
        if n == 0:
            raise BookRefused("PDF không có trang nào.")
        sample = sorted({round(i * (n - 1) / 9) for i in range(10)}) if n > 10 else range(n)
        chars = sum(len(doc[i].get_text().strip()) for i in sample)
        if chars < MIN_TEXT_CHARS_PER_PAGE * len(list(sample)):
            raise BookRefused("PDF này là ảnh chụp (scan), không có chữ chọn được. "
                              "Bản này chỉ nhận PDF có chữ chọn được.")
        return n


def book_id_for(source: Path, pair: str) -> str:
    digest = hashlib.sha256()
    with source.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return f"{digest.hexdigest()[:12]}-{pair}"


class Library:
    def __init__(self, root: Path | None = None):
        self.root = root or home() / "library"

    def _path(self, book_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}-[a-z]{2}-[a-z]{2}", book_id):
            raise KeyError(book_id)
        return self.root / book_id

    def add(self, name: str, source: Path, pair: str) -> Entry:
        """Take the uploaded file `source` (it is moved) into the library as a book of language pair `pair`."""
        if pair not in SUPPORTED_PAIRS:
            raise BookRefused(f"cặp ngôn ngữ {pair!r} chưa hỗ trợ: {', '.join(SUPPORTED_PAIRS)}")
        pages = check_text_layer(source)
        book_id = book_id_for(source, pair)
        target = self._path(book_id)
        if target.is_symlink():
            raise BookRefused("Không thể mở sách vì thư mục sách là liên kết.")
        if target.exists():
            try:
                existing = self.get(book_id)
            except KeyError:
                raise BookRefused("Thư mục sách đã tồn tại nhưng không đầy đủ; không ghi đè.") from None
            source.unlink()
            return existing
        target.mkdir(parents=True)
        file = _slug(name) + ".pdf"
        shutil.move(source, target / file)
        entry = Entry(book_id, target, {"name": Path(name).stem, "file": file, "pair": pair, "pages": pages,
                                        "settings": dict(DEFAULT_SETTINGS)})
        entry.save()
        return entry

    def get(self, book_id: str) -> Entry:
        path = self._path(book_id)
        if path.is_symlink() or not path.is_dir() or not (path / "meta.json").is_file():
            raise KeyError(book_id)
        return Entry(book_id, path, json.loads((path / "meta.json").read_text()))

    def list(self) -> list[Entry]:
        if not self.root.exists():
            return []
        found = [self.get(p.name) for p in sorted(self.root.iterdir())
                 if not p.is_symlink() and p.is_dir() and (p / "meta.json").exists()
                 and re.fullmatch(r"[0-9a-f]{12}-[a-z]{2}-[a-z]{2}", p.name)]
        return sorted(found, key=lambda e: e.dir.stat().st_mtime, reverse=True)

    def remove(self, book_id: str) -> None:
        entry = self.get(book_id)
        move_to_trash(entry.dir)
