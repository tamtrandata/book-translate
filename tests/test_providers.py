"""Intent: three providers with selectable models (captain's words; DISS-3 spec)."""
import datetime as dt
import json
import os
import stat
import subprocess
from pathlib import Path

import httpx
import pytest

from booktrans import secrets
from booktrans.cache import Cache
from booktrans.languages import parse_pair
from booktrans.providers import ClaudePlanProvider, DeepSeekProvider, OpenRouterProvider, ProviderError, ProviderRejected
from booktrans.providers.deepseek import VN, is_offpeak, seconds_until_offpeak
from booktrans.providers.openrouter import fetch_models, parse_models
from booktrans.translate import BookTranslator

NOON_TUE = dt.datetime(2026, 12, 15, 9, 0, tzinfo=VN)  # Tuesday 9:00 Vietnam, inside the 8-11 full-price window
SAT = dt.datetime(2026, 12, 19, 9, 0, tzinfo=VN)


def no_sleep(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)


def test_deepseek_uses_chat_endpoint_model_and_bearer_key(standin):
    p = DeepSeekProvider("deepseek-v4-pro", api_key="sk-test-key-123", base_url=standin.url)
    c = p.complete("sys", "hi")
    req = standin.chat_requests()[0]
    assert req["path"] == "/chat/completions"
    assert req["body"]["model"] == "deepseek-v4-pro"
    assert req["auth"] == "Bearer sk-test-key-123"
    assert c.text == "ok" and c.prompt_tokens > 0


def test_deepseek_rejects_unknown_model():
    with pytest.raises(ValueError):
        DeepSeekProvider("gpt-9", api_key="k")


@pytest.mark.parametrize("when,half", [(NOON_TUE, False), (SAT, True),
                                       (dt.datetime(2026, 12, 15, 12, 0, tzinfo=VN), True),
                                       (dt.datetime(2026, 12, 15, 13, 0, tzinfo=VN), False),
                                       (dt.datetime(2026, 12, 15, 17, 0, tzinfo=VN), True),
                                       (dt.datetime(2026, 12, 15, 7, 59, tzinfo=VN), True)])
def test_deepseek_half_price_outside_weekday_8_11_and_13_17_vietnam(when, half):
    """Approved plan: 50% off outside 8-11h and 13-17h; weekends are all discounted."""
    p = DeepSeekProvider("deepseek-flash", api_key="k", now=lambda: when)
    assert is_offpeak(when) is half
    assert p.price().input == (0.15 if half else 0.30)
    assert p.price().output == (0.60 if half else 1.20)


def test_seconds_until_offpeak_waits_for_the_end_of_the_peak_window():
    assert seconds_until_offpeak(NOON_TUE) == 2 * 3600  # Tue 9:00 -> 11:00
    assert seconds_until_offpeak(dt.datetime(2026, 12, 15, 14, 30, tzinfo=VN)) == 2.5 * 3600
    assert seconds_until_offpeak(SAT) == 0


def test_retries_on_429_then_succeeds(standin, monkeypatch):
    no_sleep(monkeypatch)
    standin.fail_next = [429, 500]
    p = DeepSeekProvider(api_key="k", base_url=standin.url)
    assert p.complete("s", "u").text == "ok"
    assert len(standin.chat_requests()) == 3


def test_401_is_not_retried(standin, monkeypatch):
    no_sleep(monkeypatch)
    standin.fail_next = [401, 401]
    p = DeepSeekProvider(api_key="k", base_url=standin.url)
    with pytest.raises(ProviderRejected):
        p.complete("s", "u")
    assert len(standin.chat_requests()) == 1


def test_408_is_retried_and_per_paragraph_refusals_do_not_stop_the_run(standin, monkeypatch):
    """OpenRouter answers 408 on a timeout and 403 for moderated input; DeepSeek 400 for refused content."""
    no_sleep(monkeypatch)
    p = DeepSeekProvider(api_key="k", base_url=standin.url)
    standin.fail_next = [408]
    assert p.complete("s", "u").text == "ok" and len(standin.chat_requests()) == 2
    for status in (400, 403, 413, 422):
        standin.fail_next = [status]
        with pytest.raises(ProviderError) as e:
            p.complete("s", "u")
        assert not isinstance(e.value, ProviderRejected)


def test_gives_up_after_retries_without_leaking_key(standin, monkeypatch):
    no_sleep(monkeypatch)
    standin.fail_next = [500] * 10
    p = DeepSeekProvider(api_key="sk-supersecretvalue", base_url=standin.url, max_retries=2)
    with pytest.raises(ProviderError) as e:
        p.complete("s", "u")
    assert "sk-supersecretvalue" not in str(e.value)
    assert len(standin.chat_requests()) == 3


