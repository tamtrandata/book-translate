"""Intent: two different books are read and built at the same time and each comes out as it does alone (captain's words:
"cho phép dịch cùng 1 lúc nhiều sách khác nhau"; approved plan DISS-54). Real BabelDOC on Alice A5 pages 4-6 and Think
Bayes pages 20-21, real server, stand-in provider. Needs BabelDOC's model files and ~3 GB memory; run with: pytest -m e2e"""
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pymupdf
import pytest

from booktrans.turns import Turns
from booktrans.web.library import Library
from booktrans.web.server import App, LocalServer
from standin import pseudo_vi
from test_e2e_pause import Booktrans, group_members, process_state, seed_accepted_sample, until

pytestmark = pytest.mark.e2e
FIXTURES = {"alice": Path("tests/fixtures/alice-a5-p4-6.pdf").resolve(),
            "bayes": Path("tests/fixtures/think-bayes-formulas-p20-21.pdf").resolve()}
# A few words printed only in that book, as the stand-in provider translates them: they are in a PDF only if that
# book's own text was translated and built into it.
ONLY_IN = {"alice": "of having nothing to do", "bayes": "there are two bowls of cookies"}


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
        seed_accepted_sample(app.library.get(book))

    alone = {}
    for book in books:
        assert translate(app, http, [book]) == 1
        alone[book] = pages_of(app, book)
    assert [len(alone[book]) for book in books] == [3, 2]

    assert translate(app, http, books) == 2
    together = {book: pages_of(app, book) for book in books}
    for own, book in zip(FIXTURES, books):
        text = " ".join(" ".join(together[book]).split()).lower()
        for name, words in ONLY_IN.items():
            assert (pseudo_vi(words).lower() in text) == (name == own), f"{name}'s words, looked for in {own}"
    assert together == alone


# The operating system also ends a stopped, orphaned process group, so this proves the outcome (both books still paused,
# no process left), not that App.close did the kill; test_books_at_once.py owns that, with the server process alive.
def test_a_server_that_exits_with_two_builds_frozen_keeps_both_paused_and_leaves_no_process(tmp_path, standin):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "BOOKTRANS_HOME": str(tmp_path / "home"), "BOOKTRANS_DEEPSEEK_URL": standin.url,
           "DEEPSEEK_API_KEY": "stand-in-key"}
    # Two slots whatever memory this computer has; everything else is the command a person runs.
    serve = ("import sys; from booktrans.web import slots, server; server.physical_memory = lambda: 16 * 1024**3; "
             "from booktrans.cli import main; sys.exit(main())")
    server = subprocess.Popen([sys.executable, "-c", serve, "serve", "--no-browser", "--port", str(port)],
                              env=env, stdout=subprocess.DEVNULL)
    pids: list[int] = []
    try:
        url = f"http://127.0.0.1:{port}"

        def up():
            try:
                return httpx.get(url + "/").status_code == 200
            except httpx.ConnectError:
                return False

        until(up, "the server answers", seconds=30)
        clients = {name: Booktrans(url) for name in FIXTURES}
        for name, client in clients.items():
            client.book = client.call("POST", f"books?name={name}.pdf&pair=en-vi", content=FIXTURES[name].read_bytes())["id"]
        library = Library(tmp_path / "home" / "library")
        for client in clients.values():
            until(lambda: client.job()["state"] == "done", "the book is read")
            client.call("PUT", f"books/{client.book}/settings", json={"mode": "full", "max_usd": 5})
            seed_accepted_sample(library.get(client.book))

        jobs = {name: client.start() for name, client in clients.items()}
        works = {name: tmp_path / "home" / "library" / client.book.split("~")[0] / "work" for name, client in clients.items()}

        unfrozen = set(jobs)

        def both_frozen():
            # Each build is paused as soon as it has a process: a short one could otherwise end before the other starts.
            for name in sorted(unfrozen):
                j = clients[name].call("GET", f"jobs/{jobs[name]}")
                assert j["state"] == "running", (name, j)
                try:
                    pid = int((works[name] / "babeldoc.pid").read_text())
                except (FileNotFoundError, ValueError):
                    continue
                clients[name].call("POST", f"jobs/{jobs[name]}/pause")
                pids.append(pid)
                unfrozen.discard(name)
            return not unfrozen

        until(both_frozen, "both books have a BabelDOC process")
        for name, client in clients.items():
            until(lambda: client.call("GET", f"jobs/{jobs[name]}")["state"] == "paused", f"{name} settles", seconds=15)
        assert [process_state(pid)[:1] for pid in pids] == ["T", "T"]

        server.send_signal(signal.SIGTERM)
        assert server.wait(timeout=15) == 0
        until(lambda: not any(group_members(pid) for pid in pids), "both frozen BabelDOCs are gone", seconds=5)
        assert [(work / "run-state.json").exists() for work in works.values()] == [True, True]
    finally:
        if server.poll() is None:
            server.kill()
            server.wait()
        for pid in pids:
            if group_members(pid):
                os.killpg(pid, signal.SIGKILL)
