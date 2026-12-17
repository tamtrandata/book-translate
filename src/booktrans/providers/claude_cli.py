"""Claude plan through the official `claude -p` program the user is already signed in to.

This module never reads, copies or stores a token: the official program handles its
own sign-in. Every built-in tool is switched off, so the model can only answer in
text, and each call is one turn with no saved session.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from contextlib import nullcontext

from ..turns import Turns
from .base import Completion, Price, Provider, ProviderError, ProviderInterrupted, ProviderRejected

MODELS = ("sonnet", "opus")

# With -p the official program bills these to the account behind them, not to the signed-in plan,
# while booktrans would quote and report $0. They are removed from the environment it is started with.
# By prefix, because new provider switches keep appearing; CLAUDE_CODE_OAUTH_TOKEN is the plan's own
# sign-in and matches neither prefix.
BILLING_PREFIXES = ("ANTHROPIC_", "CLAUDE_CODE_USE_")
BILLING_VARIABLES = ("AWS_BEARER_TOKEN_BEDROCK",)


def _bills_elsewhere(name: str) -> bool:
    return name.startswith(BILLING_PREFIXES) or name in BILLING_VARIABLES


class ClaudePlanProvider(Provider):
    name = "claude"
    turns: Turns | None = None  # set by a caller whose books share one limit on calls in flight

    def __init__(self, model: str = "sonnet", *, executable: str | None = None, timeout: float = 300.0):
        if model not in MODELS:
            raise ValueError(f"choose a Claude plan model from {', '.join(MODELS)}")
        self.model = model
        self._exe = executable or shutil.which("claude")
        self._timeout = timeout

    def price(self) -> Price:
        return Price(0.0, 0.0)  # drawn from the plan's allowance, no extra money

    def command(self, system: str) -> list[str]:
        if not self._exe:
            raise ProviderRejected("The official `claude` program was not found on PATH.")
        return [
            self._exe, "-p",
            "--model", self.model,
            "--tools", "",
            "--safe-mode",  # no CLAUDE.md, hooks or skills: only the book text reaches the model
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--output-format", "json",
            "--system-prompt", system,
        ]

    def complete(self, system: str, user: str) -> Completion:
        try:
            return self._complete(system, user)
        except ProviderRejected:
            raise
        except ProviderError as exc:
            if self.holding():
                raise ProviderInterrupted(str(exc)) from exc
            raise

    def _refuse_if_holding(self) -> None:
        if self.holding():
            raise ProviderInterrupted("the run was paused or stopped before this request was sent")

    def _complete(self, system: str, user: str) -> Completion:
        command = self.command(system)
        with self.turns.held(check=self._refuse_if_holding) if self.turns else nullcontext():
            return self._call(command, user)

    def _call(self, command: list[str], user: str) -> Completion:
        # An empty working folder, so no project CLAUDE.md is found from where booktrans was started.
        env = {k: v for k, v in os.environ.items() if not _bills_elsewhere(k)}
        with tempfile.TemporaryDirectory() as cwd:
            try:
                proc = self.launch(lambda: subprocess.Popen(
                    command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=cwd, env=env
                ))
            except OSError as exc:
                raise ProviderError(f"claude could not be started: {exc}") from exc
            if proc is None:
                raise ProviderInterrupted("the run was paused or stopped before this request was sent")
            with proc:
                try:
                    stdout, stderr = proc.communicate(user, timeout=self._timeout)
                except subprocess.TimeoutExpired as exc:
                    proc.kill()
                    raise ProviderError(f"claude gave no answer within {self._timeout:.0f} s") from exc
                except BaseException:
                    proc.kill()
                    raise
        if proc.returncode != 0:
            raise ProviderError(f"claude exited with {proc.returncode}: {stderr.strip()[:300]}")
        try:
            data = json.loads(stdout)
            text = data["result"]
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError(f"claude printed an unreadable answer ({exc!r})") from exc
        if data.get("is_error"):
            raise ProviderError(f"claude reported an error: {str(text)[:300]}")
        usage = data.get("usage") or {}
        return Completion(
            text=str(text),
            # Cached prompt text is reported apart from input_tokens, which is then only the uncached tail.
            prompt_tokens=sum(int(usage.get(k) or 0) for k in
                              ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")),
            completion_tokens=int(usage.get("output_tokens") or 0),
            cost_usd=0.0,
        )
