"""Intent: the command line enforces the book's money ceiling and prices only what it will translate
(captain's words: quote and ceiling before and during a run; DISS-3 spec: 'trần tiền mỗi cuốn')."""
from pathlib import Path

import pytest

from alice_text import P1, P2
from booktrans.engine.base import LayoutEngine
from booktrans import cli


class Engine(LayoutEngine):
    """Stands in for BabelDOC: extraction returns fixed paragraphs per page selection; nothing is rendered."""
    extracted: list = []

    def __init__(self, pair):
        pass

    def extract(self, pdf, work, pages=None):
        Engine.extracted.append(pages)
        return [P1, P2] if pages else [P1, P2, "The Rabbit-Hole went straight on like a tunnel for some way."]

    def render(self, *a, **k):
        raise AssertionError("a stopped run must not render")


@pytest.fixture
def env(standin, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "BabelDocEngine", Engine)
    Engine.extracted = []
    monkeypatch.setenv("BOOKTRANS_DEEPSEEK_URL", standin.url)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    pdf = tmp_path / "b.pdf"
    pdf.write_bytes(b"%PDF book")
    return ["--work", str(tmp_path / "work")], str(pdf)


def test_quote_after_a_partial_run_prices_the_whole_book_not_the_stored_pages(env, capsys):
    work, pdf = env
    assert cli.main(["quote", pdf, *work, "--pages", "5-7"]) == 0
    assert "2 request(s)" in capsys.readouterr().out
    assert cli.main(["quote", pdf, *work]) == 0
    assert "3 request(s)" in capsys.readouterr().out


def test_trial_spending_counts_toward_the_books_ceiling(env):
    from booktrans.cache import Cache

    work, pdf = env
    assert cli.main(["trial", pdf, *work, "--models", "deepseek:deepseek-flash,deepseek:deepseek-v4-pro"]) == 0
    assert Cache(Path(work[1]) / "cache.sqlite").spent() > 0


def test_quote_before_prepare_reads_the_book_instead_of_a_traceback(env, capsys):
    work, pdf = env
    assert cli.main(["quote", pdf, *work]) == 0
    assert Engine.extracted == [None]


def test_ceiling_below_the_quote_exits_3_and_says_the_ceiling_is_for_the_whole_book(env, capsys, standin):
    work, pdf = env
    assert cli.main(["translate", pdf, *work, "--max-usd", "0"]) == 3
    assert "for the whole book" in capsys.readouterr().err and standin.chat_requests() == []
