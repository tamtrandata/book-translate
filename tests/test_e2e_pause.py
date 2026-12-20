"""Intent: pause and stop reach the PDF build (approved plan DISS-39: "Tạm dừng đóng băng BabelDOC; Dừng hẳn tắt nó trong
vòng 1 giây; PDF cũ giữ nguyên"; a frozen process is killed when the server exits). Real BabelDOC on Alice A5 pages
4-6, real server, stand-in provider. Needs BabelDOC's model files and ~1.5 GB memory; run with: pytest -m e2e"""
import os
import re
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

from booktrans import book as bk
from booktrans import sample
from booktrans.web.library import Library
from booktrans.web.server import App, LocalServer

pytestmark = pytest.mark.e2e
FIXTURE = Path("tests/fixtures/alice-a5-p4-6.pdf").resolve()


def until(condition, what: str, seconds: float = 180.0):
    deadline = time.monotonic() + seconds
    while not (value := condition()):
        assert time.monotonic() < deadline, f"never happened: {what}"
        time.sleep(0.05)
    return value


def process_state(pid: int) -> str:
    return subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def group_members(pgid: int) -> list[str]:
    rows = subprocess.run(["ps", "-axo", "pid=,pgid=,stat="], capture_output=True, text=True, check=True).stdout
    return [r for r in rows.splitlines() if r.split()[1] == str(pgid) and not r.split()[2].startswith("Z")]


class Booktrans:
    def __init__(self, url: str):
        token = re.search(r'booktrans-token" content="([^"]+)"', httpx.get(url + "/").text).group(1)
        self.http = httpx.Client(base_url=url + "/api/", timeout=30, headers={"X-Booktrans-Token": token})
        self.book = ""

    def call(self, method: str, path: str, **kwargs):
        r = self.http.request(method, path, **kwargs)
        assert r.status_code == 200, (r.status_code, r.text)
        return r.json()

    def job(self) -> dict:
        return self.call("GET", f"books/{self.book}")["job"]

    def open_book(self):
        self.book = self.call("POST", "books?name=alice.pdf&pair=en-vi", content=FIXTURE.read_bytes())["id"]
        until(lambda: self.job()["state"] == "done", "the book is read")
        self.call("PUT", f"books/{self.book}/settings", json={"mode": "bilingual", "layout": "print", "max_usd": 5})

    def start(self) -> str:
        return self.call("POST", f"books/{self.book}/translate")["id"]

    def finish(self, job: str) -> dict:
        done = until(lambda: (j := self.call("GET", f"jobs/{job}"))["state"] not in ("running", "pausing", "paused") and j,
                     "the run ends")
        return done

    def freeze_the_build(self, job: str, work: Path) -> int:
        """Pause once BabelDOC reports progress; returns the frozen worker's pid."""
        def reporting():
            j = self.call("GET", f"jobs/{job}")
            assert j["state"] == "running", j
            return j["stage"] == "Dựng PDF" and j["log"]["live"] and (work / "babeldoc.pid").exists()

        until(reporting, "BabelDOC reports progress")
        pid = int((work / "babeldoc.pid").read_text())
        self.call("POST", f"jobs/{job}/pause")
        until(lambda: self.call("GET", f"jobs/{job}")["state"] == "paused", "the run settles", seconds=10)
        return pid


def seed_accepted_sample(entry) -> None:
    """Marks one page as an already accepted sample so these BabelDOC tests start the full run directly."""
    out = sample.out_dir(entry.dir)
    out.mkdir(parents=True, exist_ok=True)
    bk._slice(entry.book, "1", sample.pdf_path(entry.book, out))
    fp = sample.fingerprint(entry.book, entry.meta["settings"], 1)
    sample.write_state(entry.book, {
        "pages": 1, "status": "done", "done": True, "accepted": True,
        "fingerprint": fp, "accepted_fingerprint": fp, "cost_usd": 0.0, "flagged": 0})


