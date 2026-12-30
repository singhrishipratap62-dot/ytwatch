"""Choosing, extracting and packing the frames worth looking at."""

from __future__ import annotations

import math
import os
import re
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .tools import ffmpeg
from .youtube import WatchError

RATE = 2             # thumbnails scanned per second
SMALL = (160, 90)
NEW_SCENE = 0.08     # share of the picture that must change to start a new scene
SAME = 0.001         # below this, two frames are the same picture
LONGEST = 30         # seconds before a long scene is split
MAX_PREVIEW_CLIP_BYTES = 5_000_000  # 5 MB

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_RE = re.compile(r"Stream\s+#\d+:\d+.*?Video:\s*([^\s(,]+).*?(\d{2,5})x(\d{2,5})")
_AUDIO_RE = re.compile(r"Stream\s+#\d+:\d+.*?Audio:\s*([^\s(,]+)")


def scan(video: Path) -> np.ndarray:
    """The whole video as tiny grey thumbnails, RATE per second. Give it the smallest copy: 100x faster."""
    width, height = SMALL
    done = subprocess.run(
        [ffmpeg(), "-v", "error", "-nostdin", "-i", str(video), "-an", "-vf",
         f"fps={RATE},scale={width}:{height}:flags=area,format=gray", "-f", "rawvideo", "-"], capture_output=True)
    thumbs = np.frombuffer(done.stdout, np.uint8)
    thumbs = thumbs[: len(thumbs) // (width * height) * width * height].reshape(-1, height, width)
    if not len(thumbs):
        raise WatchError("Could not read the video: " + done.stderr.decode(errors="replace")[-300:])
    return thumbs


def changed(a: np.ndarray, b: np.ndarray) -> float:
    return float((np.abs(a.astype(np.int16) - b) > 20).mean())


def budget(seconds: float, detail: str) -> int:
    if detail == "high":
        return int(min(max(seconds / 5, 18), 270))
    return int(max(9, min(seconds / 3, 18), min(seconds / 12, 90), min(seconds / 40, 240)))


def choose(thumbs: np.ndarray, limit: int) -> list[int]:
    """Indexes of the thumbnails to keep: one late frame per scene, thinned to the limit."""
    picks, start = [], 0
    for i in range(1, len(thumbs) + 1):
        if i == len(thumbs) or i - start >= LONGEST * RATE or changed(thumbs[start], thumbs[i]) > NEW_SCENE:
            # Near the end of the scene, take the stillest frame, to avoid landing mid-transition.
            late = range(max(start + 1, i - 3), i)
            picks.append(min(late, key=lambda j: changed(thumbs[j - 1], thumbs[j]), default=start))
            start = i
    kept = picks[:1]
    for i in picks[1:]:
        if changed(thumbs[kept[-1]], thumbs[i]) > SAME:
            kept.append(i)

    # Drop the frame that adds least: little new to see, and close to its neighbours.
    def worth(k):
        after = kept[k + 1] if k + 1 < len(kept) else len(thumbs)
        return (changed(thumbs[kept[k - 1]], thumbs[kept[k]]) + 0.02) * (after - kept[k - 1])
    values = [math.inf] + [worth(k) for k in range(1, len(kept))]
    while len(kept) > limit:
        k = int(np.argmin(values))
        del kept[k], values[k]
        for n in (k - 1, k):
            if 0 < n < len(kept):
                values[n] = worth(n)
    return kept


def grab(video: Path, times: list[float], folder: Path, prefix: str = "") -> list[tuple[float, Path]]:
    """Save full-resolution frames. Returns the ones that worked, with their times."""
    folder.mkdir(parents=True, exist_ok=True)

    def one(seconds: float):
        path = folder / f"{prefix}{int(seconds * 1000):09d}.jpg"
        for at in (seconds, max(0, seconds - 0.5), max(0, seconds - 1.5)):  # the very end may hold no frame
            if not path.exists():
                subprocess.run([ffmpeg(), "-v", "error", "-nostdin", "-y", "-ss", f"{at:.3f}", "-i", str(video),
                                "-frames:v", "1", "-q:v", "3", str(path)], capture_output=True)
        return (seconds, path) if path.exists() else None
    with ThreadPoolExecutor(4) as pool:
        return [r for r in pool.map(one, times) if r]


def clock(seconds: float) -> str:
    seconds = int(seconds)
    hours, minutes, seconds = seconds // 3600, seconds // 60 % 60, seconds % 60
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def sheet_shape(path: Path) -> tuple[int, int, int]:
    """Columns, rows and cell width that keep a sheet near 1500 px on its long side."""
    with Image.open(path) as image:
        return (3, 3, 512) if image.width >= image.height else (5, 2, 300)


def sheet(cells: list[tuple[int, float, Path]], shape: tuple[int, int, int], out: Path) -> Path:
    """Pack frames into one image, each labelled with its number and time."""
    columns, _, width = shape
    pictures = []
    for number, seconds, path in cells:
        with Image.open(path) as image:
            pictures.append((f"#{number}   {clock(seconds)}",
                             image.convert("RGB").resize((width, round(width * image.height / image.width)))))
    height, bar = max(p.height for _, p in pictures), 28
    rows = math.ceil(len(pictures) / columns)
    canvas = Image.new("RGB", (width * min(columns, len(pictures)), (height + bar) * rows), "black")
    draw, font = ImageDraw.Draw(canvas), ImageFont.load_default(size=20)
    for i, (label, picture) in enumerate(pictures):
        x, y = i % columns * width, i // columns * (height + bar)
        draw.text((x + 8, y + 2), label, fill="yellow", font=font)
        canvas.paste(picture, (x, y + bar))
    canvas.save(out, quality=82)
    return out


def probe_media(video: Path) -> dict:
    """Read duration, resolution, and codecs from a media file using ffmpeg (no ffprobe needed)."""
    done = subprocess.run(
        [ffmpeg(), "-nostdin", "-i", str(video)],
        capture_output=True,
        text=True,
    )
    info = done.stderr or ""
    duration = None
    if m := _DURATION_RE.search(info):
        h, mins, secs = int(m.group(1)), int(m.group(2)), float(m.group(3))
        duration = h * 3600 + mins * 60 + secs
    vcodec = width = height = None
    if m := _VIDEO_RE.search(info):
        vcodec = m.group(1)
        width, height = int(m.group(2)), int(m.group(3))
    acodec = None
    if m := _AUDIO_RE.search(info):
        acodec = m.group(1)
    return {
        "duration": duration,
        "width": width,
        "height": height,
        "vcodec": vcodec,
        "acodec": acodec,
    }


def preview_sheet(
    video: Path,
    out: Path,
    frames_dir: Path,
    duration: float | None = None,
    prefix: str = "preview-",
) -> Path:
    """Generate a 9-frame preview sheet spread evenly across the video."""
    if out.is_file() and out.stat().st_size > 0:
        return out
    if not duration or duration <= 0:
        duration = probe_media(video)["duration"]
    if not duration or duration <= 0:
        raise WatchError("Could not determine video duration for preview image.")

    times = [max(0.0, duration * (i + 0.5) / 9) for i in range(9)]
    shots = grab(video, times, frames_dir, prefix=prefix)
    if not shots:
        raise WatchError("Could not extract preview frames from video.")

    shape = sheet_shape(shots[0][1])
    numbered = [(n, seconds, path) for n, (seconds, path) in enumerate(shots, 1)]
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.{os.getpid()}.tmp.jpg")
    try:
        sheet(numbered, shape, tmp)
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return out


def preview_clip(
    video: Path,
    out: Path,
    duration: float | None = None,
    max_bytes: int = MAX_PREVIEW_CLIP_BYTES,
) -> Path:
    """Generate a <=480p H.264/AAC preview clip (< 5 MB, +faststart) from a quarter of the way in."""
    if out.is_file() and out.stat().st_size > 0:
        return out
    if not duration or duration <= 0:
        duration = probe_media(video)["duration"]
    if not duration or duration <= 0:
        raise WatchError("Could not determine video duration for preview clip.")

    if duration < 10.0:
        start, length = 0.0, duration
    else:
        start, length = duration / 4.0, 10.0

    # Keep portrait portrait and landscape landscape; cap the shorter side at 480 with even dimensions.
    vf = (
        "scale=w='if(gt(iw,ih),-2,trunc(min(480,iw)/2)*2)'"
        ":h='if(gt(iw,ih),trunc(min(480,ih)/2)*2,-2)'"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.{uuid.uuid4().hex}.tmp.mp4")

    def encode(extra_args: list[str]) -> None:
        cmd = [
            ffmpeg(), "-v", "error", "-nostdin", "-y",
            "-ss", f"{start:.3f}", "-i", str(video), "-t", f"{length:.3f}",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p",
            *extra_args,
            "-c:a", "aac",
            "-movflags", "+faststart",
            str(tmp),
        ]
        done = subprocess.run(cmd, capture_output=True)
        if done.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
            err = done.stderr.decode(errors="replace")[-300:]
            raise WatchError(f"Could not create preview clip: {err or 'ffmpeg failed'}")

    try:
        encode(["-crf", "28", "-b:a", "96k"])
        for safety in (0.88, 0.72):
            if tmp.stat().st_size < max_bytes:
                break
            target_total_bps = int((max_bytes * safety * 8) / max(length, 0.5))
            audio_bps = min(96_000, max(24_000, target_total_bps // 5))
            video_bps = max(50_000, target_total_bps - audio_bps)
            encode([
                "-b:v", str(video_bps),
                "-maxrate", str(video_bps),
                "-bufsize", str(video_bps * 2),
                "-b:a", str(audio_bps),
            ])
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return out
