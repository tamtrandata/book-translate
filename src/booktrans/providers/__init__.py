from __future__ import annotations

import os

from .base import Completion, Price, Provider, ProviderError, ProviderRejected
from .claude_cli import ClaudePlanProvider
from .deepseek import DeepSeekProvider
from .openrouter import OpenRouterProvider


def _url(var: str) -> dict:
    return {"base_url": os.environ[var]} if os.environ.get(var) else {}


def make_provider(spec: str) -> Provider:
    """Build a provider from 'deepseek:deepseek-flash', 'openrouter:<id>' or 'claude:sonnet'."""
    name, _, model = spec.partition(":")
    if name == "deepseek":
        # The base-URL variables let tests and local gateways point a provider elsewhere.
        return DeepSeekProvider(model or "deepseek-flash", **_url("BOOKTRANS_DEEPSEEK_URL"))
    if name == "openrouter":
        if not model:
            raise ValueError("openrouter needs a model id, e.g. openrouter:anthropic/claude-sonnet-5.5")
        return OpenRouterProvider(model, **_url("BOOKTRANS_OPENROUTER_URL"))
    if name == "claude":
        return ClaudePlanProvider(model or "sonnet")
    raise ValueError(f"unknown provider {name!r}; use deepseek, openrouter or claude")


__all__ = ["Completion", "Price", "Provider", "ProviderError", "ProviderRejected", "make_provider",
           "ClaudePlanProvider", "DeepSeekProvider", "OpenRouterProvider"]
