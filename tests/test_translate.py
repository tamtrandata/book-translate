"""Intent: context, glossary, cache + resume, quote and money ceiling, trial (captain's words; DISS-3 spec)."""
import json
from pathlib import Path

import pytest

from alice_text import P1, P2, SPLIT_A, SPLIT_B_LOWER
from booktrans.engine.base import LayoutEngine
from booktrans.cache import Cache
from booktrans.glossary import Entry, Glossary
from booktrans.languages import parse_pair
from booktrans import book as bk
from booktrans.providers import DeepSeekProvider, ProviderError, ProviderRejected
from booktrans.providers.base import Completion, Price, Provider
from booktrans.quote import OverCeiling
from booktrans.translate import BookTranslator
from booktrans.trial import run_trial

FIXTURES = Path(__file__).parent / "fixtures"
PAIR = parse_pair("en-vi")
PARAS = [P1, P2, SPLIT_A, SPLIT_B_LOWER, "The Rabbit-Hole went straight on like a tunnel for some way."]


def make(standin, tmp_path, **kw):
    p = DeepSeekProvider(api_key="k", base_url=standin.url)
    return BookTranslator(p, Cache(tmp_path / "c.sqlite"), PAIR, **kw), p


def test_every_paragraph_replaced_and_split_fragments_rejoined(standin, tmp_path):
    bt, _ = make(standin, tmp_path)
    r = bt.run(PARAS)
    assert r.replaced == r.total == 5 and r.replaced_ratio == 1.0
    assert len(standin.chat_requests()) == 4  # SPLIT_A + SPLIT_B_LOWER travel as one request
    assert set(r.translations) == set(PARAS)


def test_prompt_carries_up_to_three_previous_paragraphs_and_glossary(standin, tmp_path):
    g = Glossary(True, [Entry("White Rabbit", "Thỏ Trắng"), Entry("Zebra", "Ngựa vằn"),
                        Entry("Alice to the Rabbit", "cô / bác", kind="address")])
    bt, _ = make(standin, tmp_path, glossary=g, workers=1)
    bt.run(PARAS)
    users = {r["body"]["messages"][1]["content"] for r in standin.chat_requests()}
    last = next(u for u in users if "Rabbit-Hole went straight" in u)
    assert last.count("\n") and "<context>" in last
    ctx = last.split("<context>")[1].split("</context>")[0]
    assert len([ln for ln in ctx.splitlines() if ln.strip()]) == 3  # the 3 units before it
    second = next(u for u in users if "daisy-chain would be worth" in u.split("<translate>")[1])
    assert "White Rabbit => Thỏ Trắng" in second and "Zebra" not in second and "cô / bác" in second


def test_rerun_after_interrupt_sends_nothing_for_cached_work(standin, tmp_path):
    bt, p = make(standin, tmp_path, workers=1)
    standin.fail_next = []
    first = bt.run(PARAS[:2])
    n = len(standin.chat_requests())
    bt2 = BookTranslator(p, Cache(tmp_path / "c.sqlite"), PAIR, workers=1)
    again = bt2.run(PARAS)  # superset: the first two come from the cache file
    assert len(standin.chat_requests()) - n == 2
    assert again.cache_hits == 2 and again.translations[P1] == first.translations[P1]


def test_quote_counts_only_uncached_and_ceiling_refuses_before_any_request(standin, tmp_path):
    bt, p = make(standin, tmp_path, max_usd=0.0)
    q = bt.quote(PARAS)
    assert q.requests == 4 and q.cached == 0 and q.usd > 0
    with pytest.raises(OverCeiling):
        bt.run(PARAS)
    assert standin.chat_requests() == []


def test_ceiling_stops_a_run_midway_and_keeps_progress(standin, tmp_path):
    from dataclasses import replace

    p = DeepSeekProvider(api_key="k", base_url=standin.url)
    real = p.complete
    p.complete = lambda s, u: replace(real(s, u), cost_usd=1.0)  # each answer bills $1
    bt = BookTranslator(p, Cache(tmp_path / "c.sqlite"), PAIR, workers=1, max_usd=2.5)
    r = bt.run(PARAS)
    assert r.stopped_by_ceiling and len(standin.chat_requests()) == 3  # stops once $3 > $2.5
    assert r.skipped == 1 and not r.flags  # the unsent paragraph is counted, not blamed on the provider
    assert 0 < len(bt.cache._db.execute("select * from t").fetchall()) <= 3


