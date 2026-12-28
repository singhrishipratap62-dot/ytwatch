"""Diagnose local setup, relay connectivity, and YouTube access."""

from __future__ import annotations

import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp

from . import ocr, save, tools, youtube
from .youtube import WatchError

DEFAULT_VIDEO_ID = "aircAruvnKk"
MEDIA_PROBE_BYTES = 262_144  # 256 KB


def _one_line(text: str) -> str:
    cleaned = " ".join(str(text).splitlines()).strip()
    return youtube.redact_secrets(cleaned)


def _format_line(status: str, label: str, detail: str, fix: str = "") -> str:
    suffix = f" — Fix: {fix}" if fix else ""
    return _one_line(f"[{status}] {label}: {detail}{suffix}")


def _check_python() -> tuple[str, bool]:
    v = sys.version_info
    ver = f"{v.major}.{v.minor}.{v.micro}"
    if (3, 11) <= (v.major, v.minor) < (3, 14):
        return _format_line("ok", "Python", ver), True
    return _format_line(
        "fail",
        "Python",
        f"{ver} (requires >= 3.11 and < 3.14)",
        "Install Python 3.11-3.13 and run 'uv sync --python 3.12'.",
    ), False


def _check_ffmpeg() -> tuple[str, bool]:
    try:
        path = tools.ffmpeg()
        return _format_line("ok", "ffmpeg", path), True
    except (WatchError, OSError) as error:
        return _format_line(
            "fail",
            "ffmpeg",
            str(error),
            "Install ffmpeg or reinstall dependencies with 'uv sync'.",
        ), False


def _check_deno() -> tuple[str, bool]:
    try:
        path = tools.deno()
        return _format_line("ok", "deno", path), True
    except (WatchError, OSError) as error:
        return _format_line(
            "fail",
            "deno",
            str(error),
            "Install deno or reinstall dependencies with 'uv sync'.",
        ), False


def _check_yt_dlp() -> tuple[str, bool]:
    try:
        ver = yt_dlp.version.__version__
        if not ver:
            raise RuntimeError("version unknown")
        return _format_line("ok", "yt-dlp", ver), True
    except Exception as error:
        return _format_line(
            "fail",
            "yt-dlp",
            str(error),
            "Install or update yt-dlp with 'uv sync --upgrade-package yt-dlp'.",
        ), False


def _check_ocr() -> tuple[str, bool]:
    engine = ocr.engine()
    if engine:
        return _format_line("ok", "Text reading (OCR)", engine), True
    hint = (
        "install Tesseract (e.g. 'sudo apt install tesseract-ocr' on Linux)"
        if sys.platform != "darwin"
        else "Apple Vision should be available on macOS"
    )
    return _format_line("warn", "Text reading (OCR)", "none installed (optional)", hint), True


def _check_whisper() -> tuple[str, bool]:
    path = shutil.which("whisper") or shutil.which("whisper", path="/opt/homebrew/bin:/usr/local/bin")
    if path:
        return _format_line("ok", "Whisper", path), True
    return _format_line(
        "warn",
        "Whisper",
        "not installed (optional)",
        "Install openai-whisper if you need transcription for videos without captions.",
    ), True


def _check_downloads_and_space() -> tuple[tuple[str, bool], tuple[str, bool]]:
    dl_dir: Path | None = None
    try:
        dl_dir = save.downloads_dir()
        with tempfile.NamedTemporaryFile(dir=dl_dir, prefix=".ytwatch-doctor-", delete=True) as probe:
            probe.write(b"ok")
            probe.flush()
        dl_result = (_format_line("ok", "Downloads folder", f"{dl_dir} (writable)"), True)
    except (WatchError, OSError) as error:
        dl_result = (
            _format_line(
                "fail",
                "Downloads folder",
                str(error),
                "Check permissions or set YTWATCH_DOWNLOADS to a writable folder.",
            ),
            False,
        )

    target = dl_dir if dl_dir and dl_dir.exists() else Path.home()
    try:
        usage = shutil.disk_usage(target)
        free_gb = usage.free / 1024**3
        if usage.free >= save.MIN_FREE_BYTES:
            space_result = (_format_line("ok", "Free space", f"{free_gb:.1f} GB free in {target}"), True)
        else:
            space_result = (
                _format_line(
                    "fail",
                    "Free space",
                    f"{free_gb:.1f} GB free in {target} (need at least 2.0 GB)",
                    "Free up disk space or set YTWATCH_DOWNLOADS to a drive with >= 2 GB free.",
                ),
                False,
            )
    except OSError as error:
        space_result = (
            _format_line(
                "fail",
                "Free space",
                str(error),
                "Ensure the downloads folder exists and is accessible.",
            ),
            False,
        )

    return dl_result, space_result


