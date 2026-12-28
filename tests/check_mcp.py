"""Live check over real MCP: python tests/check_mcp.py  (needs the internet; not part of pytest)"""
from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ytwatch import frames
from ytwatch.tools import ffmpeg

URL = os.environ.get("YTWATCH_TEST_URL", "https://www.youtube.com/watch?v=aircAruvnKk")
SHORT_URL = os.environ.get("YTWATCH_TEST_SHORT_URL", "https://www.youtube.com/shorts/Da7Q963yO2k")
FOURK_URL = os.environ.get("YTWATCH_TEST_4K_URL", "https://www.youtube.com/watch?v=LXb3EKWsInQ")
AUDIO_URL = os.environ.get("YTWATCH_TEST_AUDIO_URL", "https://www.youtube.com/watch?v=jNQXAC9IVRw")
HINDI_URL = os.environ.get("YTWATCH_TEST_HINDI_URL", "https://www.youtube.com/watch?v=e61K5WEFBEQ")
PRIVATE_URL = os.environ.get("YTWATCH_TEST_PRIVATE_URL", "https://www.youtube.com/watch?v=badbadbad11")


def _parse_field(text: str, prefix: str) -> str | None:
    for line in text.splitlines():
        if line.startswith(prefix):
            return line[len(prefix):].strip()
    return None


def _verify_playable(path: Path) -> None:
    assert path.is_file() and path.stat().st_size > 0, f"missing or empty file: {path}"
    done = subprocess.run(
        [ffmpeg(), "-v", "error", "-nostdin", "-i", str(path), "-f", "null", "-"],
        capture_output=True,
    )
    assert done.returncode == 0, f"ffmpeg decode failed for {path}: {done.stderr.decode(errors='replace')}"
    assert not done.stdout, f"unexpected ffmpeg stdout for {path}: {done.stdout!r}"
    assert not done.stderr, f"unexpected ffmpeg stderr for {path}: {done.stderr.decode(errors='replace')}"


def _check_resource_link(result, expected_path: Path) -> None:
    links = [c for c in result.content if c.type == "resource_link"]
    assert len(links) == 1, f"expected 1 ResourceLink, got {len(links)}"
    link = links[0]
    assert str(link.uri) == expected_path.as_uri(), f"uri mismatch: {link.uri} != {expected_path.as_uri()}"
    assert link.name == expected_path.name, f"name mismatch: {link.name} != {expected_path.name}"


def _check_previews(result, text: str, *, expect_portrait: bool = False) -> None:
    images = [c for c in result.content if c.type == "image"]
    assert len(images) == 1, f"expected 1 preview image in content, got {len(images)}"

    img_str = _parse_field(text, "Preview image: ")
    clip_str = _parse_field(text, "Preview clip: ")
    assert img_str and Path(img_str).is_file(), f"missing preview image: {img_str}"
    assert clip_str and Path(clip_str).is_file(), f"missing preview clip: {clip_str}"

    clip_path = Path(clip_str)
    clip_size = clip_path.stat().st_size
    assert 0 < clip_size < 5_000_000, f"preview clip size out of bounds: {clip_size}"
    _verify_playable(clip_path)

    clip_meta = frames.probe_media(clip_path)
    cw, ch = clip_meta["width"], clip_meta["height"]
    assert cw and ch, f"could not probe preview clip dimensions: {clip_meta}"
    if expect_portrait:
        assert ch > cw, f"expected portrait preview clip, got {cw}x{ch}"
    else:
        assert cw >= ch, f"expected landscape preview clip, got {cw}x{ch}"


async def call_tool(session: ClientSession, name: str, **arguments):
    started = time.monotonic()
    while True:
        result = await session.call_tool(name, arguments)
        text = result.content[0].text
        if "Still working" not in text:
            elapsed = time.monotonic() - started
            images = [c for c in result.content if c.type == "image"]
            print(
                f"{name}: error={result.isError} time={elapsed:.1f}s "
                f"text={len(text)} images={[len(i.data) // 1024 for i in images]}KB"
            )
            return result, elapsed
        print("  ", text[:110])