def test_bad_key_aborts_the_run_instead_of_burning_through_the_book(standin, tmp_path):
    standin.fail_next = [401] * 20
    bt, _ = make(standin, tmp_path, workers=1)
    with pytest.raises(ProviderRejected):
        bt.run(PARAS)
    assert len(standin.chat_requests()) == 1


def test_answer_that_loses_a_number_gets_one_retry_naming_the_problem(standin, tmp_path):
    standin.drop_digits_until_retry = True
    bt, _ = make(standin, tmp_path, workers=1)
    r = bt.run(["She waited 4 minutes by the old clock."])
    reqs = standin.chat_requests()
    assert len(reqs) == 2 and "numbers lost: 4" in reqs[1]["body"]["messages"][1]["content"]
    assert r.replaced == 1 and not r.flags


def test_persistent_error_is_flagged_for_review_not_hidden(standin, tmp_path):
    standin.drop_digits_until_retry = True
    standin.never_fix = True
    bt, _ = make(standin, tmp_path, workers=1)
    r = bt.run(["She waited 4 minutes by the old clock."])
    assert r.replaced == 1 and [i.kind for i in r.flags[0].issues] == ["numbers"] and not r.flags[0].kept_source


def test_trial_costs_what_a_model_billed_before_it_failed(standin, tmp_path):
    """A model that answers once and then fails (balance used up) still billed that answer."""
    standin.fail_next = [200, 402]
    flaky = DeepSeekProvider("deepseek-flash", api_key="k", base_url=standin.url)
    other = DeepSeekProvider("deepseek-v4-pro", api_key="k", base_url=standin.url)
    cols = run_trial(PARAS[:2], [flaky, other], PAIR, tmp_path)
    assert cols[0].error and cols[0].cost_usd > 0


def test_trial_compares_two_to_four_models_and_survives_one_failing(standin, tmp_path):
    good = DeepSeekProvider("deepseek-flash", api_key="k", base_url=standin.url)
    pro = DeepSeekProvider("deepseek-v4-pro", api_key="k", base_url=standin.url)
    cols = run_trial(PARAS[:2], [good, pro], PAIR, tmp_path)
    assert [c.model for c in cols] == ["deepseek:deepseek-flash", "deepseek:deepseek-v4-pro"]
    assert all(len(c.translations) == 2 and c.cost_usd > 0 for c in cols)
    with pytest.raises(ValueError):
        run_trial(PARAS[:1], [good], PAIR, tmp_path)
    standin.fail_next = [401]
    cols = run_trial(PARAS[:1], [good, pro], PAIR, tmp_path / "x")
    assert cols[0].error and not cols[1].error


def test_lone_letter_that_is_a_drop_cap_anywhere_is_blanked_everywhere(standin, tmp_path):
    """BabelDOC asks by source text only: one stray 'A' elsewhere must not bring the drop cap back."""
    standin.keep_words = {"Alice"}
    bt, _ = make(standin, tmp_path, workers=1)
    r = bt.run(["A", "lice was beginning to get very tired of sitting by her sister on the bank,", "A"])
    assert r.translations["A"] == "​"
    assert r.translations["lice was beginning to get very tired of sitting by her sister on the bank,"].startswith("Alice")
    assert [i.kind for f in r.flags for i in f.issues] == ["blanked"]  # the stray 'A' is erased, so it says so


def test_refused_paragraph_is_flagged_and_the_rest_of_the_book_goes_on(standin, tmp_path):
    standin.fail_next = [403]  # e.g. OpenRouter moderation of one passage
    bt, _ = make(standin, tmp_path, workers=1)
    r = bt.run(PARAS)
    assert [f.issues[0].kind for f in r.flags] == ["provider"] and r.flags[0].kept_source
    assert r.replaced == r.total - 1


def test_real_token_counts_are_kept_with_the_cached_answer(standin, tmp_path):
    bt, _ = make(standin, tmp_path, workers=1)
    r = bt.run(PARAS[:1])
    assert r.prompt_tokens > 0 and r.completion_tokens > 0
    row = bt.cache._db.execute("select pt, ct from t").fetchone()
    assert row == (r.prompt_tokens, r.completion_tokens)


def test_the_flash_quote_covers_what_deepseek_billed_for_a_real_page_in_each_run(standin, tmp_path):
    page = json.loads((FIXTURES / "deepseek-flash-alice-p5-billed.json").read_text())
    flash = BookTranslator(DeepSeekProvider("deepseek-flash", api_key="k", base_url=standin.url),
                           Cache(tmp_path / "a.sqlite"), PAIR)
    quoted = flash.quote([p["text"] for p in page["paragraphs"]]).completion_tokens
    for run, billed in enumerate(zip(*(p["billed_output_tokens"] for p in page["paragraphs"])), 1):
        assert quoted >= sum(billed), f"run {run}"


