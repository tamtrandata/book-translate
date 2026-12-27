"""Intent: the local web app lets the owner open a book, pick mode and model, see the quote and ceiling,
translate, review side by side, edit one paragraph and rebuild only that page, keep keys private, and export
(captain's words in the giao-dien task; spec: DISS-3 plan, phần 2). The layout engine is a stand-in
(tests/webfixtures.py); the provider is the local stand-in server; tests/test_e2e.py runs BabelDOC itself."""
import json
import os
import stat
import threading
from dataclasses import asdict

import httpx
import pymupdf
import pytest

from booktrans import secrets, vision
from booktrans.paragraphs import Piece, occurrence_key
from booktrans.web.library import Library
from booktrans.web.server import App, LocalServer
from webfixtures import FakeEngine, make_pdf, make_scan_pdf, scan_of

ALICE = "tests/fixtures/alice-a5-p4-6.pdf"
needs_vision = pytest.mark.skipif(vision.unavailable_reason("en") is not None, reason="reads pages with Apple Vision")


class Client:
    def __init__(self, server):
        self.server = server
        self.http = httpx.Client(base_url=server.url, timeout=30)
        self.headers = {"X-Booktrans-Token": server.app.token}

    def call(self, method, path, body=None, headers=None, content=None):
        h = {**self.headers, **(headers or {})}
        r = self.http.request(method, "/api/" + path, json=body, content=content, headers=h)
        return r

    def ok(self, method, path, body=None):
        r = self.call(method, path, body)
        assert r.status_code == 200, (r.status_code, r.text)
        return r.json()

    def upload(self, pdf, pair="en-vi"):
        r = self.call("POST", f"books?name={pdf.name}&pair={pair}", content=pdf.read_bytes(),
                      headers={"Content-Type": "application/pdf"})
        self.server.app.jobs.wait_idle()
        return r


