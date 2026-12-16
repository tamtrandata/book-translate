"""DISS-47: removal keeps a book's data in Trash and cannot race a final log write."""
import shutil
import threading
from pathlib import Path
from contextlib import contextmanager

import httpx
import pytest

from booktrans.web import library
from booktrans.web.jobs import Job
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
    assert reopened.json()["id"] == book
    assert web.ok("GET", f"books/{book}")["spent_usd"] == 0
    assert not (entry.out / "translated.pdf").exists()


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
