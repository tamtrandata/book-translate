"""Intent: section "4. Dịch" shows a log of the steps a run is in (captain's words: "tôi muốn có 1 vùng log rõ hơn về
các stage nó đang làm việc lúc dịch"), with the lines, caps and saved file of the approved plan DISS-26.
The layout engine is tests/webfixtures.FakeEngine and the provider the local stand-in; tests/test_e2e.py reads
the progress of BabelDOC itself."""
import io
import json
import re
import threading

import pytest

from alice_text import NUMBERS, P1, P2
from booktrans import book as bk
from booktrans import secrets
from booktrans.cache import Cache
from booktrans.engine import babeldoc_engine
from booktrans.engine.babeldoc_worker import progress_writer
from booktrans.languages import parse_pair
from booktrans.paragraphs import Piece
from booktrans.providers import DeepSeekProvider
from booktrans.runlog import RunLog
from booktrans.translate import BookTranslator
from booktrans.web.jobs import Job, read_log_file
from booktrans.web.library import Library
from booktrans.web.server import App
from test_linebreaks import LayoutEngine as CuttingEngine, pdf_with_lines
from test_web import book, pdf, translate, web  # noqa: F401  (fixtures)
from webfixtures import FakeEngine, seed_accepted_sample


class Recorded(RunLog):
    def __init__(self):
        self.lines: list[tuple[str, str]] = []

    def line(self, text, level="info"):
        self.lines.append((level, text))

    def texts(self):
        return [t for _, t in self.lines]


@pytest.fixture(autouse=True)
def stages(monkeypatch):
    monkeypatch.setattr(FakeEngine, "read_stages", [("Parse PDF and Create Intermediate Representation", 3)])
    monkeypatch.setattr(FakeEngine, "render_stages", [("Translate Paragraphs", 5), ("Save PDF", 2)])


def texts(log: dict) -> list[str]:
    return [line["text"] for line in log["lines"]]


def test_a_finished_run_logs_each_step_in_order(web, book):
    job = translate(web, book, mode="bilingual", layout="print", max_usd=5)
    lines = texts(job["log"])
    expected = [
        r"Bắt đầu dịch · deepseek-flash · sách in song ngữ · trần \$5\.00 cho cả cuốn",
        r"Không có bảng tên cho cuốn này",
        r"Cần dịch \d+ đoạn · 0 đoạn có sẵn trong bộ nhớ đệm · đã tốn trước \$0\.0000",
        r"Dịch xong · thay 5/5 đoạn · \d+ yêu cầu · \$\d+\.\d{4} · \d+ đoạn bị đánh dấu · \d+ giây",
        r"Dựng PDF lần 1 · BabelDOC · 3 trang",
        r"Dựng lần 1 xong · \d+ giây · lâu nhất: (Đặt bản dịch vào trang|Lưu PDF) \d+ giây",
        r"Kiểm tra cuối dòng: \d+ từ bị cắt, \d+ từ dính.*",
        r"Đo bố cục: \d+ chỗ chữ đè chữ · \d+ đoạn bị cắt · \d+ đoạn nhỏ hơn 15% · \d+ dòng còn tiếng gốc",
        r"Xuất bản dịch đầy đủ · alice\.vi\.pdf · \d+ KB",
        r"Xuất sách in song ngữ · alice\.en-vi\.print\.pdf · \d+ KB",
        r"Xong · \d+ giây",
    ]
    position = -1
    for pattern in expected:
        found = [i for i, line in enumerate(lines) if i > position and re.fullmatch(pattern, line)]
        assert found, f"no line after {position} matches {pattern!r}:\n" + "\n".join(lines)
        position = found[0]
    assert position == len(lines) - 1 and job["log"]["live"] is None and job["step"] is None


def test_the_log_rides_on_the_job_and_stays_out_of_the_state(web, book):
    job = translate(web, book, mode="full", max_usd=5)
    assert job["log"]["lines"]
    state = web.ok("GET", "state")
    assert "log" not in state["books"][0]["job"]


def test_reading_a_book_is_logged(web, book):
    lines = texts(web.ok("GET", f"books/{book}/log"))
    assert lines[0] == "Đọc sách · BabelDOC · 3 trang"
    assert re.fullmatch(r"Đọc xong · 5 đoạn · \d+ giây · lâu nhất: Đọc cấu trúc PDF \d+ giây", lines[1])