def test_the_v4_pro_quote_allows_for_thinking_beyond_flash(standin, tmp_path):
    flash = BookTranslator(DeepSeekProvider("deepseek-flash", api_key="k", base_url=standin.url),
                           Cache(tmp_path / "a.sqlite"), PAIR)
    pro = BookTranslator(DeepSeekProvider("deepseek-v4-pro", api_key="k", base_url=standin.url),
                         Cache(tmp_path / "b.sqlite"), PAIR)
    # Three Alice paragraphs sent to both models for real: v4-pro cost 19.1x flash at 3.3x its output price.
    assert pro.quote(PARAS).completion_tokens >= 19.1 / 3.3 * flash.quote(PARAS).completion_tokens


class FakeEngine(LayoutEngine):
    """Stands in for BabelDOC so the stored-pages rule is tested without a render."""
    def __init__(self):
        self.extracted = []

    def extract(self, pdf, work, pages=None):
        self.extracted.append(pages)
        return [f"paragraph of {pages}"]

    def render(self, *args, **kwargs):
        raise AssertionError("this stand-in never renders")


def test_stored_paragraphs_are_reused_only_for_the_same_pages_and_the_same_pdf(tmp_path):
    """Translating pages 5-7 and then the whole book must not render the whole book from pages 5-7;
    a corrected PDF, or another book with the same file name, must be read again."""
    (tmp_path / "b.pdf").write_bytes(b"%PDF first edition")
    book = bk.Book(tmp_path / "b.pdf", tmp_path / "work", PAIR)
    eng = FakeEngine()
    assert bk.ensure_prepared(book, eng, "5-7") == ["paragraph of 5-7"]
    assert bk.ensure_prepared(book, eng, "5-7") == ["paragraph of 5-7"]
    assert bk.ensure_prepared(book, eng, None) == ["paragraph of None"]
    assert eng.extracted == ["5-7", None]
    (tmp_path / "b.pdf").write_bytes(b"%PDF corrected edition")
    bk.ensure_prepared(book, eng, None)
    assert eng.extracted == ["5-7", None, None]


class Stub(Provider):
    """A provider that answers from a function, to make the failure and drop-cap cases exact."""
    name, model = "stub", "m"

    def __init__(self, answer):
        self.answer, self.calls = answer, 0

    def complete(self, system, user):
        self.calls += 1
        return Completion(self.answer(user), 10, 10, 0.0)

    def price(self):
        return Price(0.0, 0.0)


SENTENCES = [f"Sentence number {n} walks slowly down the long garden path." for n in range(8)]


def test_ceiling_counts_what_the_book_was_billed_in_earlier_runs(standin, tmp_path):
    """The plan's ceiling is per book: a second run with the same --max-usd must not pay another full ceiling."""
    from dataclasses import replace

    def billing(max_usd):
        p = DeepSeekProvider(api_key="k", base_url=standin.url)
        real = p.complete
        p.complete = lambda s, u: replace(real(s, u), cost_usd=1.0)
        return BookTranslator(p, Cache(tmp_path / "c.sqlite"), PAIR, workers=1, max_usd=max_usd)

    first = billing(2.5).run(PARAS)
    assert first.stopped_by_ceiling and first.cost_usd == 3.0 and first.book_cost_usd == 3.0
    with pytest.raises(OverCeiling, match=r"\$3.00 already billed"):
        billing(3.0).run(PARAS)  # the same ceiling again: $3 spent, more still to pay
    n = len(standin.chat_requests())
    second = billing(4.0).run(PARAS)
    assert len(standin.chat_requests()) - n == 1  # one more $1 answer reaches the $4 book total
    assert second.spent_before_usd == 3.0 and second.book_cost_usd == 4.0 and second.replaced == second.total


def test_money_spent_on_the_glossary_shows_up_in_the_next_runs_total(standin, tmp_path):
    book = bk.Book(tmp_path / "b.pdf", tmp_path / "work", PAIR)
    book.work.mkdir()
    book.paragraphs_file.write_text('{"paragraphs": ["The White Rabbit ran."]}')
    _, cost = bk.build_glossary(book, DeepSeekProvider(api_key="k", base_url=standin.url))
    r = BookTranslator(DeepSeekProvider(api_key="k", base_url=standin.url), book.cache, PAIR).run(PARAS[:1])
    assert cost > 0 and r.spent_before_usd == pytest.approx(cost)


