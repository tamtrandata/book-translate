"""Gives BabelDOC the serif typeface booktrans prints Vietnamese in.

BabelDOC's Noto Serif is about a fifth wider than the faces books are usually set in, so a
translation needs far more room than the original and gets shrunk. Crimson Pro does not.
"""

from __future__ import annotations

import hashlib
from importlib.metadata import version
from pathlib import Path

FONT_DIR = Path(__file__).resolve().parent.parent / "fonts" / "crimson-pro"

# BabelDOC's face -> ours. BabelDOC tells serif from sans by "serif" in the id.
FACES = {
    f"NotoSerif-{style}.ttf": f"Serif-CrimsonPro-{style}.ttf"
    for style in ("Regular", "Bold", "Italic", "BoldItalic")
}


def is_patched(babeldoc_version: str) -> bool:
    return "+booktrans." in babeldoc_version


def install(lang_out: str) -> None:
    """Swap the faces in for this process. Must run before BabelDOC builds its run context."""
    # Unpatched BabelDOC refuses any face that is not one of its own, by hash.
    if lang_out != "vi" or not is_patched(version("babeldoc")):
        return

    import pymupdf
    from babeldoc import rust_run_context
    from babeldoc.assets.embedding_assets_metadata import EMBEDDING_FONT_METADATA

    bundled = rust_run_context._font_assets

    def with_our_faces(config):
        family, paths, checksums = bundled(config)
        family = {group: [FACES.get(i, i) for i in ids] for group, ids in family.items()}
        for theirs, ours in FACES.items():
            path = FONT_DIR / ours.removeprefix("Serif-")
            font = pymupdf.Font(fontfile=str(path))
            paths.pop(theirs, None)
            checksums.pop(theirs, None)
            paths[ours] = str(path)
            checksums[ours] = hashlib.sha3_256(path.read_bytes()).hexdigest()
            EMBEDDING_FONT_METADATA[ours] = {
                **EMBEDDING_FONT_METADATA[theirs],
                "file_name": ours,
                "font_name": path.stem.replace("-", " "),
                "ascent": round(font.ascender * 1000),
                "descent": round(font.descender * 1000),
                "sha3_256": checksums[ours],
                "size": path.stat().st_size,
            }
        return family, paths, checksums

    rust_run_context._font_assets = with_our_faces
