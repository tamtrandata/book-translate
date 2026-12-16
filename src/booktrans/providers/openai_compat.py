"""HTTP client for OpenAI-style chat endpoints, with retries.

Retry on 408, 429, 5xx and network errors. 400/403/413/422 refuse one paragraph (moderation, too
long) and are raised as ProviderRefused so the book goes on; any other 4xx (bad key, unknown model,
no credit) is the caller's mistake and stops the run, since repeating it would only cost time.
"""

from __future__ import annotations

import time

import httpx

from ..secrets import redact
from .base import Completion, Price, Provider, ProviderError, ProviderInterrupted, ProviderRefused, ProviderRejected


RETRYABLE = (408, 429)
PER_REQUEST_REFUSALS = (400, 403, 413, 422)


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
    ):
        self.name = name
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._client = client or httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))
        self._max_retries = max_retries
        self._backoff = backoff

    def _headers(self) -> dict[str, str]:
        if not self._api_key:
            raise ProviderRejected(f"No API key stored for {self.name}. Run: booktrans keys set {self.name}")
        return {"Authorization": f"Bearer {self._api_key}"}

    def complete(self, system: str, user: str) -> Completion:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.3,
            "stream": False,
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
                if resp.status_code in PER_REQUEST_REFUSALS:
                    # Concerns this paragraph only (moderation, too long): flag it, keep the book going.
                    raise ProviderRefused(f"{self.name} refused this request ({last})")
                if resp.status_code not in RETRYABLE and resp.status_code < 500:
                    raise ProviderRejected(f"{self.name} rejected the request ({last})")
            self._wait_to_retry(self._backoff * (2**attempt) if attempt < self._max_retries else 0, last)
        raise ProviderError(f"{self.name} failed after {self._max_retries + 1} attempts ({last})")

    def _wait_to_retry(self, seconds: float, last: str) -> None:
        # In short sleeps: a pause pressed during a 12 s backoff must not wait it out and send again.
        until = time.monotonic() + seconds
        while True:
            if self.holding():
                raise ProviderInterrupted(f"{self.name} failed and the run is on hold ({last})")
            left = until - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(0.1, left))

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
