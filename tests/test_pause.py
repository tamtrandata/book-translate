"""Intent: the owner can pause and stop a translation (captain's words: "sẽ có trường hợp tôi đang dịch thì muốn dừng
lại, hãy thêm nút tạm dừng và dừng hẳn vào chương trình này"), with the behaviour of the approved plan DISS-39.
The layout engine is tests/webfixtures.FakeEngine and the provider the local stand-in; tests/test_e2e_pause.py
pauses and stops BabelDOC itself."""
import os
import signal
import subprocess
import sys
import threading
import time

import httpx
import pytest

from booktrans import book as bk
from booktrans.providers import ClaudePlanProvider, DeepSeekProvider
from booktrans.providers.base import ProviderInterrupted
from booktrans.web.library import Library
from booktrans.web.server import App, LocalServer
from test_web import Client, book, pdf, translate, web  # noqa: F401  (fixtures)
from webfixtures import FakeEngine, seed_accepted_sample

PARAGRAPHS = 5  # what webfixtures.PAGE_TEXTS holds, each sent as one request


def until(condition, what: str, seconds: float = 30.0):
    deadline = time.monotonic() + seconds
    while not (value := condition()):
        assert time.monotonic() < deadline, f"never happened: {what}"
        time.sleep(0.02)
    return value


def state_of(web, job_id: str) -> str:
    return web.ok("GET", f"jobs/{job_id}")["state"]


def texts(web, job_id: str) -> list[str]:
    return [line["text"] for line in web.ok("GET", f"jobs/{job_id}")["log"]["lines"]]


@pytest.fixture
def held(monkeypatch):
    """Every send waits here until `open()`, so a test presses a button while paragraphs are in flight."""

    class Held:
        def __init__(self):
            self.arrived = 0
            self._open = threading.Event()
            self._lock = threading.Lock()

        def open(self):
            self._open.set()

    gate = Held()
    plain = httpx.Client.post

    def post(self, url, **kwargs):
        if str(url).endswith("/chat/completions"):
            with gate._lock:
                gate.arrived += 1
            assert gate._open.wait(30)
        return plain(self, url, **kwargs)

    monkeypatch.setattr(httpx.Client, "post", post)
    yield gate
    gate.open()


@pytest.fixture
def sending(web, book, held):
    """A running translation with its four workers each holding a paragraph; the fifth paragraph is not sent yet."""
    seed_accepted_sample(web, book)
    web.ok("PUT", f"books/{book}/settings", {"mode": "full", "max_usd": 5})
    job = web.ok("POST", f"books/{book}/translate")["id"]
    until(lambda: held.arrived == 4, "four paragraphs in flight")
    yield job
    held.open()
    for running in web.server.app.jobs.running():
        running.control.stop()


def entry_of(web, book):
    return web.server.app.library.get(book)


def state_file(web, book):
    return entry_of(web, book).book.work / "run-state.json"


# -- while paragraphs are being sent -------------------------------------------------------------------

def test_a_pause_waits_for_the_paragraphs_in_flight_and_sends_nothing_new_until_resumed(web, book, standin, held, sending):
    web.ok("POST", f"jobs/{sending}/pause")
    pausing = web.ok("GET", f"jobs/{sending}")
    assert (pausing["state"], pausing["waiting"]) == ("pausing", 4)
    assert not state_file(web, book).exists()

    held.open()
    until(lambda: state_of(web, sending) == "paused", "the run settles")
    paused = web.ok("GET", f"jobs/{sending}")
    assert len(standin.chat_requests()) == 4 and held.arrived == 4
    assert (paused["done"], paused["total"], paused["waiting"]) == (4, PARAGRAPHS, 0)
    assert paused["paused"]["spent"] == pytest.approx(web.ok("GET", f"books/{book}")["spent_usd"])
    assert paused["paused"]["spent"] > 0 and state_file(web, book).exists()
    assert texts(web, sending)[-1] == f"Tạm dừng · 4/5 đoạn · ${paused['paused']['spent']:.4f}"

    web.ok("POST", f"jobs/{sending}/resume")
    web.server.app.jobs.wait_idle()
    done = web.ok("GET", f"jobs/{sending}")
    assert done["state"] == "done", done
    sent = [r["body"]["messages"][-1]["content"] for r in standin.chat_requests()]
    assert len(sent) == len(set(sent)) == PARAGRAPHS
    assert "Tiếp tục" in texts(web, sending) and not state_file(web, book).exists()


