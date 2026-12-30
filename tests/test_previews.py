import asyncio
import subprocess
import threading
import time
from pathlib import Path

import pytest
from mcp.server.fastmcp import Image as FastMCPImage
from mcp.types import ImageContent, ResourceLink, TextContent
from PIL import Image

from ytwatch import frames, save, server, watch
from ytwatch.tools import ffmpeg

VID = "aircAruvnKk"


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    cache_dir = tmp_path / "cache"
    dl_dir = tmp_path / "downloads"
    monkeypatch.setattr(watch, "CACHE", cache_dir)
    monkeypatch.setattr(watch, "PATIENCE", 60.0)
    monkeypatch.setenv("YTWATCH_DOWNLOADS", str(dl_dir))
    monkeypatch.delenv("YTWATCH_RATE_LIMIT", raising=False)
    return tmp_path


def _make_video(path: Path, width: int, height: int, duration: float) -> Path:
    cmd = [
        ffmpeg(), "-v", "error", "-y",
        "-f", "lavfi", "-i", f"testsrc=duration={duration}:size={width}x{height}:rate=12",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def _make_audio(path: Path, duration: float) -> Path:
    cmd = [
        ffmpeg(), "-v", "error", "-y",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
        "-c:a", "libmp3lame",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def _make_details(duration: float, width: int = 1280, height: int = 720) -> dict:
    return {
        "id": VID,
        "url": f"https://www.youtube.com/watch?v={VID}",
        "title": "Preview Test Video",
        "channel": "Channel",
        "channel_url": None,
        "channel_follower_count": None,
        "channel_is_verified": None,
        "view_count": 100,
        "like_count": 10,
        "comment_count": 1,
        "upload_date": "20240101",
        "duration": duration,
        "description": "",
        "chapters": [],
        "links": [],
        "fetched_at": time.time(),
        "live_status": "not_live",
        "language": "en",
        "tracks": [],
        "width": width,
        "height": height,
    }


def _mock_ydl_with_file(monkeypatch, src_file: Path, width: int | None, height: int | None, is_audio: bool = False):
    class RealFileYDL:
        calls: list[dict] = []

        def __init__(self, opts):
            self.opts = opts
            RealFileYDL.calls.append(opts)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=True):
            probe = (
                {
                    "vcodec": "none",
                    "acodec": "mp3",
                    "requested_formats": [{"vcodec": "none", "acodec": "mp3", "filesize": src_file.stat().st_size}],
                }
                if is_audio
                else {
                    "width": width,
                    "height": height,
                    "vcodec": "avc1.640028",
                    "acodec": "mp4a.40.2",
                    "requested_formats": [
                        {"width": width, "height": height, "vcodec": "avc1.640028", "acodec": "none", "filesize": src_file.stat().st_size},
                        {"vcodec": "none", "acodec": "mp4a.40.2", "filesize": 10_000},
                    ],
                }
            )
            if not download:
                return probe
            ext = src_file.suffix.lstrip(".")
            out_path = Path(self.opts["outtmpl"].replace("%(ext)s", ext))
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(src_file.read_bytes())
            return probe

    monkeypatch.setattr(save.youtube, "_ydl", lambda **opts: RealFileYDL(opts))
    monkeypatch.setattr(save.shutil, "disk_usage", lambda p: type("DU", (), {"free": 20 * 1024**3})())
    return RealFileYDL


# ---------- Direct preview_clip & preview_sheet tests ----------


def test_short_landscape_preview_clip_and_sheet(tmp_path):
    src = _make_video(tmp_path / "short_land.mp4", 1280, 720, 4.0)
    clip_out = tmp_path / "clip.mp4"
    sheet_out = tmp_path / "sheet.jpg"

    frames.preview_clip(src, clip_out, duration=4.0)
    frames.preview_sheet(src, sheet_out, tmp_path / "frames", duration=4.0)

    assert clip_out.is_file()
    assert clip_out.stat().st_size < frames.MAX_PREVIEW_CLIP_BYTES
    meta = frames.probe_media(clip_out)
    assert 3.5 <= meta["duration"] <= 4.5
    assert meta["width"] > meta["height"]
    assert min(meta["width"], meta["height"]) == 480
    assert meta["vcodec"].startswith("h264")
    assert meta["acodec"].startswith("aac")

    # +faststart puts moov atom before mdat atom
    raw = clip_out.read_bytes()
    assert raw.index(b"moov") < raw.index(b"mdat")

    assert sheet_out.is_file()
    with Image.open(sheet_out) as img:
        assert img.width > 1000 and img.height > 500
    assert len(list((tmp_path / "frames").glob("*.jpg"))) == 9


def test_long_portrait_preview_clip_and_sheet(tmp_path):
    src = _make_video(tmp_path / "long_port.mp4", 720, 1280, 20.0)
    clip_out = tmp_path / "clip.mp4"
    sheet_out = tmp_path / "sheet.jpg"

    frames.preview_clip(src, clip_out, duration=20.0)
    frames.preview_sheet(src, sheet_out, tmp_path / "frames", duration=20.0)

    assert clip_out.is_file()
    assert clip_out.stat().st_size < frames.MAX_PREVIEW_CLIP_BYTES
    meta = frames.probe_media(clip_out)
    assert 9.5 <= meta["duration"] <= 10.5
    assert meta["height"] > meta["width"]  # portrait stays portrait!
    assert min(meta["width"], meta["height"]) == 480
    assert meta["vcodec"].startswith("h264")
    assert meta["acodec"].startswith("aac")

    assert sheet_out.is_file()
    assert len(list((tmp_path / "frames").glob("*.jpg"))) == 9


def test_preview_clip_enforces_size_cap_by_reencoding(tmp_path):
    src = _make_video(tmp_path / "cap.mp4", 1280, 720, 12.0)
    clip_out = tmp_path / "capped.mp4"
    # Force bitrate-capped re-encode with a tight limit
    frames.preview_clip(src, clip_out, duration=12.0, max_bytes=120_000)
    assert clip_out.is_file()
    assert clip_out.stat().st_size < 120_000


# ---------- save.download & server.download_video integration ----------


def test_download_video_creates_and_reuses_cached_previews(tmp_path, monkeypatch):
    src = _make_video(tmp_path / "src.mp4", 1280, 720, 12.0)
    monkeypatch.setattr(watch, "info", lambda url: _make_details(12.0, 1280, 720))
    _mock_ydl_with_file(monkeypatch, src, 1280, 720)

    res = save.download(VID, quality="720p")
    img_path = Path(res["preview_image"])
    clip_path = Path(res["preview_clip"])
    assert img_path.is_file()
    assert clip_path.is_file()
    assert clip_path.stat().st_size < frames.MAX_PREVIEW_CLIP_BYTES
    # Previews are in cache, NOT in downloads folder
    assert watch.folder(VID) in img_path.parents
    assert watch.folder(VID) in clip_path.parents
    assert save.downloads_dir() not in img_path.parents
    assert save.downloads_dir() not in clip_path.parents

    text = save.describe(res)
    assert f"Saved: {res['path']}" in text
    assert f"Preview clip: {clip_path}" in text
    assert "send the preview clip through your chat" in text
    assert "MCP cannot put a large video into a chat window" in text

    # Repeat call reuses cached previews without calling ffmpeg again
    monkeypatch.setattr(frames, "preview_sheet", lambda *a, **kw: pytest.fail("should reuse cached sheet"))
    monkeypatch.setattr(frames, "preview_clip", lambda *a, **kw: pytest.fail("should reuse cached clip"))
    res2 = save.download(VID, quality="720p")
    assert res2["already_existed"] is True
    assert res2["preview_image"] == str(img_path)
    assert res2["preview_clip"] == str(clip_path)


def test_audio_download_gets_no_previews(tmp_path, monkeypatch):
    src = _make_audio(tmp_path / "src.mp3", 6.0)
    monkeypatch.setattr(watch, "info", lambda url: _make_details(6.0))
    _mock_ydl_with_file(monkeypatch, src, None, None, is_audio=True)

    res = save.download(VID, quality="audio")
    assert res["preview_image"] is None
    assert res["preview_clip"] is None

    text = save.describe(res)
    assert "Preview clip:" not in text
    assert "Preview image:" not in text
    assert "MCP cannot put a large video" not in text

    items = server.download_video(VID, quality="audio")
    assert isinstance(items[0], str)
    assert not any(isinstance(x, FastMCPImage) for x in items)
    links = [x for x in items if isinstance(x, ResourceLink)]
    assert len(links) == 1
    assert str(links[0].uri) == Path(res["path"]).as_uri()
    assert links[0].mimeType == "audio/mpeg"


def test_server_download_video_returns_image_and_resource_link(tmp_path, monkeypatch):
    src = _make_video(tmp_path / "src.mp4", 720, 1280, 12.0)
    monkeypatch.setattr(watch, "info", lambda url: _make_details(12.0, 720, 1280))
    _mock_ydl_with_file(monkeypatch, src, 720, 1280)

    items = server.download_video(VID, quality="720p")
    assert len(items) == 3
    assert isinstance(items[0], str)
    assert isinstance(items[1], FastMCPImage)
    assert isinstance(items[2], ResourceLink)
    assert str(items[2].uri).startswith("file://")
    assert items[2].mimeType == "video/mp4"

    # Also verify full FastMCP call_tool serialization
    mcp_res = asyncio.run(server.mcp.call_tool("download_video", {"url": VID, "quality": "720p"}))
    assert isinstance(mcp_res[0], TextContent)
    assert isinstance(mcp_res[1], ImageContent)
    assert isinstance(mcp_res[2], ResourceLink)


def test_asking_again_while_previews_are_made_does_not_make_them_twice(tmp_path, monkeypatch):
    src = _make_video(tmp_path / "src.mp4", 320, 180, 2.0)
    monkeypatch.setattr(watch, "info", lambda url: _make_details(2.0, 320, 180))
    _mock_ydl_with_file(monkeypatch, src, 320, 180)
    started, finish, calls = threading.Event(), threading.Event(), []
    real = frames.preview_clip

    def slow_clip(*args, **kwargs):
        calls.append(1)
        started.set()
        assert finish.wait(30)
        return real(*args, **kwargs)

    monkeypatch.setattr(frames, "preview_clip", slow_clip)
    monkeypatch.setattr(watch, "PATIENCE", 0.05)
    with pytest.raises(watch.StillWorking):
        save.download(VID, quality="360p")
    assert started.wait(30)
    with pytest.raises(watch.StillWorking):  # the video is saved, but its previews are not ready
        save.download(VID, quality="360p")
    finish.set()
    monkeypatch.setattr(watch, "PATIENCE", 60.0)
    result = save.download(VID, quality="360p")
    assert Path(result["preview_clip"]).is_file()
    assert calls == [1]
