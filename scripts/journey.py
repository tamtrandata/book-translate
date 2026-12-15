"""Run the whole CLI on a book against the local stand-in server and report the measures.

usage: journey.py <pdf> <out-dir> [--pair en-vi] [--pages 5-7]
Stand-in output is pseudo-Vietnamese (see tests/standin.py): this proves layout, replacement
ratio, overlaps and exports, not translation quality.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "tests"))
import pymupdf  # noqa: E402
from standin import StandIn  # noqa: E402

from booktrans import cli  # noqa: E402
from booktrans.languages import parse_pair  # noqa: E402
from booktrans.verify import find_overlaps, font_shrinks, leftover_source_lines, missing_translations  # noqa: E402

pdf, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
pair = sys.argv[sys.argv.index("--pair") + 1] if "--pair" in sys.argv else "en-vi"
pages = sys.argv[sys.argv.index("--pages") + 1] if "--pages" in sys.argv else None
out.mkdir(parents=True, exist_ok=True)

with StandIn() as s:
    s.keep_words = {"Alice", "ALICE", "Rabbit", "Duchess", "Peter", "Rabbit"}
    os.environ.update(BOOKTRANS_DEEPSEEK_URL=s.url, DEEPSEEK_API_KEY="standin-key")
    args = ["translate", str(pdf), "--work", str(out / "work"), "--out", str(out), "--pair", pair,
            "--model", "deepseek:deepseek-flash", "--formats", "full,print,side-by-side", "--workers", "4"]
    if pages:
        args += ["--pages", pages]
    code = cli.main(args)

stem = pdf.stem
full = out / f"{stem}.{parse_pair(pair).dst}.pdf"
flags = json.loads((out / "work" / "flags.json").read_text())
paras = json.loads((out / "work" / "paragraphs.json").read_text())["paragraphs"]
ov_src = find_overlaps(pdf, [int(x) - 1 for x in range(1, 1000)][:0] or None)
ov = find_overlaps(full)
left = leftover_source_lines(full, parse_pair(pair))
translations = json.loads((out / "work" / "translations.json").read_text())
shr = font_shrinks(pdf, full, int(pages.split("-")[0]) if pages else 1)
stats = {"exit": code, "font_shrink_over_15pct": [(x.page, x.text, round(x.ratio, 2)) for x in shr],
         "translations_cut_off": missing_translations(full, translations)[:5], "paragraphs": len(paras), "flagged": len(flags),
         "kept_source": sum(f["kept_source"] for f in flags),
         "replaced_ratio": 1 - sum(f["kept_source"] for f in flags) / max(1, len(paras)),
         "overlaps_in_source": len(ov_src), "overlaps_in_output": len(ov),
         "overlaps": [(o.page, o.a[:30], o.b[:30]) for o in ov], "leftover_source_lines": left[:5]}
print(json.dumps(stats, ensure_ascii=False, indent=1))
(out / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1))

pics = out / "pics"
pics.mkdir(exist_ok=True)
src_pages = None
with pymupdf.open(pdf) as src, pymupdf.open(full) as dst:
    first = 0
    if pages:
        first = int(pages.split("-")[0].split(",")[0]) - 1
    for i in range(len(dst)):
        for tag, doc, n in (("before", src, first + i), ("after", dst, i)):
            doc[n].get_pixmap(dpi=80).save(pics / f"{tag}-p{first + i + 1:03d}.png")