def test_stop_while_sending_keeps_what_was_paid_for_and_builds_nothing(web, book, standin, held, sending):
    work = entry_of(web, book).book.work
    (work / "translations.json").write_text('{"from": "an earlier complete run"}')
    web.ok("POST", f"jobs/{sending}/cancel")
    held.open()
    web.server.app.jobs.wait_idle()

    job = web.ok("GET", f"jobs/{sending}")
    assert (job["state"], job["message"]) == ("cancelled", "Đã dừng. Phần đã dịch được giữ lại; bấm Bắt đầu dịch để làm tiếp.")
    assert texts(web, sending)[-1] == "Dừng hẳn · Phần đã dịch được giữ lại; bấm Bắt đầu dịch để làm tiếp."
    assert len(standin.chat_requests()) == 4
    assert (work / "translations.json").read_text() == '{"from": "an earlier complete run"}'
    assert not (work / "flags.json").exists() and FakeEngine.renders == []

    again = translate(web, book, mode="full", max_usd=5)
    assert (again["state"], again["result"]["cache_hits"], again["result"]["requests"]) == ("done", 4, 1)


def test_stop_while_paused_ends_the_run_and_removes_the_saved_pause(web, book, standin, held, sending):
    web.ok("POST", f"jobs/{sending}/pause")
    held.open()
    until(lambda: state_of(web, sending) == "paused", "the run settles")
    web.ok("POST", f"jobs/{sending}/cancel")
    web.server.app.jobs.wait_idle()
    assert state_of(web, sending) == "cancelled" and not state_file(web, book).exists()
    assert len(standin.chat_requests()) == 4


def test_a_send_that_fails_after_pause_is_not_retried_and_goes_out_once_more_on_resume(web, book, standin, held, sending):
    standin.fail_next = [503]
    web.ok("POST", f"jobs/{sending}/pause")
    held.open()
    until(lambda: state_of(web, sending) == "paused", "the run settles")
    assert len(standin.chat_requests()) == 4  # the failed one among them, without a second try

    web.ok("POST", f"jobs/{sending}/resume")
    web.server.app.jobs.wait_idle()
    done = web.ok("GET", f"jobs/{sending}")
    assert (done["state"], done["result"]["flagged"], done["result"]["replaced"]) == ("done", 0, PARAGRAPHS), done
    sent = [r["body"]["messages"][-1]["content"] for r in standin.chat_requests()]
    failed = sent[:4]
    assert len(sent) == PARAGRAPHS + 1 and len(set(sent)) == PARAGRAPHS
    assert sum(sent.count(text) == 2 for text in set(failed)) == 1


def test_a_send_that_fails_after_stop_is_not_flagged(web, book, standin, held, sending):
    standin.fail_next = [503]
    web.ok("POST", f"jobs/{sending}/cancel")
    held.open()
    web.server.app.jobs.wait_idle()
    assert state_of(web, sending) == "cancelled"
    assert len(standin.chat_requests()) == 4
    assert not [t for t in texts(web, sending) if "Lỗi nhà cung cấp" in t]