# Entries as GET /api/v1/models gave them (15 Dec 2026), cut to the fields booktrans reads.
OR_MODELS = {"data": [
    {"id": "anthropic/claude-sonnet-5.5", "name": "Anthropic: Claude Sonnet 5.5", "context_length": 1000000,
     "pricing": {"prompt": "0.000002", "completion": "0.00001"},
     "supported_parameters": ["include_reasoning", "max_tokens", "reasoning", "reasoning_effort", "stop"],
     "reasoning": {"mandatory": True, "supported_efforts": ["max", "xhigh", "high", "medium", "low"],
                   "default_effort": "high"}},
    {"id": "deepseek/deepseek-v4-pro", "name": "DeepSeek: DeepSeek V4 Pro 0423", "context_length": 1048576,
     "pricing": {"prompt": "0.000000888188", "completion": "0.0000015075"},
     "supported_parameters": ["include_reasoning", "max_tokens", "reasoning", "reasoning_effort", "temperature"],
     "reasoning": {"mandatory": False, "supported_efforts": ["xhigh", "high", "none"], "default_effort": "high"}},
    {"id": "deepseek/deepseek-v3.2", "name": "DeepSeek: DeepSeek V3.2", "context_length": 163840,
     "pricing": {"prompt": "0.00000028", "completion": "0.00000042"},
     "supported_parameters": ["include_reasoning", "max_tokens", "reasoning", "temperature"],
     "reasoning": {"mandatory": False, "default_enabled": False}},
    {"id": "openrouter/auto", "name": "Auto", "context_length": 2000000,
     "pricing": {"prompt": "-1", "completion": "-1"}},
]}


def test_openrouter_models_and_prices_from_models_endpoint(standin):
    standin.models = OR_MODELS
    models = fetch_models(base_url=standin.url)
    assert [m.id for m in models] == ["anthropic/claude-sonnet-5.5", "deepseek/deepseek-v4-pro",
                                      "deepseek/deepseek-v3.2"]  # variable-priced auto is skipped
    assert models[0].price.input == pytest.approx(2.0) and models[0].price.output == pytest.approx(10.0)
    p = OpenRouterProvider("anthropic/claude-sonnet-5.5", api_key="k", base_url=standin.url)
    assert p.price().output == pytest.approx(10.0)
    assert p.complete("system prompt " * 10, "user prompt " * 10).cost_usd > 0
    assert standin.chat_requests()[0]["body"]["model"] == "anthropic/claude-sonnet-5.5"


def test_an_openrouter_model_that_thinks_by_default_is_quoted_with_the_thinking_allowance(standin, tmp_path):
    """Intent: a quote before running (DISS-3 spec); a model that thinks is billed for it as output."""
    standin.models = OR_MODELS
    measured = DeepSeekProvider("deepseek-flash", api_key="k").output_factor
    factors = {m: OpenRouterProvider(m, api_key="k", base_url=standin.url).output_factor
               for m in ("anthropic/claude-sonnet-5.5", "deepseek/deepseek-v4-pro", "deepseek/deepseek-v3.2")}
    # thinking always on; on unless switched off (entry does not say); off unless asked for
    assert factors == {"anthropic/claude-sonnet-5.5": measured, "deepseek/deepseek-v4-pro": measured,
                       "deepseek/deepseek-v3.2": 1.0}
    thinks = BookTranslator(OpenRouterProvider("anthropic/claude-sonnet-5.5", api_key="k", base_url=standin.url),
                            Cache(tmp_path / "a.sqlite"), parse_pair("en-vi"))
    plain = BookTranslator(OpenRouterProvider("deepseek/deepseek-v3.2", api_key="k", base_url=standin.url),
                           Cache(tmp_path / "b.sqlite"), parse_pair("en-vi"))
    text = ["Alice was not a bit hurt, and she jumped up on to her feet in a moment."]
    assert "an allowance, not a measurement" in thinks.quote(text).line()
    assert "allowance" not in plain.quote(text).line()


def test_openrouter_unknown_model_is_refused_with_hint(standin):
    standin.models = OR_MODELS
    with pytest.raises(ProviderError, match="booktrans models openrouter"):
        OpenRouterProvider("nope/none", api_key="k", base_url=standin.url).price()


def test_missing_key_message_names_the_fix():
    with pytest.raises(ProviderError, match="booktrans keys set deepseek"):
        DeepSeekProvider(api_key=None).complete("s", "u")


def test_parse_models_skips_entries_without_pricing():
    assert parse_models({"data": [{"id": "x"}]}) == []


