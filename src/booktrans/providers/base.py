"""Provider interface shared by DeepSeek, OpenRouter and the Claude plan."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class ProviderError(RuntimeError):
    """A failure the caller may report; never carries a key in its message."""


class ProviderRefused(ProviderError):
    """The service refused this one paragraph (moderation, too long): the book can go on without it."""


class ProviderRejected(ProviderError):
    """The service refused the request itself (bad key, unknown model); retrying cannot help."""


# Hidden thinking billed as output, as a multiple of the plain output estimate. Measured on a real
# deepseek-flash page of Alice, where each request billed 1.2-3.5x the plain estimate (visible answers
# 636 tokens, billed output 3262); a model with no measurement of its own that thinks borrows it.
THINKING_ALLOWANCE = 4.0


@dataclass(frozen=True)
class Completion:
    text: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float


@dataclass(frozen=True)
class Price:
    """USD per one million tokens."""

    input: float
    output: float

    def cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        return (prompt_tokens * self.input + completion_tokens * self.output) / 1_000_000


class Provider(ABC):
    name: str
    model: str
    # How many times the plain output estimate a quote allows, for thinking billed as output.
    output_factor: float = 1.0

    @abstractmethod
    def complete(self, system: str, user: str) -> Completion: ...

    @abstractmethod
    def price(self) -> Price:
        """Price of the selected model right now (off-peak discount included)."""

    def identity(self) -> str:
        return f"{self.name}:{self.model}"
