"""The local web server: JSON API plus one static page, bound to this computer only.

Three guards keep other websites open in the same browser away from it: the Host header must name this
server (a rebinding attack arrives with another host), a request that carries an Origin must come from this
page, and every change needs the token printed into the page when it was served. API keys go in, never out.
"""

from __future__ import annotations

import atexit
import hmac
import json
import os
import re
import secrets as token_source
import signal
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .. import book as bk
from .. import review, sample, vision
from ..cache import Cache
from ..control import Closing, Stopped
from ..engine.babeldoc_engine import PID_FILE, BabelDocEngine
from ..glossary import KINDS, Entry, Glossary
from ..languages import (
    GENRES, QUICK_PAIRS, SUPPORTED_PAIRS, Pair, catalog_json, check_pair, pair_label, parse_pair,
    resolve_pair, resolve_pair_text,
)
from ..providers import make_provider
from ..providers.base import ProviderError, ProviderInterrupted
from ..providers.claude_cli import MODELS as CLAUDE_MODELS, ClaudePlanProvider
from ..providers.deepseek import MODELS as DEEPSEEK_MODELS
from ..providers.openrouter import fetch_models
from ..quote import OverCeiling
from ..secrets import PROVIDERS_WITH_KEYS, delete_key, get_key, redact, set_key
from ..turns import Turns
from . import connection, runstate
from .jobs import Busy, Job, Jobs, read_log_file
from .library import BookRefused, Library, Settings, MAX_PDF_BYTES, book_id_for
from .slots import SlottedEngine, physical_memory, slots_for

STATIC = Path(__file__).parent / "static"
PAGES_PATTERN = re.compile(r"\d+(-\d+)?(,\d+(-\d+)?)*")
MAX_JSON_BYTES = 8 * 1024 * 1024
MODEL_LIST_SECONDS = 600
CLAUDE_REQUESTS_AT_ONCE = 4  # one plan's allowance serves every book
PAUSABLE = ("prepare", "trial", "rebuild", "sample", "translate")  # the kinds that wait for a slot
MODE_NAMES = {"full": "toàn bộ cuốn", "print": "sách in song ngữ", "side-by-side": "hai trang ngang song ngữ"}


