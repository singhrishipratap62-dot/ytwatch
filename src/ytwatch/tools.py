"""Locate or provide external binaries (ffmpeg, deno) without requiring system installs."""

from __future__ import annotations

import os
import shutil
import sys
import threading
from pathlib import Path

from .youtube import WatchError

_EXTRA_PATH = "/opt/homebrew/bin:/usr/local/bin"


def _which(name: str) -> str | None:
    exe = shutil.which(name)
    if exe:
        return exe
    if os.environ.get("PATH"):
        return shutil.which(name, path=_EXTRA_PATH)
    return None


def _cache_dir() -> Path:
    return Path(os.environ.get("YTWATCH_CACHE", "~/.cache/ytwatch")).expanduser()


def _ffmpeg_link(bundled: str) -> str:
    """Point CACHE/bin/ffmpeg at the bundled binary, which has a platform-suffixed name."""
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    link = _cache_dir() / "bin" / name
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink() and os.readlink(link) == bundled:
        return str(link)
    tmp = link.with_name(f".{name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.symlink_to(bundled)
        tmp.replace(link)
        return str(link)
    except OSError:
        tmp.unlink(missing_ok=True)
    # Windows refuses links to most users, and yt-dlp needs a file really named ffmpeg.
    if link.is_file() and link.stat().st_size == os.path.getsize(bundled):
        return str(link)
    try:
        shutil.copy2(bundled, tmp)
        tmp.replace(link)
        return str(link)
    except OSError as error:
        tmp.unlink(missing_ok=True)
        raise WatchError(f"Could not prepare ffmpeg in {link.parent}: {error.strerror or error}") from error


def ffmpeg() -> str:
    """Return path to ffmpeg, preferring system PATH then the bundled imageio-ffmpeg binary."""
    exe = _which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as error:
        raise WatchError("ffmpeg is not installed and the bundled copy could not be found.") from error
    if not bundled or not os.path.isfile(bundled):
        raise WatchError("ffmpeg is not installed and the bundled copy could not be found.")
    return _ffmpeg_link(bundled)


def deno() -> str:
    """Return path to deno, preferring system PATH then the bundled deno package."""
    exe = _which("deno")
    if exe:
        return exe
    bundled: str | None = None
    try:
        import deno as _deno

        bundled = _deno.find_deno_bin()
    except Exception:
        candidate = Path(sys.executable).parent / ("deno.exe" if os.name == "nt" else "deno")
        if candidate.is_file():
            bundled = str(candidate)
    if not bundled or not os.path.isfile(bundled):
        raise WatchError("deno is not installed and the bundled copy could not be found.")
    return bundled
