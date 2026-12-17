"""Provider interface shared by DeepSeek, OpenRouter and the Claude plan."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, TypeVar

T = TypeVar("T")


class ProviderError(RuntimeError):
    """A failure the caller may report; never carries a key in its message."""


class ProviderRefused(ProviderError):
    """The service refused this one paragraph (moderation, too long): the book can go on without it."""


class ProviderRejected(ProviderError):
    """The service refused the request itself (bad key, unknown model); retrying cannot help."""


class ProviderInterrupted(ProviderError):
    """A send failed after the owner asked to pause or stop: it is not retried, and the paragraph goes back unflagged."""


# Hidden thinking billed as output, as a multiple of the plain output estimate. Measured on one Alice
# page sent twice to the real deepseek-flash: the plain estimate was 1030 tokens and DeepSeek billed
# 3262, then 3991 (3.2x, 3.9x). A single paragraph varies more from run to run, so the allowance holds
# for a page or a book, not for each request. A model with no measurement of its own that thinks
# borrows it.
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

    def holding(self) -> bool:
        """True when the owner asked the run to pause or stop. The translator points this at its run's control."""
        return False

    def launch(self, start: Callable[[], T]) -> T | None:
        """Calls `start`, or returns None without calling it when the run is on hold. The translator points this
        at its run's control, for a provider that starts a program per request."""
        return start()

    @abstractmethod
    def complete(self, system: str, user: str) -> Completion: ...

    @abstractmethod
    def price(self) -> Price:
        """Price of the selected model right now (off-peak discount included)."""

    def identity(self) -> str:
        return f"{self.name}:{self.model}"