def test_the_saved_log_is_shown_by_a_server_started_afterwards(web, book):
    job = translate(web, book, mode="full", max_usd=5)
    app = App(Library(web.server.app.library.root), engine_factory=FakeEngine)
    after = app.run_log(app.entry(book))
    assert after["job"] is None
    assert [(l["time"], l["level"], l["text"]) for l in after["lines"]] == \
           [(l["time"], l["level"], l["text"]) for l in job["log"]["lines"]]


def test_the_next_run_replaces_the_saved_log(web, book):
    translate(web, book, mode="full", max_usd=5)
    translate(web, book, mode="full", max_usd=7)
    saved = read_log_file(web.server.app.library.get(book).book.work / "run-log.txt")
    starts = [l["text"] for l in saved if l["text"].startswith("Bắt đầu dịch")]
    assert starts == ["Bắt đầu dịch · deepseek-flash · toàn bộ cuốn · trần $7.00 cho cả cuốn"]


def test_another_kind_of_job_does_not_take_over_the_log_of_section_4(web, book):
    run = translate(web, book, mode="full", max_usd=5)
    web.ok("POST", f"books/{book}/rebuild", {"page": 2})
    web.server.app.jobs.wait_idle()
    assert web.ok("GET", f"books/{book}/log")["job"] == run["id"]


def test_the_counter_is_one_line_replaced_in_place_and_the_status_follows_the_step(web, book, monkeypatch):
    reached, resume = threading.Semaphore(0), threading.Semaphore(0)

    def render(self, pdf, translations, out_pdf, work, pages=None, progress=None):
        for kind, current in (("progress_start", 0), ("progress_update", 1235), ("progress_update", 1800)):
            progress({"type": kind, "stage": "Translate Paragraphs", "stage_current": current, "stage_total": 2024})
            reached.release()
            assert resume.acquire(timeout=30)
        plain(self, pdf, translations, out_pdf, work, pages)

    plain = FakeEngine.render
    monkeypatch.setattr(FakeEngine, "render", render)
    seed_accepted_sample(web, book)
    web.ok("PUT", f"books/{book}/settings", {"mode": "full", "max_usd": 5})
    job = web.ok("POST", f"books/{book}/translate")
    seen = []
    for _ in range(3):
        assert reached.acquire(timeout=30)
        seen.append(web.ok("GET", f"jobs/{job['id']}"))
        resume.release()
    web.server.app.jobs.wait_idle()
    assert [s["log"]["live"]["text"] for s in seen] == [
        "↻ Đặt bản dịch vào trang — 0/2024 đoạn (0%)",
        "↻ Đặt bản dịch vào trang — 1235/2024 đoạn (61%)",
        "↻ Đặt bản dịch vào trang — 1800/2024 đoạn (89%)",
    ]
    assert seen[1]["step"] == {"text": "Dựng PDF lần 1 · Đặt bản dịch vào trang 1235/2024 đoạn (61%)",
                               "done": 1235, "total": 2024}
    assert texts(seen[0]["log"]) == texts(seen[2]["log"])
    assert not [t for t in texts(web.ok("GET", f"jobs/{job['id']}")["log"]) if "↻" in t]


def test_a_job_reads_as_running_until_its_last_line_is_in(web, book, monkeypatch):
    seen = []
    plain = Job.line

    def line(self, text, level="info"):
        if text.startswith("Xong"):
            seen.append(web.ok("GET", f"jobs/{self.id}")["state"])
        plain(self, text, level)

    monkeypatch.setattr(Job, "line", line)
    job = translate(web, book, mode="full", max_usd=5)
    assert seen == ["running"] and job["state"] == "done"


def test_a_ceiling_below_the_quote_ends_the_log_with_the_reason(web, book):
    job = translate(web, book, max_usd=0.0001)
    last = job["log"]["lines"][-1]
    assert last["level"] == "warn" and "vượt trần $0.0001 cho cả cuốn" in last["text"]


