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

# Half price in these Vietnam-time windows on weekdays (approved plan).
OFFPEAK_WINDOWS = ((8, 11), (13, 17))


def is_offpeak(now: dt.datetime) -> bool:
    local = now.astimezone(VN)
    return local.weekday() < 5 and any(a <= local.hour < b for a, b in OFFPEAK_WINDOWS)


def seconds_until_offpeak(now: dt.datetime) -> float:
    """0 when already inside a window; otherwise time to the next window start."""
    if is_offpeak(now):
        return 0.0
    local = now.astimezone(VN)
    for day in range(0, 8):
        d = (local + dt.timedelta(days=day)).date()
        if d.weekday() >= 5:
            continue
        for start, _ in OFFPEAK_WINDOWS:
            at = dt.datetime(d.year, d.month, d.day, start, tzinfo=VN)
            if at > local:
                return (at - local).total_seconds()
    raise AssertionError("a weekday window always exists within 8 days")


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

    def price(self) -> Price:
        peak = PEAK_PRICES[self.model]
        if is_offpeak(self._now()):
            return Price(peak.input / 2, peak.output / 2)
        return peak
