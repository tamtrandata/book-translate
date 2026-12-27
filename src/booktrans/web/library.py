"""The owner's books on this computer: each has its own folder with the PDF, notes, cache and outputs.

The folder lives in booktrans's private home, so a book can be uploaded from anywhere and the project
folder never holds a book or a key.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .. import book as bk, scan
from ..languages import check_pair, parse_pair
from ..paths import home
from ..pdflock import one_at_a_time
from .trash import move_to_trash

MAX_PDF_BYTES = 400 * 1024 * 1024

DEFAULT_SETTINGS = {
    "model": "deepseek:deepseek-flash",
    "genre": None,
    "mode": "bilingual",  # "full": the translated book only; "bilingual": original and translation together
    "layout": "print",  # bilingual only: "print" (left original, right translation) or "side-by-side"
    "max_usd": 3.0,
    "ocr": False,  # also translate the words inside pictures; a book saved before this key existed has it off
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
        if not isinstance(out["ocr"], bool):
            raise ValueError("ocr must be true or false")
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
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.dir, delete=False) as output:
            temporary = Path(output.name)
            try:
                output.write(json.dumps(self.meta, ensure_ascii=False, indent=1))
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
        try:
            os.replace(temporary, self.dir / "meta.json")
        finally:
            temporary.unlink(missing_ok=True)


def _slug(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(name).stem).strip("-._")[:60]
    return stem or "book"


@one_at_a_time
def _open_page_count(path: Path) -> int:
    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # pymupdf raises its own types for every kind of broken file
        raise BookRefused("Tệp này không phải PDF đọc được.") from exc
    with doc:
        if doc.needs_pass:
            raise BookRefused("PDF có mật khẩu; hãy bỏ mật khẩu rồi mở lại.")
        if len(doc) == 0:
            raise BookRefused("PDF không có trang nào.")
        return len(doc)


def check_pdf(path: Path, src: str) -> tuple[int, bool]:
    """Page count, and whether it is a scan to be read with OCR; raises BookRefused for a PDF with nothing to
    translate or a scan that cannot be read here."""
    pages = _open_page_count(path)
    if not scan.lacks_text(path):
        return pages, False
    if not scan.is_scan(path):
        raise BookRefused("PDF này gần như không có chữ nào, nên không có gì để dịch.")
    try:
        scan.check_readable(src)
    except scan.ScanRefused as exc:
        raise BookRefused(str(exc)) from None
    if not scan.has_readable_text(path, src):
        raise BookRefused(scan.NO_TEXT)
    return pages, True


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
        directory = book_id.split("~", 1)[0]
        if not re.fullmatch(r"[0-9a-f]{12}-[a-z]{2}-[a-z]{2}", directory):
            raise KeyError(book_id)
        return self.root / directory

    def add(self, name: str, source: Path, pair: str, book_id: str | None = None) -> Entry:
        """Take the uploaded file `source` (it is moved) into the library as a book of language pair `pair`."""
        try:
            parsed = parse_pair(pair)
        except ValueError as exc:
            raise BookRefused(str(exc)) from None
        checked = check_pair(parsed)
        if checked.blocked:
            raise BookRefused(" ".join(checked.reasons))
        pair = str(parsed)
        pages, scanned = check_pdf(source, parsed.src)
        book_id = book_id or book_id_for(source, pair)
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
        self.root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".book-", dir=self.root) as staging:
            directory = Path(staging)
            file = _slug(name) + ".pdf"
            shutil.move(source, directory / file)
            meta = {"name": Path(name).stem, "file": file, "pair": pair, "pages": pages,
                    "settings": dict(DEFAULT_SETTINGS), "instance": uuid.uuid4().hex, "scan": scanned}
            Entry(book_id, directory, meta).save()
            directory.rename(target)
        return self.get(book_id)

    def get(self, book_id: str) -> Entry:
        path = self._path(book_id)
        if path.is_symlink() or not path.is_dir() or not (path / "meta.json").is_file():
            raise KeyError(book_id)
        meta_file = path / "meta.json"
        meta = json.loads(meta_file.read_text())
        generation = meta.get("instance") or f"legacy-{path.stat().st_ino:x}"
        identity = f"{path.name}~{generation}"
        if "~" in book_id and book_id != identity:
            raise KeyError(book_id)
        return Entry(identity, path, meta)

    def ids(self) -> list[str]:
        try:
            return [p.name for p in self.root.iterdir()
                    if re.fullmatch(r"[0-9a-f]{12}-[a-z]{2}-[a-z]{2}", p.name)]
        except FileNotFoundError:
            return []

    def list(self) -> list[Entry]:
        found = []
        for book_id in self.ids():
            try:
                entry = self.get(book_id)
                found.append((entry.dir.stat().st_mtime, entry))
            except (KeyError, FileNotFoundError, json.JSONDecodeError):
                continue
        return [entry for _, entry in sorted(found, key=lambda item: item[0], reverse=True)]

    def remove(self, book_id: str) -> None:
        entry = self.get(book_id)
        move_to_trash(entry.dir)
