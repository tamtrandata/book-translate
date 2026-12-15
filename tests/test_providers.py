"""Intent: three providers with selectable models (captain's words; DISS-3 spec)."""
import datetime as dt
import json
import os
import stat
import subprocess

import httpx
import pytest

from booktrans import secrets
from booktrans.providers import ClaudePlanProvider, DeepSeekProvider, OpenRouterProvider, ProviderError, ProviderRejected
from booktrans.providers.deepseek import VN, is_offpeak, seconds_until_offpeak
from booktrans.providers.openrouter import fetch_models, parse_models

NOON_TUE = dt.datetime(2026, 12, 15, 9, 0, tzinfo=VN)  # Tuesday 9:00 Vietnam, inside 8-11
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


@pytest.mark.parametrize("when,half", [(NOON_TUE, True), (SAT, False),
                                       (dt.datetime(2026, 12, 15, 12, 0, tzinfo=VN), False),
                                       (dt.datetime(2026, 12, 15, 13, 0, tzinfo=VN), True)])
def test_deepseek_offpeak_halves_price_in_vietnam_weekday_windows(when, half):
    p = DeepSeekProvider("deepseek-flash", api_key="k", now=lambda: when)
    assert is_offpeak(when) is half
    assert p.price().input == (0.15 if half else 0.30)
    assert p.price().output == (0.60 if half else 1.20)


def test_seconds_until_offpeak_from_saturday_is_to_monday_8am():
    assert seconds_until_offpeak(SAT) == (2 * 24 - 1) * 3600  # Sat 9:00 -> Mon 8:00
    assert seconds_until_offpeak(NOON_TUE) == 0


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


def test_gives_up_after_retries_without_leaking_key(standin, monkeypatch):
    no_sleep(monkeypatch)
    standin.fail_next = [500] * 10
    p = DeepSeekProvider(api_key="sk-supersecretvalue", base_url=standin.url, max_retries=2)
    with pytest.raises(ProviderError) as e:
        p.complete("s", "u")
    assert "sk-supersecretvalue" not in str(e.value)
    assert len(standin.chat_requests()) == 3


OR_MODELS = {"data": [
    {"id": "anthropic/claude-sonnet-5.5", "name": "Claude Sonnet 5.5", "context_length": 1000000,
     "pricing": {"prompt": "0.000002", "completion": "0.00001"}},
    {"id": "openrouter/auto", "name": "Auto", "context_length": 2000000,
     "pricing": {"prompt": "-1", "completion": "-1"}},
]}


def test_openrouter_models_and_prices_from_models_endpoint(standin):
    standin.models = OR_MODELS
    models = fetch_models(base_url=standin.url)
    assert [m.id for m in models] == ["anthropic/claude-sonnet-5.5"]  # variable-priced auto is skipped
    assert models[0].price.input == pytest.approx(2.0) and models[0].price.output == pytest.approx(10.0)
    p = OpenRouterProvider("anthropic/claude-sonnet-5.5", api_key="k", base_url=standin.url)
    assert p.price().output == pytest.approx(10.0)
    assert p.complete("system prompt " * 10, "user prompt " * 10).cost_usd > 0
    assert standin.chat_requests()[0]["body"]["model"] == "anthropic/claude-sonnet-5.5"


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
cat > "$FAKE_STDIN"
printf '{"result":"Xin chào","is_error":false,"usage":{"input_tokens":12,"output_tokens":3}}'
"""


def test_claude_plan_runs_official_cli_with_tools_off_one_turn(tmp_path, monkeypatch):
    """The command never carries a token and switches every tool off."""
    exe = tmp_path / "claude"
    exe.write_text(FAKE_CLAUDE)
    exe.chmod(0o755)
    monkeypatch.setenv("FAKE_ARGV", str(tmp_path / "argv"))
    monkeypatch.setenv("FAKE_STDIN", str(tmp_path / "stdin"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-be-needed")
    p = ClaudePlanProvider("opus", executable=str(exe))
    c = p.complete("system text", "Hello")
    argv = (tmp_path / "argv").read_text().split("\n")
    assert argv[argv.index("--model") + 1] == "opus"
    assert argv[argv.index("--tools") + 1] == ""
    assert "--no-session-persistence" in argv and "--strict-mcp-config" in argv
    assert argv[argv.index("--system-prompt") + 1] == "system text"
    assert not any("token" in a.lower() or "should-not" in a for a in argv)
    assert (tmp_path / "stdin").read_text() == "Hello"
    assert (c.text, c.prompt_tokens, c.completion_tokens, c.cost_usd) == ("Xin chào", 12, 3, 0.0)


def test_claude_plan_nonzero_exit_is_an_error(tmp_path):
    exe = tmp_path / "claude"
    exe.write_text("#!/bin/sh\necho not logged in >&2\nexit 1\n")
    exe.chmod(0o755)
    with pytest.raises(ProviderError, match="not logged in"):
        ClaudePlanProvider(executable=str(exe)).complete("s", "u")


def test_key_store_is_owner_only_outside_project(tmp_path):
    path = secrets.set_key("deepseek", "sk-abcdefghijkl")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert str(path).startswith(str(tmp_path))
    assert secrets.get_key("deepseek") == "sk-abcdefghijkl"
    assert "sk-abcdefghijkl" not in secrets.redact("failed with key sk-abcdefghijkl and Bearer abcdefgh12345")
    assert "[redacted]" in secrets.redact("Bearer abcdefgh12345")
