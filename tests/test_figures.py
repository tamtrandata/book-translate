"""Intent: the words inside a PDF's pictures can be translated, as an option that is off until the owner turns it on
(captain's words: "thêm tính năng OCR để có thể dịch các chữ trong ảnh trong file pdf. tuy nhiên tính năng OCR này là 1
option mặc định là tắt, chỉ khi nào tôi chủ đích bật lên thì mới sử dụng nó thôi"), in the way the approved plan DISS-54
part ocr-hinh describes. The chart is drawn here; no book from anyone's library is used. BabelDOC is
tests/webfixtures.FakeEngine and the model the local stand-in; Apple Vision is real where a test says so."""
import json
import subprocess
import sys
import threading
from pathlib import Path

import pymupdf
import pytest

from booktrans import book as bk
from booktrans import cli, figure_paint, figures as figs, vision
from booktrans.cache import Cache
from booktrans.control import RunControl, Stopped
from booktrans.engine import assets as whole_downloads
from booktrans.providers import ProviderError
from booktrans.languages import parse_pair
from booktrans.providers import DeepSeekProvider
from booktrans.quote import OverCeiling
from booktrans.translate import BookTranslator
from booktrans.web.library import DEFAULT_SETTINGS
from standin import pseudo_vi
from test_web import book, translate, web  # noqa: F401  (fixtures)
from webfixtures import make_pdf, seed_accepted_sample

PROSE = ("The town library counted its visitors for one year and drew the result as a chart, "
         "so that the librarians could decide when to keep the reading room open late.")
PICTURE = pymupdf.Rect(40, 200, 380, 427)


def chart_book(path: Path) -> Path:
    """One page: a paragraph of real text and, below it, a raster chart with words inside."""
    with pymupdf.open() as chart:
        p = chart.new_page(width=340, height=227)
        p.insert_text((92, 26), "Library visits by month", fontsize=14)
        p.insert_text((30, 176), "number of visitors", fontsize=11, rotate=90)
        p.draw_line((57, 42), (57, 188))
        p.draw_line((57, 188), (325, 188))
        p.draw_line((82, 58), (100, 58), color=(0.85, 0.2, 0.15), width=3)
        p.insert_text((106, 62), "Members", fontsize=10)
        pix = p.get_pixmap(dpi=216, alpha=False)
    with pymupdf.open() as doc:
        page = doc.new_page(width=420, height=595)
        page.insert_textbox(pymupdf.Rect(40, 50, 380, 170), PROSE, fontsize=10)
        page.insert_image(PICTURE, pixmap=pix)
        doc.save(path)
    return path


def line(*words, confidence=1.0):
    """An OCR line as Apple Vision returns it: (text, left, right) per word, in fractions of the picture."""
    return vision.Line(confidence, [vision.Word(t, (a, 0.40, b, 0.45), 0) for t, a, b in words])


def texts_of(lines) -> list[str]:
    return [label.text for label in figs.labels_from(lines, tuple(PICTURE))]


def chart_reader(png, width, height, src):
    """What Apple Vision answers for chart_book's picture, to the second decimal."""
    return [vision.Line(1.0, [vision.Word("Members", (0.29, 0.21, 0.42, 0.29), 0)]),
            vision.Line(1.0, [vision.Word("Library", (0.27, 0.05, 0.41, 0.125), 0),
                              vision.Word("visits", (0.43, 0.05, 0.54, 0.125), 0),
                              vision.Word("by", (0.56, 0.05, 0.62, 0.125), 0),
                              vision.Word("month", (0.63, 0.05, 0.76, 0.125), 0)])]


@pytest.fixture
def ocr_reader(monkeypatch):
    monkeypatch.setattr(vision, "read_lines", chart_reader)
    monkeypatch.setattr(vision, "unavailable_reason", lambda src=None: None)


@pytest.fixture
def chart(tmp_path):
    return chart_book(tmp_path / "visits.pdf")


@pytest.fixture
def pdf(chart):
    return chart


