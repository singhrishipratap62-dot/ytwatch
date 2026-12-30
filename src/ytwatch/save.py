"""Download YouTube videos, clips, and audio safely."""

from __future__ import annotations

import os
import re
import shutil
import time
import uuid
from pathlib import Path

import yt_dlp
from yt_dlp.utils import download_range_func

from . import frames, watch, youtube
from .frames import clock
from .youtube import WatchError

QUALITIES = ("1080p", "720p", "480p", "360p", "best", "audio")
MIN_FREE_BYTES = 2 * 1024**3  # 2 GB
TMP_DIR_NAME = ".ytwatch-tmp"
TMP_MAX_AGE = 86400  # 1 day
MAX_FILENAME_BYTES = 200

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RATE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgKMG]?)[bB]?\s*$")


def downloads_dir() -> Path:
    """Return the downloads folder, creating it if needed."""
    if env := os.environ.get("YTWATCH_DOWNLOADS", "").strip():
        path = Path(env).expanduser()
    elif (home_dl := Path.home() / "Downloads").exists():
        path = home_dl
    else:
        path = Path.home() / "ytwatch-downloads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def parse_rate_limit(raw: str | None = None) -> int | None:
    """Parse YTWATCH_RATE_LIMIT (e.g. '5M', '500K') into bytes/sec."""
    if raw is None:
        raw = os.environ.get("YTWATCH_RATE_LIMIT", "")
    raw = raw.strip()
    if not raw:
        return None
    match = _RATE_RE.match(raw)
    if not match:
        raise WatchError(f"Invalid YTWATCH_RATE_LIMIT: '{raw}'. Use a number with optional K, M, or G (e.g. '5M').")
    value = float(match.group(1))
    unit = match.group(2).upper()
    scale = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3}[unit]
    limit = int(value * scale)
    if limit <= 0:
        raise WatchError(f"Invalid YTWATCH_RATE_LIMIT: '{raw}' must be positive.")
    return limit


def sanitize_title(title: str) -> str:
    """Remove characters Windows/macOS refuse and collapse runs of dots/spaces."""
    cleaned = _INVALID_CHARS.sub(" ", title)
    cleaned = " ".join(cleaned.split())
    while ".." in cleaned:
        cleaned = cleaned.replace("..", ".")
    cleaned = cleaned.strip(". ")
    return cleaned or "video"


def build_filename(title: str, vid: str, quality: str, ext: str, clip_tag: str = "") -> str:
    """Build '<Title> [<ID>] <quality>[ <start>-<end>].<ext>' under 200 UTF-8 bytes."""
    clean = sanitize_title(title)
    clip_part = f" {clip_tag}" if clip_tag else ""
    suffix = f" [{vid}] {quality}{clip_part}.{ext}"
    max_title_bytes = MAX_FILENAME_BYTES - 1 - len(suffix.encode("utf-8"))
    if max_title_bytes < 1:
        raise WatchError("Filename suffix is too long.")
    encoded = clean.encode("utf-8")
    if len(encoded) > max_title_bytes:
        clean = encoded[:max_title_bytes].decode("utf-8", errors="ignore").rstrip(". ")
        while ".." in clean:
            clean = clean.replace("..", ".")
        clean = clean.strip(". ")
        if not clean:
            clean = "video"[:max_title_bytes]
    return f"{clean}{suffix}"


def _cleanup_old_tmp(tmp_root: Path) -> None:
    if not tmp_root.exists():
        return
    cutoff = time.time() - TMP_MAX_AGE
    for entry in tmp_root.iterdir():
        try:
            if entry.stat().st_mtime < cutoff:
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
        except OSError:
            pass


def _format_options(quality: str) -> dict:
    if quality not in QUALITIES:
        raise WatchError(
            f"Unsupported quality '{quality}'. Choose from: {', '.join(QUALITIES)}."
        )
    metadata_pp = {"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": True}
    if quality == "audio":
        return {
            "format": "ba/b",
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3"},
                metadata_pp,
            ],
        }
    if quality == "best":
        return {
            "format": "bv*+ba/b",
            "merge_output_format": "mp4/mkv",
            "postprocessors": [metadata_pp],
        }
    height = int(quality[:-1])
    return {
        "format": "bv*+ba/b",
        "format_sort": [f"res:{height}", "vcodec:h264", "acodec:aac"],
        "merge_output_format": "mp4",
        "postprocessors": [metadata_pp],
    }


