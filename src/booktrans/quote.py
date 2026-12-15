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
    note: str = ""

    def line(self) -> str:
        return (
            f"{self.model}: {self.requests} request(s), {self.cached} already cached, "
            f"~{self.prompt_tokens} prompt + ~{self.completion_tokens} output tokens, ~${self.usd:.2f}"
            + (f" ({self.note})" if self.note else "")
        )


class OverCeiling(RuntimeError):
    def __init__(self, quote: Quote, ceiling: float):
        super().__init__(f"Quote ${quote.usd:.2f} is above the ceiling ${ceiling:.2f}; nothing was sent.")
        self.quote = quote
        self.ceiling = ceiling