class Refused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class App:
    def __init__(self, library: Library | None = None, engine_factory=BabelDocEngine):
        self.library = library or Library()
        self.engine_factory = engine_factory
        self.jobs = Jobs()
        self.slots = Turns(slots_for(physical_memory()))
        self.claude_turns = Turns(CLAUDE_REQUESTS_AT_ONCE)
        self.token = token_source.token_urlsafe(24)
        self.hosts: set[str] = set()
        self._models: tuple[float, list] | None = None
        self.kill_orphaned_workers()

    def kill_orphaned_workers(self) -> None:
        """End a BabelDOC process a server that died left behind; a running one builds on to the end, since it ignores a closed pipe."""
        for entry in self.library.list():
            pid_file = entry.book.work / PID_FILE
            try:
                pid = int(pid_file.read_text())
            except (FileNotFoundError, ValueError):
                continue
            found = subprocess.run(["ps", "-ww", "-o", "ppid=,command=", "-p", str(pid)],
                                   capture_output=True, text=True).stdout.split(maxsplit=1)
            # The pid may belong to anything by now. Only this book's worker is ours, and only once its
            # server is gone (parent 1): another server on the same library may be running it.
            ours = len(found) == 2 and "booktrans.engine.babeldoc_worker" in found[1] and str(entry.book.work) in found[1]
            if ours and found[0] != "1":
                continue
            if ours:
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            pid_file.unlink(missing_ok=True)

    def close(self) -> None:
        """The server is going away: end every job's BabelDOC process and release its waiting threads."""
        self.jobs.close()

    def refuse_if_paused(self, entry) -> None:
        if (self.job_json(entry) or {}).get("state") in ("pausing", "paused"):
            raise Busy(f"Sách «{entry.meta['name']}» đang tạm dừng: bấm Tiếp tục hoặc Dừng hẳn trước.")

    def job_json(self, entry) -> dict | None:
        job = self.jobs.latest(entry.id)
        if job is None or job.finished:
            saved = runstate.load(entry.book.work)
            if saved is not None:
                return {"id": None, "kind": "translate", "book": entry.id, "state": "paused", "stage": saved["stage"],
                        "done": saved["done"], "total": saved["total"], "message": "", "result": saved["result"],
                        "waiting": 0, "paused": {"at": saved["at"], "spent": saved["spent"]}, "queued": None,
                        "step": saved["step"], "seconds": 0}
        return job.to_json() if job else None

    # -- helpers -------------------------------------------------------------------------------

    def entry(self, book_id: str):
        try:
            return self.library.get(book_id)
        except KeyError:
            raise Refused(404, "Không có cuốn sách này.") from None

    def engine(self, entry, job: Job | None = None):
        """With `job`, the engine waits for a BabelDOC slot and its process ends with the job."""
        engine = self.engine_factory(entry.book.pair)
        return SlottedEngine(engine, self.slots, entry.meta["name"], job) if job else engine

    @staticmethod
    def pair_of(entry) -> Pair:
        """The book's pair even when an old meta.json holds a code outside the catalog; check_pair judges it."""
        try:
            return parse_pair(entry.meta["pair"])
        except ValueError:
            raw = str(entry.meta.get("pair", ""))
            src, _, dst = raw.partition("-")
            return Pair(src, dst)

    def refuse_pair(self, entry) -> None:
        checked = check_pair(self.pair_of(entry))
        if checked.blocked:
            raise Refused(409, "Cặp ngôn ngữ của cuốn này chưa dùng được. " + " ".join(checked.reasons))

    def pair_status(self, src_text: str, dst_text: str) -> dict:
        try:
            pair = resolve_pair(src_text, dst_text)
        except ValueError as exc:
            message = str(exc)
            return {"pair": None, "src": src_text.strip(), "dst": dst_text.strip(),
                    "label": f"{src_text.strip() or '?'} → {dst_text.strip() or '?'}",
                    "status": "blocked", "reasons": [message], "notes": [], "error": message,
                    "ocr_unavailable": None}
        checked = check_pair(pair)
        return {"pair": str(pair), "src": pair.src, "dst": pair.dst, "label": pair_label(pair),
                "status": checked.status, "reasons": list(checked.reasons), "notes": list(checked.reasons),
                "error": " ".join(checked.reasons) if checked.blocked else None,
                "ocr_unavailable": vision.unavailable_for_pair(pair.src, pair.dst)}

    def provider(self, spec: str):
        name = spec.partition(":")[0]
        try:
            provider = make_provider(spec)
        except ValueError as exc:
            raise Refused(400, str(exc)) from None
        if isinstance(provider, ClaudePlanProvider):
            provider.turns = self.claude_turns
        if name in PROVIDERS_WITH_KEYS and not get_key(name):
            raise Refused(400, f"Chưa có khóa API {name}. Nhập khóa ở mục Khóa API rồi thử kết nối.")
        return provider

    def book_json(self, entry) -> dict:
        pair = self.pair_of(entry)
        checked = check_pair(pair)
        book = bk.Book(entry.pdf, entry.dir / "work", pair)
        work = book.work
        cache = work / "cache.sqlite"
        spent = 0.0
        if cache.exists():
            ledger = Cache(cache)
            try:
                spent = ledger.spent()
            finally:
                ledger.close()
        mono = book.mono_path(entry.out)
        glossary = None
        if book.glossary_file.exists():
            g = Glossary.load(book.glossary_file)
            glossary = {"approved": g.approved, "entries": len(g.entries)}
        report = work / "layout-report.json"
        sample_current = self.sample_status(entry)
        return {
            "id": entry.id, "name": entry.meta["name"], "pair": entry.meta["pair"], "pages": entry.meta["pages"],
            "pair_label": pair_label(pair), "pair_status": checked.status, "pair_notes": list(checked.reasons),
            "ocr_unavailable": vision.unavailable_for_pair(pair.src, pair.dst),
            "settings": entry.meta["settings"], "prepared": bk.is_prepared(book),
            "translated": (work / "translations.json").exists() and mono.exists(), "spent_usd": spent,
            "glossary": glossary, "job": self.job_json(entry),
            "files": sorted(p.name for p in entry.out.glob("*.pdf")) if entry.out.exists() else [],
            "rev": mono.stat().st_mtime_ns if mono.exists() else 0,
            "layout": json.loads(report.read_text()) if report.exists() else None,
            "sample": sample_current,
            "sample_locked": self.sample_lock(entry, sample_current) is not None,
        }

    def openrouter_models(self, query: str) -> list[dict]:
        now = time.time()
        if self._models is None or now - self._models[0] > MODEL_LIST_SECONDS:
            import os

            from ..providers.openrouter import BASE_URL

            try:
                self._models = (now, fetch_models(base_url=os.environ.get("BOOKTRANS_OPENROUTER_URL") or BASE_URL))
            except ProviderError as exc:
                raise Refused(502, str(exc)) from None
        found = [m for m in self._models[1] if query.lower() in m.id.lower() or query.lower() in m.name.lower()]
        return [{"id": m.id, "name": m.name, "input": m.price.input, "output": m.price.output,
                 "context": m.context_length, "thinks": m.thinks} for m in found[:100]]

    # -- reads ---------------------------------------------------------------------------------

    def books_json(self) -> list[dict]:
        books = []
        for book_id in self.library.ids():
            with self.jobs.writes.guard(book_id):
                try:
                    entry = self.library.get(book_id)
                    books.append((entry.dir.stat().st_mtime, self.book_json(entry)))
                except (KeyError, FileNotFoundError):
                    continue
        return [book for _, book in sorted(books, key=lambda item: item[0], reverse=True)]

    def state(self) -> dict:
        books = self.books_json()
        return {
            "pairs": list(SUPPORTED_PAIRS), "languages": catalog_json(),
            "quick_pairs": [{"pair": p, "label": pair_label(parse_pair(p))} for p in QUICK_PAIRS],
            "genres": sorted(GENRES),
            "models": {"deepseek": [f"deepseek:{m}" for m in DEEPSEEK_MODELS],
                       "claude": [f"claude:{m}" for m in CLAUDE_MODELS]},
            "keys": {p: bool(get_key(p)) for p in PROVIDERS_WITH_KEYS},
            "ocr_unavailable": vision.unavailable_reason(),
            "books": books,
            "busy": [b["job"] for b in books if b["job"] and b["job"]["state"] in ("running", "pausing", "paused")],
        }

    def refuse_without_ocr(self, entry, settings: dict) -> None:
        if not settings.get("ocr"):
            return
        pair = self.pair_of(entry)
        reason = vision.unavailable_for_pair(pair.src, pair.dst)
        if reason:
            raise Refused(409, f"Cuốn này đang bật dịch chữ trong hình, nhưng chưa làm được cho cặp ngôn ngữ này. {reason} "
                               "Bỏ tích ô đó ở mục «1. Kiểu dịch» để dịch không có chữ trong hình.")

    @staticmethod
    def refuse_another_ocr_choice(settings: dict, body: dict) -> None:
        """A page sends the OCR choice it shows; a quote or a run for the other choice would not be the one asked for."""
        if "ocr" in body and bool(body["ocr"]) != bool(settings.get("ocr")):
            raise Refused(412, "Tùy chọn dịch chữ trong hình vừa đổi nên chưa làm gì. Xem lại ô OCR rồi bấm lại.")

    def quote(self, book_id: str, body: dict | None = None) -> dict:
        """One reading of the settings prices the book. Pictures not read yet are read holding the book the way a
        job does: that keeps a translation from reading them at the same time, and the book's lock, which the book
        list waits for, is not held for as long as OCR takes."""
        writes = self.jobs.writes
        lookup, figures, unread = None, None, False
        with writes.guard(book_id):
            entry = self.entry(book_id)
            self.refuse_pair(entry)
            book, s = entry.book, dict(entry.meta["settings"])
            self.refuse_another_ocr_choice(s, body or {})
            if not bk.is_prepared(book):
                raise Refused(409, "Sách chưa đọc xong; chờ bước đọc sách hoàn tất.")
            provider = self.provider(s["model"])
            if s.get("ocr"):
                self.refuse_without_ocr(entry, s)
                lookup = bk.look_up_figures(book)
                figures = lookup.found
                unread = figures is None
                if unread:
                    self.refuse_if_paused(entry)
                    writes.reserve(book_id)
        if unread:
            try:
                figures = bk.read_figures(book, lookup=lookup)
            finally:
                writes.release(book_id)
        with writes.guard(book_id):
            self.entry(book_id)
            try:
                q = bk.quote(book, provider, s["genre"], figures)
            except bk.GlossaryNotApproved:
                raise Refused(409, "Bảng tên và thuật ngữ đang chờ duyệt: mở mục Bảng tên, kiểm tra rồi bấm Duyệt.") from None
            ledger = book.cache
            try:
                spent = ledger.spent()
            finally:
                ledger.close()
        ceiling = s["max_usd"]
        return {"line": q.line(), "model": q.model, "requests": q.requests, "cached": q.cached, "usd": q.usd,
                "thinking": q.thinking, "prompt_tokens": q.prompt_tokens, "completion_tokens": q.completion_tokens,
                "spent_usd": spent, "ceiling_usd": ceiling,
                "over_ceiling": bool(ceiling is not None and q.usd > 0 and spent + q.usd > ceiling)}

    # -- jobs ----------------------------------------------------------------------------------

    def start_prepare(self, entry) -> Job:
        def work(job: Job) -> None:
            job.stage = "Đọc sách"
            book, engine = entry.book, self.engine(entry, job)
            bk.ensure_prepared(book, engine, None, job, job.control.clock)
            job.control.checkpoint()
            job.step("Đọc sách · tìm vị trí từng đoạn trên trang")
            review.locations(book, engine)
            job.step(None)

        return self.jobs.start("prepare", entry.id, work, refuse=lambda: self.refuse_if_paused(entry))

    def start_translate(self, entry, resumed: dict | None = None) -> Job:
        """A new translation run, or with `resumed` the paused one a previous server saved."""
        self.refuse_pair(entry)
        s = resumed["settings"] if resumed else entry.meta["settings"]
        provider = self.provider(s["model"])
        formats = ["print"] if s["mode"] == "bilingual" and s["layout"] == "print" else \
                  ["side-by-side"] if s["mode"] == "bilingual" else []
        if not bk.is_prepared(entry.book):
            raise Refused(409, "Sách chưa đọc xong; chờ bước đọc sách hoàn tất.")
        self.refuse_without_ocr(entry, s)
        if resumed is None:
            current = self.sample_lock(entry)
            if current is not None:
                raise Refused(409, current["reason"] or
                              "Chưa có bản thử được chấp nhận. Hãy dịch mẫu rồi bấm Chấp nhận bản thử trước.")

        def work(job: Job) -> None:
            book, engine, control = entry.book, self.engine(entry, job), job.control
            snapshot = {"settings": s, "glossary": resumed["glossary"] if resumed else None}

            def on_paused() -> None:
                ledger = book.cache
                try:
                    spent = ledger.spent()
                finally:
                    ledger.close()
                at = time.strftime("%H:%M")
                runstate.save(book.work, {**snapshot, "stage": job.stage, "step": job.to_json()["step"],
                                          "done": job.done, "total": job.total, "result": job.result,
                                          "at": at, "spent": spent})
                job.paused = {"at": at, "spent": spent}
                job.line(f"Tạm dừng · {job.done}/{job.total} đoạn · ${spent:.4f}", "warn")

            def on_resumed() -> None:
                runstate.clear(book.work)
                job.line("Tiếp tục", "head")

            if resumed:
                job.stage, job.done, job.total, job.result = \
                    resumed["stage"], resumed["done"], resumed["total"], resumed["result"]
                runstate.clear(book.work)
                job.line("Tiếp tục sau khi mở lại máy chủ", "head")
            else:
                job.stage = "Dịch"
                ceiling = "không đặt trần" if s["max_usd"] is None else f"trần ${s['max_usd']:.2f} cho cả cuốn"
                job.line(f"Bắt đầu dịch · {s['model'].partition(':')[2]} · {MODE_NAMES[formats[0] if formats else 'full']}"
                         f" · {ceiling}", "head")
                try:
                    snapshot["glossary"] = runstate.glossary_to_json(bk.approved_glossary(book))
                except bk.GlossaryNotApproved:
                    raise RuntimeError("Bảng tên và thuật ngữ đang chờ duyệt: mở mục Bảng tên, kiểm tra rồi bấm Duyệt.") from None
            job.control.on_paused, job.control.on_resumed = on_paused, on_resumed
            try:
                # A run paused while building has its translations on disk: going back through the translator
                # would send the paragraphs the provider had failed, and resuming a build costs nothing.
                if job.stage == "Dịch":
                    figures = bk.read_figures(book, log=job, control=control) if s.get("ocr") else None
                    result = bk.translate(book, provider, genre=s["genre"], workers=4, max_usd=s["max_usd"],
                                          progress=job.progress, control=control, log=job, figures=figures,
                                          glossary=lambda: runstate.glossary_from_json(snapshot["glossary"]))
                    job.result = {"replaced": result.replaced, "total": result.total, "requests": result.requests,
                                  "cache_hits": result.cache_hits, "cost_usd": result.cost_usd,
                                  "book_cost_usd": result.book_cost_usd, "flagged": len(result.flags)}
                    if result.cancelled:
                        raise Closing() if control.closing else Stopped()
                    if result.stopped_by_ceiling:
                        job.state = "stopped"
                        job.message = (f"Dừng vì chạm trần ${s['max_usd']:.2f} cho cả cuốn: đã tốn ${result.book_cost_usd:.4f}, "
                                       f"còn {result.skipped} đoạn chưa dịch và chưa dựng PDF. Nâng trần cao hơn tổng đã tốn "
                                       f"(không phải mức tốn thêm) rồi dịch tiếp; phần đã dịch lấy từ bộ nhớ đệm.")
                        return
                    job.stage = "Dựng PDF"
                outputs = bk.render_outputs(book, engine, entry.out, formats, log=job, control=control,
                                            reading=lambda: self.jobs.writes.guard(entry.id))
                job.result["files"] = sorted(p.name for p in outputs.values())
            finally:
                if not control.closing:
                    runstate.clear(book.work)

        return self.jobs.start("translate", entry.id, work, log_file=entry.book.work / "run-log.txt",
                               resume=resumed is not None,
                               refuse=(lambda: None) if resumed else lambda: self.refuse_if_paused(entry))

    def sample_status(self, entry) -> dict:
        return sample.status(entry.book, entry.meta["settings"], sample.out_dir(entry.dir))

    def already_translated(self, entry) -> bool:
        book = entry.book
        return book.mono_path(entry.out).exists() and (book.work / "translations.json").exists()

    def sample_lock(self, entry, current: dict | None = None) -> dict | None:
        """The sample status when the gate refuses a new full run, else None.

        A book translated before the sample flow (full outputs, no sample record at all) keeps its exemption;
        a book with any sample record, even corrupt, must hold a current accepted sample.
        """
        current = current if current is not None else self.sample_status(entry)
        if current["accepted"]:
            return None
        if self.already_translated(entry) and not sample.has_record(entry.book):
            return None
        return current

    def start_sample(self, entry, body: dict) -> Job:
        """Translate the first N pages into the book's cache and build a sample PDF, leaving the full outputs alone."""
        self.refuse_pair(entry)
        s = dict(entry.meta["settings"])
        provider = self.provider(s["model"])
        book = entry.book
        if not bk.is_prepared(book):
            raise Refused(409, "Sách chưa đọc xong; chờ bước đọc sách hoàn tất.")
        self.refuse_without_ocr(entry, s)
        try:
            pages = sample.resolve_pages(body.get("pages"), entry.meta["pages"])
        except ValueError as exc:
            raise Refused(400, str(exc)) from None
        try:
            glossary = bk.approved_glossary(book)
        except bk.GlossaryNotApproved:
            raise Refused(409, "Bảng tên và thuật ngữ đang chờ duyệt: mở mục Bảng tên, kiểm tra rồi bấm Duyệt.") from None
        out = sample.out_dir(entry.dir)

        def work(job: Job) -> None:
            job.stage = "Dịch mẫu"
            engine = self.engine(entry, job)
            ceiling = "không đặt trần" if s["max_usd"] is None else f"trần ${s['max_usd']:.2f} cho cả cuốn"
            whole = " · cả cuốn (sách ngắn hơn 5 trang)" if pages == entry.meta["pages"] else ""
            job.line(f"Dịch mẫu {pages} trang đầu{whole} · {s['model'].partition(':')[2]} · {ceiling}", "head")
            result = sample.run(book, engine, s, pages, provider, glossary, out, log=job,
                                control=job.control, progress=job.progress)
            st = sample.status(book, s, out)
            job.result = {"pages": pages, "requests": result.requests, "cache_hits": result.cache_hits,
                          "cost_usd": result.cost_usd, "book_cost_usd": result.book_cost_usd,
                          "flagged": st["flagged"], "whole_book": pages == entry.meta["pages"]}
            if result.stopped_by_ceiling:
                job.state = "stopped"
                job.message = (f"Dừng vì chạm trần ${s['max_usd']:.2f} cho cả cuốn: đã tốn ${result.book_cost_usd:.4f}, "
                               f"còn {result.skipped} đoạn chưa dịch và chưa có bản thử. Nâng trần hoặc chọn model rẻ hơn "
                               f"rồi dịch mẫu lại; phần đã dịch lấy từ bộ nhớ đệm.")

        return self.jobs.start("sample", entry.id, work, refuse=lambda: self.refuse_if_paused(entry))

    def accept_sample(self, entry) -> dict:
        try:
            return sample.accept(entry.book, entry.meta["settings"], sample.out_dir(entry.dir))
        except sample.CannotAccept as exc:
            raise Refused(409, str(exc)) from None

    def start_sample_rebuild(self, entry, page: int) -> Job:
        current = self.sample_status(entry)
        if not current["done"] or not current["pdf"] or current["pages"] is None:
            raise Refused(409, "Chưa có bản thử hoàn tất nên chưa dựng lại trang mẫu được.")
        if not 1 <= page <= current["pages"]:
            raise Refused(400, "Trang không có trong bản thử.")
        out = sample.out_dir(entry.dir)

        def work(job: Job) -> None:
            job.stage = f"Dựng lại trang mẫu {page}"
            outputs = review.rebuild_page(entry.book, self.engine(entry, job), out, page, job.control,
                                          lambda: self.jobs.writes.guard(entry.id),
                                          store=sample.store(entry.book, out))
            job.result = {"page": page, "files": sorted(p.name for p in outputs.values())}

        return self.jobs.start("rebuild", entry.id, work, refuse=lambda: self.refuse_if_paused(entry))

    def resume_saved(self, entry) -> Job:
        saved = runstate.load(entry.book.work)
        if saved is None:
            raise Refused(409, "Cuốn này không có lần dịch nào đang tạm dừng.")
        return self.start_translate(entry, resumed=saved)

    def stop_saved(self, entry) -> Job:
        """Stop a run that was paused by a previous server: there is nothing running to tell."""
        saved = runstate.load(entry.book.work)
        if saved is None:
            raise Refused(409, "Cuốn này không có lần dịch nào đang tạm dừng.")

        def work(job: Job) -> None:
            job.stage, job.done, job.total = saved["stage"], saved["done"], saved["total"]
            runstate.clear(entry.book.work)
            raise Stopped()

        return self.jobs.start("translate", entry.id, work, log_file=entry.book.work / "run-log.txt", resume=True)

    def run_log(self, entry) -> dict:
        """The log section 4 shows: of this server's latest reading or translation, else what the last
        translation run saved in the book's folder."""
        job = self.jobs.latest(entry.id, ("translate", "prepare"))
        if job:
            return job.log_json()
        return {"job": None, "started": 0, "seq": 0, "live": None,
                "lines": read_log_file(entry.book.work / "run-log.txt")}

    def start_glossary_extract(self, entry, replace: bool) -> Job:
        self.refuse_pair(entry)
        book = entry.book
        if not bk.is_prepared(book):
            raise Refused(409, "Sách chưa đọc xong; chờ bước đọc sách hoàn tất.")
        if book.glossary_file.exists() and Glossary.load(book.glossary_file).entries and not replace:
            raise Refused(409, "Đã có bảng tên; trích lại sẽ ghi đè phần bạn đã sửa.")
        provider = self.provider(entry.meta["settings"]["model"])

        def work(job: Job) -> None:
            job.stage = "Trích bảng tên"
            provider.holding, provider.launch = job.control.holding, job.control.launch
            try:
                g, cost = bk.build_glossary(book, provider)
            except ProviderInterrupted:
                job.control.checkpoint()  # a stop or a closing server ends the job as that, not as a failure
                raise
            job.result = {"entries": len(g.entries), "cost_usd": cost}

        return self.jobs.start("glossary", entry.id, work, refuse=lambda: self.refuse_if_paused(entry))

    def start_trial(self, entry, models: list[str], pages: str) -> Job:
        self.refuse_pair(entry)
        if not 2 <= len(models) <= 4:
            raise Refused(400, "Dịch thử so sánh từ 2 đến 4 model.")
        if not PAGES_PATTERN.fullmatch(pages):
            raise Refused(400, "Số trang phải có dạng 5-7 hoặc 1,3,5.")
        providers = {spec: self.provider(spec) for spec in models}
        s = entry.meta["settings"]

        def work(job: Job) -> None:
            job.stage = "Dịch thử"
            cols = bk.trial(entry.book, self.engine(entry, job), models, pages, s["genre"], providers.__getitem__,
                            job.control)
            job.result = {"models": [{"model": c.model, "cost_usd": c.cost_usd, "flagged": c.flagged, "error": c.error}
                                     for c in cols]}

        return self.jobs.start("trial", entry.id, work, refuse=lambda: self.refuse_if_paused(entry))

    def start_rebuild(self, entry, page: int) -> Job:
        mono = entry.book.mono_path(entry.out)
        if not mono.exists():
            raise Refused(409, "Chưa dịch và dựng xong cả cuốn nên chưa dựng lại từng trang được.")
        if not 1 <= page <= entry.meta["pages"]:
            raise Refused(400, "Trang không có trong sách.")

        def work(job: Job) -> None:
            job.stage = f"Dựng lại trang {page}"
            outputs = review.rebuild_page(entry.book, self.engine(entry, job), entry.out, page, job.control,
                                          lambda: self.jobs.writes.guard(entry.id))
            job.result = {"page": page, "files": sorted(p.name for p in outputs.values())}

        return self.jobs.start("rebuild", entry.id, work, refuse=lambda: self.refuse_if_paused(entry))

    # -- writes --------------------------------------------------------------------------------

    def save_settings(self, entry, data: dict) -> dict:
        try:
            clean = Settings.clean({**entry.meta["settings"], **data})
            if data.get("genre") == "":
                clean["genre"] = None
            if clean["genre"] is not None and clean["genre"] not in GENRES:
                raise ValueError(f"thể loại phải là một trong: {', '.join(sorted(GENRES))}")
            make_provider(clean["model"])
            if data.get("ocr") is True:
                pair = self.pair_of(entry)
                reason = vision.unavailable_for_pair(pair.src, pair.dst)
                if reason:
                    raise ValueError(reason)
        except (ValueError, TypeError) as exc:
            raise Refused(400, str(exc)) from None
        entry.meta["settings"] = clean
        entry.save()
        return clean

    def save_glossary(self, entry, data: dict) -> dict:
        entries = []
        for item in data.get("entries", []):
            source, target = str(item.get("source", "")).strip(), str(item.get("target", "")).strip()
            kind = item.get("kind", "name")
            if not source or not target:
                raise Refused(400, "Mỗi dòng cần cả cột gốc và cột dịch.")
            if kind not in KINDS:
                raise Refused(400, f"Loại phải là một trong: {', '.join(KINDS)}.")
            entries.append(Entry(source, target, kind, str(item.get("note", "")).strip()))
        g = Glossary(bool(data.get("approved")), entries)
        entry.book.work.mkdir(parents=True, exist_ok=True)
        g.save(entry.book.glossary_file)
        return {"approved": g.approved, "entries": len(entries)}

    def export(self, entry, layout: str) -> dict:
        from ..export import export_print, export_side_by_side

        # A running job replaces the translation and the bilingual files that exist when it looks for them: a file
        # made now from the old translation would be missed and stay old.
        if self.jobs.writing(entry.id):
            raise Refused(409, "Sách đang có việc chạy; đợi việc đó kết thúc rồi xuất.")
        book = entry.book
        mono = book.mono_path(entry.out)
        if not mono.exists():
            raise Refused(409, "Chưa có bản dịch để xuất.")
        if layout == "print":
            path = book.export_path(entry.out, "print")
            export_print(book.pdf, mono, path)
        elif layout == "side-by-side":
            path = book.export_path(entry.out, "side-by-side")
            export_side_by_side(book.pdf, mono, path)
        else:
            raise Refused(400, "Kiểu xuất phải là print hoặc side-by-side.")
        return {"file": path.name}


