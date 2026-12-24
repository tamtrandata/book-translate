"""Paragraph-by-paragraph translation with context, glossary, cache, retry and a money ceiling."""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Sequence

from . import prompts
from .cache import Cache, request_key
from .checks import Issue, check, has_error
from .control import RunControl
from .figures import Figure, is_label_key, key_text, label_key
from .glossary import Glossary
from .languages import Pair
from .paragraphs import Piece, Unit, group, keep_as_is, piece_key, split_translation
from .placeholders import strip_placeholders
from .providers.base import Provider, ProviderError, ProviderInterrupted, ProviderRefused, ProviderRejected
from .quote import OUTPUT_TOKEN_FACTOR, OverCeiling, Quote, count_tokens
from .runlog import SILENT, RunLog, duration

MAX_CONSECUTIVE_FAILURES = 5
MAX_FLAG_LINES = 20  # flagged paragraphs named one by one in the run log; the rest are counted in one line
MAX_PROVIDER_ERROR_LINES = 5
FATAL_KINDS = ("placeholders", "empty")  # a translation with these cannot be placed on the page


def check_label(text: str, translated: str, pair: Pair, glossary: Glossary | None) -> list[Issue]:
    # A label is a few words, often abbreviated in one language and not the other: its length says nothing.
    return [i for i in check(text, translated, pair, glossary) if i.kind != "length"]


