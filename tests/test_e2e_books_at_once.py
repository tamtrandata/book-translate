"""Intent: two different books are read and built at the same time and each comes out as it does alone (captain's words:
"cho phép dịch cùng 1 lúc nhiều sách khác nhau"; approved plan DISS-54). Real BabelDOC on Alice A5 pages 4-6 and Think
Bayes pages 20-21, real server, stand-in provider. Needs BabelDOC's model files and ~3 GB memory; run with: pytest -m e2e"""
import threading
import time
from pathlib import Path

import httpx
import pymupdf
import pytest

from booktrans.turns import Turns
from booktrans.web.library import Library
from booktrans.web.server import App, LocalServer

pytestmark = pytest.mark.e2e
FIXTURES = {"alice": Path("tests/fixtures/alice-a5-p4-6.pdf").resolve(),
            "bayes": Path("tests/fixtures/think-bayes-formulas-p20-21.pdf").resolve()}


@pytest.fixture
def served(tmp_path, standin, monkeypatch):
    monkeypatch.setenv("BOOKTRANS_DEEPSEEK_URL", standin.url)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "stand-in-key")
    standin.keep_words = {"Alice", "ALICE", "Rabbit", "Duchess"}
    app = App(Library(tmp_path / "library"))
    app.slots = Turns(2)  # what a 16 GB computer gets, whatever this one has
    server = LocalServer(app, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    http = httpx.Client(base_url=server.url + "/api/", timeout=30, headers={"X-Booktrans-Token": app.token})
    yield app, http
    app.close()
    app.jobs.wait_idle()
    server.shutdown()
    server.server_close()


def call(http, method: str, path: str, **kwargs):
    r = http.request(method, path, **kwargs)
    assert r.status_code == 200, (r.status_code, r.text)
    return r.json()


def finish(app, http, jobs: dict[str, str]) -> int:
    """Waits for the jobs (book id to job id) to end well; returns the most BabelDOC workers seen at once."""
    works = [app.library.get(book).book.work for book in jobs]
    most, deadline = 0, time.monotonic() + 600
    while True:
        most = max(most, sum((work / "babeldoc.pid").exists() for work in works))
        states = [call(http, "GET", f"jobs/{job}") for job in jobs.values()]
        if all(j["state"] != "running" for j in states):
            assert [j["state"] for j in states] == ["done"] * len(jobs), states
            return most
        assert time.monotonic() < deadline, states
        time.sleep(0.1)


def translate(app, http, books: list[str]) -> int:
    return finish(app, http, {book: call(http, "POST", f"books/{book}/translate")["id"] for book in books})


def pages_of(app, book: str) -> list[str]:
    entry = app.library.get(book)
    with pymupdf.open(entry.book.mono_path(entry.out)) as doc:
        return [page.get_text() for page in doc]


def test_two_books_go_through_babeldoc_side_by_side_into_their_own_pdfs(served):
    app, http = served
    books = [call(http, "POST", f"books?name={name}.pdf&pair=en-vi", content=path.read_bytes())["id"]
             for name, path in FIXTURES.items()]
    reading = {book: call(http, "GET", f"books/{book}")["job"]["id"] for book in books}
    assert finish(app, http, reading) == 2
    for book in books:
        call(http, "PUT", f"books/{book}/settings", json={"mode": "full", "max_usd": 5})

    alone = {}
    for book in books:
        assert translate(app, http, [book]) == 1
        alone[book] = pages_of(app, book)
    assert [len(alone[book]) for book in books] == [3, 2]
    assert alone[books[0]] != alone[books[1]][:len(alone[books[0]])]

    assert translate(app, http, books) == 2
    assert {book: pages_of(app, book) for book in books} == alone
