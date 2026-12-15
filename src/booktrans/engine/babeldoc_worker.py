"""Runs BabelDOC in its own process. Invoked as: python -m booktrans.engine.babeldoc_worker <job.json>

A separate process keeps BabelDOC's large memory use and any native crash away from the
translation pipeline. The job file says whether to only collect paragraph texts or to
render a PDF from a text->translation map.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from pathlib import Path


def run(job: dict) -> dict:
    import babeldoc.format.pdf.high_level as high_level
    from babeldoc.docvision.doclayout import DocLayoutModel
    from babeldoc.format.pdf.translation_config import TranslationConfig, WatermarkOutputMode
    from babeldoc.translator.translator import BaseTranslator

    collected: list[str] = []
    mapping: dict[str, str] = job.get("translations", {})
    missing: list[str] = []
    collect = job["mode"] == "collect"

    class MapTranslator(BaseTranslator):
        name = "booktrans"

        def __init__(self, lang_in, lang_out):
            super().__init__(lang_in, lang_out, ignore_cache=True)
            self.model = "booktrans"

        def do_translate(self, text, rate_limit_params=None):
            if collect:
                collected.append(text)
                return text
            if text in mapping:
                return mapping[text]
            missing.append(text)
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
    started = time.time()
    result = {}

    async def go():
        async for event in high_level.async_translate(config):
            if event["type"] == "error":
                raise RuntimeError(str(event["error"]))
            if event["type"] == "finish":
                r = event["translate_result"]
                result["mono"] = str(r.mono_pdf_path) if r.mono_pdf_path else None

    asyncio.run(go())
    return {"collected": collected, "missing": missing, "mono": result.get("mono"),
            "seconds": time.time() - started}


def main() -> None:
    logging.getLogger().setLevel(logging.WARNING)
    job = json.loads(Path(sys.argv[1]).read_text())
    out = run(job)
    Path(job["result"]).write_text(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    import multiprocessing as mp

    mp.set_start_method("spawn")
    main()
