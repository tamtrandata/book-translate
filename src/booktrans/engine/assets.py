"""Lets several BabelDOC processes share one asset cache.

BabelDOC downloads a missing model, font or cmap straight into its place in ~/.cache/babeldoc and deletes the file
when its hash does not match. With two workers on a cold cache, one reads the other's half-written file, calls it
corrupt and deletes it, or loads it as it is.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
from pathlib import Path

STAGING = ".booktrans-download-"  # followed by the pid of the worker that owns the folder
_installing = threading.Lock()


def _running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _remove_abandoned(cache: Path) -> None:
    """A worker is stopped with SIGKILL, so the download it was in the middle of is cleared by a later worker."""
    if os.name != "posix":
        return  # on Windows os.kill(pid, 0) sends a console control event: it is not a probe
    for folder in cache.glob(f"*/{STAGING}*"):
        owner = folder.name.removeprefix(STAGING).partition("-")[0]
        if owner.isdecimal() and not _running(int(owner)):
            shutil.rmtree(folder, ignore_errors=True)


def install() -> None:
    """Make BabelDOC's downloads appear in the cache only once they are whole. For this process, once: the web
    server asks again at every build that prints figure labels, and each wrapper would nest in the last."""
    from babeldoc import const
    from babeldoc.assets import assets

    with _installing:
        if getattr(assets.download_file, "booktrans_whole", False):
            return
        _wrap(assets, const)


def _wrap(assets, const) -> None:
    _remove_abandoned(Path(const.CACHE_FOLDER))
    download = assets.download_file

    async def download_file(client=None, url: str | None = None, path: Path | None = None, sha3_256: str | None = None):
        # Beside the destination: os.replace is atomic only within one file system.
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=f"{STAGING}{os.getpid()}-") as private:
            whole = Path(private) / path.name
            await download(client, url, whole, sha3_256)
            os.replace(whole, path)

    download_file.booktrans_whole = True
    assets.download_file = download_file