def test_pressing_stop_ends_the_log_with_the_stop(web, book, monkeypatch):
    plain = DeepSeekProvider.complete

    def complete(self, system, user):
        web.server.app.jobs.running()[0].control.stop()
        return plain(self, system, user)

    monkeypatch.setattr(DeepSeekProvider, "complete", complete)
    job = translate(web, book, mode="full", max_usd=5)
    lines = job["log"]["lines"]
    assert job["state"] == "cancelled"
    assert (lines[-1]["level"], lines[-1]["text"]) == ("warn", "Dừng hẳn · Phần đã dịch được giữ lại; bấm Bắt đầu dịch để làm tiếp.")
    assert not [t for t in texts(job["log"]) if t.startswith(("Dịch xong", "Dựng PDF"))]


def test_a_ceiling_reached_midway_ends_the_log_with_the_stop(web, book, monkeypatch):
    from dataclasses import replace

    plain = DeepSeekProvider.complete
    monkeypatch.setattr(DeepSeekProvider, "complete", lambda self, s, u: replace(plain(self, s, u), cost_usd=10.0))
    job = translate(web, book, mode="full", max_usd=5)
    last = job["log"]["lines"][-1]
    assert job["state"] == "stopped" and last["level"] == "warn" and last["text"].startswith("Dừng vì chạm trần $5.00")
    assert not [t for t in texts(job["log"]) if t.startswith(("Dịch xong", "Dựng PDF"))]


def test_a_build_that_fails_ends_the_log_with_the_error_and_no_counter(web, book, monkeypatch):
    def render(self, pdf, translations, out_pdf, work, pages=None, progress=None):
        progress({"type": "progress_start", "stage": "Typesetting", "stage_current": 0, "stage_total": 3})
        raise RuntimeError("BabelDOC worker failed (1): MemoryError")

    monkeypatch.setattr(FakeEngine, "render", render)
    job = translate(web, book, mode="full", max_usd=5)
    log = job["log"]
    assert (log["lines"][-1]["level"], log["lines"][-1]["text"]) == ("error", "Lỗi: BabelDOC worker failed (1): MemoryError")
    assert log["live"] is None and job["step"] is None


def test_a_stored_key_reaches_neither_the_log_nor_its_file(tmp_path):
    secrets.set_key("deepseek", "plain-looking-key-0123456789")
    job = Job("translate", "b", tmp_path / "run-log.txt")
    job.line("Lỗi: request with plain-looking-key-0123456789 failed", "error")
    assert job.log_json()["lines"][0]["text"] == "Lỗi: request with [redacted] failed"
    assert "plain-looking" not in (tmp_path / "run-log.txt").read_text()


def test_only_the_newest_500_lines_are_kept_and_the_log_says_how_many_went(tmp_path):
    job = Job("translate", "b", tmp_path / "run-log.txt")
    for i in range(1, 521):
        job.line(f"dòng {i}")
    for lines in (job.log_json()["lines"], read_log_file(tmp_path / "run-log.txt")):
        assert [l["text"] for l in lines] == ["… đã bỏ 20 dòng cũ"] + [f"dòng {i}" for i in range(21, 521)]


def translator(standin, tmp_path, log):
    provider = DeepSeekProvider(api_key="k", base_url=standin.url)
    return BookTranslator(provider, Cache(tmp_path / "c.sqlite"), parse_pair("en-vi"), workers=1, log=log)


def test_a_milestone_is_logged_at_each_tenth_of_the_paragraphs(standin, tmp_path):
    log = Recorded()
    paragraphs = [f"Alice opened door {n} and looked into the long low hall." for n in range(1, 21)]
    translator(standin, tmp_path, log).run(paragraphs)
    milestones = [t for t in log.texts() if re.match(r"Dịch \d+%", t)]
    assert [t.split(" · ")[:2] for t in milestones] == [
        [f"Dịch {k * 10}%", f"{k * 2}/20 đoạn"] for k in range(1, 10)]
    assert all(t.endswith(" · còn dưới 1 phút") for t in milestones)


def test_the_start_line_and_the_milestones_count_the_same_paragraphs(standin, tmp_path):
    """Approved preview of DISS-26 shows one total in both. Page numbers are kept as they are and never sent."""
    log = Recorded()
    sentences = [f"Alice opened door {n} and looked into the long low hall." for n in range(1, 9)]
    translator(standin, tmp_path, log).run([*sentences, "12", "13"])
    assert log.texts()[0].startswith("Cần dịch 10 đoạn · ")
    milestones = [t for t in log.texts() if re.match(r"Dịch \d+%", t)]
    assert milestones and all("/10 đoạn · " in t for t in milestones)


