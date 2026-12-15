"""OpenRouter API: model list and prices come live from GET /api/v1/models."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from ..secrets import get_key
from .base import Price, ProviderError
from .openai_compat import OpenAICompatProvider

BASE_URL = "https://openrouter.ai/api/v1"


@dataclass(frozen=True)
class ModelInfo:
    id: str
    name: str
    context_length: int
    price: Price


def parse_models(payload: dict) -> list[ModelInfo]:
    out = []
    for item in payload.get("data", []):
        pricing = item.get("pricing") or {}
        try:
            # OpenRouter quotes USD per single token as strings.
            price = Price(float(pricing["prompt"]) * 1e6, float(pricing["completion"]) * 1e6)
        except (KeyError, TypeError, ValueError):
            continue  # models with variable or missing pricing cannot be quoted
        if price.input < 0 or price.output < 0:
            continue
        out.append(ModelInfo(item["id"], item.get("name", item["id"]),
                             int(item.get("context_length") or 0), price))
    return out


def fetch_models(client: httpx.Client | None = None, base_url: str = BASE_URL) -> list[ModelInfo]:
    client = client or httpx.Client(timeout=30.0)
    resp = client.get(f"{base_url}/models")
    if resp.status_code != 200:
        raise ProviderError(f"OpenRouter model list failed: HTTP {resp.status_code}")
    return parse_models(resp.json())


class OpenRouterProvider(OpenAICompatProvider):
    def __init__(self, model: str, *, api_key: str | None = None, client: httpx.Client | None = None,
                 base_url: str = BASE_URL, models: list[ModelInfo] | None = None, **kw):
        super().__init__(
            name="openrouter", model=model, base_url=base_url,
            api_key=api_key if api_key is not None else get_key("openrouter"), client=client, **kw,
        )
        self._models = models

    def price(self) -> Price:
        if self._models is None:
            self._models = fetch_models(self._client, self.base_url)
        for m in self._models:
            if m.id == self.model:
                return m.price
        raise ProviderError(f"OpenRouter has no priced model {self.model!r}; list them with: booktrans models openrouter")