def _expected_exts(quality: str) -> tuple[str, ...]:
    if quality == "audio":
        return ("mp3",)
    if quality == "best":
        return ("mp4", "mkv")
    return ("mp4",)


def _parse_range(start: str, end: str, duration: float) -> tuple[bool, float, float, str]:
    """Return (is_clip, start_sec, end_sec, clip_tag)."""
    start_s = str(start).strip() if start is not None else ""
    end_s = str(end).strip() if end is not None else ""
    if not start_s and not end_s:
        return False, 0.0, float(duration), ""
    a = watch.seconds(start_s) if start_s else 0.0
    b = watch.seconds(end_s) if end_s else float(duration)
    if a >= duration:
        raise WatchError(f"Start time ({clock(a)}) is past the end of the video ({clock(duration)}).")
    if b <= a:
        raise WatchError(f"End time ({clock(b)}) must be after start time ({clock(a)}).")
    b = min(b, float(duration))
    tag = f"{clock(a).replace(':', '.')}-{clock(b).replace(':', '.')}"
    return True, a, b, tag


def _estimate_size(info: dict, clip_duration: float, full_duration: float) -> int | None:
    """Estimate download size in bytes from yt-dlp info dict."""
    formats = info.get("requested_formats") or [info]
    total = 0.0
    known = False
    for fmt in formats:
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        if size:
            if full_duration > 0 and clip_duration < full_duration:
                size = size * (clip_duration / full_duration)
            total += size
            known = True
        elif fmt.get("tbr"):
            # tbr is in kbps
            total += float(fmt["tbr"]) * 1000.0 / 8.0 * clip_duration
            known = True
    return int(total) if known else None


def _check_disk_space(folder: Path, estimated_bytes: int | None) -> None:
    free = shutil.disk_usage(folder).free
    if estimated_bytes is None:
        if free < MIN_FREE_BYTES:
            raise WatchError(
                f"Not enough disk space: {free / 1024**3:.2f} GB free, need at least {MIN_FREE_BYTES / 1024**3:.1f} GB free."
            )
        return
    if free - estimated_bytes < MIN_FREE_BYTES:
        raise WatchError(
            f"Not enough disk space: estimated download is {estimated_bytes / 1024**3:.2f} GB "
            f"(leaving {(free - estimated_bytes) / 1024**3:.2f} GB free), "
            f"but only {free / 1024**3:.2f} GB is free and at least {MIN_FREE_BYTES / 1024**3:.1f} GB must remain free."
        )


def _extract_media_meta(info: dict) -> dict:
    formats = info.get("requested_formats") or []
    width = info.get("width")
    height = info.get("height")
    vcodec = info.get("vcodec")
    acodec = info.get("acodec")
    for fmt in formats:
        if fmt.get("vcodec") and fmt.get("vcodec") != "none":
            width = fmt.get("width") or width
            height = fmt.get("height") or height
            vcodec = fmt.get("vcodec")
        if fmt.get("acodec") and fmt.get("acodec") != "none":
            acodec = fmt.get("acodec")
    return {
        "width": width,
        "height": height,
        "vcodec": None if vcodec == "none" else vcodec,
        "acodec": None if acodec == "none" else acodec,
        "ext": info.get("ext"),
    }


def _find_downloaded_file(tmp_dir: Path) -> Path | None:
    candidates = [
        p for p in tmp_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".mp4", ".mkv", ".mp3", ".webm", ".m4a")
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_size)


def _preview_paths(vid: str, quality: str, clip_tag: str) -> tuple[Path, Path, Path, str]:
    tag = f"{quality}-{clip_tag or 'full'}"
    home = watch.folder(vid)
    return (
        home / f"preview-{tag}.jpg",
        home / f"preview-{tag}.mp4",
        home / "preview-frames",
        f"{tag}-",
    )