def test_a_flagged_paragraph_is_named_with_its_fault_in_vietnamese(standin, tmp_path):
    standin.drop_digits_until_retry = standin.never_fix = True
    log = Recorded()
    translator(standin, tmp_path, log).run([NUMBERS])
    assert ("warn", "⚠ Đánh dấu: mất số 100, 3, 4 — “The Rabbit pulled out a watch at 4 o'clock and Alice fell do…”") in log.lines


def test_a_bracket_to_check_by_hand_is_named_in_the_log(standin, tmp_path):
    """The formula work flags this after all paragraphs are done; that flag must reach the log like the others."""
    log = Recorded()
    text = "The bowls hold fifty vanilla cookies, so p B {v1}/2 is what we assume."
    result = translator(standin, tmp_path, log).run([text], pieces=[Piece(
        shown="The bowls hold fifty vanilla cookies, so p(B{v1})/2 is what we assume.", formulas=("p(B{v1})",), inexact=True)])
    assert len(result.flags) == 1
    assert [t for t in log.texts() if t.startswith("⚠ Đánh dấu")] == [
        "⚠ Đánh dấu: kiểm tra công thức p(B{v1}) — “The bowls hold fifty vanilla cookies, so p B /2 is what we a…”"]


def test_a_formula_the_model_rewrote_is_named_in_the_log(standin, tmp_path):
    standin.rewrite_formulas = 99
    log = Recorded()
    text = "The usual notation for conditional probability is p A B , the probability of A given that B is true."
    translator(standin, tmp_path, log).run([text], pieces=[Piece(shown=text.replace("p A B", "p(A|B)"), formulas=("p(A|B)",))])
    assert [t.split(" — ")[0] for t in log.texts() if t.startswith("⚠ Đánh dấu")] == [
        "⚠ Đánh dấu: công thức bị mất hoặc đổi: p(A|B)"]


def test_flagged_paragraphs_after_the_twentieth_are_counted_in_one_line(standin, tmp_path):
    standin.drop_digits_until_retry = standin.never_fix = True
    log = Recorded()
    result = translator(standin, tmp_path, log).run(
        [f"Alice opened door {n} and looked into the long low hall." for n in range(101, 126)])
    assert len(result.flags) == 25
    assert len([t for t in log.texts() if t.startswith("⚠ Đánh dấu")]) == 20
    assert "… và 5 đoạn khác bị đánh dấu, xem mục Duyệt" in log.texts()


def test_provider_errors_after_the_fifth_are_counted_in_one_line(standin, tmp_path):
    standin.fail_next = [200] + [400] * 8
    log = Recorded()
    translator(standin, tmp_path, log).run(
        [f"Alice opened door {n} and looked into the long low hall." for n in range(1, 10)])
    errors = [t for t in log.texts() if t.startswith("⚠ Lỗi nhà cung cấp: ")]
    assert len(errors) == 5 and all("refused this request" in t for t in errors)
    assert "… và 3 lỗi nhà cung cấp khác" in log.texts()


def test_an_approved_glossary_is_named(standin, tmp_path):
    b = bk.Book(tmp_path / "b.pdf", tmp_path, parse_pair("en-vi"))
    b.paragraphs_file.write_text(json.dumps({"paragraphs": [P1, P2]}))
    b.glossary_file.write_text(json.dumps({"approved": True, "entries": [
        {"source": "White Rabbit", "target": "Thỏ Trắng", "kind": "name", "note": ""}]}))
    log = Recorded()
    bk.translate(b, DeepSeekProvider(api_key="k", base_url=standin.url), genre=None, workers=1, max_usd=None, log=log)
    assert log.texts()[0] == "Dùng bảng tên đã duyệt · 1 mục"


def line_checks(tmp_path, engine, text) -> list[str]:
    src = pdf_with_lines(tmp_path / "b.pdf", "EN")
    b = bk.Book(src, tmp_path / "work", parse_pair("en-vi"))
    b.work.mkdir()
    (b.work / "translations.json").write_text(json.dumps({"EN": text}))

    class Reporting:
        def render(self, pdf, translations, out_pdf, work, pages=None, progress=None):
            engine.render(pdf, translations, out_pdf, work, pages)

    log = Recorded()
    bk.render_outputs(b, Reporting(), tmp_path / "out", [], log=log)
    return [t for t in log.texts() if t.startswith(("Dựng PDF lần", "Kiểm tra cuối dòng", "→ dựng lại"))]


