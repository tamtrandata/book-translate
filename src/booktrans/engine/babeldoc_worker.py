"""Runs BabelDOC in its own process. Invoked as: python -m booktrans.engine.babeldoc_worker <job.json>

A separate process keeps BabelDOC's large memory use and any native crash away from the
translation pipeline. The job file says whether to only collect paragraph texts or to
render a PDF from a text->translation map.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Callable

PROGRESS_INTERVAL = 1.0  # seconds between two progress_update lines of one stage


def progress_writer(out, clock: Callable[[], float] = time.monotonic) -> Callable[[dict], None]:
    """Returns a function that writes BabelDOC's progress events to `out` as one JSON object per line."""
    last: dict[str, float] = {}

    def emit(event: dict) -> None:
        kind = event.get("type")
        if kind not in ("progress_start", "progress_update", "progress_end"):
            return
        stage = event.get("stage")
        now = clock()
        if kind == "progress_update" and stage in last and now - last[stage] < PROGRESS_INTERVAL:
            return
        last[stage] = now
        row = {k: event.get(k) for k in ("type", "stage", "stage_current", "stage_total")}
        try:
            out.write(json.dumps(row) + "\n")
            out.flush()
        except OSError:
            pass  # nobody is reading any more; the build itself does not depend on it

    return emit


def take_stdout():
    """A private stream to the parent's pipe, with fd 1 pointed at stderr.

    Whatever a library prints, and whatever a process BabelDOC spawns inherits, then lands in the stderr
    file: it cannot mix with the progress lines or hold the pipe open after this process ends.
    """
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")  # os.dup gives a non-inheritable descriptor
    os.dup2(2, 1)
    return out


def run(job: dict, emit: Callable[[dict], None]) -> dict:
    import babeldoc.format.pdf.high_level as high_level
    from babeldoc.docvision.doclayout import DocLayoutModel
    from babeldoc.format.pdf.translation_config import TranslationConfig, WatermarkOutputMode
    from babeldoc.translator.translator import BaseTranslator

    from booktrans.engine import assets, fonts
    from booktrans.engine.occurrences import verify_render
    from booktrans.paragraphs import occurrence_key

    assets.install()
    fonts.install(job["lang_out"])
    collected: list[str] = []
    occurrences: list[dict] = []
    mapping: dict[str, str] = job.get("translations", {})
    collect = job["mode"] == "collect"
    expected = job.get("expected_occurrences")
    selected_pages = set(job.get("selected_pages", []))
    edits = job.get("occurrence_edits", {})

    class MapTranslator(BaseTranslator):
        name = "booktrans"

        def __init__(self, lang_in, lang_out):
            super().__init__(lang_in, lang_out, ignore_cache=True)
            self.model = "booktrans"

        def do_translate(self, text, rate_limit_params=None):
            if collect or expected is not None:
                if rate_limit_params and "booktrans_page_index" in rate_limit_params:
                    occurrences.append({"text": text, "occurrence": rate_limit_params})
                elif expected is not None:
                    occurrences.append({"text": text, "occurrence": rate_limit_params})
                if collect:
                    collected.append(text)
                    return text
            if expected is not None:
                meta = rate_limit_params or {}
                page = meta.get("booktrans_page_index")
                index = meta.get("booktrans_paragraph_index")
                if page is None or index is None or page + 1 not in selected_pages:
                    return text
                return edits.get(text, mapping.get(occurrence_key(page + 1, index, text), text))
            if text in mapping:
                return mapping[text]
            return text

        # Same placeholder shapes BabelDOC's own OpenAI translator uses, which the prompts and checks expect.
        def get_formular_placeholder(self, placeholder_id):
            return "{v" + str(placeholder_id) + "}", f"{{\\s*v\\s*{placeholder_id}\\s*}}"

        def get_rich_text_left_placeholder(self, placeholder_id):
            return f"<style id='{placeholder_id}'>", f"<\\s*style\\s*id\\s*=\\s*'\\s*{placeholder_id}\\s*'\\s*>"

        def get_rich_text_right_placeholder(self, placeholder_id):
            return "</style>", r"<\s*\/\s*style\s*>"

        def do_llm_translate(self, text, rate_limit_params=None):
            raise NotImplementedError  # makes BabelDOC use plain per-paragraph translate()

    high_level.init()
    translator = MapTranslator(job["lang_in"], job["lang_out"])
    layout = DocLayoutModel.load_onnx()
    out_dir = Path(job["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    config = TranslationConfig(
        input_file=job["pdf"],
        font=None,
        pages=job.get("pages"),
        output_dir=str(out_dir),
        translator=translator,
        debug=False,
        min_text_length=1,  # drop caps are one letter and must reach the pipeline
        lang_in=job["lang_in"],
        lang_out=job["lang_out"],
        no_dual=True,
        no_mono=False,
        qps=50,  # BabelDOC sizes its thread pool from qps; a huge value exhausts the machine's threads
        doc_layout_model=layout,
        watermark_output_mode=WatermarkOutputMode.NoWatermark,
        working_dir=job["work"],
        auto_extract_glossary=False,
        save_auto_extracted_glossary=False,
        pool_max_workers=1 if collect else 4,  # keeps run-to-run order stable; the true reading order comes from engine/ordering.py
        only_include_translated_page=bool(job.get("pages")),  # partial runs yield only those pages
    )
    getattr(layout, "init_font_mapper", lambda _c: None)(config)
    result = {}

    async def go():
        async for event in high_level.async_translate(config):
            emit(event)
            if event["type"] == "error":
                raise RuntimeError(str(event["error"]))
            if event["type"] == "finish":
                r = event["translate_result"]
                result["mono"] = str(r.mono_pdf_path) if r.mono_pdf_path else None

    asyncio.run(go())
    if expected is not None:
        verify_render(expected, occurrences, list(selected_pages), mapping, edits)
    return {"collected": collected, "occurrences": occurrences, "mono": result.get("mono")}


def main() -> None:
    logging.getLogger().setLevel(logging.WARNING)
    job = json.loads(Path(sys.argv[1]).read_text())
    out = run(job, progress_writer(take_stdout()))
    Path(job["result"]).write_text(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    import multiprocessing as mp

    mp.set_start_method("spawn")
    main()
