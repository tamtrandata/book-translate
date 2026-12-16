"""Run the whole CLI on a book against the local stand-in server and report the measures.

usage: journey.py <pdf> <out-dir> [--pair en-vi] [--pages 5-7] [--real <max-usd>]
Stand-in output is pseudo-Vietnamese (see tests/standin.py): this proves layout, replacement
ratio, overlaps and exports, not translation quality.
--real sends the book to DeepSeek with the key booktrans already uses, under the given money
ceiling, and reports the endpoint and the billed cost; it needs a new out-dir.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "tests"))
import pymupdf  # noqa: E402
from standin import StandIn  # noqa: E402

from booktrans import cli  # noqa: E402
from booktrans.cache import Cache  # noqa: E402
from booktrans.languages import parse_pair  # noqa: E402
from booktrans.verify import find_overlaps, strokes_over_text  # noqa: E402

pdf, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
pair = sys.argv[sys.argv.index("--pair") + 1] if "--pair" in sys.argv else "en-vi"
pages = sys.argv[sys.argv.index("--pages") + 1] if "--pages" in sys.argv else None
out.mkdir(parents=True, exist_ok=True)

args = ["translate", str(pdf), "--work", str(out / "work"), "--out", str(out), "--pair", pair,
        "--model", "deepseek:deepseek-flash", "--formats", "full,print,side-by-side", "--workers", "4"]
if pages:
    args += ["--pages", pages]
if "--real" in sys.argv:
    if (out / "work").exists():
        sys.exit("--real needs a new out-dir: a work folder holds cached answers, which may be the stand-in's")
    code = cli.main(args + ["--max-usd", sys.argv[sys.argv.index("--real") + 1]])
    ledger = Cache(out / "work" / "cache.sqlite")
    requests = {"endpoint": os.environ.get("BOOKTRANS_DEEPSEEK_URL") or "DeepSeek API", "billed_usd": ledger.spent()}
    ledger.close()
else:
    with StandIn() as s:
        s.keep_words = {"Alice", "ALICE", "Rabbit", "Duchess", "Peter", "Rabbit"}
        os.environ.update(BOOKTRANS_DEEPSEEK_URL=s.url, DEEPSEEK_API_KEY="standin-key")
        code = cli.main(args)
        sent = sorted(m["content"] for r in s.chat_requests() for m in r["body"]["messages"])
        requests = {"endpoint": "stand-in", "count": len(s.chat_requests()),
                    "digest": hashlib.sha256(json.dumps(sent).encode()).hexdigest()}
    (out / "requests.json").write_text(json.dumps(sent, ensure_ascii=False, indent=1))  # to diff two runs

stem = pdf.stem
full = out / f"{stem}.{parse_pair(pair).dst}.pdf"
flags = json.loads((out / "work" / "flags.json").read_text())
paras = json.loads((out / "work" / "paragraphs.json").read_text())["paragraphs"]
report = json.loads((out / "work" / "layout-report.json").read_text())  # measured by the CLI itself
original = out / "work" / "original-slice.pdf" if pages else pdf  # exactly the rendered pages
kept = sum(f["kept_source"] for f in flags)


def _blanks_out(text: str) -> str:
    return "".join(text.split())


# Each formula read from the page must be in the translated text exactly as printed, or its paragraph must
# carry a formulas flag; a formula on a line of its own is returned untouched and keeps its drawn strokes.
with pymupdf.open(full) as doc:
    rendered = _blanks_out("".join(page.get_text() for page in doc))
stored = json.loads((out / "work" / "paragraphs.json").read_text())
flagged_sources = {f["source"] for f in flags if any(i["kind"] == "formulas" for i in f["issues"])}
wanted: dict[str, int] = {}
for source, piece in zip(stored["paragraphs"], stored.get("pieces", [])):
    if piece["standalone"] != "formula" and source not in flagged_sources:
        for formula in piece["formulas"]:
            wanted[_blanks_out(formula)] = wanted.get(_blanks_out(formula), 0) + 1
formulas_total = sum(wanted.values())
# A formula that several paragraphs print must be in the output as often as they print it.
formulas_missing = [f for f, n in wanted.items() if rendered.count(f) < n]
stats = {"exit": code, "requests": requests, "formulas_total": formulas_total, "formulas_not_printed_or_flagged": formulas_missing, "paragraphs": len(paras), "flagged": len(flags), "kept_source": kept,
         "replaced_ratio": 1 - kept / max(1, len(paras)),
         "overlaps_in_source": len(find_overlaps(original)), "strokes_over_text_in_source": len(strokes_over_text(original)), "overlaps_in_output": len(report["overlaps"]),
         "overlaps": report["overlaps"], "strokes_over_text": report["strokes_over_text"],
         "formula_flags": [f for f in flags if any(i["kind"] == "formulas" for i in f["issues"])], "font_shrink_over_15pct": report["shrunk_over_15_percent"],
         "translations_cut_off": report["cut_off"][:5], "leftover_source_lines": report["source_left"][:5],
         "blanked_lone_letters": report["blanked_lone_letters"],
         "broken_words": report["broken_words"], "glued_words": report["glued_words"], "wide_gaps": report["wide_gaps"],
         "broken_word_render_passes": report["broken_word_render_passes"]}
print(json.dumps(stats, ensure_ascii=False, indent=1))
(out / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1))

pics = out / "pics"
pics.mkdir(exist_ok=True)
with pymupdf.open(original) as src, pymupdf.open(full) as dst:
    for i in range(len(dst)):
        for tag, doc in (("before", src), ("after", dst)):
            doc[i].get_pixmap(dpi=80).save(pics / f"{tag}-p{i + 1:03d}.png")