def _issue_words(issue: Issue) -> str:
    """An issue in the owner's language, for the run log."""
    after_colon = issue.detail.partition(": ")[2]
    if issue.kind == "numbers":
        return f"mất số {after_colon}"
    if issue.kind == "formulas":
        named = issue.detail.partition(": check ")[2]
        return f"kiểm tra công thức {named}" if named else f"công thức bị mất hoặc đổi: {after_colon}"
    if issue.kind == "labels":
        return "model không trả lời đủ từng nhãn trong hình"
    if issue.kind == "length":
        ratio = re.search(r"\d+\.\d+", issue.detail)
        return f"độ dài lạ ({ratio.group(0).replace('.', ',')})" if ratio else "độ dài lạ"
    if issue.kind == "terms":
        terms = re.fullmatch(r"(['\"])(.*)\1 should be (['\"])(.*)\3", issue.detail)
        return f"thuật ngữ “{terms.group(2)}” phải dịch là “{terms.group(4)}”" if terms else "sai thuật ngữ"
    return {"placeholders": "công thức hoặc định dạng bị đổi", "untranslated": "còn câu chưa dịch",
            "empty": "bản dịch trống", "blanked": "xóa một chữ cái đứng riêng"}.get(issue.kind, issue.detail)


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
    labels: dict[str, str] = field(default_factory=dict)  # figure label key -> what is printed for it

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
                 control: RunControl | None = None, log: RunLog = SILENT):
        self.provider, self.cache, self.pair = provider, cache, pair
        self.control = control or RunControl()
        if control is not None:
            provider.holding = control.holding
            provider.launch = control.launch
        self.log = log
        self._flag_lines = self._provider_errors = 0
        self.genre, self.glossary, self.workers, self.max_usd = genre, glossary, workers, max_usd
        self._lock = threading.Lock()
        self._free = False

    def _context(self, units: list[Unit], i: int) -> list[str]:
        prev = units[max(0, i - prompts.CONTEXT_PARAGRAPHS):i]
        return [" ".join(strip_placeholders(u.text).split()) for u in prev]

    def _request(self, units: list[Unit], i: int, text: str | None = None,
                 formulas: tuple[str, ...] | None = None) -> Request:
        unit = units[i]
        if formulas is None:
            formulas = tuple(f for part in unit.part_formulas for f in part)
        system = prompts.system_prompt(self.pair, self.genre)
        user = prompts.user_prompt(text if text is not None else unit.text, self._context(units, i), self.glossary,
                                   formulas, marked=text is None and bool(unit.seams))
        return Request(i, system, user, request_key(self.provider.identity() + self.pair.src + self.pair.dst, system, user))

    def _figure_request(self, index: int, figure: Figure) -> Request:
        system = prompts.figure_system_prompt(self.pair, self.genre)
        user = prompts.figure_user_prompt([label.text for label in figure.labels], self.glossary)
        return Request(index, system, user, request_key(self.provider.identity() + self.pair.src + self.pair.dst, system, user))

    def plan(self, paragraphs: list[str], pieces: list[Piece | None] | None = None) -> tuple[list[Unit], list[Request]]:
        units = group(paragraphs, pieces)
        return units, [self._request(units, i) for i in range(len(units))]

    @staticmethod
    def _answered_by_itself(unit: Unit) -> bool:
        return unit.verbatim or (len(unit.parts) == 1 and keep_as_is(unit.text))

    def _model_units(self, units: list[Unit]) -> list[int]:
        return [i for i, u in enumerate(units) if not self._answered_by_itself(u)]

    def quote(self, paragraphs: list[str], pieces: list[Piece | None] | None = None,
              figures: Sequence[Figure] = ()) -> Quote:
        units, reqs = self.plan(paragraphs, pieces)
        needed = [(reqs[i], units[i].text) for i in self._model_units(units)]
        needed += [(self._figure_request(i, f), "\n".join(label.text for label in f.labels))
                   for i, f in enumerate(figures) if f.labels]
        todo = [(r, text) for r, text in needed if self.cache.get(r.key) is None]
        pt = sum(count_tokens(r.system) + count_tokens(r.user) for r, _ in todo)
        source_tokens = sum(count_tokens(text) for _, text in todo)
        # A figure's answer repeats the number of every label; that part does not grow with the translation.
        keys = {r.key for r, _ in todo}
        numbering = sum(count_tokens(f"{n}. \n") for i, f in enumerate(figures) if f.labels
                        and self._figure_request(i, f).key in keys for n in range(1, len(f.labels) + 1))
        thinking = self.provider.output_factor
        ct = int((source_tokens * OUTPUT_TOKEN_FACTOR + numbering) * thinking)
        price = self.provider.price()
        return Quote(self.provider.identity(), len(todo), len(needed) - len(todo), pt, ct, price.cost(pt, ct),
                     thinking)

    def run(self, paragraphs: list[str], progress: Callable[[int, int], None] | None = None,
            pieces: list[Piece | None] | None = None, figures: Sequence[Figure] = ()) -> Result:
        units, reqs = self.plan(paragraphs, pieces)
        # A figure with labels is one more unit of work, after the paragraphs: same workers, pause, ceiling and failures.
        figures = [f for f in figures if f.labels]
        items = len(units) + len(figures)
        quote = self.quote(paragraphs, pieces, figures)
        spent = self.cache.spent()
        price = self.provider.price()
        self._free = price.input == 0 and price.output == 0  # the Claude plan: no money to ceiling
        # A run with nothing to pay (all cached, or a free model) is never refused for money already spent.
        if self.max_usd is not None and quote.usd > 0 and spent + quote.usd > self.max_usd:
            raise OverCeiling(quote, self.max_usd, spent)
        result = Result(total=len(paragraphs), spent_before_usd=spent)
        state = {"failures": 0, "fatal": None, "done": 0, "answered": 0, "last_error": "", "milestone": 0}
        started = self.control.clock()
        self._flag_lines = self._provider_errors = 0
        with_figures = f" và chữ trong {len(figures)} hình" if figures else ""
        self.log.line(f"Cần dịch {len(units)} đoạn{with_figures} · {quote.cached} đoạn có sẵn trong bộ nhớ đệm"
                      f" · đã tốn trước ${spent:.4f}")

        # BabelDOC asks for a translation by source text only, so every lone "A" gets one answer.
        # When any "A" is a drop cap the answer must be the blank, or it would be drawn over its paragraph.
        # A unit with keys is answered by occurrence, so its blank reaches no other paragraph.
        dropcap_letters = {u.parts[0] for u in units if u.dropcap and not u.keys}

        def work(i: int) -> None:
            if i < len(units) and self._answered_by_itself(units[i]):
                with self._lock:
                    source = units[i].parts[0]
                    key = units[i].keys[0] if units[i].keys else source
                    if source not in dropcap_letters:
                        result.translations[key] = source
                    else:
                        self._flag(result, Flag(source, "", [Issue(
                            "blanked", "warn", "a lone letter that is a drop cap elsewhere in the book: "
                            "BabelDOC maps text to one answer, so this one is erased too")], False))
                    result.total -= 1  # nothing to translate, so it does not count toward the ratio
                    state["done"] += 1
                return
            while True:
                if not self.control.take_unit():
                    with self._lock:
                        result.cancelled = True
                        result.skipped += 1
                    return
                try:
                    if not attempt(i):
                        return
                    break
                except ProviderInterrupted:
                    continue  # back in the queue: take_unit waits out a pause, or says the run is over
                finally:
                    self.control.finish_unit()

        def attempt(i: int) -> bool:
            """One try at unit `i`; False when the run has already ended for another reason."""
            if state["fatal"] is not None:
                return False
            if result.stopped_by_ceiling:
                with self._lock:
                    result.skipped += 1
                return False
            try:
                if i < len(units):
                    self._do_unit(units, i, reqs[i], result, state)
                else:
                    self._do_figure(figures[i - len(units)], result, state)
            except ProviderInterrupted:
                raise
            except CeilingReached:
                with self._lock:
                    result.skipped += 1
            except ProviderRejected as exc:
                state["fatal"] = exc
            except ProviderError as exc:
                with self._lock:
                    state["last_error"] = str(exc)
                    self._provider_errors += 1
                    if self._provider_errors <= MAX_PROVIDER_ERROR_LINES:
                        self.log.line(f"⚠ Lỗi nhà cung cấp: {exc}", "error")
                    # A refused paragraph says nothing about the next one once the provider has answered;
                    # before that it may be a wrong model name, so it counts like any other failure.
                    if not (isinstance(exc, ProviderRefused) and state["answered"]):
                        state["failures"] += 1
                    if state["failures"] >= MAX_CONSECUTIVE_FAILURES:
                        state["fatal"] = ProviderError(
                            f"too many consecutive provider failures; run stopped, progress is saved. Last: {exc}")
                    if i < len(units):
                        parts = units[i].parts
                    else:
                        figure = figures[i - len(units)]
                        parts = self._label_keys(figure)
                        # Kept as their source text, so the review screen still lists them for a hand edit.
                        result.labels.update(zip(parts, (label.text for label in figure.labels)))
                    for part in parts:
                        result.flags.append(Flag(part, "", [Issue("provider", "error", f"provider failed: {exc}")], True))
            # Counted while the worker still holds the unit, so a pause that settles now saves this count.
            with self._lock:
                state["done"] += 1
                if progress:
                    progress(state["done"], items)
                self._milestone(state, items, result, self.control.clock() - started)
            return True

        pool = ThreadPoolExecutor(max_workers=self.workers)
        try:
            try:
                with self.control.waiting():
                    list(pool.map(work, range(items)))
            finally:
                pool.shutdown(wait=True, cancel_futures=True)  # on Ctrl-C the cache already holds finished work
            self._flag_inexact_formulas(paragraphs, pieces, result)
        finally:
            # After the formula flags, which count toward the lines left unnamed.
            if self._flag_lines > MAX_FLAG_LINES:
                self.log.line(f"… và {self._flag_lines - MAX_FLAG_LINES} đoạn khác bị đánh dấu, xem mục Duyệt", "warn")
            if self._provider_errors > MAX_PROVIDER_ERROR_LINES:
                self.log.line(f"… và {self._provider_errors - MAX_PROVIDER_ERROR_LINES} lỗi nhà cung cấp khác", "error")
        if state["fatal"] is not None:
            raise state["fatal"]
        if state["last_error"] and not state["answered"] and not result.cache_hits:
            raise ProviderError(f"the provider answered nothing: {state['last_error']}")
        if not (result.cancelled or result.stopped_by_ceiling):
            self.log.line(f"Dịch xong · thay {result.replaced}/{result.total} đoạn · {result.requests} yêu cầu"
                          f" · ${result.cost_usd:.4f} · {len(result.flags)} đoạn bị đánh dấu"
                          f" · {duration(self.control.clock() - started)}", "ok")
        return result

    def _flag_inexact_formulas(self, paragraphs: list[str], pieces: list[Piece | None] | None, result: Result) -> None:
        for i, piece in enumerate(pieces or []):
            # A bracket that had to move past a placeholder: the model copied the formula as shown, which is
            # not exactly as printed, so no formulas check can see it.
            source = paragraphs[i]
            key = piece_key(source, piece)
            if piece is not None and piece.inexact and result.translations.get(key, source) != source:
                warning = Issue("formulas", "warn", "a bracket was placed beside a placeholder: check "
                                + ", ".join(piece.formulas))
                # One flag per source: the review screen keeps only the last one it reads.
                flag = next((f for f in result.flags if f.source == source), None)
                if flag is None:
                    self._flag(result, Flag(source, result.translations[key], [warning], False))
                elif warning not in flag.issues:
                    flag.issues.append(warning)

    def _milestone(self, state: dict, units: int, result: Result, elapsed: float) -> None:
        """One log line each time another tenth of the units is behind. Called with the lock held."""
        tenth = state["done"] * 10 // units
        if tenth <= state["milestone"] or tenth >= 10 or result.stopped_by_ceiling or state["fatal"] is not None:
            return
        state["milestone"] = tenth
        left = elapsed * (units - state["done"]) / state["done"]
        eta = f"còn ~{round(left / 60)} phút" if left >= 60 else "còn dưới 1 phút"
        self.log.line(f"Dịch {tenth * 10}% · {state['done']}/{units} đoạn · ${result.cost_usd:.4f}"
                      f" · {len(result.flags)} đoạn bị đánh dấu · {eta}")

    def _flag(self, result: Result, flag: Flag) -> None:
        """Record a paragraph the checks marked. Called with the lock held, or after the workers have finished."""
        result.flags.append(flag)
        self._flag_lines += 1
        if self._flag_lines <= MAX_FLAG_LINES:
            shown = key_text(flag.source) if is_label_key(flag.source) else flag.source
            excerpt = " ".join(strip_placeholders(shown).split())
            excerpt = excerpt[:60].rstrip() + "…" if len(excerpt) > 60 else excerpt
            self.log.line(f"⚠ Đánh dấu: {'; '.join(_issue_words(i) for i in flag.issues)} — “{excerpt}”", "warn")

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

    def _translate_text(self, text: str, req: Request, result: Result,
                        formulas: tuple[str, ...] = ()) -> tuple[str, list[Issue]]:
        cached = self.cache.get(req.key)
        if cached is not None:
            with self._lock:
                result.cache_hits += 1
            return cached, check(text, cached, self.pair, self.glossary, formulas)
        answer, pt, ct = self._call(req.system, req.user, result)
        issues = check(text, answer, self.pair, self.glossary, formulas)
        if has_error(issues):
            note = "; ".join(i.detail for i in issues if i.severity == "error")
            retry_user = req.user + f"\n\nYour previous answer had problems: {note}. Translate again and fix them."
            answer2, pt2, ct2 = self._call(req.system, retry_user, result)
            pt, ct = pt + pt2, ct + ct2
            issues2 = check(text, answer2, self.pair, self.glossary, formulas)
            if len(issues2) <= len(issues):
                answer, issues = answer2, issues2
        self.cache.put(req.key, answer, pt, ct)
        return answer, issues

    def _do_unit(self, units: list[Unit], i: int, req: Request, result: Result, state: dict) -> None:
        unit = units[i]
        shown, formulas = unit.shown_parts, unit.part_formulas
        translated, issues = self._translate_text(unit.text, req, result, tuple(f for fs in formulas for f in fs))
        with self._lock:
            state["failures"] = 0
            state["answered"] += 1
        pieces = split_translation(translated, shown, unit.dropcap, unit.seams)
        if pieces is None:
            # No cut keeps placeholders with their owners: translate the fragments separately instead.
            # All answers before the first is recorded: a unit interrupted halfway is run again from its start.
            answers = [self._translate_text(seen, self._request(units, i, seen, fs), result, fs)
                       for seen, fs in zip(shown, formulas)]
            for part, key, (sub, sub_issues) in zip(unit.parts, unit.keys or unit.parts, answers):
                self._record(part, sub, sub_issues, result, key)
            return
        body_kept = False
        for k, (part, piece) in enumerate(zip(unit.parts, pieces)):
            if unit.dropcap and k == 0:
                continue
            # A blanked first part hands its words to the body: only the whole unit says what the body must hold.
            part_issues = (check(shown[k], piece, self.pair, self.glossary, formulas[k])
                           if len(unit.parts) > 1 and not unit.dropcap else issues)
            body_kept = self._record(part, piece, part_issues, result, unit.keys[k] if unit.keys else part)
        if unit.dropcap:
            letter, blank = unit.parts[0], pieces[0]
            key = unit.keys[0] if unit.keys else letter
            with self._lock:  # the big first letter is not a paragraph of its own
                if body_kept:
                    # The body stays in the source language and still starts mid-word: keep its letter,
                    # unless another drop cap of the same letter already asked for the blank.
                    result.translations.setdefault(key, letter)
                else:
                    result.translations[key] = blank
                result.total -= 1

    @staticmethod
    def _label_keys(figure: Figure) -> list[str]:
        return [label_key(figure.page, label) for label in figure.labels]

    def _label_answer(self, texts: list[str], raw: str) -> tuple[list[str], list[list[Issue]]] | None:
        answers = prompts.parse_labels(raw, len(texts))
        if answers is None:
            return None
        return answers, [check_label(t, a, self.pair, self.glossary) for t, a in zip(texts, answers)]

    def _do_figure(self, figure: Figure, result: Result, state: dict) -> None:
        req = self._figure_request(0, figure)
        texts = [label.text for label in figure.labels]
        cached = self.cache.get(req.key)
        best = self._label_answer(texts, cached) if cached is not None else None
        if best is not None:
            with self._lock:
                result.cache_hits += 1
        else:
            raw, pt, ct = self._call(req.system, req.user, result)
            best = self._label_answer(texts, raw)
            errors = ["the answer was not the same numbered list, one line per label"] if best is None else \
                     [i.detail for issues in best[1] for i in issues if i.severity == "error"]
            if errors:
                retry = req.user + f"\n\nYour previous answer had problems: {'; '.join(errors)}. Translate again and fix them."
                raw2, pt2, ct2 = self._call(req.system, retry, result)
                pt, ct = pt + pt2, ct + ct2
                second = self._label_answer(texts, raw2)
                if second is not None and (best is None or sum(map(len, second[1])) <= sum(map(len, best[1]))):
                    best, raw = second, raw2
            if best is not None:  # an answer that cannot be read is not kept: the next run asks again
                self.cache.put(req.key, raw, pt, ct)
        with self._lock:
            state["failures"] = 0
            state["answered"] += 1
            for n, key in enumerate(self._label_keys(figure)):
                if best is None:
                    result.labels[key] = texts[n]
                    self._flag(result, Flag(key, "", [Issue("labels", "error", "the model did not answer with one line per label")], True))
                    continue
                answer, issues = best[0][n], best[1][n]
                keep_source = any(i.kind in FATAL_KINDS for i in issues)
                result.labels[key] = texts[n] if keep_source else answer
                if issues:
                    self._flag(result, Flag(key, answer, issues, keep_source))

    def _record(self, source: str, translated: str, issues: list[Issue], result: Result, key: str | None = None) -> bool:
        """Store one paragraph's answer; True when the source text was kept instead."""
        errors = [i for i in issues if i.severity == "error"]
        keep_source = any(i.kind in FATAL_KINDS for i in errors)
        key = key if key is not None else source
        with self._lock:
            if keep_source:
                result.translations[key] = source
            else:
                result.translations[key] = translated
                result.replaced += 1
            if issues:
                self._flag(result, Flag(source, translated, issues, keep_source))
        return keep_source