def _ensure_previews(
    media_path: Path,
    vid: str,
    quality: str,
    clip_tag: str,
    duration: float,
    notes: list[str],
    say=None,
) -> tuple[str | None, str | None, dict]:
    if quality == "audio":
        return None, None, {}
    img_path, clip_path, frames_dir, prefix = _preview_paths(vid, quality, clip_tag)
    img_cached = img_path.is_file() and img_path.stat().st_size > 0
    clip_cached = clip_path.is_file() and clip_path.stat().st_size > 0
    probed: dict = {}
    if img_cached and clip_cached:
        return str(img_path), str(clip_path), probed

    if say:
        say("creating previews")
    try:
        probed = frames.probe_media(media_path)
    except OSError:
        probed = {}
    actual_duration = probed.get("duration") or duration

    out_img: str | None = str(img_path) if img_cached else None
    out_clip: str | None = str(clip_path) if clip_cached else None
    try:
        if not img_cached:
            frames.preview_sheet(media_path, img_path, frames_dir, duration=actual_duration, prefix=prefix)
            out_img = str(img_path)
    except (WatchError, OSError) as error:
        notes.append(f"Preview image skipped: {error}")

    try:
        if not clip_cached:
            frames.preview_clip(media_path, clip_path, duration=actual_duration)
            out_clip = str(clip_path)
    except (WatchError, OSError) as error:
        notes.append(f"Preview clip skipped: {error}")

    return out_img, out_clip, probed


def download(url: str, quality: str = "1080p", start: str = "", end: str = "") -> dict:
    """Download a YouTube video, clip, or audio to the downloads folder."""
    if quality not in QUALITIES:
        raise WatchError(f"Unsupported quality '{quality}'. Choose from: {', '.join(QUALITIES)}.")
    rate_limit = parse_rate_limit()
    details = watch.info(url)
    watch._check_watchable(details)
    vid = details["id"]
    full_duration = float(details["duration"])
    is_clip, start_sec, end_sec, clip_tag = _parse_range(start, end, full_duration)
    clip_duration = (end_sec - start_sec) if is_clip else full_duration

    dl_dir = downloads_dir()
    _cleanup_old_tmp(dl_dir / TMP_DIR_NAME)

    job_key = f"download {quality} {clip_tag or 'full'}"

    def work(say):
        # Inside the job, so a repeat call never makes the same previews at the same time.
        for ext in _expected_exts(quality):
            existing = dl_dir / build_filename(details["title"], vid, quality, ext, clip_tag)
            if existing.is_file() and existing.stat().st_size > 0:
                notes = ["File already exists; skipped download."]
                preview_image, preview_clip, probed = _ensure_previews(
                    existing, vid, quality, clip_tag, clip_duration, notes, say=say
                )
                if not probed and quality != "audio":
                    try:
                        probed = frames.probe_media(existing)
                    except OSError:
                        probed = {}
                return {
                    "id": vid,
                    "title": details["title"],
                    "path": str(existing),
                    "size": existing.stat().st_size,
                    "duration": probed.get("duration") or clip_duration,
                    "quality": quality,
                    "start": start_sec if is_clip else None,
                    "end": end_sec if is_clip else None,
                    "width": probed.get("width") or details.get("width"),
                    "height": probed.get("height") or details.get("height"),
                    "vcodec": probed.get("vcodec"),
                    "acodec": probed.get("acodec"),
                    "preview_image": preview_image,
                    "preview_clip": preview_clip,
                    "notes": notes,
                    "already_existed": True,
                }

        say("checking format and disk space")
        opts = _format_options(quality)
        if rate_limit is not None:
            opts["ratelimit"] = rate_limit
        if is_clip:
            opts["download_ranges"] = download_range_func(None, [(start_sec, end_sec)])
            opts["force_keyframes_at_cuts"] = True

        video_url = f"https://www.youtube.com/watch?v={vid}"
        try:
            with youtube._ydl(**opts, skip_download=True) as ydl:
                probe = ydl.extract_info(video_url, download=False)
        except yt_dlp.utils.DownloadError as error:
            raise youtube._explain(error) from error

        est_bytes = _estimate_size(probe, clip_duration, full_duration)
        _check_disk_space(dl_dir, est_bytes)

        tmp_root = dl_dir / TMP_DIR_NAME
        tmp_dir = tmp_root / uuid.uuid4().hex
        tmp_dir.mkdir(parents=True, exist_ok=True)

        def hook(d):
            status = d.get("status")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                if total:
                    pct = d.get("downloaded_bytes", 0) / total * 100
                    say(f"downloading ({pct:.0f}%)")
                elif pstr := d.get("_percent_str"):
                    say(f"downloading ({pstr.strip()})")
                else:
                    say("downloading")
            elif status == "finished":
                say("processing")

        try:
            say("downloading")
            dl_opts = {
                **opts,
                "outtmpl": str(tmp_dir / "download.%(ext)s"),
                "progress_hooks": [hook],
            }
            try:
                with youtube._ydl(**dl_opts) as ydl:
                    raw = ydl.extract_info(video_url, download=True)
            except yt_dlp.utils.DownloadError as error:
                raise youtube._explain(error) from error

            produced = _find_downloaded_file(tmp_dir)
            if not produced or produced.stat().st_size == 0:
                raise WatchError("Download finished but no output file was produced.")

            meta = _extract_media_meta(raw or probe)
            ext = produced.suffix.lstrip(".").lower()
            final_path = dl_dir / build_filename(details["title"], vid, quality, ext, clip_tag)
            os.replace(produced, final_path)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        notes: list[str] = []
        preview_image, preview_clip, probed = _ensure_previews(
            final_path, vid, quality, clip_tag, clip_duration, notes, say=say
        )
        width = meta["width"] or probed.get("width")
        height = meta["height"] or probed.get("height")
        vcodec = meta["vcodec"] or probed.get("vcodec")
        acodec = meta["acodec"] or probed.get("acodec")
        if quality in ("1080p", "720p", "480p", "360p") and width and height:
            target = int(quality[:-1])
            actual_short = min(width, height)
            if actual_short < target:
                notes.append(f"Requested {quality}, but the best available resolution was {width}x{height}.")
        if quality == "best" and vcodec:
            vc = vcodec.lower()
            if vc.startswith(("av01", "av1", "vp9", "vp09")):
                notes.append(f"Video uses {vcodec}, which may not play on older devices.")

        return {
            "id": vid,
            "title": details["title"],
            "path": str(final_path),
            "size": final_path.stat().st_size,
            "duration": probed.get("duration") or clip_duration,
            "quality": quality,
            "start": start_sec if is_clip else None,
            "end": end_sec if is_clip else None,
            "width": width,
            "height": height,
            "vcodec": vcodec,
            "acodec": acodec,
            "preview_image": preview_image,
            "preview_clip": preview_clip,
            "notes": notes,
            "already_existed": False,
        }

    result = watch._job(vid, job_key, work)
    if not Path(result["path"]).is_file():  # finished earlier, then deleted before anyone asked for the result
        result = watch._job(vid, job_key, work)
    return result


