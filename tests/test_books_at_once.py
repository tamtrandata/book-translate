"""Intent: several books are worked on at the same time (captain's words: "cho phép dịch cùng 1 lúc nhiều sách khác
nhau"), with the behaviour of the approved plan DISS-54: one job per book, PDF builds share slots by memory, a pause or
stop reaches only its own book, and Claude plan calls share one limit. BabelDOC is tests/webfixtures.FakeEngine here;
tests/test_e2e_books_at_once.py runs it for real."""
import os
import threading
import time

import httpx
import pymupdf
import pytest

from booktrans.cache import Cache
from booktrans.control import RunControl, Stopped
from booktrans.engine import assets as booktrans_assets
from booktrans.engine import babeldoc_engine
from booktrans.languages import parse_pair
from booktrans.pdflock import one_at_a_time
from booktrans.providers.base import ProviderInterrupted
from booktrans.providers import claude_cli
from booktrans.translate import BookTranslator
from booktrans.turns import Turns
from booktrans.web.jobs import Busy, Job, Jobs
from booktrans.web.slots import SlottedEngine, slots_for
from test_pause import held, restart, state_of, until  # noqa: F401  (fixtures)
from test_web import book, pdf, web  # noqa: F401  (fixtures)
from webfixtures import FakeEngine, make_pdf

GIB = 1024**3