class Handler(BaseHTTPRequestHandler):
    server: "LocalServer"
    protocol_version = "HTTP/1.0"  # one request per connection: a refused upload leaves no unread body behind

    def log_message(self, *args) -> None:  # the terminal belongs to the owner; request lines would bury its messages
        pass

    # -- plumbing ------------------------------------------------------------------------------

    def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _json_response(status: int, payload):
        return (status, json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8", None)

    def _json(self, status: int, payload) -> None:
        self._send(*self._json_response(status, payload))

    def _guard(self, mutating: bool) -> None:
        app = self.server.app
        if self.headers.get("Host", "") not in app.hosts:
            raise Refused(403, "Host không hợp lệ.")
        origin = self.headers.get("Origin")
        if origin is not None and origin not in {f"http://{h}" for h in app.hosts}:
            raise Refused(403, "Yêu cầu đến từ trang web khác.")
        if mutating and not hmac.compare_digest(self.headers.get("X-Booktrans-Token", ""), app.token):
            raise Refused(403, "Thiếu mã phiên; tải lại trang.")

    def _body(self, limit: int = MAX_JSON_BYTES) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            raise Refused(413, "Dữ liệu gửi lên quá lớn.")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            raise Refused(400, "Dữ liệu gửi lên không phải JSON.") from None
        if not isinstance(data, dict):
            raise Refused(400, "Dữ liệu gửi lên phải là một đối tượng JSON.")
        return data

    def _handle(self, method: str) -> None:
        url = urlsplit(self.path)
        path, query = url.path, parse_qs(url.query)
        try:
            self._guard(method != "GET")
            self._route(method, path, query)
        except Refused as exc:
            self._json(exc.status, {"error": exc.message})
        except Busy as exc:
            self._json(409, {"error": str(exc)})
        except (BookRefused, review.EditRefused, ValueError, ProviderError) as exc:
            self._json(400, {"error": redact(str(exc))})
        except KeyError:
            self._json(404, {"error": "Không tìm thấy."})
        except Exception as exc:  # the page shows the reason instead of a dropped connection
            self._json(500, {"error": redact(f"Lỗi bên trong: {exc}")})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")

    # -- routes --------------------------------------------------------------------------------

    def _route(self, method: str, path: str, query: dict) -> None:
        app = self.server.app
        if method == "GET" and path == "/":
            page = (STATIC / "index.html").read_text().replace("__TOKEN__", app.token)
            return self._send(200, page.encode(), "text/html; charset=utf-8")
        if method == "GET" and path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        if not path.startswith("/api/"):
            raise Refused(404, "Không tìm thấy.")
        parts = [unquote(p) for p in path[5:].split("/")]
        route = (method, parts[0], len(parts))

        if route == ("GET", "state", 1):
            return self._json(200, app.state())
        if route == ("GET", "pair", 1):
            return self._json(200, app.pair_status(query.get("src", [""])[0], query.get("dst", [""])[0]))
        if route == ("GET", "openrouter-models", 1):
            return self._json(200, app.openrouter_models(query.get("q", [""])[0]))
        if parts[0] == "keys" and len(parts) >= 2:
            provider = parts[1]
            if provider not in PROVIDERS_WITH_KEYS:
                raise Refused(404, "Nhà cung cấp này không dùng khóa API.")
            if method == "PUT" and len(parts) == 2:
                set_key(provider, str(self._body().get("key", "")))
                return self._json(200, {"ok": True})
            if method == "DELETE" and len(parts) == 2:
                delete_key(provider)
                return self._json(200, {"ok": True})
        if method == "POST" and parts[0] == "connection" and len(parts) == 2 and parts[1] in connection.TESTS:
            return self._json(200, connection.TESTS[parts[1]]())
        if method == "GET" and parts[0] == "jobs" and len(parts) == 2:
            return self._json(200, app.jobs.get(parts[1]).to_json(log=True))
        if method == "POST" and parts[0] == "jobs" and len(parts) == 3 and parts[2] in ("pause", "resume", "cancel"):
            job = app.jobs.get(parts[1])
            if parts[2] == "cancel":
                if not job.control.stop():
                    raise Refused(409, "Việc này đã ghi xong kết quả nên không dừng được nữa.")
            elif job.kind not in PAUSABLE or job.finished:
                raise Refused(409, "Việc này không tạm dừng hay tiếp tục được.")
            elif parts[2] == "pause":
                if not job.control.pause():
                    raise Refused(409, "Việc này đã ghi xong kết quả nên không tạm dừng được nữa.")
            else:
                job.control.resume()
            return self._json(200, {"ok": True})
        if parts[0] == "books":
            return self._books(method, parts[1:], query)
        raise Refused(404, "Không tìm thấy.")

    def _upload(self, query: dict) -> None:
        app = self.server.app
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= MAX_PDF_BYTES:
            raise Refused(413, "Tệp PDF trống hoặc lớn hơn 400 MB.")
        name = query.get("name", ["book.pdf"])[0]
        try:
            if "src" in query or "dst" in query:
                pair = resolve_pair(query.get("src", [""])[0], query.get("dst", [""])[0])
            else:
                pair = resolve_pair_text(query.get("pair", ["en-vi"])[0])
        except ValueError as exc:
            raise BookRefused(str(exc)) from None
        checked = check_pair(pair)
        if checked.blocked:
            raise BookRefused(" ".join(checked.reasons))
        pair_text = str(pair)
        app.library.root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=app.library.root, suffix=".upload", delete=False) as tmp:
            left = length
            while left:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                tmp.write(chunk)
                left -= len(chunk)
        path = Path(tmp.name)
        try:
            book_id = book_id_for(path, pair_text)
            with app.jobs.writes.guard(book_id):
                entry = app.library.add(name, path, pair_text, book_id=book_id)
                job = app.start_prepare(entry)
                result = {**app.book_json(entry), "job": job.to_json()}
            self._json(200, result)
        finally:
            path.unlink(missing_ok=True)

    def _books(self, method: str, parts: list[str], query: dict) -> None:
        app = self.server.app
        if not parts:
            if method == "GET":
                return self._json(200, app.books_json())
            if method == "POST":
                return self._upload(query)
        if "~" not in parts[0]:
            raise Refused(404, "Không có cuốn sách này.")
        body = self._body() if method in ("POST", "PUT") else {}
        if method == "POST" and parts[1:] == ["quote"]:
            return self._json(200, app.quote(parts[0], body))
        with app.jobs.writes.guard(parts[0]):
            response = self._book(method, parts, query, body)
        return self._send(*response)

    def _book(self, method: str, parts: list[str], query: dict, body: dict):
        app = self.server.app
        entry = app.entry(parts[0])
        rest = parts[1:]
        key = (method, rest[0] if rest else "", len(rest))
        if key == ("GET", "", 0):
            return self._json_response(200, app.book_json(entry))
        if key == ("DELETE", "", 0):
            if app.jobs.writing(entry.id):
                raise Refused(409, "Sách đang có việc chạy; dừng việc đó trước.")
            if (entry.book.work / runstate.FILE).exists():
                raise Refused(409, "Sách đang tạm dừng; bấm Dừng hẳn và đợi kết thúc trước.")
            try:
                app.library.remove(entry.id)
            except OSError as exc:
                raise Refused(500, f"Không chuyển được sách vào Thùng rác: {exc}") from exc
            app.jobs.forget(entry.id)
            return self._json_response(200, {"ok": True})
        if key == ("PUT", "settings", 1):
            return self._json_response(200, app.save_settings(entry, body))
        if key == ("POST", "prepare", 1):
            return self._json_response(200, app.start_prepare(entry).to_json())
        if key == ("POST", "translate", 1):
            app.refuse_another_ocr_choice(entry.meta["settings"], body)
            return self._json_response(200, app.start_translate(entry).to_json())
        if key == ("POST", "resume", 1):
            return self._json_response(200, app.resume_saved(entry).to_json())
        if key == ("POST", "stop", 1):
            return self._json_response(200, app.stop_saved(entry).to_json())
        if key == ("GET", "log", 1):
            return self._json_response(200, app.run_log(entry))
        if key == ("GET", "glossary", 1):
            g = Glossary.load(entry.book.glossary_file) if entry.book.glossary_file.exists() else None
            return self._json_response(200, None if g is None else {"approved": g.approved, "kinds": list(KINDS),
                                                           "entries": [vars(e) for e in g.entries]})
        if key == ("PUT", "glossary", 1):
            return self._json_response(200, app.save_glossary(entry, body))
        if key == ("POST", "glossary-extract", 1):
            return self._json_response(200, app.start_glossary_extract(entry, bool(body.get("replace"))).to_json())
        if key == ("POST", "trial", 1):
            return self._json_response(200, app.start_trial(entry, list(body.get("models", [])), str(body.get("pages", ""))).to_json())
        if key == ("GET", "trial", 1):
            path = entry.book.work / "trial.json"
            return self._json_response(200, json.loads(path.read_text()) if path.exists() else None)
        if key == ("GET", "review", 2):
            return self._review(entry, rest[1])
        if key == ("GET", "flagged-pages", 1):
            return self._json_response(200, review.flagged_pages(entry.book, app.engine(entry))
                              if bk.is_prepared(entry.book) else [])
        if key == ("PUT", "paragraph", 1):
            labels = None
            sample_labels = sample.work_dir(entry.book) / "figure-translations.json"
            if sample_labels.exists():
                labels = json.loads(sample_labels.read_text()).get("labels") or {}
            number = body.get("id")
            issues = review.save_edit(entry.book, str(body.get("source", "")), str(body.get("translation", "")),
                                      labels=labels, paragraph=number if type(number) is int else None)
            return self._json_response(200, {"issues": issues})
        if key == ("POST", "sample", 1):
            app.refuse_another_ocr_choice(entry.meta["settings"], body)
            return self._json_response(200, app.start_sample(entry, body).to_json())
        if key == ("GET", "sample", 1):
            return self._json_response(200, app.sample_status(entry))
        if key == ("POST", "sample", 2) and rest[1] == "accept":
            return self._json_response(200, app.accept_sample(entry))
        if key == ("POST", "sample", 2) and rest[1] == "rebuild":
            return self._json_response(200, app.start_sample_rebuild(entry, int(body.get("page", 0))).to_json())
        if key == ("GET", "sample", 2) and rest[1] == "pdf":
            return self._sample_download(entry)
        if key == ("GET", "sample", 2) and rest[1] == "flagged-pages":
            out = sample.out_dir(entry.dir)
            current = app.sample_status(entry)
            if not current["pdf"] or not bk.is_prepared(entry.book):
                return self._json_response(200, [])
            return self._json_response(200, review.flagged_pages(entry.book, app.engine(entry),
                                                                 store=sample.store(entry.book, out)))
        if key == ("GET", "sample", 3) and rest[1] == "review":
            return self._sample_review(entry, rest[2])
        if method == "GET" and rest[:1] == ["sample"] and len(rest) == 4 and rest[1] == "page" and rest[3] == "trans.png":
            return self._sample_page_image(entry, int(rest[2]))
        if key == ("POST", "rebuild", 1):
            return self._json_response(200, app.start_rebuild(entry, int(body.get("page", 0))).to_json())
        if key == ("POST", "export", 1):
            return self._json_response(200, app.export(entry, str(body.get("layout", ""))))
        if method == "GET" and rest[:1] == ["page"] and len(rest) == 3:
            return self._page_image(entry, int(rest[1]), rest[2])
        if method == "GET" and rest[:1] == ["files"] and len(rest) == 2:
            return self._download(entry, rest[1])
        raise Refused(404, "Không tìm thấy.")

    def _review(self, entry, page: str):
        app = self.server.app
        if not bk.is_prepared(entry.book):
            raise Refused(409, "Sách chưa đọc xong.")
        return self._json_response(200, review.page_view(entry.book, app.engine(entry), entry.out, int(page)))

    def _sample_review(self, entry, page: str):
        app = self.server.app
        if not bk.is_prepared(entry.book):
            raise Refused(409, "Sách chưa đọc xong.")
        current = app.sample_status(entry)
        if not current["done"] or not current["pdf"]:
            raise Refused(409, "Chưa có bản thử hoàn tất. Hãy dịch mẫu trước.")
        out = sample.out_dir(entry.dir)
        return self._json_response(200, review.page_view(entry.book, app.engine(entry), out, int(page),
                                                         store=sample.store(entry.book, out)))

    def _sample_download(self, entry):
        pdf = sample.pdf_path(entry.book, sample.out_dir(entry.dir))
        if not pdf.exists():
            raise Refused(404, "Chưa có bản thử.")
        return (200, pdf.read_bytes(), "application/pdf",
                {"Content-Disposition": f'attachment; filename="{pdf.name}"'})

    def _sample_page_image(self, entry, page: int):
        pdf = sample.pdf_path(entry.book, sample.out_dir(entry.dir))
        if not pdf.exists():
            raise Refused(404, "Chưa có bản thử.")
        limit = self.server.app.sample_status(entry)["pages"] or 0
        if not 1 <= page <= limit:
            raise Refused(400, "Trang không có trong bản thử.")
        return (200, review.page_png(pdf, page), "image/png", None)

    def _page_image(self, entry, page: int, which: str):
        if which == "orig.png":
            pdf = entry.pdf
        elif which == "trans.png":
            pdf = entry.book.mono_path(entry.out)
            if not pdf.exists():
                raise Refused(404, "Chưa có bản dịch.")
        else:
            raise Refused(404, "Không tìm thấy.")
        return (200, review.page_png(pdf, page), "image/png", None)

    def _download(self, entry, name: str):
        listed = {p.name: p for p in entry.out.glob("*.pdf")} if entry.out.exists() else {}
        if name not in listed:
            raise Refused(404, "Không có tệp này.")
        return (200, listed[name].read_bytes(), "application/pdf",
                {"Content-Disposition": f'attachment; filename="{name}"'})


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, app: App, port: int = 0):
        super().__init__(("127.0.0.1", port), Handler)
        self.app = app
        host, bound = self.server_address[:2]
        app.hosts = {f"127.0.0.1:{bound}", f"localhost:{bound}"}

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


def serve(port: int = 8765, open_browser: bool = True) -> int:
    server = LocalServer(App(), port)
    atexit.register(server.app.close)
    # SIGTERM and SIGHUP (the Terminal window closed) take the same way out as Ctrl-C, through the `finally` below.
    # A server started under nohup ignores SIGHUP on purpose and keeps doing so.
    for sig in (signal.SIGTERM, signal.SIGHUP):
        if sig != signal.SIGHUP or signal.getsignal(sig) != signal.SIG_IGN:
            signal.signal(sig, signal.default_int_handler)
    print(f"booktrans đang chạy tại {server.url} (chỉ máy này truy cập được). Nhấn Ctrl-C để tắt.")
    if open_browser:
        import webbrowser

        threading.Timer(0.5, webbrowser.open, args=(server.url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        # Before the interpreter waits for translation threads, which wait for ever while a run is paused.
        server.app.close()
        server.server_close()
    return 0
