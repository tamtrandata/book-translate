"""DISS-47: removal keeps a book's data in Trash and cannot race a final log write."""
import json
import shutil
import threading
from pathlib import Path
from contextlib import contextmanager

import httpx
import pytest

from booktrans.web import library
from booktrans.web.jobs import Job
from booktrans.web.server import Handler
from test_web import book, web


@pytest.fixture
def pdf():
    return Path(__file__).parent / "fixtures" / "alice-a5-p4-6.pdf"


def test_delete_refuses_until_final_log_is_written(web, book, tmp_path, monkeypatch):
    app = web.server.app
    entry = app.library.get(book)
    arrived = threading.Event()
    release = threading.Event()
    original = Job.line

    def hold_final_line(self, text, level="info"):
        if text.startswith("Xong ·"):
            arrived.set()
            if not release.wait(10):
                raise RuntimeError("Final log was not released")
        return original(self, text, level)

    monkeypatch.setattr(Job, "line", hold_final_line)
    monkeypatch.setattr(library, "move_to_trash", lambda path: shutil.move(path, tmp_path / "trashed"))
    app.jobs.start("prepare", book, lambda job: None, log_file=entry.book.work / "run-log.txt")
    try:
        assert arrived.wait(5), "The job did not reach its final log"
        assert web.call("DELETE", f"books/{book}").status_code == 409
        assert entry.dir.exists()
    finally:
        release.set()
        app.jobs.wait_idle()
    assert "Xong ·" in (entry.book.work / "run-log.txt").read_text()


def test_delete_moves_whole_book_and_reopening_starts_fresh(web, book, pdf, tmp_path, monkeypatch):
    entry = web.server.app.library.get(book)
    exported = entry.out / "translated.pdf"
    exported.parent.mkdir(exist_ok=True)
    exported.write_bytes(pdf.read_bytes())
    before = {p.relative_to(entry.dir): p.read_bytes() for p in entry.dir.rglob("*") if p.is_file()}
    destination = tmp_path / "trash" / book
    destination.parent.mkdir()
    monkeypatch.setattr(library, "move_to_trash", lambda path: shutil.move(path, destination))
    assert web.call("DELETE", f"books/{book}").status_code == 200
    assert not entry.dir.exists()
    after = {p.relative_to(destination): p.read_bytes() for p in destination.rglob("*") if p.is_file()}
    assert after == before
    assert web.call("GET", f"books/{book}").status_code == 404
    reopened = web.upload(pdf)
    assert reopened.status_code == 200
    fresh = reopened.json()["id"]
    assert fresh != book
    assert web.ok("GET", f"books/{fresh}")["spent_usd"] == 0
    for method, suffix, body in [
        ("PUT", "settings", {"max_usd": 4}), ("PUT", "glossary", {}),
        ("PUT", "paragraph", {}), ("POST", "prepare", {}), ("POST", "translate", {}),
        ("POST", "resume", {}), ("POST", "stop", {}), ("POST", "glossary-extract", {}),
        ("POST", "trial", {}), ("POST", "rebuild", {}), ("POST", "export", {}),
        ("DELETE", "", None),
    ]:
        path = f"books/{book}" + (f"/{suffix}" if suffix else "")
        assert web.call(method, path, body).status_code == 404, path
    assert web.ok("GET", f"books/{fresh}")["settings"]["max_usd"] == 3.0
    assert not (entry.out / "translated.pdf").exists()


def test_existing_book_keeps_its_identity_when_settings_are_saved(web, book):
    app = web.server.app
    entry = app.library.get(book)
    entry.meta.pop("instance")
    entry.save()
    legacy = app.library.get(book.split("~", 1)[0]).id
    assert web.call("PUT", f"books/{legacy}/settings", {"max_usd": 4}).status_code == 200
    assert web.ok("GET", f"books/{legacy}")["settings"]["max_usd"] == 4


def test_existing_book_can_download_export_when_source_pdf_is_missing(web, book, pdf):
    app = web.server.app
    entry = app.library.get(book)
    entry.meta.pop("instance")
    entry.save()
    entry.out.mkdir(exist_ok=True)
    exported = entry.out / "translated.pdf"
    shutil.copy(pdf, exported)
    entry.pdf.unlink()
    books = web.ok("GET", "state")["books"]
    assert len(books) == 1
    legacy = books[0]["id"]
    response = web.call("GET", f"books/{legacy}/files/translated.pdf")
    assert response.status_code == 200
    assert response.content == pdf.read_bytes()


def test_failed_open_can_be_retried_without_an_incomplete_book(web, pdf, monkeypatch):
    original = library.Entry.save

    def fail(entry):
        raise OSError("Cannot write metadata")

    monkeypatch.setattr(library.Entry, "save", fail)
    assert web.upload(pdf).status_code == 500
    assert web.server.app.library.ids() == []
    monkeypatch.setattr(library.Entry, "save", original)
    assert web.upload(pdf).status_code == 200


