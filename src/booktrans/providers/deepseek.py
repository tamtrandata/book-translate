"""DeepSeek API (OpenAI-style) with the off-peak half price."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import httpx

from ..secrets import get_key
from .base import Price
from .openai_compat import OpenAICompatProvider

BASE_URL = "https://api.deepseek.com"
VN = ZoneInfo("Asia/Ho_Chi_Minh")

# USD per million tokens at peak, from the approved plan (DeepSeek pricing page, 14 Dec 2026).
PEAK_PRICES = {
    "deepseek-flash": Price(0.30, 1.20),
    "deepseek-v4-pro": Price(1.32, 3.96),
}
MODELS = tuple(PEAK_PRICES)

# Both models think before answering unless told not to, and DeepSeek bills the thinking as output.
# How many times the plain output estimate a quote allows, from real runs:
# - deepseek-flash: on Alice page 5 each request billed 1.2-3.5x the plain estimate (visible answers
#   636 tokens, billed output 3262), so 4.
# - deepseek-v4-pro: the same three short Alice paragraphs cost 19.1x flash at 3.3x its output price,
#   i.e. about 6x flash's output tokens, so 6 x 4 = 24. Not yet measured on a whole page.
# The quote is printed next to the billed cost after every run so it can be judged.
OUTPUT_FACTORS = {"deepseek-flash": 4.0, "deepseek-v4-pro": 24.0}

# Full price in these Vietnam-time windows on weekdays; half price at every other hour
# and all weekend (approved plan: "giảm 50% ngoài giờ 8–11h và 13–17h").
PEAK_WINDOWS = ((8, 11), (13, 17))


def _in_peak(local: dt.datetime) -> bool:
    return local.weekday() < 5 and any(a <= local.hour < b for a, b in PEAK_WINDOWS)


def is_offpeak(now: dt.datetime) -> bool:
    return not _in_peak(now.astimezone(VN))


def seconds_until_offpeak(now: dt.datetime) -> float:
    """0 when the half price already applies; otherwise time to the end of the current peak window."""
    local = now.astimezone(VN)
    if not _in_peak(local):
        return 0.0
    end = next(b for a, b in PEAK_WINDOWS if a <= local.hour < b)
    at = local.replace(hour=end, minute=0, second=0, microsecond=0)
    return (at - local).total_seconds()


class DeepSeekProvider(OpenAICompatProvider):
    def __init__(self, model: str = "deepseek-flash", *, api_key: str | None = None,
                 client: httpx.Client | None = None, base_url: str = BASE_URL,
                 now=lambda: dt.datetime.now(dt.timezone.utc), **kw):
        if model not in PEAK_PRICES:
            raise ValueError(f"unknown DeepSeek model {model!r}; choose from {', '.join(MODELS)}")
        super().__init__(
            name="deepseek", model=model, base_url=base_url,
            api_key=api_key if api_key is not None else get_key("deepseek"), client=client, **kw,
        )
        self._now = now
        self.output_factor = OUTPUT_FACTORS[model]

    def price(self) -> Price:
        peak = PEAK_PRICES[self.model]
        if is_offpeak(self._now()):
            return Price(peak.input / 2, peak.output / 2)
        return peak
