"""Paragraph-by-paragraph translation with context, glossary, cache, retry and a money ceiling."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

from . import prompts
from .cache import Cache, request_key
from .checks import Issue, check, has_error
from .glossary import Glossary
from .languages import Pair
from .paragraphs import Unit, group, keep_as_is, split_translation
from .placeholders import strip_placeholders
from .providers.base import Provider, ProviderError, ProviderRefused, ProviderRejected
from .quote import OUTPUT_TOKEN_FACTOR, OverCeiling, Quote, count_tokens

MAX_CONSECUTIVE_FAILURES = 5
FATAL_KINDS = ("placeholders", "empty")  # a translation with these cannot be placed on the page


@dataclass
class Flag:
    source: str
    translation: str
    issues: list[Issue]
    kept_source: bool


@dataclass
class Result:
    translations: dict[str, str] = field(default_factory=dict)
    flags: list[Flag] = field(default_factory=list)
    total: int = 0
    replaced: int = 0
    requests: int = 0
    cache_hits: int = 0
    cost_usd: float = 0.0
    stopped_by_ceiling: bool = False
    cancelled: bool = False  # the owner stopped the run; finished paragraphs are in the cache
    skipped: int = 0  # paragraphs not sent because the ceiling stopped the run or the owner did
    spent_before_usd: float = 0.0  # billed for this book by earlier runs
    prompt_tokens: int = 0  # billed counts as the provider reported them
    completion_tokens: int = 0

    @property
    def book_cost_usd(self) -> float:
        return self.spent_before_usd + self.cost_usd

    @property
    def replaced_ratio(self) -> float:
        return self.replaced / self.total if self.total else 1.0


class CeilingReached(Exception):
    """The money ceiling is spent: not a provider fault, so it is neither flagged nor counted as a failure."""


@dataclass(frozen=True)
class Request:
    unit_index: int
    system: str
    user: str
    key: str


class BookTranslator:
    def __init__(self, provider: Provider, cache: Cache, pair: Pair, *, genre: str | None = None,
                 glossary: Glossary | None = None, workers: int = 4, max_usd: float | None = None,
                 cancelled: Callable[[], bool] = lambda: False):
        self.provider, self.cache, self.pair = provider, cache, pair
        self.cancelled = cancelled
        self.genre, self.glossary, self.workers, self.max_usd = genre, glossary, workers, max_usd
        self._lock = threading.Lock()
        self._free = False

    def _context(self, units: list[Unit], i: int) -> list[str]:
        prev = units[max(0, i - prompts.CONTEXT_PARAGRAPHS):i]
        return [" ".join(strip_placeholders(u.text).split()) for u in prev]

    def _request(self, units: list[Unit], i: int, text: str | None = None) -> Request:
        system = prompts.system_prompt(self.pair, self.genre)
        user = prompts.user_prompt(text if text is not None else units[i].text, self._context(units, i), self.glossary)
        return Request(i, system, user, request_key(self.provider.identity() + self.pair.src + self.pair.dst, system, user))

    def plan(self, paragraphs: list[str]) -> tuple[list[Unit], list[Request]]:
        units = group(paragraphs)
        return units, [self._request(units, i) for i in range(len(units))]

    def _model_units(self, units: list[Unit]) -> list[int]:
        return [i for i, u in enumerate(units) if not (len(u.parts) == 1 and keep_as_is(u.text))]

    def quote(self, paragraphs: list[str]) -> Quote:
        units, reqs = self.plan(paragraphs)
        needed = [reqs[i] for i in self._model_units(units)]
        todo = [r for r in needed if self.cache.get(r.key) is None]
        pt = sum(count_tokens(r.system) + count_tokens(r.user) for r in todo)
        source_tokens = sum(count_tokens(units[r.unit_index].text) for r in todo)
        thinking = self.provider.output_factor
        ct = int(source_tokens * OUTPUT_TOKEN_FACTOR * thinking)
        price = self.provider.price()
        return Quote(self.provider.identity(), len(todo), len(needed) - len(todo), pt, ct, price.cost(pt, ct),
                     thinking)

    def run(self, paragraphs: list[str], progress: Callable[[int, int], None] | None = None) -> Result:
        units, reqs = self.plan(paragraphs)
        quote = self.quote(paragraphs)
        spent = self.cache.spent()
        price = self.provider.price()
        self._free = price.input == 0 and price.output == 0  # the Claude plan: no money to ceiling
        # A run with nothing to pay (all cached, or a free model) is never refused for money already spent.
        if self.max_usd is not None and quote.usd > 0 and spent + quote.usd > self.max_usd:
            raise OverCeiling(quote, self.max_usd, spent)
        result = Result(total=len(paragraphs), spent_before_usd=spent)
        state = {"failures": 0, "fatal": None, "done": 0, "answered": 0, "last_error": ""}

        # BabelDOC asks for a translation by source text only, so every lone "A" gets one answer.
        # When any "A" is a drop cap the answer must be the blank, or it would be drawn over its paragraph.
        dropcap_letters = {u.parts[0] for u in units if u.dropcap}

        def work(i: int) -> None:
            if len(units[i].parts) == 1 and keep_as_is(units[i].text):
                with self._lock:
                    if units[i].text not in dropcap_letters:
                        result.translations[units[i].text] = units[i].text
                    else:
                        result.flags.append(Flag(units[i].text, "", [Issue(
                            "blanked", "warn", "a lone letter that is a drop cap elsewhere in the book: "
                            "BabelDOC maps text to one answer, so this one is erased too")], False))
                    result.total -= 1  # nothing to translate, so it does not count toward the ratio
                    state["done"] += 1
                return
            if state["fatal"] is not None:
                return
            if self.cancelled():
                with self._lock:
                    result.cancelled = True
                    result.skipped += 1
                return
            if result.stopped_by_ceiling:
                with self._lock:
                    result.skipped += 1
                return
            try:
                self._do_unit(units, i, reqs[i], result, state)
            except CeilingReached:
                with self._lock:
                    result.skipped += 1
            except ProviderRejected as exc:
                state["fatal"] = exc
            except ProviderError as exc:
                with self._lock:
                    state["last_error"] = str(exc)
                    # A refused paragraph says nothing about the next one once the provider has answered;
                    # before that it may be a wrong model name, so it counts like any other failure.
                    if not (isinstance(exc, ProviderRefused) and state["answered"]):
                        state["failures"] += 1
                    if state["failures"] >= MAX_CONSECUTIVE_FAILURES:
                        state["fatal"] = ProviderError(
                            f"too many consecutive provider failures; run stopped, progress is saved. Last: {exc}")
                    for part in units[i].parts:
                        result.flags.append(Flag(part, "", [Issue("provider", "error", f"provider failed: {exc}")], True))
            with self._lock:
                state["done"] += 1
                if progress:
                    progress(state["done"], len(units))

        pool = ThreadPoolExecutor(max_workers=self.workers)
        try:
            list(pool.map(work, range(len(units))))
        finally:
            pool.shutdown(wait=True, cancel_futures=True)  # on Ctrl-C the cache already holds finished work
        if state["fatal"] is not None:
            raise state["fatal"]
        if state["last_error"] and not state["answered"] and not result.cache_hits:
            raise ProviderError(f"the provider answered nothing: {state['last_error']}")
        return result

    def _call(self, system: str, user: str, result: Result) -> tuple[str, int, int]:
        with self._lock:
            if self.max_usd is not None and not self._free and result.book_cost_usd >= self.max_usd:
                result.stopped_by_ceiling = True
                raise CeilingReached()
        completion = self.provider.complete(system, user)
        with self._lock:
            result.requests += 1
            result.cost_usd += completion.cost_usd
            self.cache.add_spend(completion.cost_usd)
            result.prompt_tokens += completion.prompt_tokens
            result.completion_tokens += completion.completion_tokens
        return prompts.clean_answer(completion.text), completion.prompt_tokens, completion.completion_tokens

    def _translate_text(self, text: str, req: Request, result: Result) -> tuple[str, list[Issue]]:
        cached = self.cache.get(req.key)
        if cached is not None:
            with self._lock:
                result.cache_hits += 1
            return cached, check(text, cached, self.pair, self.glossary)
        answer, pt, ct = self._call(req.system, req.user, result)
        issues = check(text, answer, self.pair, self.glossary)
        if has_error(issues):
            note = "; ".join(i.detail for i in issues if i.severity == "error")
            retry_user = req.user + f"\n\nYour previous answer had problems: {note}. Translate again and fix them."
            answer2, pt2, ct2 = self._call(req.system, retry_user, result)
            pt, ct = pt + pt2, ct + ct2
            issues2 = check(text, answer2, self.pair, self.glossary)
            if len(issues2) <= len(issues):
                answer, issues = answer2, issues2
        self.cache.put(req.key, answer, pt, ct)
        return answer, issues

    def _do_unit(self, units: list[Unit], i: int, req: Request, result: Result, state: dict) -> None:
        unit = units[i]
        translated, issues = self._translate_text(unit.text, req, result)
        with self._lock:
            state["failures"] = 0
            state["answered"] += 1
        pieces = split_translation(translated, unit.parts, unit.dropcap)
        if pieces is None:
            # No cut keeps placeholders with their owners: translate the fragments separately instead.
            for part in unit.parts:
                sub, sub_issues = self._translate_text(part, self._request(units, i, part), result)
                self._record(part, sub, sub_issues, result)
            return
        body_kept = False
        for part, piece in zip(unit.parts, pieces):
            if unit.dropcap and part is unit.parts[0]:
                continue
            part_issues = check(part, piece, self.pair, self.glossary) if len(unit.parts) > 1 else issues
            body_kept = self._record(part, piece, part_issues, result)
        if unit.dropcap:
            letter, blank = unit.parts[0], pieces[0]
            with self._lock:  # the big first letter is not a paragraph of its own
                if body_kept:
                    # The body stays in the source language and still starts mid-word: keep its letter,
                    # unless another drop cap of the same letter already asked for the blank.
                    result.translations.setdefault(letter, letter)
                else:
                    result.translations[letter] = blank
                result.total -= 1

    def _record(self, source: str, translated: str, issues: list[Issue], result: Result) -> bool:
        """Store one paragraph's answer; True when the source text was kept instead."""
        errors = [i for i in issues if i.severity == "error"]
        keep_source = any(i.kind in FATAL_KINDS for i in errors)
        with self._lock:
            if keep_source:
                result.translations[source] = source
            else:
                result.translations[source] = translated
                result.replaced += 1
            if issues:
                result.flags.append(Flag(source, translated, issues, keep_source))
        return keep_source