def _check_relay() -> tuple[str, bool]:
    raw = os.environ.get("YTWATCH_PROXY", "").strip()
    if not raw:
        return _format_line("ok", "Relay", "not configured (direct)"), True
    try:
        validated = youtube.proxy_url()
    except WatchError as error:
        return _format_line(
            "fail",
            "Relay",
            str(error),
            "Set YTWATCH_PROXY=http://user:password@host:port.",
        ), False

    assert validated is not None
    parsed = urlparse(validated)
    host = parsed.hostname or ""
    port = parsed.port or 80
    try:
        with socket.create_connection((host, port), timeout=5):
            pass
        return _format_line("ok", "Relay", f"reachable at {host}:{port}"), True
    except OSError as error:
        return _format_line(
            "fail",
            "Relay",
            f"unreachable at {host}:{port} ({error})",
            "Check that your home computer is awake and 'ytwatch relay' is running.",
        ), False


def _pick_media_url(raw: dict | None) -> str | None:
    if not raw:
        return None
    if isinstance(raw.get("url"), str) and raw["url"].startswith(("http://", "https://")):
        return raw["url"]
    for group_key in ("requested_formats", "formats"):
        entries = raw.get(group_key) or []
        for fmt in entries:
            url = fmt.get("url")
            proto = fmt.get("protocol", "")
            if isinstance(url, str) and url.startswith(("http://", "https://")) and proto in ("https", "http", ""):
                return url
        for fmt in entries:
            url = fmt.get("url")
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                return url
    return None


def _youtube_fix_hint(message: str) -> str:
    lower = message.lower()
    if "relay" in lower or "readme" in lower or "wait " in lower or "ytwatch_proxy" in lower:
        return ""
    return "Check your network, set YTWATCH_PROXY if YouTube is blocking this IP, or update yt-dlp."


def _check_youtube_stats(vid: str) -> tuple[str, bool]:
    try:
        info = youtube.fetch_info(vid)
        title = (info.get("title") or vid)[:60]
        return _format_line("ok", "YouTube stats", f'fetched "{title}" ({vid})'), True
    except WatchError as error:
        msg = str(error)
        return _format_line("fail", "YouTube stats", msg, _youtube_fix_hint(msg)), False
    except Exception as error:
        msg = str(youtube._explain(error))
        return _format_line("fail", "YouTube stats", msg, _youtube_fix_hint(msg)), False


def _check_youtube_media(vid: str) -> tuple[str, bool]:
    try:
        with youtube._ydl(skip_download=True) as ydl:
            raw = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
            media_url = _pick_media_url(raw)
            if not media_url:
                return _format_line(
                    "fail",
                    "YouTube media",
                    "no downloadable media format URL returned",
                    "Update yt-dlp or check if YouTube is blocking media access.",
                ), False
            req = yt_dlp.networking.Request(
                media_url,
                headers={"Range": f"bytes=0-{MEDIA_PROBE_BYTES - 1}"},
            )
            with ydl.urlopen(req) as resp:
                chunk = resp.read(MEDIA_PROBE_BYTES)
        if not chunk:
            return _format_line(
                "fail",
                "YouTube media",
                "received 0 bytes from media URL",
                "Check your connection or YTWATCH_PROXY relay.",
            ), False
        kb = len(chunk) / 1024
        return _format_line("ok", "YouTube media", f"fetched {kb:.0f} KB ({vid})"), True
    except WatchError as error:
        msg = str(error)
        return _format_line("fail", "YouTube media", msg, _youtube_fix_hint(msg)), False
    except Exception as error:
        msg = str(youtube._explain(error))
        return _format_line("fail", "YouTube media", msg, _youtube_fix_hint(msg)), False


def run_doctor(video_id: str = DEFAULT_VIDEO_ID) -> tuple[str, int]:
    """Run all diagnostic checks and return (formatted_report, exit_code)."""
    dl_result, space_result = _check_downloads_and_space()
    results = [
        _check_python(),
        _check_ffmpeg(),
        _check_deno(),
        _check_yt_dlp(),
        _check_ocr(),
        _check_whisper(),
        dl_result,
        space_result,
        _check_relay(),
        _check_youtube_stats(video_id),
        _check_youtube_media(video_id),
    ]
    lines = [youtube.redact_secrets(line) for line, _ in results]
    all_ok = all(ok for _, ok in results)
    return "\n".join(lines), (0 if all_ok else 1)