@pytest.fixture
def web(tmp_path, standin, monkeypatch):
    monkeypatch.setenv("BOOKTRANS_DEEPSEEK_URL", standin.url)
    monkeypatch.setenv("BOOKTRANS_OPENROUTER_URL", standin.url)
    standin.keep_words = {"Alice", "ALICE", "Rabbit"}
    FakeEngine.renders = []
    app = App(Library(tmp_path / "library"), engine_factory=FakeEngine)
    server = LocalServer(app, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = Client(server)
    client.ok("PUT", "keys/deepseek", {"key": "sk-test-deepseek-key-123456"})
    yield client
    app.jobs.wait_idle()
    server.shutdown()
    server.server_close()


@pytest.fixture
def pdf(tmp_path):
    return make_pdf(tmp_path / "alice.pdf")


@pytest.fixture
def book(web, pdf):
    r = web.upload(pdf)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def translate(web, book, **settings):
    web.ok("PUT", f"books/{book}/settings", settings)
    job = web.ok("POST", f"books/{book}/translate")
    web.server.app.jobs.wait_idle()
    return web.ok("GET", f"jobs/{job['id']}")


# -- local-only safety -------------------------------------------------------------------------------

def test_server_listens_on_this_computer_only(web):
    assert web.server.server_address[0] == "127.0.0.1"


@pytest.mark.parametrize("headers", [{"Host": "evil.example"}, {"Origin": "http://evil.example"}])
def test_requests_from_another_site_are_refused(web, headers):
    assert web.call("GET", "state", headers=headers).status_code == 403
    assert web.call("PUT", "keys/deepseek", {"key": "sk-attacker-key-123456"}, headers=headers).status_code == 403


def test_a_change_without_the_session_token_is_refused(web):
    r = httpx.put(web.server.url + "/api/keys/deepseek", json={"key": "sk-other-key-1234567"})
    assert r.status_code == 403
    assert secrets.get_key("deepseek") == "sk-test-deepseek-key-123456"


def test_the_page_carries_the_session_token(web):
    page = httpx.get(web.server.url + "/").text
    assert web.server.app.token in page and "__TOKEN__" not in page


# -- keys and connection test ------------------------------------------------------------------------

def test_key_is_kept_private_outside_the_project_and_never_returned(web, tmp_path):
    state = web.call("GET", "state")
    assert state.json()["keys"] == {"deepseek": True, "openrouter": False}
    assert "sk-test-deepseek-key-123456" not in state.text
    path = secrets._keys_file()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert str(path).startswith(os.environ["BOOKTRANS_HOME"])
    web.ok("DELETE", "keys/deepseek")
    assert web.ok("GET", "state")["keys"]["deepseek"] is False


def test_test_connection_says_ok_for_a_good_key_and_refused_for_a_wrong_one(web, standin):
    standin.valid_key = "sk-test-deepseek-key-123456"
    assert web.ok("POST", "connection/deepseek")["ok"] is True
    web.ok("PUT", "keys/deepseek", {"key": "sk-wrong-wrong-wrong-1234"})
    bad = web.ok("POST", "connection/deepseek")
    assert bad["ok"] is False and "từ chối khóa" in bad["message"] and "sk-wrong" not in bad["message"]


def test_test_connection_without_a_key_says_so_for_openrouter(web):
    r = web.ok("POST", "connection/openrouter")
    assert r["ok"] is False and "Chưa có khóa" in r["message"]


@pytest.mark.parametrize("script,ok", [("echo '{\"loggedIn\": true}'", True), ("echo '{\"loggedIn\": false}'; exit 1", False)])
def test_claude_test_asks_only_whether_it_is_signed_in(web, tmp_path, monkeypatch, script, ok):
    fake = tmp_path / "bin" / "claude"
    fake.parent.mkdir()
    fake.write_text(f"#!/bin/sh\n[ \"$1 $2\" = \"auth status\" ] || exit 9\n{script}\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + "/usr/bin:/bin")
    assert web.ok("POST", "connection/claude")["ok"] is ok


def test_claude_test_says_when_the_program_is_missing(web, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    r = web.ok("POST", "connection/claude")
    assert r["ok"] is False and "claude" in r["message"]


# -- opening a book ----------------------------------------------------------------------------------

@needs_vision
def test_a_scanned_english_book_opens_labelled_and_translates(web, tmp_path):
    """Captain approved DISS-114's plan: scanned PDFs are accepted, labelled «sách scan», then quoted and
    translated like any book, and the owner's file is left as it was."""
    scan = scan_of(ALICE, tmp_path / "alice-scan.pdf")
    r = web.upload(scan)
    assert r.status_code == 200, r.text
    book = r.json()["id"]
    state = web.ok("GET", f"books/{book}")
    assert state["scan"] is True and state["prepared"] and state["pages"] == 3
    assert web.ok("POST", f"books/{book}/quote")["requests"] > 0
    assert translate(web, book)["state"] == "done"
    assert web.server.app.entry(book).book.pdf.read_bytes() == scan.read_bytes()


@pytest.mark.parametrize("pdf,pair,words", [
    ("alice", "zh-vi", "chỉ đọc được sách scan tiếng Anh"),  # captain: «Chỉ tiếng Anh thôi»
    pytest.param("blank", "en-vi", "không đọc được chữ nào", marks=needs_vision),
])
def test_a_scan_that_cannot_be_read_is_refused_in_plain_words(web, tmp_path, pdf, pair, words):
    """Captain approved DISS-114's plan: another language, or a scan with no words, is refused and not saved."""
    path = tmp_path / "scan.pdf"
    scan_of(ALICE, path) if pdf == "alice" else make_scan_pdf(path)
    r = web.upload(path, pair)
    assert r.status_code == 400 and words in r.json()["error"]
    assert web.ok("GET", "state")["books"] == []


def test_a_file_that_is_not_a_pdf_is_refused(web, tmp_path):
    bad = tmp_path / "x.pdf"
    bad.write_bytes(b"not a pdf")
    assert web.upload(bad).status_code == 400


def test_opening_a_book_reads_its_paragraphs_and_the_same_file_is_one_book(web, pdf):
    first = web.upload(pdf).json()
    again = web.upload(pdf).json()
    assert first["id"] == again["id"] and len(web.ok("GET", "state")["books"]) == 1
    state = web.ok("GET", f"books/{first['id']}")
    assert state["prepared"] and state["pages"] == 3 and state["pair"] == "en-vi"


def test_languages_outside_the_five_groups_are_refused_before_a_book_is_saved(web, pdf, standin):
    """Captain's narrowed ask: only Vietnamese, Latin script, Han, Japanese and Korean; everything else ignored."""
    for src, dst in (("ar", "vi"), ("en", "ru"), ("hi", "vi"), ("th", "vi")):
        r = web.call("POST", f"books?name=x.pdf&src={src}&dst={dst}", content=pdf.read_bytes(),
                     headers={"Content-Type": "application/pdf"})
        assert r.status_code == 400
        assert "chưa có trong danh mục" in r.json()["error"]
    assert web.ok("GET", "state")["books"] == []
    root = web.server.app.library.root
    assert not root.exists() or list(root.iterdir()) == []
    assert standin.chat_requests() == []


def test_the_catalog_holds_only_the_five_supported_groups(web):
    langs = web.ok("GET", "state")["languages"]
    codes = {l["code"] for l in langs}
    assert {"vi", "en", "fr", "de", "es", "zh", "ja", "ko"} <= codes
    assert not ({"ar", "ru", "uk", "hi", "th", "el", "he"} & codes)
    assert {l["group"] for l in langs} == {"vi", "latin", "han", "ja", "ko"}
    assert all(len(l["code"]) == 2 for l in langs)


def test_typed_names_and_codes_resolve_with_a_preflight_pair_status(web):
    from urllib.parse import quote

    q = web.ok("GET", f"pair?src={quote('Pháp')}&dst={quote('tiếng Việt')}")
    assert q["pair"] == "fr-vi" and q["label"] == "Pháp → Việt" and q["status"] == "limited"
    assert any("luật chung" in n for n in q["notes"])
    assert any("chữ trong hình" in n for n in q["notes"])
    old = web.ok("GET", f"pair?src=Anh&dst={quote('Việt')}")
    assert old["pair"] == "en-vi" and old["status"] == "ok" and old["reasons"] == []
    zh = web.ok("GET", f"pair?src={quote('Trung Quốc')}&dst=vi")
    assert zh["pair"] == "zh-vi" and zh["status"] == "ok"
    bad = web.ok("GET", "pair?src=ar&dst=vi")
    assert bad["pair"] is None and bad["status"] == "blocked" and "danh mục" in bad["reasons"][0]
    near = web.ok("GET", "pair?src=frnch&dst=vi")
    assert near["status"] == "blocked" and "Pháp (fr)" in near["reasons"][0]


def test_the_three_original_pairs_stay_quick_choices(web):
    state = web.ok("GET", "state")
    assert state["pairs"] == ["en-vi", "zh-vi", "ja-vi"]
    assert state["quick_pairs"] == [
        {"pair": "en-vi", "label": "Anh → Việt"},
        {"pair": "zh-vi", "label": "Trung → Việt"},
        {"pair": "ja-vi", "label": "Nhật → Việt"},
    ]


def test_a_latin_pair_opens_as_limited_and_can_be_quoted_and_translated(web, pdf, standin):
    from urllib.parse import quote

    r = web.call("POST", f"books?name={quote('Pháp.pdf')}&src={quote('Pháp')}&dst={quote('Việt')}",
                 content=pdf.read_bytes(), headers={"Content-Type": "application/pdf"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["pair"] == "fr-vi" and b["pair_label"] == "Pháp → Việt" and b["pair_status"] == "limited"
    assert any("luật chung" in n for n in b["pair_notes"])
    assert "Chưa đọc được chữ trong hình" in b["ocr_unavailable"]
    web.server.app.jobs.wait_idle()
    assert web.ok("POST", f"books/{b['id']}/quote")["requests"] > 0
    job = translate(web, b["id"], mode="full", max_usd=5)
    assert job["state"] == "done"
    files = web.ok("GET", f"books/{b['id']}")["files"]
    assert len(files) == 1 and files[0].endswith(".vi.pdf")
    assert standin.chat_requests() != []


def test_ocr_is_off_for_a_cjk_target_and_refused_before_any_model_call(web, pdf, standin):
    r = web.call("POST", "books?name=x.pdf&src=en&dst=Trung", content=pdf.read_bytes(),
                 headers={"Content-Type": "application/pdf"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["pair"] == "en-zh" and b["pair_status"] == "limited"
    assert "bộ chữ vẽ nhãn hình" in b["ocr_unavailable"]
    web.server.app.jobs.wait_idle()
    assert web.call("PUT", f"books/{b['id']}/settings", {"ocr": True}).status_code == 400
    entry = web.server.app.library.get(b["id"])
    entry.meta["settings"]["ocr"] = True
    entry.save()
    for action in ("quote", "translate"):
        r = web.call("POST", f"books/{b['id']}/{action}")
        assert r.status_code == 409 and "bộ chữ vẽ nhãn hình" in r.json()["error"]
    assert standin.chat_requests() == []


def test_ocr_is_refused_for_a_latin_source_without_ocr_support_before_any_model_call(web, pdf, standin):
    r = web.call("POST", "books?name=x.pdf&src=Pháp&dst=Việt", content=pdf.read_bytes(),
                 headers={"Content-Type": "application/pdf"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert "Chưa đọc được chữ trong hình cho ngôn ngữ nguồn Pháp" in b["ocr_unavailable"]
    web.server.app.jobs.wait_idle()
    assert web.call("PUT", f"books/{b['id']}/settings", {"ocr": True}).status_code == 400
    entry = web.server.app.library.get(b["id"])
    entry.meta["settings"]["ocr"] = True
    entry.save()
    r = web.call("POST", f"books/{b['id']}/translate")
    assert r.status_code == 409 and "Chưa đọc được chữ trong hình" in r.json()["error"]
    assert standin.chat_requests() == []


def test_a_saved_book_with_a_blocked_pair_is_refused_before_any_model_call(web, book, standin, monkeypatch):
    from booktrans import languages

    entry = web.server.app.library.get(book)
    entry.meta["pair"] = "en-zh"
    entry.save()
    monkeypatch.setattr(languages, "PRINT_CHECKED_TARGETS", frozenset({"ja", "ko"}))
    assert web.ok("GET", f"books/{book}")["pair_status"] == "blocked"
    for path, body in (("quote", None), ("translate", None),
                       ("trial", {"models": ["deepseek:deepseek-flash", "deepseek:deepseek-v4-pro"], "pages": "1-2"}),
                       ("glossary-extract", {})):
        r = web.call("POST", f"books/{book}/{path}", body)
        assert r.status_code == 409 and "in thử một trang" in r.json()["error"], (path, r.status_code, r.text)
    assert standin.chat_requests() == []


# -- quote, ceiling, translate -----------------------------------------------------------------------

def test_quote_shows_cost_ceiling_and_money_already_spent(web, book):
    web.ok("PUT", f"books/{book}/settings", {"max_usd": 0.0001})
    q = web.ok("POST", f"books/{book}/quote")
    assert q["requests"] >= 5 and q["usd"] > 0 and q["ceiling_usd"] == 0.0001 and q["over_ceiling"] is True
    assert q["thinking"] == 4.0 and "hidden thinking" in q["line"]
    assert q["spent_usd"] == 0
    # A ceiling the quote alone fits under is crossed once money already spent on the book is added.
    web.ok("PUT", f"books/{book}/settings", {"max_usd": q["usd"] * 1.5})
    assert web.ok("POST", f"books/{book}/quote")["over_ceiling"] is False
    web.ok("POST", f"books/{book}/trial", {"models": ["deepseek:deepseek-flash", "deepseek:deepseek-v4-pro"], "pages": "1-2"})
    web.server.app.jobs.wait_idle()
    after = web.ok("POST", f"books/{book}/quote")
    assert after["spent_usd"] > 0
    assert after["over_ceiling"] is True


def test_an_openrouter_model_and_the_claude_plan_can_be_chosen_and_quoted(web, book, standin):
    standin.models = {"data": [
        {"id": "vendor/alpha", "name": "Alpha", "context_length": 32000, "pricing": {"prompt": "0.000001", "completion": "0.000002"}},
        {"id": "other/beta", "name": "Beta", "context_length": 8000, "pricing": {"prompt": "0.00001", "completion": "0.00002"}},
    ]}
    web.ok("PUT", "keys/openrouter", {"key": "sk-or-test-key-123456"})
    found = web.ok("GET", "openrouter-models?q=alp")
    assert [m["id"] for m in found] == ["vendor/alpha"]
    web.ok("PUT", f"books/{book}/settings", {"model": "openrouter:vendor/alpha", "max_usd": 50})
    assert web.ok("GET", f"books/{book}")["settings"]["model"] == "openrouter:vendor/alpha"
    q = web.ok("POST", f"books/{book}/quote")
    assert "vendor/alpha" in q["model"] and q["usd"] > 0
    web.ok("PUT", f"books/{book}/settings", {"model": "claude:sonnet"})
    q = web.ok("POST", f"books/{book}/quote")
    assert "sonnet" in q["model"] and q["usd"] == 0 and q["over_ceiling"] is False


def test_a_model_list_the_service_cannot_give_shows_its_http_failure_and_then_recovers(web, standin):
    standin.models = {"data": [{"id": "vendor/alpha", "name": "Alpha", "context_length": 1000,
                                "pricing": {"prompt": "0.000001", "completion": "0.000002"}}]}
    standin.models_fail = 1
    r = web.call("GET", "openrouter-models")
    assert r.status_code == 502 and "503" in r.text
    assert [m["id"] for m in web.ok("GET", "openrouter-models")] == ["vendor/alpha"]


def test_a_ceiling_below_the_quote_stops_the_sample_before_anything_is_sent(web, book, standin):
    web.ok("PUT", f"books/{book}/settings", {"max_usd": 0.0001})
    job = web.ok("POST", f"books/{book}/sample", {})
    web.server.app.jobs.wait_idle()
    done = web.ok("GET", f"jobs/{job['id']}")
    assert done["state"] == "stopped" and "vượt trần $0.0001 cho cả cuốn" in done["message"]
    assert standin.chat_requests() == []


def test_full_mode_exports_only_the_translated_book_with_the_same_pages(web, book, pdf):
    job = translate(web, book, mode="full", max_usd=5)
    assert job["state"] == "done", job
    files = web.ok("GET", f"books/{book}")["files"]
    assert files == ["alice.vi.pdf"]
    with pymupdf.open(pdf) as o, pymupdf.open(web.server.app.library.get(book).out / files[0]) as t:
        assert len(t) == len(o) == 3


def test_bilingual_print_mode_starts_with_the_original_page_then_its_translation(web, book, pdf):
    job = translate(web, book, mode="bilingual", layout="print", max_usd=5)
    assert job["state"] == "done" and job["result"]["replaced"] >= 5
    out = web.server.app.library.get(book).out
    with pymupdf.open(out / "alice.en-vi.print.pdf") as p, pymupdf.open(pdf) as o:
        assert len(p) == 2 * len(o) and p[0].get_text() == o[0].get_text() and "Alice" in p[1].get_text()
    assert web.call("GET", f"books/{book}/files/alice.en-vi.print.pdf").headers["content-type"] == "application/pdf"


def test_bilingual_side_by_side_makes_one_landscape_page_per_source_page(web, book):
    translate(web, book, mode="bilingual", layout="side-by-side", max_usd=5)
    with pymupdf.open(web.server.app.library.get(book).out / "alice.en-vi.side-by-side.pdf") as p:
        assert len(p) == 3 and p[0].rect.width > p[0].rect.height


def test_stopping_a_run_sends_nothing_more_and_the_next_run_continues_from_the_cache(web, book, standin):
    from booktrans import book as bk
    from booktrans.control import RunControl
    from booktrans.providers import make_provider

    entry = web.server.app.library.get(book)
    control = RunControl()
    provider = make_provider("deepseek:deepseek-flash")
    plain = provider.complete

    def stop_after_three(system, user):
        answer = plain(system, user)
        if len(standin.chat_requests()) >= 3:
            control.stop()
        return answer

    provider.complete = stop_after_three
    stopped = bk.translate(entry.book, provider, genre=None, workers=1, max_usd=None, control=control)
    assert stopped.cancelled and stopped.skipped > 0 and len(standin.chat_requests()) == 3
    done = translate(web, book, max_usd=5)
    assert done["state"] == "done" and done["result"]["cache_hits"] == 3
    assert web.ok("GET", f"books/{book}")["files"] == ["alice.en-vi.print.pdf", "alice.vi.pdf"]


def test_the_stop_button_reaches_the_running_job(web, book):
    gate = threading.Event()
    job = web.server.app.jobs.start("x", book, lambda j: gate.wait(10))
    web.ok("POST", f"jobs/{job.id}/cancel")
    assert job.control.stopped
    gate.set()
    web.server.app.jobs.wait_idle()


def test_a_provider_failure_is_shown_with_its_reason_and_the_key_is_not_in_it(web, book, standin):
    standin.fail_next = [401] * 10
    web.ok("PUT", f"books/{book}/settings", {"max_usd": 5})
    job = web.ok("POST", f"books/{book}/sample", {})
    web.server.app.jobs.wait_idle()
    done = web.ok("GET", f"jobs/{job['id']}")
    assert done["state"] == "error" and "rejected" in done["message"] and "sk-test" not in done["message"]


def test_a_second_job_while_one_runs_is_refused(web, book):
    gate = threading.Event()
    from booktrans.web.jobs import Busy

    first = web.server.app.jobs.start("x", book, lambda job: gate.wait(10))
    with pytest.raises(Busy):
        web.server.app.jobs.start("y", book, lambda job: None)
    assert web.call("POST", f"books/{book}/translate").status_code == 409
    gate.set()
    web.server.app.jobs.wait_idle()
    assert first.state == "done"


def test_model_without_a_stored_key_is_refused_before_any_job_starts(web, book):
    web.ok("DELETE", "keys/deepseek")
    r = web.call("POST", f"books/{book}/translate")
    assert r.status_code == 400 and "khóa API" in r.json()["error"]


# -- glossary -----------------------------------------------------------------------------------------

def test_an_unapproved_glossary_blocks_quote_sample_and_translation_until_approved(web, book, standin):
    web.ok("PUT", f"books/{book}/glossary", {"approved": False, "entries": [
        {"kind": "name", "source": "White Rabbit", "target": "Thỏ Trắng"}]})
    assert web.call("POST", f"books/{book}/quote").status_code == 409
    r = web.call("POST", f"books/{book}/sample", {})
    assert r.status_code == 409 and "chờ duyệt" in r.json()["error"]
    job = web.ok("POST", f"books/{book}/translate")
    web.server.app.jobs.wait_idle()
    done = web.ok("GET", f"jobs/{job['id']}")
    assert done["state"] == "error" and "chờ duyệt" in done["message"]
    assert standin.chat_requests() == []
    web.ok("PUT", f"books/{book}/glossary", {"approved": True, "entries": [
        {"kind": "name", "source": "White Rabbit", "target": "Thỏ Trắng"},
        {"kind": "address", "source": "Alice to the Rabbit", "target": "cô / bác", "note": "polite"}]})
    assert translate(web, book, max_usd=5)["state"] == "done"
    sent = " ".join(m["content"] for r in standin.chat_requests() for m in r["body"]["messages"])
    assert "White Rabbit => Thỏ Trắng" in sent and "Alice to the Rabbit => cô / bác  (polite)" in sent


@pytest.mark.parametrize("entry", [{"kind": "name", "source": "", "target": "x"}, {"kind": "mood", "source": "a", "target": "b"}])
def test_a_glossary_row_without_source_or_with_an_unknown_kind_is_refused(web, book, entry):
    assert web.call("PUT", f"books/{book}/glossary", {"entries": [entry]}).status_code == 400


def test_the_glossary_can_be_extracted_by_the_model_then_edited(web, book):
    job = web.ok("POST", f"books/{book}/glossary-extract", {})
    web.server.app.jobs.wait_idle()
    assert web.ok("GET", f"jobs/{job['id']}")["state"] == "done"
    g = web.ok("GET", f"books/{book}/glossary")
    assert g["approved"] is False and any(e["source"] == "White Rabbit" for e in g["entries"])
    assert web.call("POST", f"books/{book}/glossary-extract", {}).status_code == 409  # would overwrite edits


# -- trial --------------------------------------------------------------------------------------------

def test_trial_compares_models_and_its_cost_counts_toward_the_book(web, book):
    r = web.call("POST", f"books/{book}/trial", {"models": ["deepseek:deepseek-flash"], "pages": "1"})
    assert r.status_code == 400  # one model is not a comparison
    job = web.ok("POST", f"books/{book}/trial", {"models": ["deepseek:deepseek-flash", "deepseek:deepseek-v4-pro"], "pages": "1-2"})
    web.server.app.jobs.wait_idle()
    done = web.ok("GET", f"jobs/{job['id']}")
    assert done["state"] == "done" and [m["model"] for m in done["result"]["models"]] == [
        "deepseek:deepseek-flash", "deepseek:deepseek-v4-pro"]
    trial = web.ok("GET", f"books/{book}/trial")
    assert len(trial["columns"]) == 2 and len(trial["paragraphs"]) == 4
    assert web.ok("GET", f"books/{book}")["spent_usd"] == pytest.approx(sum(m["cost_usd"] for m in done["result"]["models"]))


def test_trial_page_range_must_look_like_a_page_range(web, book):
    r = web.call("POST", f"books/{book}/trial", {"models": ["deepseek:deepseek-flash", "deepseek:deepseek-v4-pro"], "pages": "1; rm"})
    assert r.status_code == 400


# -- review, edit, rebuild ---------------------------------------------------------------------------

def page_text(path):
    with pymupdf.open(path) as d:
        return [p.get_text() for p in d]


def test_review_shows_a_page_with_its_paragraphs_boxes_and_the_marks_of_the_checks(web, book, standin):
    standin.drop_digits_until_retry = True
    standin.never_fix = True
    translate(web, book, mode="full", max_usd=5)
    page2 = web.ok("GET", f"books/{book}/review/2")
    marked = [p for p in page2["paragraphs"] if p["issues"]]
    assert page2["pages"] == 3 and page2["translated"] and marked
    assert any(i["kind"] == "numbers" for p in marked for i in p["issues"])
    assert all(p["box"] and len(p["box"]) == 4 for p in page2["paragraphs"])
    assert {"page": 2, "level": "error"} in web.ok("GET", f"books/{book}/flagged-pages")
    assert web.call("GET", f"books/{book}/page/2/orig.png").headers["content-type"] == "image/png"
    assert web.call("GET", f"books/{book}/page/2/trans.png").content[:4] == b"\x89PNG"


@pytest.mark.parametrize("text", ["", "   "])
def test_an_empty_edit_is_refused(web, book, text):
    translate(web, book, mode="full", max_usd=5)
    source = web.ok("GET", f"books/{book}/review/1")["paragraphs"][1]["source"]
    assert web.call("PUT", f"books/{book}/paragraph", {"source": source, "translation": text}).status_code == 400


def test_an_edit_that_loses_a_placeholder_is_refused_and_not_stored(web, book):
    translate(web, book, mode="full", max_usd=5)
    lib = web.server.app.library.get(book)
    source = "Alice had {v1} pictures"
    paragraphs = json.loads(lib.book.paragraphs_file.read_text())
    paragraphs["paragraphs"].append(source)
    lib.book.paragraphs_file.write_text(json.dumps(paragraphs))
    r = web.call("PUT", f"books/{book}/paragraph", {"source": source, "translation": "Alice có tranh"})
    assert r.status_code == 400 and "placeholders" in r.json()["error"]
    assert not lib.book.edits_file.exists()


def test_an_edit_for_text_that_is_not_in_the_book_is_refused(web, book):
    assert web.call("PUT", f"books/{book}/paragraph", {"source": "never printed", "translation": "x"}).status_code == 400


def test_an_edit_sent_with_the_paragraph_number_changes_only_that_paragraph_of_two_with_the_same_words(web, book):
    """DISS-84: a running title that prints on two pages is edited on one of them."""
    translate(web, book, mode="full", max_usd=5)
    lib = web.server.app.library.get(book)
    shown = {n: web.ok("GET", f"books/{book}/review/{n}")["paragraphs"] for n in (1, 2, 3)}
    where = {p["id"]: (n, tuple(p["box"])) for n, paragraphs in shown.items() for p in paragraphs}
    stored = json.loads(lib.book.paragraphs_file.read_text())
    assert sorted(where) == list(range(len(stored["paragraphs"])))
    title = shown[1][0]["source"]
    stored["paragraphs"].append(title)  # the same title again, printed on page 3
    again = len(stored["paragraphs"]) - 1
    places = [where[i] for i in range(again)] + [(3, where[shown[3][0]["id"]][1])]
    stored["pieces"] = [asdict(Piece(page=page, box=box, occurrence=i)) for i, (page, box) in enumerate(places)]
    lib.book.paragraphs_file.write_text(json.dumps(stored))
    refused = web.call("PUT", f"books/{book}/paragraph", {"source": title, "translation": "TITLE"})
    assert refused.status_code == 400 and "which one" in refused.json()["error"]
    web.ok("PUT", f"books/{book}/paragraph", {"id": again, "source": title, "translation": "TITLE"})
    assert json.loads(lib.book.edits_file.read_text()) == {occurrence_key(3, again, title): "TITLE"}
    first = web.ok("GET", f"books/{book}/review/1")["paragraphs"][0]
    last = next(p for p in web.ok("GET", f"books/{book}/review/3")["paragraphs"] if p["id"] == again)
    assert (first["edited"], first["translation"] != "TITLE") == (False, True)
    assert (last["edited"], last["translation"]) == (True, "TITLE")


def test_editing_one_paragraph_rebuilds_that_page_and_leaves_the_others_as_they_were(web, book):
    translate(web, book, mode="bilingual", layout="print", max_usd=5)
    lib = web.server.app.library.get(book)
    full = lib.out / "alice.vi.pdf"
    before = page_text(full)
    source = web.ok("GET", f"books/{book}/review/2")["paragraphs"][0]["source"]
    edit = web.ok("PUT", f"books/{book}/paragraph", {"source": source, "translation": "MY OWN WORDS FOR PAGE TWO"})
    assert edit["issues"] == [] or all(i["severity"] == "warn" for i in edit["issues"])
    assert page_text(full) == before  # saving alone changes no PDF
    FakeEngine.renders.clear()
    job = web.ok("POST", f"books/{book}/rebuild", {"page": 2})
    web.server.app.jobs.wait_idle()
    assert web.ok("GET", f"jobs/{job['id']}")["state"] == "done"
    after = page_text(full)
    assert FakeEngine.renders == ["2"]  # one page was built, not the book
    assert "MY OWN WORDS FOR PAGE TWO" in after[1].replace("\n", " ")
    assert after[0] == before[0] and after[2] == before[2] and len(after) == 3
    assert "MY OWN WORDS" not in " ".join(page_text(lib.pdf))
    print_pdf = page_text(lib.out / "alice.en-vi.print.pdf")
    assert any("MY OWN WORDS FOR PAGE TWO" in t.replace("\n", " ") for t in print_pdf)  # the bilingual file follows
    page2 = web.ok("GET", f"books/{book}/review/2")["paragraphs"][0]
    assert page2["edited"] and page2["translation"] == "MY OWN WORDS FOR PAGE TWO"


def test_a_hand_edit_survives_translating_the_book_again(web, book):
    translate(web, book, mode="full", max_usd=5)
    source = web.ok("GET", f"books/{book}/review/1")["paragraphs"][0]["source"]
    web.ok("PUT", f"books/{book}/paragraph", {"source": source, "translation": "KEEP THIS HEADING"})
    translate(web, book, mode="full", max_usd=9)
    assert "KEEP THIS HEADING" in " ".join(page_text(web.server.app.library.get(book).out / "alice.vi.pdf")[0:1])


def test_a_fresh_check_after_an_edit_clears_or_sets_the_mark(web, book, standin):
    standin.drop_digits_until_retry = True
    standin.never_fix = True
    translate(web, book, mode="full", max_usd=5)
    marked = next(p for p in web.ok("GET", f"books/{book}/review/2")["paragraphs"] if p["issues"])
    fixed = web.ok("PUT", f"books/{book}/paragraph", {"source": marked["source"],
                                                     "translation": marked["source"].replace("o'clock", "giờ")})
    assert fixed["issues"] == []
    again = next(p for p in web.ok("GET", f"books/{book}/review/2")["paragraphs"] if p["id"] == marked["id"])
    assert again["issues"] == []
    assert {"page": 2, "level": "error"} not in web.ok("GET", f"books/{book}/flagged-pages")
    # An edit that drops the number sets the mark again, on the edited text.
    broken = web.ok("PUT", f"books/{book}/paragraph", {"source": marked["source"], "translation": "Không còn số nào."})
    assert any(i["kind"] == "numbers" for i in broken["issues"])
    now = next(p for p in web.ok("GET", f"books/{book}/review/2")["paragraphs"] if p["id"] == marked["id"])
    assert any(i["kind"] == "numbers" for i in now["issues"]) and now["edited"]


def test_the_marks_of_an_edited_paragraph_survive_the_next_translation_run(web, book, standin):
    standin.drop_digits_until_retry = True
    standin.never_fix = True
    translate(web, book, mode="full", max_usd=5)
    marked = next(p for p in web.ok("GET", f"books/{book}/review/2")["paragraphs"] if p["issues"])
    web.ok("PUT", f"books/{book}/paragraph", {"source": marked["source"], "translation": marked["source"].replace("o'clock", "giờ")})
    translate(web, book, mode="full", max_usd=5)  # the run rewrites flags.json from the model's own output
    again = next(p for p in web.ok("GET", f"books/{book}/review/2")["paragraphs"] if p["id"] == marked["id"])
    assert again["issues"] == [] and again["edited"]


def test_a_stopped_run_keeps_the_last_finished_translation_for_page_rebuilds(web, book, standin):
    from booktrans import book as bk
    from booktrans.control import RunControl
    from booktrans.providers import make_provider

    translate(web, book, mode="full", max_usd=5)
    entry = web.server.app.library.get(book)
    before = (entry.book.work / "translations.json").read_text()
    flags = (entry.book.work / "flags.json").read_text()
    seen = len(standin.chat_requests())
    control = RunControl()
    control.stop()
    stopped = bk.translate(entry.book, make_provider("deepseek:deepseek-flash"), genre=None, workers=1,
                           max_usd=None, control=control)
    assert stopped.cancelled
    assert (entry.book.work / "translations.json").read_text() == before
    assert (entry.book.work / "flags.json").read_text() == flags
    assert len(standin.chat_requests()) == seen


def test_a_new_book_opens_while_another_books_job_runs(web, book, tmp_path):
    """Captain's words: "cho phép dịch cùng 1 lúc nhiều sách khác nhau"."""
    gate = threading.Event()
    first = web.server.app.jobs.start("x", book, lambda j: gate.wait(20))
    try:
        r = web.call("POST", "books?name=b.pdf&pair=en-vi",
                     content=make_pdf(tmp_path / "b.pdf", [["A second book with a paragraph of its own, long enough to count as text."]]).read_bytes(),
                     headers={"Content-Type": "application/pdf"})
        assert r.status_code == 200, r.text
        assert len(web.ok("GET", "state")["books"]) == 2
        assert first.finished is None
    finally:
        gate.set()


def test_the_layout_faults_measured_in_the_built_pdf_reach_the_review_screen(web, book):
    translate(web, book, mode="full", max_usd=5)
    entry = web.server.app.library.get(book)
    path = entry.book.work / "layout-report.json"
    report = json.loads(path.read_text())
    report = {k: ([] if isinstance(v, list) else v) for k, v in report.items()}
    report["overlaps"] = [{"page": 2, "a": "Chữ một", "b": "Chữ hai"}]
    report["wide_gaps"] = [{"page": 3, "text": "một  khoảng"}]
    path.write_text(json.dumps(report))
    assert [m["kind"] for m in web.ok("GET", f"books/{book}/review/2")["layout"]] == ["overlap"]
    assert web.ok("GET", f"books/{book}/review/1")["layout"] == []
    levels = {f["page"]: f["level"] for f in web.ok("GET", f"books/{book}/flagged-pages")}
    assert levels[2] == "warn" and levels[3] == "warn"


def test_rebuilding_a_page_before_the_book_is_translated_is_refused(web, book):
    r = web.call("POST", f"books/{book}/rebuild", {"page": 1})
    assert r.status_code == 409


def test_a_page_outside_the_book_is_refused(web, book):
    translate(web, book, mode="full", max_usd=5)
    assert web.call("GET", f"books/{book}/review/9").status_code == 400
    assert web.call("POST", f"books/{book}/rebuild", {"page": 9}).status_code == 400


# -- export and files ----------------------------------------------------------------------------------

def test_export_makes_the_other_layout_from_the_finished_translation(web, book):
    translate(web, book, mode="full", max_usd=5)
    assert web.ok("POST", f"books/{book}/export", {"layout": "print"})["file"] == "alice.en-vi.print.pdf"
    assert "alice.en-vi.print.pdf" in web.ok("GET", f"books/{book}")["files"]
    assert web.call("POST", f"books/{book}/export", {"layout": "tri-fold"}).status_code == 400


def test_a_download_name_cannot_leave_the_books_output_folder(web, book):
    translate(web, book, mode="full", max_usd=5)
    for name in ("..%2Fmeta.json", "..%2F..%2Fkeys.json", "alice.vi.pdf.try"):
        assert web.call("GET", f"books/{book}/files/{name}").status_code == 404


def test_settings_reject_an_unknown_model_or_mode(web, book):
    assert web.call("PUT", f"books/{book}/settings", {"model": "gpt:5"}).status_code == 400
    assert web.call("PUT", f"books/{book}/settings", {"mode": "poster"}).status_code == 400
    assert web.call("PUT", f"books/{book}/settings", {"max_usd": -1}).status_code == 400
