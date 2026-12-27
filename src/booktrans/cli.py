"""booktrans command line."""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import sys
import time
from pathlib import Path

from . import book as bk
from . import scan, vision
from .engine.babeldoc_engine import BabelDocEngine
from .languages import DEFAULT_PAIR, GENRES, check_pair, resolve_pair_text
from .providers import make_provider
from .providers.base import ProviderError
from .providers.deepseek import seconds_until_offpeak
from .providers.openrouter import fetch_models
from .quote import OverCeiling
from .secrets import delete_key, set_key


def _book(args) -> bk.Book:
    pair = resolve_pair_text(args.pair)
    checked = check_pair(pair)
    if checked.blocked:
        raise ValueError(" ".join(checked.reasons))
    pdf = Path(args.pdf).resolve()
    work = Path(args.work).resolve() if args.work else Path.cwd() / "work" / pdf.stem
    return bk.Book(pdf, work, pair)


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("pdf")
    p.add_argument("--work", help="folder for this book's cache and notes (default ./work/<name>)")
    p.add_argument("--pair", default="-".join(DEFAULT_PAIR), help="source-target by code or name, e.g. en-vi, fr-vi, Pháp-Việt")


def _model(p: argparse.ArgumentParser) -> None:
    p.add_argument("--model", default="deepseek:deepseek-flash",
                   help="deepseek:deepseek-flash | deepseek:deepseek-v4-pro | openrouter:<id> | claude:sonnet | claude:opus")
    p.add_argument("--genre", choices=sorted(GENRES))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="booktrans")
    sub = ap.add_subparsers(dest="cmd", required=True)

    k = sub.add_parser("keys", help="store an API key outside the project")
    ks = k.add_subparsers(dest="action", required=True)
    for action in ("set", "delete"):
        a = ks.add_parser(action)
        a.add_argument("provider", choices=["deepseek", "openrouter"])

    m = sub.add_parser("models", help="list OpenRouter models with prices")
    m.add_argument("provider", choices=["openrouter"])
    m.add_argument("--filter", default="")

    sv = sub.add_parser("serve", help="open the web app on this computer")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--no-browser", action="store_true")

    prep = sub.add_parser("prepare", help="read the PDF's paragraphs")
    _common(prep)
    prep.add_argument("--pages")

    g = sub.add_parser("glossary", help="extract or approve the names/terms table")
    gs = g.add_subparsers(dest="action", required=True)
    ge = gs.add_parser("extract")
    _common(ge)
    _model(ge)
    ge.add_argument("--pages")
    ga = gs.add_parser("approve")
    _common(ga)

    q = sub.add_parser("quote", help="price estimate before translating")
    _common(q)
    _model(q)
    q.add_argument("--pages", help="only these pages, e.g. 5-7")
    q.add_argument("--ocr", action="store_true", help="also price the words inside pictures (macOS)")

    t = sub.add_parser("translate", help="translate and export")
    _common(t)
    _model(t)
    t.add_argument("--max-usd", type=float, help="ceiling for the whole book: everything billed to this work folder, earlier runs, glossary and trials included")
    t.add_argument("--workers", type=int, default=4)
    t.add_argument("--formats", default="full,print", help="comma list of full, print, side-by-side")
    t.add_argument("--out", default="out")
    t.add_argument("--offpeak", action="store_true", help="DeepSeek only: wait for the half-price window")
    t.add_argument("--pages", help="only these pages, e.g. 5-7")
    t.add_argument("--ocr", action="store_true", help="also read and translate the words inside pictures, with Apple Vision (macOS)")

    tr = sub.add_parser("trial", help="compare 2-4 models on a few pages")
    _common(tr)
    tr.add_argument("--models", required=True, help="comma list of provider:model")
    tr.add_argument("--pages", default="5-7")
    tr.add_argument("--genre", choices=sorted(GENRES))
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return _dispatch(args)
    except OverCeiling as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except (ProviderError, bk.GlossaryNotApproved, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _dispatch(args) -> int:
    if args.cmd == "keys":
        if args.action == "set":
            path = set_key(args.provider, getpass.getpass(f"{args.provider} API key (hidden): "))
            print(f"Saved to {path} (owner-only).")
        else:
            delete_key(args.provider)
            print("Deleted.")
        return 0
    if args.cmd == "serve":
        from .web.server import serve

        return serve(args.port, not args.no_browser)
    if args.cmd == "models":
        for m in fetch_models():
            if args.filter.lower() in m.id.lower():
                print(f"{m.id}\t${m.price.input:.2f}/${m.price.output:.2f} per M tokens\tctx {m.context_length}")
        return 0

    book = _book(args)
    ocr = getattr(args, "ocr", False)
    if ocr:
        reason = vision.unavailable_for_pair(book.pair.src, book.pair.dst)
        if reason:
            raise ValueError(reason)
    engine = BabelDocEngine(book.pair)
    if book.pdf.is_file() and scan.is_scan(book.pdf):
        print("Sách scan: trang là ảnh chụp.")
    if args.cmd == "prepare":
        n = len(bk.prepare(book, engine, args.pages))
        print(f"{n} paragraphs -> {book.paragraphs_file}")
    elif args.cmd == "glossary":
        if args.action == "extract":
            bk.ensure_prepared(book, engine, args.pages)
            g, cost = bk.build_glossary(book, make_provider(args.model))
            print(f"{len(g.entries)} entries written to {book.glossary_file} (cost ${cost:.4f}, counted toward the book's ceiling). "
                  "Review it, then run: booktrans glossary approve")
        else:
            from .glossary import Glossary
            g = Glossary.load(book.glossary_file)
            g.approved = True
            g.save(book.glossary_file)
            print("Glossary approved.")
    elif args.cmd == "quote":
        bk.ensure_prepared(book, engine, args.pages)
        figures = bk.read_figures(book, args.pages) if ocr else None
        print(bk.quote(book, make_provider(args.model), args.genre, figures).line())
    elif args.cmd == "translate":
        provider = make_provider(args.model)
        if args.offpeak:
            if provider.name != "deepseek":
                raise ValueError("--offpeak only applies to DeepSeek")
            wait = seconds_until_offpeak(dt.datetime.now(dt.timezone.utc))
            if wait:
                print(f"Waiting {wait / 3600:.1f} h for the DeepSeek half-price window...")
                time.sleep(wait)
        bk.ensure_prepared(book, engine, args.pages)
        figures = bk.read_figures(book, args.pages) if ocr else None
        if figures is not None:
            print(f"ocr: {len(figures)} figures, {sum(len(f.labels) for f in figures)} labels")
        quote = bk.quote(book, provider, args.genre, figures)
        print(quote.line())
        result = bk.translate(book, provider, genre=args.genre, workers=args.workers, max_usd=args.max_usd,
                              progress=lambda d, n: print(f"\r{d}/{n}", end="", file=sys.stderr), figures=figures)
        print(f"\nreplaced {result.replaced}/{result.total} ({result.replaced_ratio:.1%}), "
              f"{result.requests} requests, {result.cache_hits} cache hits, ${result.cost_usd:.4f}, "
              f"{len(result.flags)} flagged"
              + ("" if result.stopped_by_ceiling else f" -> {book.work / 'flags.json'}"))
        if result.stopped_by_ceiling:
            print(f"Stopped: the ${args.max_usd:.2f} ceiling for this book was reached with "
                  f"${result.book_cost_usd:.4f} billed in total (${result.cost_usd:.4f} in this run); "
                  f"{result.skipped} paragraph(s) are not translated. Nothing was rendered. "
                  f"Run again with --max-usd above ${result.book_cost_usd:.2f}, the total for the whole book, "
                  f"not the extra: finished paragraphs come from the cache.", file=sys.stderr)
            return 3
        if result.requests:
            print(f"quoted ~${quote.usd:.4f}, billed ${result.cost_usd:.4f} "
                  f"({result.prompt_tokens} prompt + {result.completion_tokens} output tokens)")
        out = bk.render_outputs(book, engine, Path(args.out), args.formats.split(","), args.pages)
        import json as _json
        lr = _json.loads((book.work / "layout-report.json").read_text())
        print(f"layout: {len(lr['overlaps'])} overlaps, {len(lr['cut_off'])} cut off, "
              f"{len(lr['shrunk_over_15_percent'])} shrunk >15%, {len(lr['source_left'])} source lines left, "
              f"{len(lr['broken_words'])} cut words, {len(lr['glued_words'])} glued words, {len(lr['wide_gaps'])} wide gaps "
              + (f", {len(lr['figure_text'])} figure labels left in the source language" if "figure_text" in lr else "")
              + f" -> {book.work / 'layout-report.json'}")
        for k, v in out.items():
            print(f"{k}: {v}")
    elif args.cmd == "trial":
        cols = bk.trial(book, engine, args.models.split(","), args.pages, args.genre)
        out = book.work / "trial.html"
        for c in cols:
            print(f"{c.model}: ${c.cost_usd:.4f}, {c.flagged} flagged{' ERROR ' + c.error if c.error else ''}")
        print(f"comparison: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