async def run_watch_checks(session: ClientSession) -> None:
    await call_tool(session, "get_video_info", url=URL)
    await call_tool(session, "get_transcript", url=URL, start="1:00", end="1:30")
    r_watch, _ = await call_tool(session, "watch_video", url=URL, part=2)
    assert len(r_watch.content) == 3
    r_look1, _ = await call_tool(session, "look_at", url=URL, start="5:00", end="5:04", count=3)
    assert len(r_look1.content) == 4
    r_look2, _ = await call_tool(session, "look_at", url=URL, start="7:77")
    assert len(r_look2.content) == 2
    r_part99, _ = await call_tool(session, "watch_video", url=URL, part=99)
    assert r_part99.isError
    r_bad, _ = await call_tool(session, "get_video_info", url="https://example.com/x")
    assert r_bad.isError
    await call_tool(session, "get_report", url=URL)


async def _check_landscape_and_variants(session: ClientSession) -> None:
    # 1) Landscape at 1080p
    res, _ = await call_tool(session, "download_video", url=URL, quality="1080p")
    assert not res.isError, res.content[0].text
    text = res.content[0].text
    path_1080 = Path(_parse_field(text, "Saved: ") or "")
    _verify_playable(path_1080)
    _check_resource_link(res, path_1080)
    _check_previews(res, text, expect_portrait=False)
    meta = frames.probe_media(path_1080)
    assert (meta["width"], meta["height"]) == (1920, 1080), f"expected 1920x1080, got {meta}"
    assert "h264" in (meta["vcodec"] or "").lower(), f"expected H.264, got {meta}"
    assert "aac" in (meta["acodec"] or "").lower(), f"expected AAC, got {meta}"

    # 2) Same request twice -> second is instant
    res_repeat, elapsed_repeat = await call_tool(session, "download_video", url=URL, quality="1080p")
    assert not res_repeat.isError, res_repeat.content[0].text
    assert elapsed_repeat < 5.0, f"repeat download took too long: {elapsed_repeat:.1f}s"
    assert Path(_parse_field(res_repeat.content[0].text, "Saved: ") or "") == path_1080

    # 3) 720p then 1080p -> two distinct files
    res_720, _ = await call_tool(session, "download_video", url=URL, quality="720p")
    assert not res_720.isError, res_720.content[0].text
    path_720 = Path(_parse_field(res_720.content[0].text, "Saved: ") or "")
    assert path_720 != path_1080, "720p and 1080p should produce distinct files"
    _verify_playable(path_720)
    meta_720 = frames.probe_media(path_720)
    assert min(meta_720["width"], meta_720["height"]) == 720, f"expected 720p, got {meta_720}"

    # 4) Clip 5:00-5:10 -> ~10s duration within 1s
    res_clip, _ = await call_tool(session, "download_video", url=URL, quality="1080p", start="5:00", end="5:10")
    assert not res_clip.isError, res_clip.content[0].text
    path_clip = Path(_parse_field(res_clip.content[0].text, "Saved: ") or "")
    _verify_playable(path_clip)
    meta_clip = frames.probe_media(path_clip)
    assert abs((meta_clip["duration"] or 0) - 10.0) <= 1.0, f"expected ~10s clip, got {meta_clip}"


async def _check_short(session: ClientSession) -> None:
    res, _ = await call_tool(session, "download_video", url=SHORT_URL, quality="1080p")
    assert not res.isError, res.content[0].text
    text = res.content[0].text
    path = Path(_parse_field(text, "Saved: ") or "")
    _verify_playable(path)
    _check_resource_link(res, path)
    _check_previews(res, text, expect_portrait=True)
    meta = frames.probe_media(path)
    assert (meta["width"], meta["height"]) == (1080, 1920), f"expected 1080x1920 Short, got {meta}"


