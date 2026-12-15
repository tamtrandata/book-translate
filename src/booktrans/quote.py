"""Price estimate before translating, and the money ceiling."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

# Output is estimated at twice the source tokens (times the provider's reasoning allowance): the
# approved plan's own deliberate over-estimate, because Vietnamese needs 1.27x the tokens of English
# on measured text.
OUTPUT_TOKEN_FACTOR = 2.0


@lru_cache(maxsize=1)
def _encoding():
    import tiktoken

    return tiktoken.get_encoding("o200k_base")


def count_tokens(text: str) -> int:
    return len(_encoding().encode(text, disallowed_special=()))


@dataclass(frozen=True)
class Quote:
    model: str
    requests: int
    cached: int
    prompt_tokens: int
    completion_tokens: int
    usd: float
    thinking: float = 1.0  # times the plain output estimate, allowed for hidden thinking

    def line(self) -> str:
        allowance = (f", output allows {self.thinking:g}x for hidden thinking (an allowance, not a measurement)"
                     if self.thinking > 1 else "")
        return (
            f"{self.model}: {self.requests} request(s), {self.cached} already cached, "
            f"~{self.prompt_tokens} prompt + ~{self.completion_tokens} output tokens, ~${self.usd:.2f}{allowance}"
        )


class OverCeiling(RuntimeError):
    def __init__(self, quote: Quote, ceiling: float, spent: float = 0.0):
        earlier = f" plus ${spent:.2f} already billed for this book" if spent else ""
        super().__init__(f"Quote ${quote.usd:.2f}{earlier} is above the ceiling ${ceiling:.2f} "
                         f"for the whole book; nothing was sent.")
        self.quote = quote
        self.ceiling = ceiling
        self.spent = spent
