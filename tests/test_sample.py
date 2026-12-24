"""Intent: "Bắt đầu dịch" runs the whole book at once, without waiting for a sample
(owner's words: "tôi muốn nút "Bắt đầu dịch" không cần chờ dịch mẫu nữa mà có thể chạy luôn").
The sample stays as an optional preview: the first N pages (default min(5, total)) to view, edit and download.
It runs through the book's own cache and budget so a full run after it pays nothing again for those pages."""
import dataclasses
import json

import pymupdf
import pytest

from booktrans import languages, sample, vision
from standin import pseudo_vi
from test_web import book, pdf, translate, web  # noqa: F401  (fixtures)
from test_pause import held, state_of, until  # noqa: F401  (fixtures)
from test_figures import chart_book, chart_reader
from webfixtures import FakeEngine, make_pdf


def open_book(web, path, pair="en-vi"):
    r = web.call("POST", f"books?name={path.name}&pair={pair}", content=path.read_bytes(),
                 headers={"Content-Type": "application/pdf"})
    assert r.status_code == 200, r.text
    web.server.app.jobs.wait_idle()
    return r.json()["id"]


def sample_job(web, book, pages=None):
    body = {} if pages is None else {"pages": pages}
    job = web.ok("POST", f"books/{book}/sample", body)
    web.server.app.jobs.wait_idle()
    return web.ok("GET", f"jobs/{job['id']}")


def full_run(web, book):
    job = web.ok("POST", f"books/{book}/translate")
    web.server.app.jobs.wait_idle()
    return web.ok("GET", f"jobs/{job['id']}")


def six_page_pdf(tmp_path):
    return make_pdf(tmp_path / "six.pdf", [[f"Lesson {n}. This is a paragraph on page {n} of the sample book."]
                                            for n in range(1, 7)])


@pytest.fixture
def ocr_reader(monkeypatch):
    monkeypatch.setattr(vision, "read_lines", chart_reader)
    monkeypatch.setattr(vision, "unavailable_reason", lambda src=None: None)


# -- the sample itself --------------------------------------------------------------------------------

