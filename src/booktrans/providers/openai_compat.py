"""HTTP client for OpenAI-style chat endpoints, with retries.

Retry only on 429 and 5xx and on network errors; a 4xx other than 429 is the
caller's mistake (bad key, bad model) and repeating it would only cost time.
"""

from __future__ import annotations

import time

import httpx

from ..secrets import redact
from .base import Completion, Price, Provider, ProviderError, ProviderRejected


class OpenAICompatProvider(Provider):
    def __init__(
        self,
        *,
        name: str,
        model: str,
        base_url: str,
        api_key: str | None,
        client: httpx.Client | None = None,
        max_retries: int = 4,
        backoff: float = 1.5,
        extra_headers: dict[str, str] | None = None,
        extra_body: dict | None = None,
    ):
        self.name = name
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._client = client or httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))
        self._max_retries = max_retries
        self._backoff = backoff
        self._extra_headers = extra_headers or {}
        self._extra_body = extra_body or {}

    def _headers(self) -> dict[str, str]:
        if not self._api_key:
            raise ProviderError(f"No API key stored for {self.name}. Run: booktrans keys set {self.name}")
        return {"Authorization": f"Bearer {self._api_key}", **self._extra_headers}

    def complete(self, system: str, user: str) -> Completion:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.3,
            "stream": False,
            **self._extra_body,
        }
        last = "no attempt made"
        for attempt in range(self._max_retries + 1):
            try:
                resp = self._client.post(
                    f"{self.base_url}/chat/completions", json=body, headers=self._headers()
                )
            except httpx.HTTPError as exc:
                last = redact(f"network error: {exc}")
            else:
                if resp.status_code == 200:
                    return self._parse(resp)
                last = redact(f"HTTP {resp.status_code}: {resp.text[:300]}")
                if resp.status_code != 429 and resp.status_code < 500:
                    raise ProviderRejected(f"{self.name} rejected the request ({last})")
            if attempt < self._max_retries:
                time.sleep(self._backoff * (2**attempt))
        raise ProviderError(f"{self.name} failed after {self._max_retries + 1} attempts ({last})")

    def _parse(self, resp: httpx.Response) -> Completion:
        try:
            data = resp.json()
            text = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.name} returned an unreadable answer ({exc!r})") from exc
        if not isinstance(text, str):
            raise ProviderError(f"{self.name} returned no text")
        pt = int(usage.get("prompt_tokens") or 0)
        ct = int(usage.get("completion_tokens") or 0)
        return Completion(text=text, prompt_tokens=pt, completion_tokens=ct, cost_usd=self.price().cost(pt, ct))

    def price(self) -> Price:  # overridden by concrete providers
        raise NotImplementedError

    def ping(self) -> None:
        """Cheapest live check that the key and model work (one-token answer)."""
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": "ok"}],
            "max_tokens": 1,
        }
        resp = self._client.post(f"{self.base_url}/chat/completions", json=body, headers=self._headers())
        if resp.status_code != 200:
            raise ProviderError(f"{self.name} test failed: HTTP {resp.status_code} {redact(resp.text[:200])}")
