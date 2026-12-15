"""Claude plan through the official `claude -p` program the user is already signed in to.

This module never reads, copies or stores a token: the official program handles its
own sign-in. Every built-in tool is switched off, so the model can only answer in
text, and each call is one turn with no saved session.
"""

from __future__ import annotations

import json
import shutil
import subprocess

from .base import Completion, Price, Provider, ProviderError

MODELS = ("sonnet", "opus")


class ClaudePlanProvider(Provider):
    name = "claude"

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
            raise ProviderError("The official `claude` program was not found on PATH.")
        return [
            self._exe, "-p",
            "--model", self.model,
            "--tools", "",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--output-format", "json",
            "--system-prompt", system,
        ]

    def complete(self, system: str, user: str) -> Completion:
        proc = subprocess.run(
            self.command(system), input=user, capture_output=True, text=True, timeout=self._timeout
        )
        if proc.returncode != 0:
            raise ProviderError(f"claude exited with {proc.returncode}: {proc.stderr.strip()[:300]}")
        try:
            data = json.loads(proc.stdout)
            text = data["result"]
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError(f"claude printed an unreadable answer ({exc!r})") from exc
        if data.get("is_error"):
            raise ProviderError(f"claude reported an error: {str(text)[:300]}")
        usage = data.get("usage") or {}
        return Completion(
            text=str(text),
            prompt_tokens=int(usage.get("input_tokens") or 0),
            completion_tokens=int(usage.get("output_tokens") or 0),
            cost_usd=0.0,
        )