def test_a_backoff_already_under_way_ends_when_the_owner_presses():
    attempts, pressed = [], threading.Event()

    def answer(request):
        attempts.append(request)
        threading.Timer(0.3, pressed.set).start()
        raise httpx.ConnectError("connection reset", request=request)

    provider = DeepSeekProvider(api_key="k", client=httpx.Client(transport=httpx.MockTransport(answer)))
    provider._backoff = 600  # far longer than the test may run
    provider.holding = pressed.is_set
    with pytest.raises(ProviderInterrupted):
        provider.complete("system", "user")
    assert len(attempts) == 1


def test_a_claude_call_that_fails_while_the_run_is_on_hold_is_an_interruption(tmp_path):
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\necho 'overloaded' >&2\nexit 1\n")
    fake.chmod(0o755)
    provider = ClaudePlanProvider(executable=str(fake))
    provider.holding = lambda: True
    with pytest.raises(ProviderInterrupted, match="overloaded"):
        provider.complete("system", "user")


# -- while the PDF is built --------------------------------------------------------------------------

def outputs_of(web, book) -> dict:
    entry = entry_of(web, book)
    files = [*sorted(entry.out.iterdir()), entry.book.work / "layout-report.json"]
    return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in files}


def press_during(monkeypatch, owner, name: str, press):
    plain = getattr(owner, name)

    def step(*args, **kwargs):
        value = plain(*args, **kwargs)
        press()
        return value

    monkeypatch.setattr(owner, name, step)


STEPS = [(FakeEngine, "render"), (bk, "find_line_defects"), (bk, "write_layout_report"),
         (bk, "export_print"), (bk, "export_side_by_side")]


@pytest.mark.parametrize("owner,name", STEPS, ids=[name for _, name in STEPS])
def test_stop_during_any_step_of_the_build_leaves_the_previous_files_as_they_were(web, book, monkeypatch, owner, name):
    layout = "side-by-side" if name == "export_side_by_side" else "print"
    assert translate(web, book, mode="bilingual", layout=layout, max_usd=5)["state"] == "done"
    before = outputs_of(web, book)
    jobs = web.server.app.jobs
    press_during(monkeypatch, owner, name, lambda: jobs.running()[0].control.stop())

    job = translate(web, book, max_usd=5)
    assert (job["state"], job["message"]) == ("cancelled", "Đã dừng. Bản dịch mới chưa dựng PDF; bấm Bắt đầu dịch để dựng, không tốn tiền dịch.")
    assert outputs_of(web, book) == before


@pytest.mark.parametrize("owner,name,not_yet", [(FakeEngine, "render", "Đo bố cục"), (bk, "find_line_defects", "Đo bố cục"),
                                                (bk, "write_layout_report", "Xuất sách in song ngữ")],
                         ids=["render", "find_line_defects", "write_layout_report"])
def test_pause_during_a_step_of_the_build_takes_effect_before_the_next_one(web, book, monkeypatch, owner, name, not_yet):
    jobs = web.server.app.jobs
    seed_accepted_sample(web, book)
    press_during(monkeypatch, owner, name, lambda: jobs.running()[0].control.pause())
    web.ok("PUT", f"books/{book}/settings", {"mode": "bilingual", "layout": "print", "max_usd": 5})
    job = web.ok("POST", f"books/{book}/translate")["id"]
    try:
        until(lambda: state_of(web, job) == "paused", "the run settles")
        assert not [t for t in texts(web, job) if t.startswith(not_yet)]
        assert web.ok("GET", f"books/{book}")["files"] == []
        web.ok("POST", f"jobs/{job}/resume")
        jobs.wait_idle()
        assert state_of(web, job) == "done"
        assert web.ok("GET", f"books/{book}")["files"] == ["alice.en-vi.print.pdf", "alice.vi.pdf"]
    finally:
        for running in jobs.running():
            running.control.stop()


# -- what a paused run holds, and what it leaves for the next server -----------------------------------

