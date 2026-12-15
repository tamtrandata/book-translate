"""Intent: context, glossary, cache + resume, quote and money ceiling, trial (captain's words; DISS-3 spec)."""
import pytest

from alice_text import P1, P2, SPLIT_A, SPLIT_B_LOWER
from booktrans.cache import Cache
from booktrans.glossary import Entry, Glossary
from booktrans.languages import parse_pair
from booktrans.providers import DeepSeekProvider, ProviderRejected
from booktrans.quote import OverCeiling
from booktrans.translate import BookTranslator
from booktrans.trial import run_trial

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