FAKE_CLAUDE = """#!/bin/sh
printf '%s\\n' "$@" > "$FAKE_ARGV"
pwd > "$FAKE_CWD"
env > "$FAKE_ENV"
cat > "$FAKE_STDIN"
printf '{"result":"Xin chào","is_error":false,"usage":{"input_tokens":12,"cache_read_input_tokens":100,"cache_creation_input_tokens":5,"output_tokens":3}}'
"""


def test_claude_plan_runs_official_cli_with_tools_off_one_turn(tmp_path, monkeypatch):
    """The command never carries a token and switches every tool off."""
    exe = tmp_path / "claude"
    exe.write_text(FAKE_CLAUDE)
    exe.chmod(0o755)
    monkeypatch.setenv("FAKE_ARGV", str(tmp_path / "argv"))
    monkeypatch.setenv("FAKE_STDIN", str(tmp_path / "stdin"))
    monkeypatch.setenv("FAKE_CWD", str(tmp_path / "cwd"))
    monkeypatch.setenv("FAKE_ENV", str(tmp_path / "env"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-be-needed")
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    monkeypatch.setenv("CLAUDE_CODE_USE_MANTLE", "1")
    monkeypatch.setenv("ANTHROPIC_PROFILE", "other-account")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "plan-sign-in")  # the plan's own sign-in stays
    p = ClaudePlanProvider("opus", executable=str(exe))
    c = p.complete("system text", "Hello")
    argv = (tmp_path / "argv").read_text().split("\n")
    assert argv[argv.index("--model") + 1] == "opus"
    assert argv[argv.index("--tools") + 1] == ""
    assert "--no-session-persistence" in argv and "--strict-mcp-config" in argv
    assert "--safe-mode" in argv  # personal CLAUDE.md and hooks must not reach the book
    assert Path((tmp_path / "cwd").read_text().strip()).resolve() != Path.cwd().resolve()
    assert argv[argv.index("--system-prompt") + 1] == "system text"
    assert not any("token" in a.lower() or "should-not" in a for a in argv)
    assert (tmp_path / "stdin").read_text() == "Hello"
    seen = (tmp_path / "env").read_text()
    # An API key in the environment would make the program bill that key, not the signed-in plan,
    # while booktrans reported $0.
    assert "PATH=" in seen and "CLAUDE_CODE_OAUTH_TOKEN=plan-sign-in" in seen
    assert not any(n in seen for n in ("ANTHROPIC_", "CLAUDE_CODE_USE_"))
    assert (c.text, c.prompt_tokens, c.completion_tokens, c.cost_usd) == ("Xin chào", 117, 3, 0.0)


def test_claude_plan_nonzero_exit_is_an_error(tmp_path):
    exe = tmp_path / "claude"
    exe.write_text("#!/bin/sh\necho not logged in >&2\nexit 1\n")
    exe.chmod(0o755)
    with pytest.raises(ProviderError, match="not logged in"):
        ClaudePlanProvider(executable=str(exe)).complete("s", "u")


def test_claude_plan_timeout_and_missing_program_are_provider_errors(tmp_path):
    slow = tmp_path / "slow"
    slow.write_text("#!/bin/sh\nsleep 5\n")
    slow.chmod(0o755)
    with pytest.raises(ProviderError, match="no answer"):
        ClaudePlanProvider(executable=str(slow), timeout=0.3).complete("s", "u")
    notexec = tmp_path / "notexec"
    notexec.write_text("x")
    with pytest.raises(ProviderError, match="could not be started"):
        ClaudePlanProvider(executable=str(notexec)).complete("s", "u")


def test_key_store_is_owner_only_outside_project(tmp_path, monkeypatch):
    monkeypatch.delenv("BOOKTRANS_HOME")  # the real default location, not the test override
    monkeypatch.setenv("HOME", str(tmp_path / "userhome"))
    (tmp_path / "project").mkdir()
    monkeypatch.chdir(tmp_path / "project")
    path = secrets.set_key("deepseek", "sk-abcdefghijkl")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert path.is_relative_to(tmp_path / "userhome") and not path.is_relative_to(Path.cwd().resolve())
    assert secrets.get_key("deepseek") == "sk-abcdefghijkl"
    assert "sk-abcdefghijkl" not in secrets.redact("failed with key sk-abcdefghijkl and Bearer abcdefgh12345")
    assert "[redacted]" in secrets.redact("Bearer abcdefgh12345")


def test_missing_claude_program_stops_the_run_before_anything_is_sent(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))  # no claude here
    with pytest.raises(ProviderRejected, match="not found on PATH"):
        ClaudePlanProvider().complete("s", "u")