def test_other_work_is_refused_by_the_name_of_the_paused_book(web, book, held, sending, tmp_path):
    web.ok("POST", f"jobs/{sending}/pause")
    held.open()
    until(lambda: state_of(web, sending) == "paused", "the run settles")
    for path, body in [(f"books/{book}/translate", {}), (f"books/{book}/glossary-extract", {}),
                       (f"books/{book}/trial", {"models": ["deepseek:deepseek-flash", "deepseek:deepseek-v4-pro"], "pages": "1"})]:
        r = web.call("POST", path, body)
        assert (r.status_code, r.json()["error"]) == (409, "Sách «alice» đang tạm dừng: bấm Tiếp tục hoặc Dừng hẳn trước."), path
    assert [j["state"] for j in web.ok("GET", "state")["busy"]] == ["paused"]


@pytest.fixture
def restart(web):
    """Ends the first app as a server shutdown does and serves the same library from a new one."""
    servers = []

    def make() -> Client:
        first = web.server.app
        first.close()
        first.jobs.wait_idle()
        server = LocalServer(App(Library(first.library.root), engine_factory=FakeEngine), 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return Client(server)

    yield make
    for server in servers:
        server.app.close()
        server.app.jobs.wait_idle()
        server.shutdown()
        server.server_close()


@pytest.fixture
def paused_while_sending(web, book, held):
    web.ok("PUT", f"books/{book}/glossary", {"approved": True, "entries": [
        {"kind": "name", "source": "Cheshire", "target": "Mèo Cheshire"}]})
    seed_accepted_sample(web, book)
    web.ok("PUT", f"books/{book}/settings", {"mode": "full", "max_usd": 5})
    job = web.ok("POST", f"books/{book}/translate")["id"]
    until(lambda: held.arrived == 4, "four paragraphs in flight")
    web.ok("POST", f"jobs/{job}/pause")
    held.open()
    until(lambda: state_of(web, job) == "paused", "the run settles")


def test_a_paused_run_is_still_paused_on_the_next_server(web, book, paused_while_sending, restart):
    after = restart()
    shown = after.ok("GET", f"books/{book}")["job"]
    assert (shown["id"], shown["state"], shown["stage"], shown["done"], shown["total"]) == (None, "paused", "Dịch", 4, PARAGRAPHS)
    assert shown["paused"]["spent"] > 0
    assert [j["book"] for j in after.ok("GET", "state")["busy"]] == [book]
    r = after.call("POST", f"books/{book}/translate")
    assert (r.status_code, r.json()["error"]) == (409, "Sách «alice» đang tạm dừng: bấm Tiếp tục hoặc Dừng hẳn trước.")
    assert after.call("DELETE", f"books/{book}").status_code == 409


def test_resume_on_the_next_server_uses_the_settings_and_glossary_of_the_start(web, book, standin, paused_while_sending, restart):
    after = restart()
    after.ok("PUT", f"books/{book}/settings", {"model": "deepseek:deepseek-v4-pro", "mode": "bilingual"})
    after.ok("PUT", f"books/{book}/glossary", {"approved": True, "entries": [
        {"kind": "name", "source": "Cheshire", "target": "Miêu Cheshire"}]})
    job = after.ok("POST", f"books/{book}/resume")["id"]
    after.server.app.jobs.wait_idle()

    done = after.ok("GET", f"jobs/{job}")
    assert (done["state"], done["result"]["requests"], done["result"]["cache_hits"]) == ("done", 1, 4), done
    bodies = [r["body"] for r in standin.chat_requests()]
    assert len(bodies) == PARAGRAPHS and {b["model"] for b in bodies} == {bodies[0]["model"]}
    assert "pro" not in bodies[-1]["model"] and "Miêu Cheshire" not in str(bodies)
    assert after.ok("GET", f"books/{book}")["files"] == ["alice.vi.pdf"]  # the mode of the start: full
    lines = [line["text"] for line in done["log"]["lines"]]
    assert lines[0].startswith("Bắt đầu dịch") and "Tiếp tục sau khi mở lại máy chủ" in lines
    saved = (entry_of(web, book).book.work / "run-log.txt").read_text()
    assert "\tBắt đầu dịch" in saved and "\tTiếp tục sau khi mở lại máy chủ\n" in saved
    assert not state_file(web, book).exists()


def test_stop_on_the_next_server_releases_the_machine(web, book, standin, paused_while_sending, restart):
    after = restart()
    job = after.ok("POST", f"books/{book}/stop")["id"]
    after.server.app.jobs.wait_idle()
    done = after.ok("GET", f"jobs/{job}")
    assert done["state"] == "cancelled"
    assert done["log"]["lines"][-1]["text"] == "Dừng hẳn · Phần đã dịch được giữ lại; bấm Bắt đầu dịch để làm tiếp."
    assert not state_file(web, book).exists() and len(standin.chat_requests()) == 4
    fresh = after.ok("POST", f"books/{book}/translate")["id"]
    after.server.app.jobs.wait_idle()
    assert after.ok("GET", f"jobs/{fresh}")["result"]["cache_hits"] == 4


def test_a_build_paused_before_a_restart_is_built_again_without_sending_anything(web, book, standin, monkeypatch, restart):
    jobs = web.server.app.jobs
    standin.fail_next = [400]  # one paragraph the provider refused: it is not in the cache
    plain = FakeEngine.render

    def render(self, *args, **kwargs):
        plain(self, *args, **kwargs)
        self.control.pause()
        self.control.checkpoint()

    monkeypatch.setattr(FakeEngine, "render", render)
    seed_accepted_sample(web, book)
    web.ok("PUT", f"books/{book}/settings", {"mode": "full", "max_usd": 5})
    job = web.ok("POST", f"books/{book}/translate")["id"]
    until(lambda: state_of(web, job) == "paused", "the run settles")
    sent = len(standin.chat_requests())

    after = restart()
    monkeypatch.setattr(FakeEngine, "render", plain)
    assert after.ok("GET", f"books/{book}")["job"]["stage"] == "Dựng PDF"
    resumed = after.ok("POST", f"books/{book}/resume")["id"]
    after.server.app.jobs.wait_idle()
    assert after.ok("GET", f"jobs/{resumed}")["state"] == "done"
    assert len(standin.chat_requests()) == sent
    assert after.ok("GET", f"books/{book}")["files"] == ["alice.vi.pdf"]


# -- a BabelDOC process left behind by a server that died ----------------------------------------------

def alive(pid: int) -> bool:
    found = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(found) and not found.startswith("Z")


def orphan(*argv: str) -> int:
    """A sleeping process with `argv` on its command line, leading its own group, whose parent has exited."""
    program = [sys.executable, "-c", "import time; time.sleep(120)", *argv]
    launcher = ("import subprocess, sys; "
                "print(subprocess.Popen(sys.argv[1:], process_group=0, stdout=subprocess.DEVNULL, "
                "stderr=subprocess.DEVNULL).pid)")
    out = subprocess.run([sys.executable, "-c", launcher, *program], capture_output=True, text=True, check=True)
    return int(out.stdout)


@pytest.mark.skipif(sys.platform != "darwin", reason="an orphan's parent is pid 1 on macOS; Linux may use a subreaper")
def test_a_frozen_worker_left_by_a_dead_server_is_killed_at_startup(web, book):
    work = entry_of(web, book).book.work
    pid = orphan("booktrans.engine.babeldoc_worker", str(work / "job-render.json"))
    try:
        os.kill(pid, signal.SIGSTOP)
        (work / "babeldoc.pid").write_text(str(pid))
        App(web.server.app.library, engine_factory=FakeEngine)
        until(lambda: not alive(pid), "the worker is gone", seconds=5)
        assert not (work / "babeldoc.pid").exists()
    finally:
        if alive(pid):
            os.kill(pid, signal.SIGKILL)


def test_a_process_that_took_over_the_saved_pid_is_left_alone(web, book):
    work = entry_of(web, book).book.work
    pid = orphan("something-else-entirely")
    try:
        (work / "babeldoc.pid").write_text(str(pid))
        App(web.server.app.library, engine_factory=FakeEngine)
        assert alive(pid) and not (work / "babeldoc.pid").exists()
    finally:
        os.kill(pid, signal.SIGKILL)


def test_a_worker_whose_server_is_still_running_is_left_alone(web, book):
    work = entry_of(web, book).book.work
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)",
                             "booktrans.engine.babeldoc_worker", str(work / "job-render.json")], process_group=0)
    try:
        (work / "babeldoc.pid").write_text(str(proc.pid))
        App(web.server.app.library, engine_factory=FakeEngine)
        assert proc.poll() is None and (work / "babeldoc.pid").exists()
    finally:
        proc.kill()
        proc.wait()