def test_a_rebuild_that_cures_the_cut_is_logged_as_kept(tmp_path):
    assert line_checks(tmp_path, CuttingEngine(), "mot hai ba thay bon nam") == [
        "Dựng PDF lần 1 · BabelDOC · 1 trang",
        "Kiểm tra cuối dòng: 1 từ bị cắt, 0 từ dính → dựng lại, nới khoảng trước 1 từ",
        "Dựng PDF lần 2 · BabelDOC · 1 trang",
        "Kiểm tra cuối dòng: 0 từ bị cắt, 0 từ dính · giữ bản dựng lần 2",
    ]


def test_a_rebuild_that_is_no_better_is_logged_as_dropped(tmp_path):
    assert line_checks(tmp_path, CuttingEngine(obeys=False), "mot hai ba thay bon nam") == [
        "Dựng PDF lần 1 · BabelDOC · 1 trang",
        "Kiểm tra cuối dòng: 1 từ bị cắt, 0 từ dính → dựng lại, nới khoảng trước 1 từ",
        "Dựng PDF lần 2 · BabelDOC · 1 trang",
        "Kiểm tra cuối dòng: 1 từ bị cắt, 0 từ dính · không tốt hơn, bỏ bản dựng lần 2",
    ]


def test_each_rebuild_is_preceded_by_the_reason_for_it(tmp_path):
    assert line_checks(tmp_path, CuttingEngine(), "mot hai ba thay bon nam sau sau sau quen cuoi") == [
        "Dựng PDF lần 1 · BabelDOC · 1 trang",
        "Kiểm tra cuối dòng: 2 từ bị cắt, 0 từ dính → dựng lại, nới khoảng trước 2 từ",
        "Dựng PDF lần 2 · BabelDOC · 1 trang",
        "Kiểm tra cuối dòng: 1 từ bị cắt, 0 từ dính · giữ bản dựng lần 2",
        "→ dựng lại, nới khoảng trước 1 từ",
        "Dựng PDF lần 3 · BabelDOC · 1 trang",
        "Kiểm tra cuối dòng: 1 từ bị cắt, 0 từ dính · giữ bản dựng lần 3",
    ]


def test_a_build_without_cut_words_is_logged_as_kept(tmp_path):
    class Clean:
        def render(self, pdf, translations, out_pdf, work, pages=None):
            pdf_with_lines(out_pdf, "mot hai ba")

    assert line_checks(tmp_path, Clean(), "mot hai ba") == [
        "Dựng PDF lần 1 · BabelDOC · 1 trang",
        "Kiểm tra cuối dòng: 0 từ bị cắt, 0 từ dính · giữ bản dựng lần 1",
    ]


def test_a_logged_build_still_takes_the_formula_strokes_off_the_page(tmp_path):
    """Intent: the log and the formula work share one render call; neither argument may drop the other."""
    src = pdf_with_lines(tmp_path / "b.pdf", "EN")
    b = bk.Book(src, tmp_path / "work", parse_pair("en-vi"))
    b.work.mkdir()
    b.paragraphs_file.write_text(json.dumps({"paragraphs": ["p A B"], "pieces": [{
        "located": True, "shown": "p(A|B)", "formulas": ["p(A|B)"], "standalone": None,
        "strokes": [[0, 10.0, 20.0, 11.0, 30.0]], "inexact": False, "interrupted": False}]}))
    calls = []

    class Recording:
        def render(self, pdf, translations, out_pdf, work, pages=None, erase=None, progress=None):
            calls.append((erase, progress is not None))
            pdf_with_lines(out_pdf, "mot hai ba")

    bk.render_with_gaps(b, Recording(), {"p A B": "mot hai ba"}, tmp_path / "out.pdf", None, Recorded())
    assert calls == [({0: [(10.0, 20.0, 11.0, 30.0)]}, True)]