def test_the_sample_defaults_to_five_pages_and_keeps_the_full_book_outputs_untouched(web, tmp_path, standin):
    b = open_book(web, six_page_pdf(tmp_path))
    entry = web.server.app.library.get(b)
    work, out = entry.book.work, entry.out
    paragraphs_before = entry.book.paragraphs_file.read_bytes()

    job = sample_job(web, b)
    assert job["state"] == "done", job
    assert (job["result"]["pages"], job["result"]["whole_book"]) == (5, False)
    assert (job["result"]["requests"], job["result"]["cache_hits"]) == (5, 0)
    assert job["result"]["cost_usd"] > 0
    assert len(standin.chat_requests()) == 5

    st = web.ok("GET", f"books/{b}")["sample"]
    assert (st["status"], st["pages"], st["done"], st["valid"], st["pdf"]) == ("done", 5, True, True, True)
    assert st["cost_usd"] == pytest.approx(job["result"]["cost_usd"])
    assert entry.book.paragraphs_file.read_bytes() == paragraphs_before
    assert not (work / "translations.json").exists() and not (work / "flags.json").exists()
    assert not (work / "layout-report.json").exists()
    assert not out.exists() or list(out.iterdir()) == []
    sample_pdf = sample.pdf_path(entry.book, sample.out_dir(entry.dir))
    with pymupdf.open(sample_pdf) as d:
        assert len(d) == 5
    saved = json.loads((sample.work_dir(entry.book) / "translations.json").read_text())
    assert "Lesson 6." not in json.dumps(saved) and len(saved) == 5
    assert web.ok("GET", f"books/{b}")["spent_usd"] == pytest.approx(job["result"]["cost_usd"])

    r = web.call("GET", f"books/{b}/sample/pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert "attachment" in r.headers["content-disposition"] and r.content[:4] == b"%PDF"
    assert web.call("GET", f"books/{b}/sample/page/1/trans.png").content[:4] == b"\x89PNG"
    assert web.call("GET", f"books/{b}/sample/page/6/trans.png").status_code == 400
    assert web.call("GET", f"books/{b}/sample/review/1").status_code == 200
    assert web.call("GET", f"books/{b}/sample/review/6").status_code == 400


@pytest.mark.parametrize("pages", [0, 4, "abc", -1, True, 2.5])
def test_a_sample_size_outside_the_book_is_refused_before_any_model_call(web, book, pages, standin):
    r = web.call("POST", f"books/{book}/sample", {"pages": pages})
    assert r.status_code == 400, r.text
    assert standin.chat_requests() == []
    assert web.ok("GET", f"books/{book}")["sample"]["done"] is False


def test_a_book_shorter_than_five_pages_samples_the_whole_book_and_the_full_run_sends_nothing_new(web, book, standin):
    job = sample_job(web, book)
    assert job["state"] == "done"
    assert (job["result"]["pages"], job["result"]["whole_book"], job["result"]["requests"]) == (3, True, 5)
    assert "cả cuốn" in " ".join(line["text"] for line in job["log"]["lines"])

    done = full_run(web, book)
    assert done["state"] == "done", done
    assert (done["result"]["requests"], done["result"]["cache_hits"]) == (0, 5)
    assert len(standin.chat_requests()) == 5
    files = web.ok("GET", f"books/{book}")["files"]
    assert "alice.vi.pdf" in files and "alice.en-vi.print.pdf" in files


def test_the_sample_review_edits_and_rebuilds_only_inside_the_sample(web, book):
    job = sample_job(web, book, pages=2)
    assert job["state"] == "done" and job["result"]["pages"] == 2
    entry = web.server.app.library.get(book)
    sample_pdf = sample.pdf_path(entry.book, sample.out_dir(entry.dir))
    with pymupdf.open(sample_pdf) as d:
        before = [p.get_text() for p in d]
    assert len(before) == 2

    page1 = web.ok("GET", f"books/{book}/sample/review/1")
    assert page1["pages"] == 2 and len(page1["paragraphs"]) >= 2
    assert web.call("GET", f"books/{book}/sample/review/3").status_code == 400
    assert web.call("POST", f"books/{book}/sample/rebuild", {"page": 3}).status_code == 400

    page2 = web.ok("GET", f"books/{book}/sample/review/2")
    source = page2["paragraphs"][0]["source"]
    edit = web.ok("PUT", f"books/{book}/paragraph", {"source": source, "translation": "BAN SUA CUA TOI"})
    assert all(i["severity"] == "warn" for i in edit["issues"])
    edits = json.loads(entry.book.edits_file.read_text())
    assert edits[source] == "BAN SUA CUA TOI"
    FakeEngine.renders.clear()
    rebuilt = web.ok("POST", f"books/{book}/sample/rebuild", {"page": 2})
    web.server.app.jobs.wait_idle()
    assert web.ok("GET", f"jobs/{rebuilt['id']}")["state"] == "done"
    assert FakeEngine.renders == ["2"]
    with pymupdf.open(sample_pdf) as d:
        after = [p.get_text() for p in d]
    assert "BAN SUA CUA TOI" in after[1].replace("\n", " ") and after[0] == before[0]
    shown = web.ok("GET", f"books/{book}/sample/review/2")["paragraphs"][0]
    assert shown["edited"] and shown["translation"] == "BAN SUA CUA TOI"
    assert not (entry.out / "alice.vi.pdf").exists() and not (entry.book.work / "translations.json").exists()


def test_the_sample_reads_edits_rebuilds_and_reuses_figure_labels(web, tmp_path, standin, ocr_reader):
    b = open_book(web, chart_book(tmp_path / "visits.pdf"))
    entry = web.server.app.library.get(b)
    web.ok("PUT", f"books/{b}/settings", {"ocr": True, "mode": "full", "max_usd": 5})
    job = sample_job(web, b)
    assert job["state"] == "done", job
    assert (job["result"]["pages"], job["result"]["whole_book"], job["result"]["requests"]) == (1, True, 2)

    work = sample.work_dir(entry.book)
    assert (work / "ocr.json").exists()
    labels = json.loads((work / "figure-translations.json").read_text())["labels"]
    assert len(labels) == 2
    sample_pdf = sample.pdf_path(entry.book, sample.out_dir(entry.dir))
    with pymupdf.open(sample_pdf) as d:
        printed = " ".join(" ".join(p.get_text().split()) for p in d)
    assert pseudo_vi("Members") in printed
    assert not (entry.book.work / "ocr.json").exists()
    assert not (entry.book.work / "translations.json").exists()
    assert not (entry.out / "visits.vi.pdf").exists()

    page = web.ok("GET", f"books/{b}/sample/review/1")
    by_source = {label["source"]: label for label in page["labels"]}
    assert set(by_source) == {"Members", "Library visits by month"}
    members = by_source["Members"]
    assert members["translation"] == pseudo_vi("Members")
    web.ok("PUT", f"books/{b}/paragraph", {"source": members["key"], "translation": "Hội viên"})
    edited = {label["source"]: label for label in web.ok("GET", f"books/{b}/sample/review/1")["labels"]}
    assert edited["Members"]["translation"] == "Hội viên" and edited["Members"]["edited"]

    rebuilt = web.ok("POST", f"books/{b}/sample/rebuild", {"page": 1})
    web.server.app.jobs.wait_idle()
    assert web.ok("GET", f"jobs/{rebuilt['id']}")["state"] == "done"
    with pymupdf.open(sample_pdf) as d:
        changed = " ".join(" ".join(p.get_text().split()) for p in d)
    assert "Hội viên" in changed and pseudo_vi("Members") not in changed

    sent = len(standin.chat_requests())
    done = full_run(web, b)
    assert done["state"] == "done", done
    assert (done["result"]["requests"], done["result"]["cache_hits"]) == (0, 2)
    assert len(standin.chat_requests()) == sent
    with pymupdf.open(entry.out / "visits.vi.pdf") as d:
        exported = " ".join(" ".join(p.get_text().split()) for p in d)
    assert "Hội viên" in exported


@pytest.mark.parametrize("saved", [True, False], ids=["saved-on", "saved-off"])
def test_a_sample_asked_for_with_the_other_ocr_choice_does_nothing(web, book, standin, ocr_reader, saved):
    web.ok("PUT", f"books/{book}/settings", {"ocr": saved})
    r = web.call("POST", f"books/{book}/sample", {"ocr": not saved})
    web.server.app.jobs.wait_idle()
    assert r.status_code == 412, r.text
    assert not standin.chat_requests()
    entry = web.server.app.library.get(book)
    assert not (entry.book.work / "ocr.json").exists()
    assert not (sample.work_dir(entry.book) / "ocr.json").exists()


# -- the full run never waits for the sample -----------------------------------------------------------

def test_the_full_run_starts_with_no_sample_and_sends_every_paragraph(web, book, standin):
    assert web.ok("GET", f"books/{book}")["sample"]["status"] == "none"
    assert web.call("GET", f"books/{book}/sample/pdf").status_code == 404
    done = full_run(web, book)
    assert done["state"] == "done", done
    assert (done["result"]["requests"], done["result"]["cache_hits"]) == (5, 0)
    assert len(standin.chat_requests()) == 5
    assert web.ok("GET", f"books/{book}")["sample"]["status"] == "none"


def break_the_state_file(web, book, standin):
    assert sample_job(web, book, pages=1)["state"] == "done"
    path = sample.work_dir(web.server.app.library.get(book).book) / sample.STATE_FILE
    path.write_text("{not json")


def sample_settings_changed(web, book, standin):
    assert sample_job(web, book, pages=1)["state"] == "done"
    web.ok("PUT", f"books/{book}/settings", {"model": "deepseek:deepseek-v4-pro"})
    assert not web.ok("GET", f"books/{book}")["sample"]["valid"]


def sample_rejected_by_the_provider(web, book, standin):
    web.ok("PUT", f"books/{book}/settings", {"max_usd": 5})
    standin.fail_next = [401] * 10
    assert sample_job(web, book, pages=1)["state"] == "error"
    standin.fail_next = []


def sample_stopped_by_a_ceiling(web, book, standin):
    web.ok("PUT", f"books/{book}/settings", {"max_usd": 0.0001})
    assert sample_job(web, book, pages=1)["state"] == "stopped"
    web.ok("PUT", f"books/{book}/settings", {"max_usd": 5})


@pytest.mark.parametrize("leave", [break_the_state_file, sample_settings_changed, sample_rejected_by_the_provider,
                                   sample_stopped_by_a_ceiling], ids=lambda f: f.__name__)
def test_whatever_state_the_sample_was_left_in_the_full_run_still_starts(web, book, standin, leave):
    leave(web, book, standin)
    done = full_run(web, book)
    assert done["state"] == "done", done


def test_a_full_run_after_a_sample_reuses_its_cache_and_pays_only_for_the_rest(web, book, standin):
    web.ok("PUT", f"books/{book}/settings", {"mode": "full", "max_usd": 5})
    job = sample_job(web, book, pages=1)
    assert job["state"] == "done" and job["result"]["requests"] == 2
    spent_after_sample = web.ok("GET", f"books/{book}")["spent_usd"]
    done = full_run(web, book)
    assert done["state"] == "done", done
    assert (done["result"]["requests"], done["result"]["cache_hits"]) == (3, 2)
    assert web.ok("GET", f"books/{book}")["spent_usd"] == pytest.approx(spent_after_sample + done["result"]["cost_usd"])
    sent = [r["body"]["messages"][-1]["content"] for r in standin.chat_requests()]
    assert len(sent) == len(set(sent)) == 5
    assert web.ok("GET", f"books/{book}")["files"] == ["alice.vi.pdf"]


def test_changing_any_input_that_changes_the_sample_marks_it_out_of_date(web, book, standin):
    web.ok("PUT", f"books/{book}/settings", {"max_usd": 5})
    assert sample_job(web, book, pages=1)["state"] == "done"
    # Settings that do not change what is translated leave the sample current.
    web.ok("PUT", f"books/{book}/settings", {"mode": "full", "layout": "side-by-side", "max_usd": 9})
    assert web.ok("GET", f"books/{book}")["sample"]["valid"] is True

    web.ok("PUT", f"books/{book}/settings", {"model": "deepseek:deepseek-v4-pro"})
    st = web.ok("GET", f"books/{book}")["sample"]
    assert st["done"] and not st["valid"]

    assert sample_job(web, book, pages=1)["state"] == "done"
    assert web.ok("GET", f"books/{book}")["sample"]["valid"] is True

    web.ok("PUT", f"books/{book}/glossary", {"approved": True, "entries": [
        {"kind": "name", "source": "Alice", "target": "Alice"}]})
    st = web.ok("GET", f"books/{book}")["sample"]
    assert st["done"] and not st["valid"]


def test_a_glossary_change_during_the_sample_run_marks_it_out_of_date(web, tmp_path, held):
    b = open_book(web, six_page_pdf(tmp_path))
    entry = web.server.app.library.get(b)
    first = [{"kind": "name", "source": "Alice", "target": "Alice"}]
    web.ok("PUT", f"books/{b}/glossary", {"approved": True, "entries": first})
    web.ok("PUT", f"books/{b}/settings", {"max_usd": 5})
    old_fp = sample.fingerprint(entry.book, dict(entry.meta["settings"]), 5)
    job = web.ok("POST", f"books/{b}/sample", {})["id"]
    until(lambda: held.arrived >= 1, "a sample request in flight")
    web.ok("PUT", f"books/{b}/glossary", {"approved": True, "entries": first + [
        {"kind": "name", "source": "White Rabbit", "target": "Thỏ Trắng"}]})
    held.open()
    web.server.app.jobs.wait_idle()
    assert web.ok("GET", f"jobs/{job}")["state"] == "done"
    state = sample.read_state(entry.book)
    assert state["fingerprint"] == old_fp
    st = web.ok("GET", f"books/{b}")["sample"]
    assert st["done"] and not st["valid"]


def test_the_sample_fingerprint_covers_every_input_that_matters(web, book):
    entry = web.server.app.library.get(book)
    s = dict(entry.meta["settings"])
    base = sample.fingerprint(entry.book, s, 1)
    assert sample.fingerprint(entry.book, {**s, "model": "deepseek:deepseek-v4-pro"}, 1) != base
    assert sample.fingerprint(entry.book, {**s, "genre": "fiction"}, 1) != base
    assert sample.fingerprint(entry.book, {**s, "ocr": True}, 1) != base
    assert sample.fingerprint(entry.book, s, 2) != base
    other_pair = dataclasses.replace(entry.book, pair=languages.parse_pair("fr-vi"))
    assert sample.fingerprint(other_pair, s, 1) != base
    assert sample.fingerprint(entry.book, {**s, "mode": "full", "layout": "side-by-side", "max_usd": 99}, 1) == base
    entry.book.glossary_file.write_text(json.dumps({"approved": True, "entries": [
        {"kind": "name", "source": "Alice", "target": "Alice"}]}))
    assert sample.fingerprint(entry.book, s, 1) != base
    paragraphs = json.loads(entry.book.paragraphs_file.read_text())
    paragraphs["pdf"] = "another-pdf-digest"
    entry.book.paragraphs_file.write_text(json.dumps(paragraphs))
    assert sample.fingerprint(entry.book, s, 1) != base


def test_a_corrupt_sample_state_reads_as_no_sample(web, book, standin):
    break_the_state_file(web, book, standin)
    st = web.ok("GET", f"books/{book}")["sample"]
    assert st["status"] == "none" and not st["done"] and not st["valid"]


def test_a_stopped_sample_is_not_done_and_leaves_the_last_paragraph_unsent(web, tmp_path, held, standin):
    b = open_book(web, six_page_pdf(tmp_path))
    job = web.ok("POST", f"books/{b}/sample", {})["id"]
    until(lambda: held.arrived >= 1, "a sample request in flight")
    web.ok("POST", f"jobs/{job}/cancel")
    held.open()
    web.server.app.jobs.wait_idle()
    done = web.ok("GET", f"jobs/{job}")
    assert done["state"] in ("cancelled", "stopped")
    st = web.ok("GET", f"books/{b}")["sample"]
    assert not st["done"] and not st["valid"] and not st["pdf"]
    assert len(standin.chat_requests()) < 5


def test_a_paused_sample_resumes_and_finishes(web, tmp_path, held):
    b = open_book(web, six_page_pdf(tmp_path))
    job = web.ok("POST", f"books/{b}/sample", {})["id"]
    until(lambda: held.arrived >= 1, "a sample request in flight")
    web.ok("POST", f"jobs/{job}/pause")
    held.open()
    until(lambda: state_of(web, job) == "paused", "the sample settles paused")
    assert not web.ok("GET", f"books/{b}")["sample"]["done"]
    web.ok("POST", f"jobs/{job}/resume")
    web.server.app.jobs.wait_idle()
    done = web.ok("GET", f"jobs/{job}")
    assert done["state"] == "done", done
    st = web.ok("GET", f"books/{b}")["sample"]
    assert st["done"] and st["valid"]


def test_the_sample_size_accepts_one_page_and_the_whole_book(web, tmp_path):
    b = open_book(web, six_page_pdf(tmp_path))
    first = sample_job(web, b, pages=1)
    assert first["state"] == "done" and first["result"]["pages"] == 1
    whole = sample_job(web, b, pages=6)
    assert whole["state"] == "done" and whole["result"]["pages"] == 6
    assert web.ok("GET", f"books/{b}")["sample"]["pages"] == 6


def test_a_failed_or_ceiling_stopped_sample_is_never_done(web, book, standin):
    web.ok("PUT", f"books/{book}/settings", {"max_usd": 5})
    standin.fail_next = [401] * 10
    job = sample_job(web, book, pages=1)
    assert job["state"] == "error" and "sk-test" not in job["message"]
    st = web.ok("GET", f"books/{book}")["sample"]
    assert st["status"] == "failed" and not st["done"] and not st["valid"] and not st["pdf"]

    web.ok("PUT", f"books/{book}/settings", {"max_usd": 0.0001})
    sent = len(standin.chat_requests())
    stopped = sample_job(web, book, pages=1)
    assert stopped["state"] == "stopped" and "vượt trần" in stopped["message"]
    assert len(standin.chat_requests()) == sent
    assert not web.ok("GET", f"books/{book}")["sample"]["done"]


def test_the_trial_with_its_own_caches_stays_available_and_leaves_no_sample(web, book, standin):
    job = web.ok("POST", f"books/{book}/trial", {"models": ["deepseek:deepseek-flash", "deepseek:deepseek-v4-pro"],
                                                 "pages": "1-2"})
    web.server.app.jobs.wait_idle()
    assert web.ok("GET", f"jobs/{job['id']}")["state"] == "done"
    assert len(web.ok("GET", f"books/{book}/trial")["columns"]) == 2
    assert web.ok("GET", f"books/{book}")["sample"]["status"] == "none"


def test_a_sentence_joining_pages_n_and_n_plus_one_is_sent_once_more_on_the_full_run(web, tmp_path, standin):
    path = make_pdf(tmp_path / "straddle.pdf", [
        ["Chapter One.", "Alice sat by the river."],
        ["She was beginning to get very tired"],
        ["of sitting by her sister on the bank."],
    ])
    b = open_book(web, path)
    web.ok("PUT", f"books/{b}/settings", {"mode": "full", "max_usd": 5})
    job = sample_job(web, b, pages=2)
    assert job["state"] == "done" and job["result"]["requests"] == 3
    done = full_run(web, b)
    assert done["state"] == "done", done
    assert (done["result"]["requests"], done["result"]["cache_hits"]) == (1, 2)
    requests = [r["body"]["messages"][-1]["content"] for r in standin.chat_requests()]
    assert len(requests) == 4
    joined = [r for r in requests if "She was beginning" in r and "of sitting" in r]
    assert len(joined) == 1