def _format_size(num_bytes: int) -> str:
    if num_bytes >= 1024**3:
        return f"{num_bytes / 1024**3:.2f} GB"
    if num_bytes >= 1024**2:
        return f"{num_bytes / 1024**2:.1f} MB"
    return f"{num_bytes / 1024:.0f} KB"


def describe(result: dict) -> str:
    """Format a download result into plain text for an agent or terminal user."""
    res = f"{result['width']}x{result['height']}" if result.get("width") and result.get("height") else "audio only" if result["quality"] == "audio" else "not available"
    codecs = " / ".join(c for c in (result.get("vcodec"), result.get("acodec")) if c) or "not available"
    lines = [
        watch.UNTRUSTED,
        "",
        f"Saved: {result['path']}",
        f"Size: {_format_size(result['size'])}",
        f"Length: {clock(result['duration'])}",
        f"Quality: {result['quality']}",
        f"Resolution: {res}",
        f"Codecs: {codecs}",
    ]
    if result.get("preview_image"):
        lines.append(f"Preview image: {result['preview_image']}")
    if result.get("preview_clip"):
        lines.append(f"Preview clip: {result['preview_clip']}")
    for note in result.get("notes") or []:
        lines.append(f"Note: {note}")
    if result["quality"] != "audio":
        lines.append(
            "Next: Tell the user where the file is saved, or, if the user is elsewhere, send the preview clip through your chat."
        )
        lines.append(
            "Limit: MCP cannot put a large video into a chat window; whether a clip plays inside the chat depends on the app."
        )
    else:
        lines.append("Next: Tell the user where the file is saved.")
    return "\n".join(lines)