def test_a_finished_book_over_its_ceiling_can_still_be_exported_again_from_the_cache(standin, tmp_path):
    from dataclasses import replace

    def billing():
        p = DeepSeekProvider(api_key="k", base_url=standin.url)
        real = p.complete
        p.complete = lambda s, u: replace(real(s, u), cost_usd=1.0)
        return BookTranslator(p, Cache(tmp_path / "c.sqlite"), PAIR, workers=1, max_usd=3.5)

    first = billing().run(PARAS)  # the last answer takes the book to $4, a little over the ceiling
    assert first.book_cost_usd == 4.0 and not first.stopped_by_ceiling
    again = billing().run(PARAS)  # same command for another export format: nothing left to pay
    assert again.cache_hits == 4 and again.requests == 0


def test_a_free_model_is_not_stopped_by_money_the_book_already_spent(tmp_path):
    cache = Cache(tmp_path / "c.sqlite")
    cache.add_spend(3.0)  # paid earlier with another model; the Claude plan costs no money
    r = BookTranslator(Stub(lambda user: "Xin chào các bạn."), cache, PAIR, workers=1, max_usd=1.0).run(SENTENCES[:3])
    assert r.replaced == 3 and not r.stopped_by_ceiling


def test_a_missing_key_stops_before_anything_is_sent_and_says_why(standin, tmp_path):
    bt = BookTranslator(DeepSeekProvider(api_key=None, base_url=standin.url), Cache(tmp_path / "c.sqlite"), PAIR, workers=1)
    with pytest.raises(ProviderRejected, match="booktrans keys set deepseek"):
        bt.run(PARAS)
    assert standin.chat_requests() == []


def test_a_short_run_where_the_provider_never_answers_fails_with_the_reason(tmp_path):
    """Two paragraphs, fewer than the five-failure limit: the run used to finish with PDFs in the source language."""
    def signed_out(user):
        raise ProviderError("claude exited with 1: not logged in")

    bt = BookTranslator(Stub(signed_out), Cache(tmp_path / "c.sqlite"), PAIR, workers=1)
    with pytest.raises(ProviderError, match="not logged in"):
        bt.run(SENTENCES[:2])


def test_five_failures_in_a_row_stop_the_run_and_name_the_last_reason(tmp_path):
    def broken(user):
        raise ProviderError("claude gave no answer within 300 s")

    bt = BookTranslator(Stub(broken), Cache(tmp_path / "c.sqlite"), PAIR, workers=1)
    with pytest.raises(ProviderError, match="too many consecutive.*no answer within 300 s"):
        bt.run(SENTENCES)


def test_refusals_after_the_first_answer_are_flagged_and_the_book_goes_on(standin, tmp_path):
    """One sensitive scene (six refused paragraphs in a row) must not stop the book on every rerun."""
    standin.fail_next = [200] + [400] * 6
    bt, _ = make(standin, tmp_path, workers=1)
    r = bt.run(SENTENCES)
    assert r.replaced == 2 and len([f for f in r.flags if f.issues[0].kind == "provider"]) == 6
    assert "refused this request" in r.flags[0].issues[0].detail


def test_refusals_before_any_answer_still_stop_the_run(standin, tmp_path):
    """A wrong model name is answered with 400 on every call: stop rather than flag the whole book."""
    standin.fail_next = [400] * 10
    bt, _ = make(standin, tmp_path, workers=1)
    with pytest.raises(ProviderError, match="too many consecutive"):
        bt.run(SENTENCES)
    assert len(standin.chat_requests()) == 5


DROP_BODY = "lice was {v1}beginning to get very tired of sitting by her sister on the bank,"


def test_drop_cap_letter_stays_when_its_paragraph_is_kept_in_english(tmp_path):
    """Review finding: the big letter was erased and the English body then began 'lice was...'."""
    stub = Stub(lambda user: "Alice đã chán ngồi bên chị trên bờ sông,")  # loses the {v1} placeholder
    bt = BookTranslator(stub, Cache(tmp_path / "c.sqlite"), PAIR, workers=1)
    r = bt.run(["A", DROP_BODY])
    assert r.translations[DROP_BODY] == DROP_BODY and r.translations["A"] == "A"


def test_drop_cap_letter_is_blanked_when_its_paragraph_is_translated(tmp_path):
    stub = Stub(lambda user: "{v1}Alice đã chán ngồi bên chị trên bờ sông,")
    bt = BookTranslator(stub, Cache(tmp_path / "c.sqlite"), PAIR, workers=1)
    r = bt.run(["A", DROP_BODY])
    assert r.translations["A"] == "\u200b" and r.translations[DROP_BODY].startswith("{v1}Alice")
