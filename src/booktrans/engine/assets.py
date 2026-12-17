"""Lets several BabelDOC processes share one asset cache.

BabelDOC downloads a missing model, font or cmap straight into its place in ~/.cache/babeldoc and deletes the file
when its hash does not match. With two workers on a cold cache, one reads the other's half-written file, calls it
corrupt and deletes it, or loads it as it is.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def install() -> None:
    """Make BabelDOC's downloads appear in the cache only once they are whole. For this process."""
    from babeldoc.assets import assets

    download = assets.download_file

    async def download_file(client=None, url: str | None = None, path: Path | None = None, sha3_256: str | None = None):
        # Beside the destination: os.replace is atomic only within one file system.
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".booktrans-download-") as private:
            whole = Path(private) / path.name
            await download(client, url, whole, sha3_256)
            os.replace(whole, path)

    assets.download_file = download_file