def test_closing_the_control_kills_a_frozen_process_and_releases_its_waiting_thread():
    """Server exit (plan DISS-39: a frozen process is killed when the server exits)."""
    from booktrans.control import RunControl

    control = RunControl()
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], process_group=0)
    left = threading.Event()

    def hold():
        with control.process(proc):
            proc.wait()
        left.set()

    thread = threading.Thread(target=hold, daemon=True)
    thread.start()
    try:
        until(lambda: control._process is proc, "the control holds the process")
        control.pause()
        until(lambda: subprocess.run(["ps", "-o", "stat=", "-p", str(proc.pid)], capture_output=True,
                                     text=True).stdout.startswith("T"), "the process is frozen")
        control.close()
        until(left.is_set, "the waiting thread is released", seconds=5)
        assert proc.returncode == -signal.SIGKILL
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
        thread.join(5)


def test_the_work_clock_stands_still_while_paused():
    """Estimates and durations must not count a night's pause (review finding eta-after-pause)."""
    from booktrans.control import RunControl

    control = RunControl()
    start = control.clock()
    control.pause()
    time.sleep(0.3)
    during = control.clock()
    control.resume()
    time.sleep(0.1)
    end = control.clock()
    assert during - start < 0.1
    assert 0.1 <= end - start < 0.25