@pytest.fixture
def nobody_reads(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the figure reader was called with OCR off")

    monkeypatch.setattr(figs, "read", refuse)
    monkeypatch.setattr(vision, "read_lines", refuse)


# -- off unless turned on ----------------------------------------------------------------------------

def test_a_new_book_starts_with_ocr_off(web, book):
    assert DEFAULT_SETTINGS["ocr"] is False
    assert web.ok("GET", f"books/{book}")["settings"]["ocr"] is False


def test_with_ocr_off_a_quote_and_a_whole_translation_never_call_the_figure_reader(web, book, standin, nobody_reads):
    web.ok("POST", f"books/{book}/quote")
    job = translate(web, book, mode="full")
    assert job["state"] == "done", job
    entry = web.server.app.entry(book)
    assert not (entry.book.work / "ocr.json").exists()
    assert not any("<labels>" in r["body"]["messages"][-1]["content"] for r in standin.chat_requests())
    assert "figure_text" not in json.loads((entry.book.work / "layout-report.json").read_text())


def test_a_book_saved_before_the_switch_existed_is_off(web, book, nobody_reads):
    library = web.server.app.library
    meta = web.server.app.entry(book).dir / "meta.json"
    saved = json.loads(meta.read_text())
    del saved["settings"]["ocr"]
    saved["settings"]["mode"] = "full"
    meta.write_text(json.dumps(saved))
    assert "ocr" not in library.get(book).meta["settings"]
    seed_accepted_sample(web, book)
    job = web.ok("POST", f"books/{book}/translate")
    web.server.app.jobs.wait_idle()
    assert web.ok("GET", f"jobs/{job['id']}")["state"] == "done"


def test_importing_the_app_loads_nothing_of_apple_vision():
    probe = ("import sys, booktrans.cli, booktrans.web.server, booktrans.figures, booktrans.figure_paint; "
             "print(sorted(m for m in ('Vision', 'objc', 'Foundation') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


# -- where it cannot run -----------------------------------------------------------------------------

def test_on_a_system_without_apple_vision_the_reason_says_so(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert "macOS" in vision.unavailable_reason()


def test_the_switch_cannot_be_turned_on_where_vision_is_missing(web, book, monkeypatch):
    monkeypatch.setattr(vision, "unavailable_reason", lambda src=None: "Tính năng này chỉ chạy trên macOS.")
    assert web.ok("GET", "state")["ocr_unavailable"] == "Tính năng này chỉ chạy trên macOS."
    r = web.call("PUT", f"books/{book}/settings", {"ocr": True})
    assert r.status_code >= 400 and "macOS" in r.text
    assert web.ok("GET", f"books/{book}")["settings"]["ocr"] is False


def test_a_book_left_on_and_moved_to_such_a_system_is_refused_before_any_work(web, book, ocr_reader, monkeypatch, standin):
    web.ok("PUT", f"books/{book}/settings", {"ocr": True})
    monkeypatch.setattr(vision, "unavailable_reason", lambda src=None: "Tính năng này chỉ chạy trên macOS.")
    r = web.call("POST", f"books/{book}/translate")
    assert r.status_code == 409 and "macOS" in r.text
    assert web.call("POST", f"books/{book}/quote").status_code == 409
    assert standin.chat_requests() == []


# -- reading -----------------------------------------------------------------------------------------

def test_a_legend_swatch_splits_one_ocr_line_into_two_labels_and_stays_out_of_both():
    read = line(("Members", 0.10, 0.22), ("—", 0.235, 0.265), ("Guests", 0.28, 0.38))
    assert texts_of([read]) == ["Members", "Guests"]


def test_words_far_apart_on_one_line_are_two_labels():
    assert texts_of([line(("January", 0.05, 0.16), ("April", 0.60, 0.68))]) == ["January", "April"]


def test_words_side_by_side_are_one_label_boxed_in_page_points():
    (label,) = figs.labels_from([line(("month", 0.30, 0.40), ("of", 0.41, 0.45), ("the", 0.46, 0.51), ("year", 0.52, 0.60))],
                                tuple(PICTURE))
    assert label.text == "month of the year"
    assert label.box == pytest.approx((40 + 0.30 * 340, 200 + 0.40 * 227, 40 + 0.60 * 340, 200 + 0.45 * 227), abs=0.02)


@pytest.mark.parametrize("text", ["2019", "8", "A", "3.5%", "x"])
def test_a_label_with_fewer_than_two_letters_is_left_alone(text):
    assert texts_of([line((text, 0.1, 0.2))]) == []


def test_a_label_apple_vision_is_unsure_of_is_left_alone():
    assert texts_of([line(("Members", 0.1, 0.3), confidence=0.3)]) == []
    assert texts_of([line(("Members", 0.1, 0.3), confidence=0.5)]) == ["Members"]


def test_words_the_pdf_already_holds_as_text_over_the_picture_are_not_read_twice(tmp_path):
    path = chart_book(tmp_path / "plain.pdf")
    with pymupdf.open(path) as doc:
        x0, y0 = PICTURE.x0 + 0.29 * PICTURE.width, PICTURE.y0 + 0.28 * PICTURE.height
        doc[0].insert_text((x0, y0), "Members", fontsize=12)
        doc.saveIncr()
    found = figs.read(path, "en", [1], reader=chart_reader)
    assert [label.text for f in found for label in f.labels] == ["Library visits by month"]


@pytest.mark.parametrize("side,expected", [(70, 0), (75, 1)])
def test_only_a_picture_covering_two_percent_of_the_page_is_read(tmp_path, side, expected):
    path = tmp_path / "icon.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=500, height=500)  # 2% of it is a square of side 70.7
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
        pix.clear_with(180)
        page.insert_image(pymupdf.Rect(50, 50, 50 + side, 50 + side), pixmap=pix)
        doc.save(path)
    seen = []
    figs.read(path, "en", [1], reader=lambda *a: seen.append(a) or [])
    assert len(seen) == expected


def test_the_reader_gets_the_picture_at_three_times_its_size_and_the_books_language(chart):
    seen = []
    figs.read(chart, "ja", [1], reader=lambda png, w, h, src: seen.append((w, h, src)) or [])
    assert seen == [(340 * 3, 227 * 3, "ja")]


def test_a_stop_ends_the_reading_before_the_next_picture(chart):
    def stop():
        raise Stopped()

    seen = []
    with pytest.raises(Stopped):
        figs.read(chart, "en", [1], checkpoint=stop, reader=lambda *a: seen.append(a) or [])
    assert seen == []


def test_what_was_read_is_reused_for_the_same_pdf_and_language_only(tmp_path, chart):
    found = figs.read(chart, "en", [1], reader=chart_reader)
    figs.save(tmp_path, "abc", "en", [1], found)
    assert figs.load(tmp_path, "abc", "en", [1]) == found
    assert figs.load(tmp_path, "other-pdf", "en", [1]) is None
    assert figs.load(tmp_path, "abc", "ja", [1]) is None
    assert figs.load(tmp_path, "abc", "en", [1, 2]) is None


@pytest.mark.parametrize("press", ["stop", "pause"])
def test_a_book_stopped_or_paused_while_it_waits_for_apple_vision_does_not_start_reading(chart, press):
    control = RunControl()
    seen, ended = [], []

    def run():
        try:
            figs.read(chart, "en", [1], checkpoint=control.checkpoint, holding=control.holding,
                      reader=lambda *a: seen.append(a) or [])
        except Stopped:
            ended.append("stopped")

    another_book = vision._lock
    another_book.acquire()
    worker = threading.Thread(target=run)
    try:
        worker.start()
        worker.join(0.5)
        assert worker.is_alive() and seen == []
        getattr(control, press)()
    finally:
        another_book.release()
    worker.join(1.0)
    assert seen == []
    if press == "pause":
        assert worker.is_alive() and not another_book.locked()
        control.resume()
        worker.join(10)
        assert len(seen) == 1
    else:
        assert ended == ["stopped"]


@pytest.mark.skipif(vision.unavailable_reason("en") is not None, reason="Apple Vision runs on macOS only")
def test_apple_vision_reads_the_words_of_a_real_picture_the_upright_axis_title_included(chart):
    labels = {label.text.lower(): label.angle for f in figs.read(chart, "en", [1]) for label in f.labels}
    assert labels == {"library visits by month": 0, "number of visitors": 90, "members": 0}


CJK_CHARTS = {
    "zh": ("china-s", "图书馆访问量", "会员人数", "访客人数"),
    "ja": ("japan", "図書館の来館者", "会員の数", "ゲストの数"),
}


@pytest.mark.skipif(vision.unavailable_reason("en") is not None, reason="Apple Vision runs on macOS only")
@pytest.mark.parametrize("src", list(CJK_CHARTS))
def test_apple_vision_reads_chinese_and_japanese_legend_labels_without_their_swatch(tmp_path, src):
    # Intent: translate the words inside a PDF's pictures, zh-vi and ja-vi included. Vision reads a legend's
    # stroke as a dash joined to the label: the Chinese labels were dropped and the Japanese kept the dash.
    font, title, first, second = CJK_CHARTS[src]
    with pymupdf.open() as chart:
        p = chart.new_page(width=360, height=240)
        p.draw_rect(p.rect, color=None, fill=(1, 1, 1))
        p.insert_text((100, 40), title, fontsize=22, fontname=font)
        p.draw_line((58, 200), (330, 200))
        p.draw_line((58, 200), (58, 60))
        p.draw_line((82, 98), (112, 98), color=(0.85, 0.2, 0.15), width=4)
        p.insert_text((124, 104), first, fontsize=17, fontname=font)
        p.draw_line((82, 148), (112, 148), color=(0.1, 0.45, 0.75), width=4)
        p.insert_text((124, 154), second, fontsize=17, fontname=font)
        pix = p.get_pixmap(dpi=216, alpha=False)
    with pymupdf.open() as doc:
        doc.new_page(width=420, height=595).insert_image(PICTURE, pixmap=pix)
        doc.save(tmp_path / "chart.pdf")
    labels = {label.text: label.box for f in figs.read(tmp_path / "chart.pdf", src, [1]) for label in f.labels}
    assert set(labels) == {title, first, second}
    swatch_end = PICTURE.x0 + 112 * PICTURE.width / 360
    assert labels[first][0] > swatch_end and labels[second][0] > swatch_end


def stroke_then(text):
    """A reader for chart_book's picture that sees its legend stroke and "Members" as one line starting with `text`'s dash;
    the second answer is what Vision says about that line cut after the stroke."""
    calls = []

    def reader(png, width, height, src):
        calls.append((width, height))
        if len(calls) == 1:
            return [vision.Line(1.0, [vision.Word(text, (0.24, 0.21, 0.42, 0.29), 0)])]
        return [vision.Line(1.0, [vision.Word("Members", (0.2, 0.1, 0.9, 0.9), 0)])]

    return reader, calls


@pytest.mark.parametrize("text, readings, kept", [("－Members", 2, "Members"), ("－５度以下", 1, "－５度以下"),
                                                  ("-AB12", 1, "-AB12")])
def test_a_dash_before_a_number_or_a_code_stays_and_one_before_words_is_read_again_without_it(chart, text, readings, kept):
    # Intent: figure numbers and codes reach the model unchanged; a legend's stroke does not.
    reader, calls = stroke_then(text)
    labels = [label.text for f in figs.read(chart, "en", [1], reader=reader) for label in f.labels]
    assert (len(calls), labels) == (readings, [kept])


@pytest.mark.parametrize("gap, kept", [(0.05, ["－ ５度以下"]), (0.6, ["５度以下"])])
def test_a_dash_set_tight_against_a_number_is_its_minus_and_one_standing_apart_is_a_legend_stroke(gap, kept):
    # Intent: figure numbers reach the model unchanged; a legend's stroke does not, whether Vision joins it or not.
    height = 0.05
    dash = vision.Word("－", (0.10, 0.40, 0.14, 0.40 + height), 0)
    number = vision.Word("５度以下", (0.14 + gap * height, 0.40, 0.40, 0.40 + height), 0)
    assert texts_of([vision.Line(1.0, [dash, number])]) == kept


def test_a_small_minus_sign_beside_a_tall_number_stays_one_label():
    # Intent: figure numbers reach the model unchanged, however small the sign Vision boxes is.
    dash = vision.Word("－", (0.10, 0.45, 0.14, 0.46), 0)
    number = vision.Word("５度以下", (0.1534, 0.40, 0.40, 0.50), 0)
    assert texts_of([vision.Line(1.0, [dash, number])]) == ["－ ５度以下"]


@pytest.mark.parametrize("press", ["stop", "pause"])
def test_a_stop_or_a_pause_during_the_first_reading_ends_the_readings_of_the_strokes_after_it(chart, press):
    # Intent: a stopped or paused book starts no more Apple Vision work and keeps no other book waiting.
    control = RunControl()
    reader, calls = stroke_then("－Members")
    first = reader

    def pressing(*a):
        out = first(*a)
        if len(calls) == 1:
            getattr(control, press)()
        return out

    ended = []

    def run():
        try:
            figs.read(chart, "en", [1], checkpoint=control.checkpoint, holding=control.holding, reader=pressing)
        except Stopped:
            ended.append("stopped")

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    try:
        worker.join(0.5)
        assert len(calls) == 1 and not vision._lock.locked()
        assert worker.is_alive() == (press == "pause")
    finally:
        control.resume()
        worker.join(10)
    if press == "pause":
        assert len(calls) == 2
    else:
        assert ended == ["stopped"]


# -- translating -------------------------------------------------------------------------------------

def figures_of(*texts_per_figure):
    return [figs.Figure(n, tuple(PICTURE), [figs.Label(t, (100, 250 + 20 * i, 180, 262 + 20 * i), 0)
                                            for i, t in enumerate(texts)])
            for n, texts in enumerate(texts_per_figure, 1)]


TWO = figures_of(["Library visits by month", "Members", "Guests"], ["month of the year", "Peak season"])


def translator(standin, tmp_path, **kw):
    p = DeepSeekProvider(api_key="k", base_url=standin.url)
    return BookTranslator(p, Cache(tmp_path / "c.sqlite"), parse_pair("en-vi"), workers=1, **kw)


def test_each_picture_goes_out_as_one_request_with_its_labels_numbered(standin, tmp_path):
    result = translator(standin, tmp_path).run([], figures=TWO)
    asked = [r["body"]["messages"][-1]["content"] for r in standin.chat_requests()]
    assert len(asked) == 2
    assert "<labels>\n1. Library visits by month\n2. Members\n3. Guests\n</labels>" in asked[0]
    assert "<labels>\n1. month of the year\n2. Peak season\n</labels>" in asked[1]
    assert result.labels == {figs.label_key(f.page, label): pseudo_vi(label.text) for f in TWO for label in f.labels}


def test_a_second_run_takes_the_labels_from_the_cache(standin, tmp_path):
    first = translator(standin, tmp_path).run([], figures=TWO)
    again = translator(standin, tmp_path).run([], figures=TWO)
    assert len(standin.chat_requests()) == 2
    assert again.cache_hits == 2 and again.labels == first.labels


def test_the_quote_counts_one_request_per_picture_beside_the_paragraphs(standin, tmp_path):
    bt = translator(standin, tmp_path)
    assert bt.quote([PROSE], figures=TWO).requests == 3
    bt.run([], figures=TWO)
    after = bt.quote([PROSE], figures=TWO)
    assert (after.requests, after.cached) == (1, 2)


def test_the_money_ceiling_refuses_picture_requests_before_any_is_sent(standin, tmp_path):
    with pytest.raises(OverCeiling):
        translator(standin, tmp_path, max_usd=0.0).run([], figures=TWO)
    assert standin.chat_requests() == []


def test_the_quote_counts_the_numbers_an_answer_has_to_repeat(standin, tmp_path):
    ticks = figures_of([f"tick{c}" for c in "abcdefghij"])
    bt = translator(standin, tmp_path)
    words_only = BookTranslator.quote(bt, ["\n".join(f"tick{c}" for c in "abcdefghij")]).completion_tokens
    assert bt.quote([], figures=ticks).completion_tokens >= words_only + 10


def test_a_picture_the_provider_fails_on_keeps_its_labels_beside_the_flags(standin, tmp_path):
    bt = translator(standin, tmp_path)
    real = bt.provider.complete

    def complete(system, user):
        if "Peak season" in user:
            raise ProviderError("the model declined this request")
        return real(system, user)

    bt.provider.complete = complete
    result = bt.run([], figures=TWO)
    failed = {figs.label_key(2, label): label.text for label in TWO[1].labels}
    assert {k: v for k, v in result.labels.items() if figs.key_page(k) == 2} == failed
    assert {f.source for f in result.flags if f.kept_source} == set(failed)


def test_an_answer_without_the_numbered_lines_keeps_the_labels_as_they_are_and_flags_them(standin, tmp_path):
    bt = translator(standin, tmp_path)
    real = bt.provider.complete
    from dataclasses import replace

    bt.provider.complete = lambda s, u: replace(real(s, u), text="Xin lỗi, tôi không thấy hình nào.")
    result = bt.run([], figures=TWO[1:])
    assert result.labels == {figs.label_key(2, label): label.text for label in TWO[1].labels}
    keys = set(result.labels)
    assert {f.source for f in result.flags if f.kept_source} == keys


# -- printing ----------------------------------------------------------------------------------------

def vector_chart(path: Path, draw) -> Path:
    """A page whose picture is drawn straight on it, so a test knows where every mark is."""
    with pymupdf.open() as doc:
        draw(doc.new_page(width=420, height=595))
        doc.save(path)
    return path


def spans(path: Path) -> list[tuple[str, float, tuple]]:
    with pymupdf.open(path) as doc:
        return [(s["text"], s["size"], tuple(round(v) for v in ln["dir"]))
                for b in doc[0].get_text("dict")["blocks"] if b["type"] == 0
                for ln in b["lines"] for s in ln["spans"] if "Noto" in s["font"]]


def picture_of(path: Path) -> list[figs.Label]:
    """The labels as OCR would box them: the bounds of the words drawn on the page."""
    with pymupdf.open(path) as doc:
        return [figs.Label(" ".join(s["text"] for s in ln["spans"]), tuple(ln["bbox"]),
                           90 if round(ln["dir"][1]) == -1 else 0)
                for b in doc[0].get_text("dict")["blocks"] if b["type"] == 0 for ln in b["lines"]]


def paint(path: Path, vietnamese: dict[str, str]):
    labels = picture_of(path)
    figure = figs.Figure(1, (0, 0, 420, 595), labels)
    translations = {figs.label_key(1, label): vietnamese[label.text] for label in labels if label.text in vietnamese}
    return figure_paint.paint(path, [figure], translations, [1], figure_paint.font_file())


def test_a_label_is_printed_in_vietnamese_at_about_its_own_size(tmp_path):
    path = vector_chart(tmp_path / "a.pdf", lambda p: p.insert_text((100, 100), "Members", fontsize=12))
    assert paint(path, {"Members": "Hội viên"}) == (1, [])
    ((text, size, direction),) = spans(path)
    assert text == "Hội viên" and direction == (1, 0)
    assert 10 < size < 14


def test_an_upright_label_is_printed_upright(tmp_path):
    path = vector_chart(tmp_path / "a.pdf", lambda p: p.insert_text((100, 300), "number of visitors", fontsize=11, rotate=90))
    assert paint(path, {"number of visitors": "số lượt khách"})[0] == 1
    assert [(t, d) for t, _, d in spans(path)] == [("số lượt khách", (0, -1))]


def test_labels_in_one_row_are_printed_at_one_size(tmp_path):
    def draw(p):
        p.insert_text((60, 300), "January", fontsize=10)
        p.insert_text((190, 300), "April", fontsize=11.5)
        p.insert_text((320, 300), "July", fontsize=10)

    path = vector_chart(tmp_path / "a.pdf", draw)
    assert paint(path, {"January": "Tháng Một", "April": "Tháng Tư", "July": "Tháng Bảy"})[0] == 3
    assert len({round(size, 2) for _, size, _ in spans(path)}) == 1


def test_a_label_that_would_shrink_below_seventy_percent_keeps_its_words_and_is_reported(tmp_path):
    def draw(p):
        p.draw_rect(pymupdf.Rect(246, 150, 392, 186))
        p.insert_text((255, 172), "Peak season", fontsize=11)

    path = vector_chart(tmp_path / "a.pdf", draw)
    before = path.read_bytes()
    long = "Mùa cao điểm đông khách nhất trong cả năm"
    (label,) = picture_of(path)
    assert paint(path, {"Peak season": long}) == (0, [{"key": figs.label_key(1, label), "page": 1, "text": "Peak season",
                                                      "translation": long}])
    assert path.read_bytes() == before


def paint_blocks(path: Path, labels: list[figs.Label], texts: list[str], marks: list[float] = ()) -> dict[str, float]:
    """Paint labels whose ink is a solid block filling their box, so capitals measure exactly height / 0.72 points.
    `marks` are the x of vertical lines drawn beside them. Returns the size each text was printed at."""
    def draw(p):
        for label in labels:
            p.draw_rect(pymupdf.Rect(label.box), color=None, fill=(0, 0, 0))
        for x in marks:
            p.draw_line((x, 280), (x, 315), width=1)

    vector_chart(path, draw)
    translations = {figs.label_key(1, label): text for label, text in zip(labels, texts)}
    figure_paint.paint(path, [figs.Figure(1, (0, 0, 420, 595), labels)], translations, [1], figure_paint.font_file())
    return {t: size for t, size, _ in spans(path) if t.strip()}


def test_no_label_is_printed_below_seventy_percent_of_its_own_size_to_match_its_row(tmp_path):
    large = figs.Label("MEMBERS", (40, 300 - 0.72 * 13, 140, 300), 0)
    small = figs.Label("GUESTS", (250, 300 - 0.72 * 10.5, 290, 300), 0)
    width = pymupdf.Font(fontfile=str(figure_paint.font_file())).text_length("NHỮNG KHÁCH", fontsize=1)
    # Room for the small label at 8.6 pt: above 70% of the row's median size and below 70% of the large label's own.
    after = 8.6 * width - 40
    sizes = paint_blocks(tmp_path / "a.pdf", [large, small], ["HỘI VIÊN", "NHỮNG KHÁCH"], [248.8, 290 + after + 1.5])
    assert "HỘI VIÊN" in sizes
    own = {"HỘI VIÊN": 13, "NHỮNG KHÁCH": 10.5}
    assert all(size >= 0.7 * own[text] - 0.3 for text, size in sizes.items()), sizes  # 0.3: the ink is measured in third-points
    assert len({round(size, 2) for size in sizes.values()}) == 1


def test_labels_that_want_the_same_free_space_still_share_one_size(tmp_path):
    first = figs.Label("APRIL", (100, 300 - 7.2, 130, 300), 0)
    second = figs.Label("JUNE", (142, 300 - 7.2, 182, 300), 0)
    # Lines close on the outer sides leave each label only the gap between them to grow into.
    sizes = paint_blocks(tmp_path / "a.pdf", [first, second], ["THÁNG TƯ", "THÁNG BẢY"], [98.5, 183.5])
    assert set(sizes) == {"THÁNG TƯ", "THÁNG BẢY"}
    assert len({round(size, 2) for size in sizes.values()}) == 1


# Each `edge` is a pixel of the mark that a wipe of the full padding would cover and a wipe up to the mark does not.
@pytest.mark.parametrize("angle,swatch,box,probe,edge", [
    (0, (80, 90, 99.3, 100), (100, 90, 160, 100), (97, 94), (98.9, 95)),
    (0, (160.7, 90, 180, 100), (100, 90, 160, 100), (162, 94), (161.05, 95)),
    (90, (90, 260.7, 100, 280), (90, 200, 100, 260), (94, 262), (95, 261.05)),
    (270, (90, 180, 100, 199.3), (90, 200, 100, 260), (94, 197), (95, 198.9)),
    (0, (100, 84, 160, 89.3), (100, 90, 160, 100), (130, 86), (130, 88.9)),
    (0, (100, 100.7, 160, 106), (100, 90, 160, 100), (130, 103), (130, 101.05)),
    (90, (84, 200, 89.3, 260), (90, 200, 100, 260), (86, 230), (88.9, 230)),
    (270, (100.7, 200, 106, 260), (90, 200, 100, 260), (103, 230), (101.05, 230)),
], ids=["before", "after", "upright-before", "upright-after", "above", "below", "upright-left", "upright-right"])
def test_a_swatch_that_nearly_touches_its_label_is_not_wiped(tmp_path, angle, swatch, box, probe, edge):
    def draw(p):
        p.draw_rect(pymupdf.Rect(swatch), color=None, fill=(1, 0, 0))
        x0, y0, x1, y1 = box
        inside = pymupdf.Rect(box) + ((2, 2, -2, -2))
        p.draw_rect(inside, color=None, fill=(0, 0, 0))  # the label's ink

    path = vector_chart(tmp_path / "a.pdf", draw)
    label = figs.Label("Members", box, angle)
    assert figure_paint.paint(path, [figs.Figure(1, (0, 0, 420, 595), [label])], {figs.label_key(1, label): "Hội"},
                              [1], figure_paint.font_file())[0] == 1
    with pymupdf.open(path) as doc:
        for x, y in (probe, edge):
            pix = doc[0].get_pixmap(clip=pymupdf.Rect(x, y, x + 0.3, y + 0.3), matrix=pymupdf.Matrix(3, 3), alpha=False)
            assert pix.pixel(0, 0) == (255, 0, 0), (x, y)


@pytest.mark.parametrize("box,mark,probe", [
    ((100.3, 130, 160, 140), (80, 125, 99.7, 145), (99.4, 135)),
    ((240, 130, 299.7, 140), (300.3, 125, 320, 145), (300.4, 135)),
    ((170, 80.3, 230, 90.3), (165, 60, 235, 79.7), (200, 79.4)),
    ((170, 189.7, 230, 199.7), (165, 200.3, 235, 220), (200, 200.4)),
], ids=["left", "right", "top", "bottom"])
def test_print_just_outside_a_picture_is_not_wiped_with_a_label_at_its_edge(tmp_path, box, mark, probe):
    def draw(p):
        p.draw_rect(pymupdf.Rect(mark), color=None, fill=(1, 0, 0))
        p.draw_rect(pymupdf.Rect(box) + (2, 2, -2, -2), color=None, fill=(0, 0, 0))  # the label's ink

    path = vector_chart(tmp_path / "a.pdf", draw)
    label = figs.Label("Members", box, 0)
    assert figure_paint.paint(path, [figs.Figure(1, (100, 80, 300, 200), [label])], {figs.label_key(1, label): "Hội"},
                              [1], figure_paint.font_file())[0] == 1
    with pymupdf.open(path) as doc:
        x, y = probe
        pix = doc[0].get_pixmap(clip=pymupdf.Rect(x, y, x + 0.3, y + 0.3), matrix=pymupdf.Matrix(3, 3), alpha=False)
    assert pix.pixel(0, 0) == (255, 0, 0)


def test_printing_again_in_the_same_process_wraps_babeldocs_download_once():
    from babeldoc.assets import assets

    figure_paint.font_file()
    wrapped = assets.download_file
    figure_paint.font_file()
    whole_downloads.install()
    assert assets.download_file is wrapped


def test_a_longer_label_stops_short_of_the_line_drawn_beside_it(tmp_path):
    def draw(p):
        p.insert_text((100, 100), "Members", fontsize=12)
        p.draw_line((158, 70), (158, 130), width=2)

    path = vector_chart(tmp_path / "a.pdf", draw)
    assert paint(path, {"Members": "Các hội viên"})[0] == 1
    with pymupdf.open(path) as doc:
        (box,) = [pymupdf.Rect(s["bbox"]) for b in doc[0].get_text("dict")["blocks"] if b["type"] == 0
                  for ln in b["lines"] for s in ln["spans"] if "Noto" in s["font"]]
    assert box.x1 <= 157


def test_a_legend_swatch_beside_a_label_keeps_its_colour(tmp_path):
    def draw(p):
        p.draw_line((82, 96), (100, 96), color=(1, 0, 0), width=3)
        p.insert_text((104, 100), "Members", fontsize=10)

    path = vector_chart(tmp_path / "a.pdf", draw)
    assert paint(path, {"Members": "Những hội viên"})[0] == 1
    with pymupdf.open(path) as doc:
        pix = doc[0].get_pixmap(clip=pymupdf.Rect(90, 95, 92, 97), alpha=False)
    assert pix.pixel(0, 0) == (255, 0, 0)


def test_the_wiped_label_takes_the_colour_around_it(tmp_path):
    def draw(p):
        p.draw_rect(pymupdf.Rect(60, 60, 300, 140), color=None, fill=(1, 1, 0))
        p.insert_text((100, 105), "Members", fontsize=12)

    path = vector_chart(tmp_path / "a.pdf", draw)
    assert paint(path, {"Members": "Ai"})[0] == 1
    with pymupdf.open(path) as doc:
        pix = doc[0].get_pixmap(clip=pymupdf.Rect(101, 97, 103, 99), alpha=False)
    assert pix.pixel(0, 0) == (255, 255, 0)


def test_a_name_the_model_kept_leaves_the_picture_untouched(tmp_path):
    path = vector_chart(tmp_path / "a.pdf", lambda p: p.insert_text((100, 100), "OpenStreetMap", fontsize=12))
    before = path.read_bytes()
    assert paint(path, {"OpenStreetMap": "OpenStreetMap"}) == (0, [])
    assert path.read_bytes() == before


# -- the whole book ----------------------------------------------------------------------------------

def printed(pdf_path: Path) -> str:
    with pymupdf.open(pdf_path) as doc:
        return " ".join(" ".join(page.get_text().split()) for page in doc)


def test_turned_on_the_run_reads_the_picture_logs_it_and_prints_its_words_in_both_exports(web, book, standin, ocr_reader):
    standin.keep_words = set()
    quote = web.ok("PUT", f"books/{book}/settings", {"ocr": True}) and web.ok("POST", f"books/{book}/quote")
    assert quote["requests"] == 2
    job = translate(web, book, mode="bilingual", layout="print")
    assert job["state"] == "done", job
    assert "Đọc chữ trong hình · 1 hình · 2 nhãn" in json.dumps(job, ensure_ascii=False)
    out = web.server.app.entry(book).dir / "out"
    for name in ("visits.vi.pdf", "visits.en-vi.print.pdf"):
        assert pseudo_vi("Members") in printed(out / name), name


def test_the_quote_reads_the_pictures_once_and_the_run_reuses_them(web, book, ocr_reader, monkeypatch):
    calls = []
    monkeypatch.setattr(vision, "read_lines", lambda *a: calls.append(1) or chart_reader(*a))
    web.ok("PUT", f"books/{book}/settings", {"ocr": True, "mode": "full"})
    web.ok("POST", f"books/{book}/quote")
    assert calls == [1]
    assert translate(web, book)["state"] == "done"
    assert calls == [1]


def test_a_label_too_long_for_its_place_is_listed_in_the_layout_report(web, book, ocr_reader, monkeypatch):
    long = "một bản dịch dài hơn rất nhiều so với chỗ mà nhãn gốc chiếm trong hình này, không cách nào in vừa " * 2
    real = bk.current_labels
    monkeypatch.setattr(bk, "current_labels", lambda *a: {k: (long if "Members" in k else v) for k, v in real(*a).items()})
    assert translate(web, book, ocr=True, mode="full")["state"] == "done"
    report = json.loads((web.server.app.entry(book).book.work / "layout-report.json").read_text())
    assert [(item["page"], item["text"]) for item in report["figure_text"]] == [(1, "Members")]


def test_review_lists_the_pages_labels_and_an_edited_one_is_printed_by_rebuilding_the_page(web, book, ocr_reader):
    assert translate(web, book, ocr=True, mode="full")["state"] == "done"
    page = web.ok("GET", f"books/{book}/review/1")
    by_source = {label["source"]: label for label in page["labels"]}
    assert set(by_source) == {"Members", "Library visits by month"}
    members = by_source["Members"]
    assert not members["edited"] and members["translation"]

    web.ok("PUT", f"books/{book}/paragraph", {"source": members["key"], "translation": "Hội viên"})
    edited = {label["source"]: label for label in web.ok("GET", f"books/{book}/review/1")["labels"]}
    assert edited["Members"]["translation"] == "Hội viên" and edited["Members"]["edited"]

    out = web.server.app.entry(book).dir / "out" / "visits.vi.pdf"
    assert "Hội viên" not in printed(out)
    job = web.ok("POST", f"books/{book}/rebuild", {"page": 1})
    web.server.app.jobs.wait_idle()
    assert web.ok("GET", f"jobs/{job['id']}")["state"] == "done"
    assert "Hội viên" in printed(out)


OCR_STATE = "figure-text.json"


def test_a_run_without_ocr_that_is_stopped_while_building_leaves_the_labels_of_the_pdf_in_place(web, book, ocr_reader, monkeypatch):
    assert translate(web, book, ocr=True, mode="full")["state"] == "done"
    before = web.ok("GET", f"books/{book}/review/1")["labels"]
    assert before

    def stop(*a, **k):
        raise Stopped()

    with monkeypatch.context() as m:
        m.setattr(bk, "write_layout_report", stop)
        assert translate(web, book, ocr=False, mode="full")["state"] == "cancelled"
    assert web.ok("GET", f"books/{book}/review/1")["labels"] == before
    members = next(label for label in before if label["source"] == "Members")
    web.ok("PUT", f"books/{book}/paragraph", {"source": members["key"], "translation": "Hội viên"})
    web.ok("POST", f"books/{book}/rebuild", {"page": 1})
    web.server.app.jobs.wait_idle()
    assert "Hội viên" in printed(web.server.app.entry(book).dir / "out" / "visits.vi.pdf")


def test_a_run_without_ocr_that_finishes_leaves_no_labels_behind(web, book, ocr_reader, standin):
    assert translate(web, book, ocr=True, mode="full")["state"] == "done"
    assert translate(web, book, ocr=False, mode="full")["state"] == "done"
    assert web.ok("GET", f"books/{book}/review/1")["labels"] == []
    assert not (web.server.app.entry(book).book.work / OCR_STATE).exists()
    assert pseudo_vi("Members") not in printed(web.server.app.entry(book).dir / "out" / "visits.vi.pdf")


def test_reading_other_pages_later_does_not_move_the_labels_of_the_pdf_in_place(web, book, ocr_reader):
    assert translate(web, book, ocr=True, mode="full")["state"] == "done"
    work = web.server.app.entry(book).book
    figs.save(work.work, bk.fingerprint(work.pdf), "en", [], [])  # what a quote of other pages leaves in ocr.json
    out = web.server.app.entry(book).dir / "out" / "visits.vi.pdf"
    web.ok("POST", f"books/{book}/rebuild", {"page": 1})
    web.server.app.jobs.wait_idle()
    assert pseudo_vi("Members") in printed(out)


def test_the_flags_of_the_pdf_in_place_outlive_the_next_runs_flags(web, book, ocr_reader, monkeypatch):
    real = BookTranslator._call

    def refuse_pictures(self, system, user, result):
        if "<labels>" in user:
            raise ProviderError("the model declined this request")
        return real(self, system, user, result)

    with monkeypatch.context() as m:
        m.setattr(BookTranslator, "_call", refuse_pictures)
        assert translate(web, book, ocr=True, mode="full")["state"] == "done"
    flagged = web.ok("GET", f"books/{book}/review/1")["labels"]
    assert {label["source"] for label in flagged if label["kept_source"]} == {"Members", "Library visits by month"}

    def stop(*a, **k):
        raise Stopped()

    monkeypatch.setattr(bk, "write_layout_report", stop)
    assert translate(web, book, ocr=False, mode="full")["state"] == "cancelled"
    assert web.ok("GET", f"books/{book}/review/1")["labels"] == flagged


def test_only_the_label_that_did_not_fit_is_marked_and_its_page_is_listed_for_review(web, book, ocr_reader):
    assert translate(web, book, ocr=True, mode="full")["state"] == "done"
    labels = web.ok("GET", f"books/{book}/review/1")["labels"]
    members = next(label for label in labels if label["source"] == "Members")
    work = web.server.app.entry(book).book.work
    report = json.loads((work / "layout-report.json").read_text())
    twin = members["key"].replace("\x1fMembers", "9\x1fMembers")  # the same words at another place on the page
    for key, marked in ((twin, False), (members["key"], True)):
        report["figure_text"] = [{"key": key, "page": 1, "text": "Members", "translation": members["translation"]}]
        (work / "layout-report.json").write_text(json.dumps(report))
        page = web.ok("GET", f"books/{book}/review/1")
        assert next(x for x in page["labels"] if x["key"] == members["key"])["does_not_fit"] is marked
    assert {"kind": "label_fit", "detail": "Members"} in page["layout"]
    assert 1 in [p["page"] for p in web.ok("GET", f"books/{book}/flagged-pages")]


def test_a_quote_prices_the_settings_it_started_with(web, book, monkeypatch):
    monkeypatch.setattr(vision, "unavailable_reason", lambda src=None: None)
    app = web.server.app
    web.ok("PUT", f"books/{book}/settings", {"ocr": True})

    def read_while_the_owner_switches_it_off(*a):
        web.ok("PUT", f"books/{book}/settings", {"ocr": False})
        return chart_reader(*a)

    monkeypatch.setattr(vision, "read_lines", read_while_the_owner_switches_it_off)
    assert app.quote(book)["requests"] == 2


def test_a_quote_with_the_pictures_already_read_looks_them_up_once(web, book, ocr_reader, monkeypatch):
    web.ok("PUT", f"books/{book}/settings", {"ocr": True})
    web.ok("POST", f"books/{book}/quote")
    loads = []
    real = figs.load
    monkeypatch.setattr(figs, "load", lambda *a: loads.append(1) or real(*a))
    web.ok("POST", f"books/{book}/quote")
    assert loads == [1]


@pytest.mark.parametrize("action", ["quote", "translate"])
@pytest.mark.parametrize("saved", [True, False], ids=["saved-on", "saved-off"])
def test_a_quote_or_a_run_asked_for_with_the_other_ocr_choice_on_screen_does_nothing(web, book, standin, ocr_reader, action, saved):
    web.ok("PUT", f"books/{book}/settings", {"ocr": saved})
    r = web.call("POST", f"books/{book}/{action}", {"ocr": not saved})
    web.server.app.jobs.wait_idle()
    assert r.status_code == 412, r.text
    assert not standin.chat_requests()
    assert not (web.server.app.entry(book).book.work / "ocr.json").exists()


def test_a_first_quote_with_ocr_hashes_the_book_and_looks_for_read_pictures_once(web, book, ocr_reader, monkeypatch):
    web.ok("PUT", f"books/{book}/settings", {"ocr": True})
    calls = []
    for owner, name in ((bk, "fingerprint"), (figs, "load")):
        real = getattr(owner, name)
        monkeypatch.setattr(owner, name, lambda *a, real=real, name=name: calls.append(name) or real(*a))
    assert web.ok("POST", f"books/{book}/quote")["requests"] == 2
    assert calls == ["fingerprint", "load"]


@pytest.mark.parametrize("kind,ocr_after", [("translate", True), ("translate", False), ("rebuild", True)],
                         ids=["labels-replaced", "labels-removed", "page-rebuilt"])
def test_a_new_pdf_its_report_and_its_bilingual_book_are_put_in_place_while_no_request_can_read_them(web, book, ocr_reader, monkeypatch, kind, ocr_after):
    assert translate(web, book, ocr=True, mode="bilingual", layout="print")["state"] == "done"
    entry = web.server.app.entry(book)
    out = entry.dir / "out"
    files = [out / "visits.vi.pdf", out / "visits.en-vi.print.pdf", entry.book.work / "layout-report.json"]
    # A file that is renamed into place is another file; one written where it stands keeps its inode.
    old = [f.stat().st_ino for f in files]
    lock = web.server.app.jobs.writes
    readable, replaced_before, replaced_after = [], [], []

    def look():
        with lock._locks[book.split("~", 1)[0]] as _:
            pass

    contents = [f.read_bytes() for f in files]
    real = RunControl.publish

    def publish(self, commit, *rest):
        def observed():
            reader = threading.Thread(target=look)
            reader.start()
            reader.join(0.3)
            readable.append(not reader.is_alive())
            replaced_before.append([f.stat().st_ino != was for f, was in zip(files, old)])
            untouched = [f.read_bytes() for f in files]
            assert untouched == contents
            commit()
            replaced_after.append([f.stat().st_ino != was for f, was in zip(files, old)])

        real(self, observed, *rest)

    monkeypatch.setattr(RunControl, "publish", publish)
    if kind == "translate":
        assert translate(web, book, ocr=ocr_after)["state"] == "done"
    else:
        job = web.ok("POST", f"books/{book}/rebuild", {"page": 1})
        web.server.app.jobs.wait_idle()
        assert web.ok("GET", f"jobs/{job['id']}")["state"] == "done"
    assert readable == [False]
    assert replaced_before == [[False, False, False]] and replaced_after == [[True, True, True]]


def test_a_format_not_made_yet_cannot_be_exported_from_the_old_pages_while_a_page_is_rebuilt(web, book, ocr_reader, monkeypatch):
    assert translate(web, book, ocr=True, mode="full")["state"] == "done"
    target = web.server.app.entry(book).dir / "out" / "visits.en-vi.side-by-side.pdf"
    chosen, go_on = threading.Event(), threading.Event()
    real = RunControl.publish

    def publish(self, *args):
        chosen.set()  # the rebuild has made every file it is going to replace
        assert go_on.wait(30)
        real(self, *args)

    monkeypatch.setattr(RunControl, "publish", publish)
    job = web.ok("POST", f"books/{book}/rebuild", {"page": 1})
    try:
        assert chosen.wait(60)
        r = web.call("POST", f"books/{book}/export", {"layout": "side-by-side"})
        assert r.status_code == 409, r.text
        assert not target.exists()
    finally:
        go_on.set()
        web.server.app.jobs.wait_idle()
    assert web.ok("GET", f"jobs/{job['id']}")["state"] == "done"
    assert web.ok("POST", f"books/{book}/export", {"layout": "side-by-side"}) == {"file": target.name}


def test_a_run_paused_before_it_publishes_leaves_the_book_readable():
    lock, committed = threading.Lock(), threading.Event()
    control = RunControl()
    assert control.pause()
    run = threading.Thread(target=lambda: control.publish(committed.set, lambda: lock), daemon=True)
    run.start()
    run.join(0.3)
    assert run.is_alive() and not committed.is_set()
    free = lock.acquire(blocking=False)
    if free:
        lock.release()
    control.resume()
    run.join(5)
    assert free and committed.is_set()


# -- command line ------------------------------------------------------------------------------------

@pytest.fixture
def shell(standin, tmp_path, monkeypatch, chart):
    from webfixtures import FakeEngine

    monkeypatch.setattr(cli, "BabelDocEngine", FakeEngine)
    monkeypatch.setenv("BOOKTRANS_DEEPSEEK_URL", standin.url)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    return [str(chart), "--work", str(tmp_path / "work")]


def test_command_line_quote_leaves_pictures_out_without_the_flag(shell, capsys, nobody_reads):
    assert cli.main(["quote", *shell]) == 0
    assert "1 request(s)" in capsys.readouterr().out


def test_command_line_quote_prices_pictures_with_the_flag(shell, capsys, ocr_reader):
    assert cli.main(["quote", *shell, "--ocr"]) == 0
    assert "2 request(s)" in capsys.readouterr().out


def test_command_line_translate_prints_the_pictures_words_with_the_flag(shell, capsys, ocr_reader, tmp_path, standin):
    assert cli.main(["translate", *shell, "--ocr", "--formats", "full", "--out", str(tmp_path / "out")]) == 0
    assert pseudo_vi("Members") in printed(tmp_path / "out" / "visits.vi.pdf")


def test_command_line_says_why_the_flag_cannot_be_used_here(shell, capsys, monkeypatch):
    monkeypatch.setattr(vision, "unavailable_reason", lambda src=None: "Tính năng này chỉ chạy trên macOS.")
    assert cli.main(["quote", *shell, "--ocr"]) != 0
    assert "macOS" in capsys.readouterr().err