async def _check_4k(session: ClientSession) -> None:
    res, _ = await call_tool(session, "download_video", url=FOURK_URL, quality="best")
    assert not res.isError, res.content[0].text
    text = res.content[0].text
    path = Path(_parse_field(text, "Saved: ") or "")
    _verify_playable(path)
    _check_resource_link(res, path)
    _check_previews(res, text, expect_portrait=False)
    meta = frames.probe_media(path)
    assert min(meta["width"], meta["height"]) == 2160, f"expected 2160 on short side, got {meta}"


async def _check_audio(session: ClientSession) -> None:
    res, _ = await call_tool(session, "download_video", url=AUDIO_URL, quality="audio")
    assert not res.isError, res.content[0].text
    text = res.content[0].text
    path = Path(_parse_field(text, "Saved: ") or "")
    assert path.suffix.lower() == ".mp3", f"expected .mp3, got {path}"
    _verify_playable(path)
    _check_resource_link(res, path)
    assert not [c for c in res.content if c.type == "image"], "audio should not include preview image"
    assert _parse_field(text, "Preview image: ") is None
    assert _parse_field(text, "Preview clip: ") is None


async def _check_hindi(session: ClientSession) -> None:
    res, _ = await call_tool(session, "download_video", url=HINDI_URL, quality="360p", start="0:00", end="0:10")
    assert not res.isError, res.content[0].text
    path = Path(_parse_field(res.content[0].text, "Saved: ") or "")
    _verify_playable(path)
    name = path.name
    assert len(name.encode("utf-8")) <= 200, f"filename exceeds 200 bytes: {name}"
    assert any(ord(ch) > 127 for ch in name), f"expected readable Hindi characters in filename: {name}"


async def _check_private_error(session: ClientSession) -> None:
    res, _ = await call_tool(session, "download_video", url=PRIVATE_URL, quality="1080p")
    assert res.isError, "expected isError=True for private/removed video"
    assert res.content[0].text.strip(), "expected non-empty error message"


async def _check_concurrent_same_video(session: ClientSession) -> None:
    r1, r2 = await asyncio.gather(
        call_tool(session, "download_video", url=AUDIO_URL, quality="360p"),
        call_tool(session, "download_video", url=AUDIO_URL, quality="360p"),
    )
    res1, _ = r1
    res2, _ = r2
    assert not res1.isError, res1.content[0].text
    assert not res2.isError, res2.content[0].text
    p1 = Path(_parse_field(res1.content[0].text, "Saved: ") or "")
    p2 = Path(_parse_field(res2.content[0].text, "Saved: ") or "")
    assert p1 == p2, f"concurrent calls returned different paths: {p1} vs {p2}"
    _verify_playable(p1)


async def run_download_checks(session: ClientSession) -> None:
    await asyncio.gather(
        _check_landscape_and_variants(session),
        _check_short(session),
        _check_4k(session),
        _check_audio(session),
        _check_hindi(session),
        _check_private_error(session),
        _check_concurrent_same_video(session),
    )


async def main(watch_only: bool = False, downloads_only: bool = False) -> None:
    with tempfile.TemporaryDirectory(prefix="ytwatch-mcp-check-") as tmp:
        tmp_path = Path(tmp)
        env = {
            **os.environ,
            "YTWATCH_WAIT": "2",
            "YTWATCH_CACHE": str(tmp_path / "cache"),
            "YTWATCH_DOWNLOADS": str(tmp_path / "downloads"),
        }
        server = StdioServerParameters(
            command=sys.executable,
            args=["-c", "from ytwatch.server import main; main()"],
            env=env,
        )
        async with stdio_client(server) as (r, w), ClientSession(r, w) as session:
            await session.initialize()
            print("tools:", [t.name for t in (await session.list_tools()).tools])

            if not downloads_only:
                await run_watch_checks(session)
            if not watch_only:
                await run_download_checks(session)
            print("ok")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Live MCP check for ytwatch")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--watch-only", action="store_true", help="Run only watch/info/transcript checks")
    group.add_argument("--downloads-only", action="store_true", help="Run only download_video checks")
    args = parser.parse_args()
    asyncio.run(main(watch_only=args.watch_only, downloads_only=args.downloads_only))
