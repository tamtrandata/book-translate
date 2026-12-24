"""Trial translation of a few pages with 2-4 models, side by side, with each model's cost."""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .cache import Cache
from .control import RunControl
from .languages import Pair
from .paragraphs import piece_key
from .providers.base import Provider, ProviderError
from .translate import BookTranslator

MIN_MODELS, MAX_MODELS = 2, 4


@dataclass
class TrialColumn:
    model: str
    translations: list[str]
    cost_usd: float
    flagged: int
    error: str = ""


def run_trial(paragraphs: list[str], providers: list[Provider], pair: Pair, work: Path, *,
              genre: str | None = None, pieces=None, control: RunControl | None = None,
              charge: Callable[[float], None] = lambda usd: None) -> list[TrialColumn]:
    if not MIN_MODELS <= len(providers) <= MAX_MODELS:
        raise ValueError(f"a trial compares {MIN_MODELS} to {MAX_MODELS} models, got {len(providers)}")
    columns = []
    for p in providers:
        cache = Cache(work / f"trial-{p.name}-{p.model.replace('/', '_')}.sqlite")
        before = cache.spent()
        try:
            if control:
                control.checkpoint()
            r = BookTranslator(p, cache, pair, genre=genre, control=control).run(paragraphs, pieces=pieces)
            if control:
                control.checkpoint()  # a stopped run comes back with its paragraphs missing: that is no column
            columns.append(TrialColumn(p.identity(), [r.translations.get(piece_key(t, pieces[i] if pieces else None), "")
                                                       for i, t in enumerate(paragraphs)],
                                       cache.spent() - before, len(r.flags)))
        except ProviderError as exc:  # one failing model must not hide the others
            # What it answered before failing was billed all the same, and the cache holds that amount.
            columns.append(TrialColumn(p.identity(), [""] * len(paragraphs), cache.spent() - before, 0, str(exc)))
        finally:
            charge(cache.spent() - before)
            cache.close()
    return columns


def write_report(paragraphs: list[str], columns: list[TrialColumn], out_html: Path) -> None:
    head = "".join(f"<th>{html.escape(c.model)}<br><small>${c.cost_usd:.4f}, {c.flagged} flagged"
                   f"{', ERROR: ' + html.escape(c.error) if c.error else ''}</small></th>" for c in columns)
    rows = "".join(
        "<tr><td>" + html.escape(src) + "</td>" + "".join(f"<td>{html.escape(c.translations[i])}</td>" for c in columns) + "</tr>"
        for i, src in enumerate(paragraphs)
    )
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(
        "<meta charset=utf-8><style>td,th{border:1px solid #999;padding:6px;vertical-align:top;max-width:30em}</style>"
        f"<table><tr><th>Source</th>{head}</tr>{rows}</table>"
    )
    out_html.with_suffix(".json").write_text(json.dumps(
        {"paragraphs": paragraphs,
         "columns": [{"model": c.model, "cost_usd": c.cost_usd, "flagged": c.flagged, "error": c.error,
                      "translations": c.translations} for c in columns]}, ensure_ascii=False, indent=2))