@pytest.mark.parametrize("press", ["pause", "stop"])
def test_a_press_just_as_the_build_exits_is_not_lost(monkeypatch, press):
    """macOS answers EPERM for a group whose only member has exited unreaped (review finding signal-eperm)."""
    from booktrans.control import RunControl

    control = RunControl()
    proc = subprocess.Popen([sys.executable, "-c", "pass"], process_group=0)
    control._process = proc

    def refused(pgid, sig):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "killpg", refused)
    getattr(control, press)()
    proc.wait()
    assert control.holding()
    assert control.stopped == (press == "stop")


def test_a_stop_pressed_while_paragraphs_are_in_flight_says_stopping(web, book, held, sending):
    """Review finding stop-shows-running: the page must not read "running" with a Pause button that does nothing."""
    before = web.ok("GET", f"jobs/{sending}")
    assert before["stopping"] is False
    web.ok("POST", f"jobs/{sending}/cancel")
    after = web.ok("GET", f"jobs/{sending}")
    assert (after["state"], after["stopping"], after["waiting"]) == ("running", True, 4)
    held.open()
    until(lambda: web.ok("GET", f"jobs/{sending}")["state"] == "cancelled", "the run ends")
    assert web.ok("GET", f"jobs/{sending}")["stopping"] is False


def test_a_stop_after_a_pause_does_not_count_the_pause_as_work():
    """Review finding clock-after-stop: pausing, then pressing stop, must keep the pause out of the job's seconds."""
    from booktrans.web.jobs import Job

    job = Job("translate", None)
    job.control.pause()
    time.sleep(0.3)
    job.control.stop()
    assert job.worked() < 0.1