def upload(web, path) -> str:
    """Opens a book without waiting for it to be read, unlike Client.upload."""
    r = web.call("POST", f"books?name={path.name}&pair=en-vi", content=path.read_bytes(),
                 headers={"Content-Type": "application/pdf"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def open_book(web, tmp_path, name: str, text: str) -> str:
    book_id = upload(web, make_pdf(tmp_path / f"{name}.pdf", [[text]]))
    web.server.app.jobs.wait_idle()
    web.ok("PUT", f"books/{book_id}/settings", {"mode": "full", "max_usd": 5})
    return book_id


def start(web, book_id: str) -> str:
    return web.ok("POST", f"books/{book_id}/translate")["id"]


@pytest.fixture
def alice(web, book):
    web.ok("PUT", f"books/{book}/settings", {"mode": "full", "max_usd": 5})
    return book


@pytest.fixture
def other(web, tmp_path):
    return open_book(web, tmp_path, "other", "The Dormouse was sitting between them, fast asleep, and the other two were using it as a cushion.")


@pytest.fixture
def both(web, alice, other, held):
    """Both books translating, their paragraphs held in flight: four of Alice's five and the other book's one."""
    first = start(web, alice)
    until(lambda: held.arrived == 4, "four of Alice's paragraphs in flight")
    second = start(web, other)
    until(lambda: held.arrived == 5, "the other book's paragraph in flight beside them")
    yield first, second
    held.open()
    for running in web.server.app.jobs.running():
        running.control.stop()


def test_two_books_translate_at_the_same_time(web, alice, other, held, both):
    first, second = both
    jobs = [web.ok("GET", f"jobs/{j}") for j in both]
    assert [(j["state"], j["waiting"]) for j in jobs] == [("running", 4), ("running", 1)]
    assert {j["book"] for j in web.ok("GET", "state")["busy"]} == {alice, other}

    held.open()
    web.server.app.jobs.wait_idle()
    assert [state_of(web, first), state_of(web, second)] == ["done", "done"]
    assert web.ok("GET", f"books/{alice}")["files"] == ["alice.vi.pdf"]
    assert web.ok("GET", f"books/{other}")["files"] == ["other.vi.pdf"]


def test_a_pause_holds_only_its_own_book(web, alice, other, held, both):
    first, second = both
    web.ok("POST", f"jobs/{first}/pause")
    held.open()
    until(lambda: state_of(web, first) == "paused", "Alice settles")
    until(lambda: state_of(web, second) == "done", "the other book finishes")
    assert state_of(web, first) == "paused"

    again = start(web, other)
    until(lambda: state_of(web, again) == "done", "the other book runs again beside the paused one")
    assert web.call("POST", f"books/{alice}/translate").status_code == 409
    web.ok("POST", f"jobs/{first}/resume")
    until(lambda: state_of(web, first) == "done", "Alice finishes")


def test_a_stop_ends_only_its_own_book(web, alice, other, held, both):
    first, second = both
    web.ok("POST", f"jobs/{first}/cancel")
    held.open()
    web.server.app.jobs.wait_idle()
    assert [state_of(web, first), state_of(web, second)] == ["cancelled", "done"]
    assert web.ok("GET", f"books/{alice}")["files"] == []
    assert web.ok("GET", f"books/{other}")["files"] == ["other.vi.pdf"]


def test_only_the_book_being_worked_on_is_kept_from_the_trash(web, alice, other, held):
    job = start(web, alice)
    until(lambda: held.arrived == 4, "Alice is translating")
    assert web.call("DELETE", f"books/{alice}").status_code == 409
    assert web.call("DELETE", f"books/{other}").status_code == 200
    held.open()
    until(lambda: state_of(web, job) == "done", "Alice finishes")


def test_two_runs_paused_before_a_restart_are_both_waiting_on_the_next_server(web, alice, other, held, both, restart):
    for job in both:
        web.ok("POST", f"jobs/{job}/pause")
    held.open()
    until(lambda: [state_of(web, j) for j in both] == ["paused", "paused"], "both settle")

    after = restart()
    assert {(j["book"], j["state"]) for j in after.ok("GET", "state")["busy"]} == {(alice, "paused"), (other, "paused")}
    resumed = after.ok("POST", f"books/{other}/resume")["id"]
    after.server.app.jobs.wait_idle()
    assert after.ok("GET", f"jobs/{resumed}")["state"] == "done"
    assert after.ok("GET", f"books/{alice}")["job"]["state"] == "paused"


# -- the slots that PDF work shares --------------------------------------------------------------------

@pytest.mark.parametrize("memory,slots", [(4 * GIB, 1), (8 * GIB, 1), (16 * GIB, 2), (24 * GIB, 3), (64 * GIB, 3)])
def test_the_number_of_builds_at_once_follows_the_memory(memory, slots):
    assert slots_for(memory) == slots


@pytest.fixture
def three(web, tmp_path, monkeypatch):
    """Three read books whose PDF builds wait for the test, on a server with two slots."""
    ids = {name: open_book(web, tmp_path, name, f"This is the only paragraph of the book called {name}, long enough to be text.")
           for name in ("one", "two", "three")}
    web.server.app.slots = Turns(2)
    gates = {name: threading.Event() for name in ids}
    entered: list[str] = []
    plain = FakeEngine.render

    @one_at_a_time
    def first_page(pdf):
        with pymupdf.open(pdf) as doc:
            return " ".join(doc[0].get_text().split())

    def render(self, pdf, translations, out_pdf, work, *args, **kwargs):
        text = first_page(pdf)
        name = next(n for n in ids if f"called {n}," in text)
        entered.append(name)
        assert gates[name].wait(30)
        plain(self, pdf, translations, out_pdf, work, *args, **kwargs)

    monkeypatch.setattr(FakeEngine, "render", render)

    class Three:
        def __init__(self):
            self.ids, self.gates, self.entered, self.jobs = ids, gates, entered, {}

        def build(self, name):
            self.jobs[name] = start(web, ids[name])

        def job(self, name):
            return web.ok("GET", f"jobs/{self.jobs[name]}")

        def queued(self, name, behind):
            return until(lambda: sorted(self.job(name)["queued"] or []) == sorted(behind), f"{name} waits behind {behind}")

    yield Three()
    for running in web.server.app.jobs.running():
        running.control.stop()
    for gate in gates.values():
        gate.set()


def test_a_third_build_waits_for_a_slot_and_then_runs(web, three):
    three.build("one")
    until(lambda: three.entered == ["one"], "the first build runs")
    three.build("two")
    until(lambda: three.entered == ["one", "two"], "the second build runs beside it")
    three.build("three")
    three.queued("three", ["one", "two"])
    assert three.entered == ["one", "two"]
    assert "Chờ lượt dựng PDF · «one», «two» đang giữ suất" in [line["text"] for line in three.job("three")["log"]["lines"]]

    three.gates["one"].set()
    until(lambda: three.entered == ["one", "two", "three"], "the third build takes the freed slot")
    assert three.job("three")["queued"] is None
    for gate in three.gates.values():
        gate.set()
    web.server.app.jobs.wait_idle()
    assert [three.job(name)["state"] for name in three.ids] == ["done", "done", "done"]


def test_stop_reaches_a_build_that_is_still_waiting_for_its_slot(web, three):
    web.server.app.slots.limit = 1
    three.build("one")
    until(lambda: three.entered == ["one"], "the first build runs")
    three.build("two")
    three.queued("two", ["one"])

    web.ok("POST", f"jobs/{three.jobs['two']}/cancel")
    until(lambda: three.job("two")["state"] == "cancelled", "the waiting build ends while the slot is still taken")
    assert three.entered == ["one"]
    assert three.job("one")["state"] == "running"


def test_a_paused_build_in_the_queue_lets_the_one_behind_it_go_first(web, three):
    web.server.app.slots.limit = 1
    three.build("one")
    until(lambda: three.entered == ["one"], "the first build runs")
    three.build("two")
    three.queued("two", ["one"])
    three.build("three")
    three.queued("three", ["one"])

    web.ok("POST", f"jobs/{three.jobs['two']}/pause")
    three.gates["two"].set()
    three.gates["three"].set()
    three.gates["one"].set()
    until(lambda: three.job("three")["state"] == "done", "the book behind the paused one is built")
    assert "two" not in three.entered

    web.ok("POST", f"jobs/{three.jobs['two']}/resume")
    until(lambda: three.job("two")["state"] == "done", "the paused book is built after it is resumed")


def test_reading_a_book_waits_for_a_slot_too(web, tmp_path, monkeypatch):
    web.server.app.slots = Turns(1)
    gate, entered = threading.Event(), []
    plain = FakeEngine.extract

    def extract(self, *args, **kwargs):
        entered.append(1)
        assert gate.wait(30)
        return plain(self, *args, **kwargs)

    monkeypatch.setattr(FakeEngine, "extract", extract)
    try:
        upload(web, make_pdf(tmp_path / "first.pdf", [["The first book to be read has this single paragraph of text in it."]]))
        until(lambda: entered == [1], "the first book is being read")
        second = upload(web, make_pdf(tmp_path / "second.pdf", [["The second book to be read has another single paragraph of text."]]))

        def shown():
            job = web.ok("GET", f"books/{second}")["job"]
            assert job is None or job["state"] == "running", job
            return job and job["queued"] == ["first"]

        until(shown, "the second book waits behind the first")
        assert entered == [1]
    finally:
        gate.set()
    web.server.app.jobs.wait_idle()
    assert web.ok("GET", f"books/{second}")["prepared"] is True


def test_the_work_clock_stands_still_while_waiting_for_a_slot():
    control = RunControl()
    start_at = control.clock()
    with control.queued():
        time.sleep(0.3)
        during = control.clock()
    time.sleep(0.1)
    end = control.clock()
    assert during - start_at < 0.1
    assert 0.1 <= end - start_at < 0.25


def test_a_pause_inside_the_wait_for_a_slot_is_left_out_of_the_clock_once():
    control = RunControl()
    start_at = control.clock()
    with control.queued():
        control.pause()
        time.sleep(0.3)
        control.resume()
    time.sleep(0.1)
    assert 0.1 <= control.clock() - start_at < 0.25


# -- pause and stop around the wait, in every kind of job that waits ------------------------------------

@pytest.fixture
def one_slot(web):
    """One slot, taken by the test until it calls the returned function."""
    web.server.app.slots = slots = Turns(1)
    taken = slots.held("sách khác")
    taken.__enter__()
    released = []

    def release():
        if not released:
            released.append(1)
            taken.__exit__(None, None, None)

    yield release
    for running in web.server.app.jobs.running():
        running.control.stop()
    release()


@pytest.fixture
def translated(web, alice):
    start(web, alice)
    web.server.app.jobs.wait_idle()
    assert web.ok("GET", f"books/{alice}")["files"] == ["alice.vi.pdf"]
    return alice


TRIAL = {"models": ["deepseek:deepseek-flash", "deepseek:deepseek-v4-pro"], "pages": "1-2"}


def reread(web, book_id):
    return web.ok("POST", f"books/{book_id}/prepare")["id"]


def try_out(web, book_id):
    return web.ok("POST", f"books/{book_id}/trial", TRIAL)["id"]


def rebuild(web, book_id):
    return web.ok("POST", f"books/{book_id}/rebuild", {"page": 2})["id"]


@pytest.mark.parametrize("begin,method", [(reread, "extract"), (try_out, "extract"), (rebuild, "render")],
                         ids=["reading", "trial", "rebuild"])
def test_a_job_waiting_for_a_slot_can_be_paused_and_resumed(web, translated, monkeypatch, request, begin, method):
    if begin is reread:  # a book that is already read asks for no slot
        next(web.server.app.library.root.glob("*/work/paragraphs.json")).unlink()
    entered: list[int] = []
    plain = getattr(FakeEngine, method)

    def counted(self, *args, **kwargs):
        entered.append(1)
        return plain(self, *args, **kwargs)

    monkeypatch.setattr(FakeEngine, method, counted)
    release = request.getfixturevalue("one_slot")
    job = begin(web, translated)
    until(lambda: web.ok("GET", f"jobs/{job}")["queued"] == ["sách khác"], "the job waits for the slot")

    web.ok("POST", f"jobs/{job}/pause")
    until(lambda: state_of(web, job) == "paused", "the waiting job is paused")
    release()
    time.sleep(0.5)  # the fact under test is that a free slot does not start a paused job
    assert entered == []
    assert web.ok("GET", f"books/{translated}")["job"]["state"] == "paused"

    web.ok("POST", f"jobs/{job}/resume")
    until(lambda: state_of(web, job) == "done", "the job runs after Resume")
    assert entered


def test_a_trial_stopped_while_its_pages_are_read_sends_nothing_to_a_model(web, alice, standin, monkeypatch):
    reached, gate = threading.Event(), threading.Event()
    plain = FakeEngine.extract

    def extract(self, *args, **kwargs):
        reached.set()
        assert gate.wait(30)
        return plain(self, *args, **kwargs)

    monkeypatch.setattr(FakeEngine, "extract", extract)
    sent = len(standin.requests)
    try:
        job = try_out(web, alice)
        assert reached.wait(10)
        web.ok("POST", f"jobs/{job}/cancel")
    finally:
        gate.set()
    until(lambda: state_of(web, job) == "cancelled", "the trial ends as stopped")
    assert [r for r in standin.requests[sent:] if r["path"].endswith("/chat/completions")] == []


def test_a_rebuild_stopped_during_its_build_leaves_the_books_pdf_as_it_was(web, translated, monkeypatch):
    app = web.server.app
    mono = app.entry(translated).out / "alice.vi.pdf"
    before = mono.read_bytes()
    reached, gate = threading.Event(), threading.Event()
    plain = FakeEngine.render

    def render(self, *args, **kwargs):
        plain(self, *args, **kwargs)
        reached.set()
        assert gate.wait(30)

    monkeypatch.setattr(FakeEngine, "render", render)
    try:
        job = rebuild(web, translated)
        assert reached.wait(10)
        web.ok("POST", f"jobs/{job}/cancel")
    finally:
        gate.set()
    until(lambda: state_of(web, job) == "cancelled", "the rebuild ends as stopped")
    assert mono.read_bytes() == before


class PausedOnArrival(Turns):
    """Slots whose first taker is paused in the moment it gets its slot, before it has started anything."""

    def __init__(self, control):
        super().__init__(1)
        self.control, self.arrived = control, threading.Event()

    def held(self, name="", **how):
        inner = super().held(name, **how)
        if self.arrived.is_set() or name != "one":
            return inner
        outer = self

        class Arrival:
            def __enter__(self):
                inner.__enter__()
                outer.control.pause()
                outer.arrived.set()

            def __exit__(self, *exc):
                return inner.__exit__(*exc)

        return Arrival()


@pytest.mark.parametrize("end", ["resume", "stop"])
def test_a_pause_that_lands_with_the_slot_gives_the_slot_back_before_any_process_starts(tmp_path, monkeypatch, end):
    started = tmp_path / "started"
    stub = tmp_path / "python"
    stub.write_text(f"#!/bin/sh\ntouch '{started}'\n")
    stub.chmod(0o755)
    monkeypatch.setattr(babeldoc_engine.sys, "executable", str(stub))
    job = Job("prepare", "one")
    slots = PausedOnArrival(job.control)
    inner = babeldoc_engine.BabelDocEngine(parse_pair("en-vi"))
    SlottedEngine(inner, slots, "one", job)
    outcome: list = []

    def run():
        try:
            outcome.append(inner._run_worker(tmp_path / "job.json", tmp_path / "stderr.log", None))
        except Stopped:
            outcome.append("stopped")

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert slots.arrived.wait(10)
        other_got_it = threading.Event()

        def other():
            with slots.held("two"):
                other_got_it.set()

        second = threading.Thread(target=other, daemon=True)
        second.start()
        assert other_got_it.wait(5), "the paused job kept the slot"
        assert not started.exists() and outcome == []
        second.join(5)
        if end == "resume":
            job.control.resume()
        else:
            job.control.stop()
    finally:
        if thread.is_alive() and not (job.control.state == "running"):
            thread.join(0.5)
        thread.join(10)
        if thread.is_alive():
            job.control.stop()
    assert outcome == ([0] if end == "resume" else ["stopped"])
    assert started.exists() == (end == "resume")


def test_a_job_refused_because_the_server_is_closing_leaves_the_last_runs_log(tmp_path):
    log = tmp_path / "run-log.txt"
    log.write_text("09:15:02\tok\tXong · 4 phút 12 giây\n")
    jobs = Jobs()
    jobs.close()
    with pytest.raises(Busy):
        jobs.start("translate", "alice~en-vi", lambda job: None, log_file=log)
    assert log.read_text() == "09:15:02\tok\tXong · 4 phút 12 giây\n"


# -- the cache BabelDOC processes share -----------------------------------------------------------------

def test_a_download_that_goes_wrong_leaves_the_file_another_process_already_finished(tmp_path, monkeypatch):
    import asyncio
    import hashlib

    from babeldoc.assets import assets

    whole = b"the whole layout model" * 1000
    cached = tmp_path / "model.onnx"
    cached.write_bytes(whole)
    seen_by_the_other_process = []

    def answer(request):
        seen_by_the_other_process.append(cached.read_bytes() if cached.exists() else None)
        return httpx.Response(200, content=whole[:100])

    monkeypatch.setattr(assets, "download_file", assets.download_file)
    monkeypatch.setattr(assets.download_file.retry, "sleep", lambda seconds: asyncio.sleep(0))
    plain_verify = assets.verify_file

    def verify(path, sha3_256):
        seen_by_the_other_process.append(cached.read_bytes() if cached.exists() else None)
        return plain_verify(path, sha3_256)

    monkeypatch.setattr(assets, "verify_file", verify)
    booktrans_assets.install()

    async def fetch(transport):
        async with httpx.AsyncClient(transport=transport) as client:
            await assets.download_file(client, "https://assets.invalid/model.onnx", cached, hashlib.sha3_256(whole).hexdigest())

    with pytest.raises(Exception, match="corrupted|RetryError"):
        asyncio.run(fetch(httpx.MockTransport(answer)))
    assert seen_by_the_other_process and set(seen_by_the_other_process) == {whole}
    assert cached.read_bytes() == whole

    asyncio.run(fetch(httpx.MockTransport(lambda request: httpx.Response(200, content=whole))))
    assert cached.read_bytes() == whole
    assert list(tmp_path.iterdir()) == [cached]


# -- the Claude plan ------------------------------------------------------------------------------------

def test_a_call_that_gives_up_waiting_leaves_the_other_waiting_calls_in_line():
    turns = Turns(1)
    first_in, gave_up = threading.Event(), threading.Event()
    served = threading.Event()

    def paused():
        if gave_up.is_set():
            raise ProviderInterrupted("paused")

    def one_book():
        with turns.held():
            served.set()

    def other_book():
        with pytest.raises(ProviderInterrupted), turns.held(check=paused):
            pass

    with turns.held():
        ahead = threading.Thread(target=one_book, daemon=True)
        ahead.start()
        until(lambda: len(turns._waiting) == 1, "a call waits")
        behind = threading.Thread(target=other_book)
        behind.start()
        until(lambda: len(turns._waiting) == 2, "a second call waits behind it")
        gave_up.set()
        behind.join(5)
        assert not behind.is_alive() and not served.is_set()
    assert served.wait(5), "the call ahead of the one that gave up was never served"


@pytest.mark.parametrize("press", ["pause", "stop"])
def test_no_claude_program_starts_once_pause_or_stop_has_returned(tmp_path, monkeypatch, press):
    started = tmp_path / "started"
    stub = tmp_path / "claude"
    stub.write_text(f"#!/bin/sh\ntouch '{started}'\necho '{{\"result\": \"xong\"}}'\n")
    stub.chmod(0o755)
    provider = claude_cli.ClaudePlanProvider("sonnet", executable=str(stub))
    provider.turns = Turns(4)
    control = RunControl()
    cache = Cache(tmp_path / "cache.sqlite")
    BookTranslator(provider, cache, parse_pair("en-vi"), control=control)
    cache.close()
    plain = claude_cli.tempfile.TemporaryDirectory

    def pressed_while_preparing(*args, **kwargs):
        getattr(control, press)()  # after the call got its turn, before it starts the program
        return plain(*args, **kwargs)

    monkeypatch.setattr(claude_cli.tempfile, "TemporaryDirectory", pressed_while_preparing)
    with pytest.raises(ProviderInterrupted):
        provider.complete("system", "user")
    assert not started.exists()

def test_claude_calls_of_all_books_share_four_places(web, tmp_path, monkeypatch):
    running, release = tmp_path / "running", tmp_path / "release"
    running.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "claude"
    fake.write_text(f"""#!/bin/sh
touch '{running}'/$$
n=0
while [ ! -f '{release}' ] && [ $n -lt 600 ]; do sleep 0.05; n=$((n+1)); done
rm '{running}'/$$
echo '{{"result": "xong"}}'
""")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    app = web.server.app
    books = [app.provider("claude:sonnet"), app.provider("claude:opus")]
    answers = []
    calls = [threading.Thread(target=lambda p=p: answers.append(p.complete("system", "user").text))
             for p in books for _ in range(4)]
    for call in calls:
        call.start()
    try:
        until(lambda: len(list(running.iterdir())) >= 4, "four calls are running")
        time.sleep(1.5)  # the fact under test is that no fifth program starts in this time
        assert len(list(running.iterdir())) == 4
    finally:
        release.touch()
        for call in calls:
            call.join(30)
    assert answers == ["xong"] * 8