def test_library_scan_skips_a_book_moved_during_the_scan(web, book, pdf, tmp_path, monkeypatch):
    other = web.upload(pdf, pair="ja-vi").json()["id"]
    app = web.server.app
    original = app.library.get
    moved = False

    def get(book_id):
        nonlocal moved
        if not moved and book_id.split("~", 1)[0] == book.split("~", 1)[0]:
            moved = True
            shutil.move(app.library._path(book_id), tmp_path / "moved")
        return original(book_id)

    monkeypatch.setattr(app.library, "get", get)
    assert [entry["id"] for entry in web.ok("GET", "state")["books"]] == [other]
    assert web.ok("GET", f"books/{other}")["id"] == other


def test_response_wait_does_not_hold_book_lock(web, book, tmp_path, monkeypatch):
    entered, release, deleted = threading.Event(), threading.Event(), threading.Event()
    original = Handler._send
    responses = {}

    def hold_response(handler, status, body, content_type, extra=None):
        if handler.path == f"/api/books/{book}" and handler.command == "GET" and not hasattr(handler, "_held_write"):
            handler._held_write = True
            write = handler.wfile.write

            def hold_write(data):
                entered.set()
                if not release.wait(10):
                    raise RuntimeError("Response was not released")
                return write(data)

            handler.wfile.write = hold_write
        return original(handler, status, body, content_type, extra)

    monkeypatch.setattr(Handler, "_send", hold_response)
    monkeypatch.setattr(library, "move_to_trash", lambda path: shutil.move(path, tmp_path / "trashed"))
    def delete():
        responses["delete"] = web.call("DELETE", f"books/{book}").status_code
        deleted.set()

    reader = threading.Thread(target=lambda: responses.setdefault("get", web.call("GET", f"books/{book}").status_code))
    reader.start()
    remover = threading.Thread(target=delete)
    try:
        assert entered.wait(5)
        remover.start()
        assert deleted.wait(5), "DELETE waited for the held network response"
        assert responses["delete"] == 200
    finally:
        release.set()
        reader.join(10)
        if remover.ident is not None:
            remover.join(10)
    assert responses == {"get": 200, "delete": 200}


def test_delete_refuses_a_linked_book_directory(web, pdf, tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir()
    shutil.copy(pdf, outside / "alice.pdf")
    (outside / "meta.json").write_text(json.dumps({"file": "alice.pdf", "pair": "en-vi", "instance": "sample"}))
    root = web.server.app.library.root
    root.mkdir(exist_ok=True)
    (root / "123456abcdef-en-vi").symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(library, "move_to_trash", lambda path: shutil.move(path, tmp_path / "trashed-link"))
    assert web.call("DELETE", "books/123456abcdef-en-vi~sample").status_code == 404
    assert (outside / "meta.json").is_file()
    assert web.ok("GET", "state")["books"] == []


def test_delete_without_session_token_keeps_the_book(web, book, tmp_path, monkeypatch):
    entry = web.server.app.library.get(book)
    monkeypatch.setattr(library, "move_to_trash", lambda path: shutil.move(path, tmp_path / "trashed"))
    response = httpx.delete(f"{web.server.url}/api/books/{book}")
    assert response.status_code == 403
    assert entry.pdf.exists()


def test_trash_failure_keeps_the_book(web, book, monkeypatch):
    entry = web.server.app.library.get(book)

    def fail(path):
        raise OSError("Trash unavailable")

    monkeypatch.setattr(library, "move_to_trash", fail)
    response = web.call("DELETE", f"books/{book}")
    assert response.status_code == 500
    assert "Trash unavailable" in response.json()["error"]
    assert entry.pdf.exists()
    assert web.call("GET", f"books/{book}").status_code == 200


@pytest.mark.parametrize("method,suffix,body", [
    ("PUT", "settings", {"max_usd": 4}),
    ("POST", "prepare", {}),
    ("POST", "resume", {}),
    ("DELETE", "", None),
])
def test_stale_request_cannot_recreate_book_during_trash(web, book, tmp_path, monkeypatch, method, suffix, body):
    entry = web.server.app.library.get(book)
    entered = threading.Event()
    release = threading.Event()
    attempting = threading.Event()
    original_guard = web.server.app.jobs.writes.guard
    results = {}

    @contextmanager
    def observe_guard(book_id):
        if entered.is_set():
            attempting.set()
        with original_guard(book_id):
            yield

    def move(path):
        if entered.is_set():
            attempting.set()
        entered.set()
        if not release.wait(10):
            raise RuntimeError("Trash was not released")
        shutil.move(path, tmp_path / "trashed")

    def request(name, method, path, body=None):
        results[name] = web.call(method, path, body).status_code
        if name == "stale":
            attempting.set()

    monkeypatch.setattr(library, "move_to_trash", move)
    monkeypatch.setattr(web.server.app.jobs.writes, "guard", observe_guard)
    deletion = threading.Thread(target=request, args=("delete", "DELETE", f"books/{book}"))
    deletion.start()
    try:
        assert entered.wait(5)
        path = f"books/{book}" + (f"/{suffix}" if suffix else "")
        stale = threading.Thread(target=request, args=("stale", method, path, body))
        stale.start()
        assert attempting.wait(5), "The second request did not reach the server"
    finally:
        release.set()
        deletion.join(10)
    stale.join(10)
    assert not deletion.is_alive() and not stale.is_alive()
    assert results == {"delete": 200, "stale": 404}
    assert not entry.dir.exists()
    assert (tmp_path / "trashed" / "meta.json").is_file()
