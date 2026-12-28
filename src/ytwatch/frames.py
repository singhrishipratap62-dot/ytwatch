"""Choosing, extracting and packing the frames worth looking at."""

from __future__ import annotations

import math
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .youtube import WatchError

RATE = 2             # thumbnails scanned per second
SMALL = (160, 90)
NEW_SCENE = 0.08     # share of the picture that must change to start a new scene
SAME = 0.001         # below this, two frames are the same picture
LONGEST = 30         # seconds before a long scene is split


def ffmpeg() -> str:
    exe = shutil.which("ffmpeg") or shutil.which("ffmpeg", path="/opt/homebrew/bin:/usr/local/bin")
    if not exe:
        raise WatchError("ffmpeg is not installed. On a Mac: brew install ffmpeg")
    return exe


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