def test_the_worker_prints_at_most_one_update_a_second_for_a_stage():
    now = [0.0]
    out = io.StringIO()
    emit = progress_writer(out, clock=lambda: now[0])

    def event(at, kind, current, stage="Translate Paragraphs"):
        now[0] = at
        emit({"type": kind, "stage": stage, "stage_current": current, "stage_total": 317, "overall_progress": 40.0})

    event(0.0, "progress_start", 0)
    event(0.3, "progress_update", 1)
    event(0.9, "progress_update", 4)
    event(1.1, "progress_update", 6)
    event(1.5, "progress_update", 8)
    event(1.6, "progress_end", 317)
    event(1.6, "progress_start", 0, "Typesetting")
    emit({"type": "finish", "translate_result": object()})
    assert [(r["type"], r["stage"], r["stage_current"]) for r in map(json.loads, out.getvalue().splitlines())] == [
        ("progress_start", "Translate Paragraphs", 0), ("progress_update", "Translate Paragraphs", 6),
        ("progress_end", "Translate Paragraphs", 317), ("progress_start", "Typesetting", 0)]


def worker_that(tmp_path, monkeypatch, body: str):
    """Makes BabelDocEngine start `body` as its worker process instead of BabelDOC."""
    import sys
    import types

    script = tmp_path / "worker.py"
    script.write_text(body)
    launcher = tmp_path / "python"
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$3"\n')
    launcher.chmod(0o755)
    monkeypatch.setattr(babeldoc_engine, "sys", types.SimpleNamespace(executable=str(launcher)))
    return babeldoc_engine.BabelDocEngine(parse_pair("en-vi"))


def test_progress_reaches_the_caller_while_the_worker_is_still_running(tmp_path, monkeypatch):
    seen_file = tmp_path / "seen"
    engine = worker_that(tmp_path, monkeypatch, f"""
import json, pathlib, sys, time
job = json.load(open(sys.argv[1]))
print(json.dumps({{"type": "progress_start", "stage": "Typesetting"}}), flush=True)
for _ in range(400):  # finishes only after the parent has handled the line above
    if pathlib.Path({str(seen_file)!r}).exists():
        json.dump({{"collected": []}}, open(job["result"], "w"))
        sys.exit(0)
    time.sleep(0.05)
sys.exit(7)
""")
    events = []

    def progress(event):
        events.append(event)
        seen_file.touch()

    out = engine._job("collect", tmp_path / "x.pdf", tmp_path / "work", None, {}, progress)
    assert out == {"collected": []} and events == [{"type": "progress_start", "stage": "Typesetting"}]


def test_a_worker_that_fills_stderr_and_fails_is_reported_with_its_last_words(tmp_path, monkeypatch):
    engine = worker_that(tmp_path, monkeypatch, """
import sys
sys.stderr.write("warning: font not found\\n" * 40000)  # far more than a pipe holds
sys.stderr.flush()
print("a line that is not JSON")
print('{"type": "progress_start", "stage": "Save PDF"}' + "\\n", end="" , flush=True)
sys.stderr.write("MemoryError: cannot allocate page image\\n")
sys.exit(3)
""")
    events, outcome = [], []

    def run():
        try:
            engine._job("render", tmp_path / "x.pdf", tmp_path / "work", None, {"translations": {}}, events.append)
        except babeldoc_engine.EngineError as exc:
            outcome.append(str(exc))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(60)
    assert not thread.is_alive(), "the reader hangs on the worker's stderr"
    assert outcome and outcome[0].startswith("BabelDOC worker failed (3): ")
    assert outcome[0].endswith("MemoryError: cannot allocate page image")
    assert events == [{"type": "progress_start", "stage": "Save PDF"}]


def test_a_fault_in_the_progress_display_does_not_lose_the_build(tmp_path, monkeypatch):
    engine = worker_that(tmp_path, monkeypatch, """
import json, sys
job = json.load(open(sys.argv[1]))
for n in range(5000):  # more than a pipe holds: the reader must keep draining after the fault
    print(json.dumps({"type": "progress_update", "stage": "Typesetting", "stage_current": n}))
json.dump({"collected": ["done"]}, open(job["result"], "w"))
""")

    def broken(event):
        raise ValueError("display fault")

    out = engine._job("collect", tmp_path / "x.pdf", tmp_path / "work", None, {}, broken)
    assert out == {"collected": ["done"]}