@pytest.fixture
def served(tmp_path, standin, monkeypatch):
    monkeypatch.setenv("BOOKTRANS_DEEPSEEK_URL", standin.url)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "stand-in-key")
    standin.keep_words = {"Alice", "ALICE", "Rabbit", "Duchess"}
    server = LocalServer(App(Library(tmp_path / "library")), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = Booktrans(server.url)
    client.open_book()
    seed_accepted_sample(server.app.library.get(client.book))
    entry = server.app.library.get(client.book)
    yield client, entry
    server.app.close()
    server.app.jobs.wait_idle()
    server.shutdown()
    server.server_close()


def test_a_paused_build_is_frozen_and_resumes_into_the_same_book(served):
    client, entry = served
    plain = client.finish(client.start())
    assert plain["state"] == "done", plain
    mono = entry.book.mono_path(entry.out)
    with pymupdf.open(mono) as d:
        unpaused = [p.get_text() for p in d]

    job = client.start()
    pid = client.freeze_the_build(job, entry.book.work)
    assert process_state(pid).startswith("T")
    seq = client.call("GET", f"jobs/{job}")["log"]["seq"]
    time.sleep(5)  # the fact under test is that nothing happens in this time
    assert client.call("GET", f"jobs/{job}")["log"]["seq"] == seq
    assert process_state(pid).startswith("T")

    client.call("POST", f"jobs/{job}/resume")
    done = client.finish(job)
    assert done["state"] == "done", done
    with pymupdf.open(mono) as d:
        assert [p.get_text() for p in d] == unpaused


@pytest.mark.parametrize("frozen", [False, True], ids=["building", "frozen"])
def test_stop_kills_the_build_and_leaves_the_previous_files(served, frozen):
    client, entry = served
    assert client.finish(client.start())["state"] == "done"
    files = [*sorted(entry.out.iterdir()), entry.book.work / "layout-report.json"]
    before = {p.name: p.read_bytes() for p in files}

    job = client.start()
    work = entry.book.work
    if frozen:
        pid = client.freeze_the_build(job, work)
    else:
        until(lambda: client.call("GET", f"jobs/{job}")["log"]["live"] and (work / "babeldoc.pid").exists(),
              "BabelDOC reports progress")
        pid = int((work / "babeldoc.pid").read_text())
    client.call("POST", f"jobs/{job}/cancel")
    until(lambda: not group_members(pid), "BabelDOC and what it started are gone", seconds=1)

    done = client.finish(job)
    assert done["state"] == "cancelled", done
    after = [*sorted(entry.out.iterdir()), work / "layout-report.json"]
    assert {p.name: p.read_bytes() for p in after} == before
    assert not (work / "babeldoc.pid").exists()


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP], ids=["ctrl-c", "sigterm", "terminal-closed"])
@pytest.mark.parametrize("stage", ["building", "sending"])
# While building, the operating system also ends a stopped, orphaned process group, so that case proves the
# outcome, not that App.close did it (test_pause.py owns the kill by RunControl.close). While sending, only
# App.close releases the paused workers: without it the interpreter waits for them for ever.
def test_a_server_that_exits_leaves_no_frozen_build_and_stays_paused(tmp_path, standin, sig, stage):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "BOOKTRANS_HOME": str(tmp_path / "home"), "BOOKTRANS_DEEPSEEK_URL": standin.url,
           "DEEPSEEK_API_KEY": "stand-in-key"}
    server = subprocess.Popen([sys.executable, "-m", "booktrans.cli", "serve", "--no-browser", "--port", str(port)],
                              env=env, stdout=subprocess.DEVNULL)
    pid = None
    try:
        url = f"http://127.0.0.1:{port}"

        def up():
            try:
                return httpx.get(url + "/").status_code == 200
            except httpx.ConnectError:
                return False

        until(up, "the server answers", seconds=30)
        client = Booktrans(url)
        client.open_book()
        library = Library(tmp_path / "home" / "library")
        seed_accepted_sample(library.get(client.book))
        work = tmp_path / "home" / "library" / client.book.split("~")[0] / "work"  # a book id is its folder name, ~, its generation
        if stage == "building":
            pid = client.freeze_the_build(client.start(), work)
            assert process_state(pid).startswith("T")
        else:
            standin.delay = 1.0
            job = client.start()
            until(lambda: standin.chat_requests(), "a paragraph is sent")
            client.call("POST", f"jobs/{job}/pause")
            until(lambda: client.call("GET", f"jobs/{job}")["state"] == "paused", "the run settles", seconds=30)

        server.send_signal(sig)
        assert server.wait(timeout=15) == 0
        if pid:
            until(lambda: not group_members(pid), "the frozen BabelDOC is gone", seconds=5)
        assert (work / "run-state.json").exists()
        assert "Lỗi" not in (work / "run-log.txt").read_text()
    finally:
        if server.poll() is None:
            server.kill()
            server.wait()
        if pid and group_members(pid):
            os.killpg(pid, signal.SIGKILL)


def test_a_server_started_under_nohup_keeps_running_when_the_terminal_closes(tmp_path, standin):
    """The main branch ignores SIGHUP when it was started that way (review finding sighup-overrides-nohup)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "BOOKTRANS_HOME": str(tmp_path / "home")}
    server = subprocess.Popen([sys.executable, "-m", "booktrans.cli", "serve", "--no-browser", "--port", str(port)],
                              env=env, stdout=subprocess.DEVNULL,
                              preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
    try:
        until(lambda: httpx.get(f"http://127.0.0.1:{port}/").status_code == 200 if _listening(port) else False,
              "the server answers", seconds=30)
        server.send_signal(signal.SIGHUP)
        time.sleep(1)
        assert server.poll() is None
    finally:
        server.kill()
        server.wait()


def _listening(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0
