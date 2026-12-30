import os
import sys
import time
from pathlib import Path

import pytest

from ytwatch import cli, save, server, watch
from ytwatch.youtube import WatchError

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


def make_details(**extra):
    return {
        "id": VID,
        "url": f"https://www.youtube.com/watch?v={VID}",
        "title": "Test Video Title",
        "channel": "Channel",
        "channel_url": None,
        "channel_follower_count": None,
        "channel_is_verified": None,
        "view_count": 100,
        "like_count": 10,
        "comment_count": 1,
        "upload_date": "20240101",
        "duration": 600.0,
        "description": "",
        "chapters": [],
        "links": [],
        "fetched_at": time.time(),
        "live_status": "not_live",
        "language": "en",
        "tracks": [],
        "width": 1920,
        "height": 1080,
    } | extra


class FakeYDL:
    """Mock yt_dlp.YoutubeDL capturing options and writing a fake output file."""

    calls: list[dict] = []
    probe_data: dict = {}
    fail_on_download: Exception | None = None

    def __init__(self, opts):
        self.opts = opts
        FakeYDL.calls.append(opts)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def extract_info(self, url, download=True):
        if not download:
            return FakeYDL.probe_data
        if FakeYDL.fail_on_download:
            raise FakeYDL.fail_on_download
        for hook in self.opts.get("progress_hooks", []):
            hook({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100})
            hook({"status": "finished"})
        outtmpl = self.opts["outtmpl"]
        ext = "mp3" if any(pp.get("key") == "FFmpegExtractAudio" for pp in self.opts.get("postprocessors", [])) else "mp4"
        out_path = Path(outtmpl.replace("%(ext)s", ext))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"fake-media-bytes" * 100)
        return FakeYDL.probe_data


@pytest.fixture
def mock_ydl(monkeypatch):
    FakeYDL.calls = []
    FakeYDL.probe_data = {
        "width": 1920,
        "height": 1080,
        "vcodec": "avc1.640028",
        "acodec": "mp4a.40.2",
        "requested_formats": [
            {"width": 1920, "height": 1080, "vcodec": "avc1.640028", "acodec": "none", "filesize": 10_000_000},
            {"vcodec": "none", "acodec": "mp4a.40.2", "filesize": 2_000_000},
        ],
    }
    FakeYDL.fail_on_download = None
    monkeypatch.setattr(save.youtube, "_ydl", lambda **opts: FakeYDL(opts))
    monkeypatch.setattr(save.shutil, "disk_usage", lambda p: type("DU", (), {"free": 20 * 1024**3})())
    return FakeYDL


# ---------- Quality rules ----------

@pytest.mark.parametrize("quality,height", [("1080p", 1080), ("720p", 720), ("480p", 480), ("360p", 360)])
def test_standard_quality_options(quality, height):
    opts = save._format_options(quality)
    assert opts["format"] == "bv*+ba/b"
    assert opts["format_sort"] == [f"res:{height}", "vcodec:h264", "acodec:aac"]
    assert opts["merge_output_format"] == "mp4"
    assert {"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": True} in opts["postprocessors"]
    assert "sponsorblock" not in str(opts).lower()


def test_best_and_audio_quality_options():
    best = save._format_options("best")
    assert best["format"] == "bv*+ba/b"
    assert "format_sort" not in best
    assert best["merge_output_format"] == "mp4/mkv"

    audio = save._format_options("audio")
    assert audio["format"] == "ba/b"
    assert "format_sort" not in audio
    assert audio["postprocessors"][0] == {"key": "FFmpegExtractAudio", "preferredcodec": "mp3"}
    assert audio["postprocessors"][1] == {"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": True}


def test_invalid_quality_refused():
    with pytest.raises(WatchError, match="Unsupported quality"):
        save.download(VID, quality="4k")


def test_lower_resolution_and_av1_notes(monkeypatch, mock_ydl):
    monkeypatch.setattr(watch, "info", lambda url: make_details())
    mock_ydl.probe_data["requested_formats"][0].update({"width": 1280, "height": 720})
    res = save.download(VID, quality="1080p")
    assert any("1280x720" in n for n in res["notes"])

    mock_ydl.probe_data["requested_formats"][0].update({"width": 3840, "height": 2160, "vcodec": "av01.0.12M.08"})
    res_best = save.download(VID, quality="best")
    assert any("older devices" in n for n in res_best["notes"])


# ---------- Filename sanitization ----------

@pytest.mark.parametrize("title", [
    'A/B\\C:D*E?F"G<H>I|J',
    "../../etc/passwd",
    "...leading and trailing...",
    "hello\x00\x1fworld",
    "🔥🚀✨ Test Emoji Title 🎬",
    "यह एक बहुत ही लंबा हिंदी शीर्षक है जो दो सौ बाइट्स से अधिक हो सकता है जब इसे फ़ाइल नाम के रूप में सहेजा जाता है और इसे सुरक्षित रूप से काटा जाना चाहिए",
])
def test_filename_sanitization_and_byte_limit(title):
    name = save.build_filename(title, VID, "1080p", "mp4", "05.00-05.10")
    assert len(name.encode("utf-8")) < 200
    name.encode("utf-8").decode("utf-8")  # valid UTF-8
    for bad in '<>:"/\\|?*\x00':
        assert bad not in name
    assert ".." not in name
    assert not name.startswith((".", " "))
    assert name.endswith(f"[{VID}] 1080p 05.00-05.10.mp4")


# ---------- Folder selection ----------

def test_downloads_dir_priority(tmp_path, monkeypatch):
    custom = tmp_path / "custom_dl"
    monkeypatch.setenv("YTWATCH_DOWNLOADS", str(custom))
    assert save.downloads_dir() == custom
    assert custom.is_dir()

    monkeypatch.delenv("YTWATCH_DOWNLOADS")
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    assert save.downloads_dir() == fake_home / "ytwatch-downloads"

    (fake_home / "Downloads").mkdir()
    assert save.downloads_dir() == fake_home / "Downloads"


# ---------- Repeats ----------

def test_repeat_skips_download_and_different_quality_redownloads(monkeypatch, mock_ydl):
    monkeypatch.setattr(watch, "info", lambda url: make_details())
    first = save.download(VID, quality="720p")
    assert not first["already_existed"]
    assert len(mock_ydl.calls) == 2  # probe + download

    second = save.download(VID, quality="720p")
    assert second["already_existed"]
    assert second["path"] == first["path"]
    assert len(mock_ydl.calls) == 2  # no extra yt-dlp calls

    third = save.download(VID, quality="1080p")
    assert not third["already_existed"]
    assert third["path"] != first["path"]
    assert len(mock_ydl.calls) == 4

    Path(first["path"]).unlink()
    fourth = save.download(VID, quality="720p")
    assert not fourth["already_existed"]


# ---------- Disk check ----------

def test_disk_check_refuses_when_insufficient(monkeypatch, mock_ydl):
    monkeypatch.setattr(watch, "info", lambda url: make_details())
    # 2.5 GB free, ~1 GB download -> leaves 1.5 GB (< 2 GB)
    monkeypatch.setattr(save.shutil, "disk_usage", lambda p: type("DU", (), {"free": int(2.5 * 1024**3)})())
    mock_ydl.probe_data["requested_formats"][0]["filesize"] = int(1.0 * 1024**3)
    with pytest.raises(WatchError, match="Not enough disk space"):
        save.download(VID, quality="1080p")

    # Unknown size, 1.5 GB free -> refused
    mock_ydl.probe_data = {"requested_formats": [{}]}
    monkeypatch.setattr(save.shutil, "disk_usage", lambda p: type("DU", (), {"free": int(1.5 * 1024**3)})())
    with pytest.raises(WatchError, match="Not enough disk space"):
        save.download(VID, quality="1080p")


# ---------- Clips & time limits ----------

def test_clip_time_validation_and_options(monkeypatch, mock_ydl):
    monkeypatch.setattr(watch, "info", lambda url: make_details(duration=300.0))

    with pytest.raises(WatchError, match="after start time"):
        save.download(VID, start="2:00", end="1:00")

    with pytest.raises(WatchError, match="after start time"):
        save.download(VID, start="1:00", end="1:00")

    with pytest.raises(WatchError, match="past the end"):
        save.download(VID, start="6:00", end="7:00")

    res = save.download(VID, start="1:00")
    assert res["start"] == 60.0 and res["end"] == 300.0
    assert "01.00-05.00" in res["path"]
    dl_opts = mock_ydl.calls[-1]
    assert dl_opts.get("force_keyframes_at_cuts") is True
    assert callable(dl_opts.get("download_ranges"))

    res2 = save.download(VID, end="0:30")
    assert res2["start"] == 0.0 and res2["end"] == 30.0
    assert "00.00-00.30" in res2["path"]


# ---------- Live stream & failure cleanup ----------

def test_live_stream_refused(monkeypatch):
    monkeypatch.setattr(watch, "info", lambda url: make_details(live_status="is_live"))
    with pytest.raises(WatchError, match="live"):
        save.download(VID)


def test_failure_leaves_nothing_behind(monkeypatch, mock_ydl):
    monkeypatch.setattr(watch, "info", lambda url: make_details())
    mock_ydl.fail_on_download = RuntimeError("network died")
    with pytest.raises(WatchError, match="network died"):
        save.download(VID, quality="1080p")
    dl_dir = save.downloads_dir()
    assert list(dl_dir.glob("*.mp4")) == []
    tmp_root = dl_dir / save.TMP_DIR_NAME
    assert not tmp_root.exists() or list(tmp_root.iterdir()) == []


def test_old_tmp_dirs_cleaned_up(tmp_path):
    tmp_root = tmp_path / save.TMP_DIR_NAME
    old_dir = tmp_root / "old"
    new_dir = tmp_root / "new"
    old_dir.mkdir(parents=True)
    new_dir.mkdir(parents=True)
    old_time = time.time() - save.TMP_MAX_AGE - 100
    os.utime(old_dir, (old_time, old_time))
    save._cleanup_old_tmp(tmp_root)
    assert not old_dir.exists()
    assert new_dir.exists()


# ---------- Rate limit ----------

def test_rate_limit_parsing_and_passing(monkeypatch, mock_ydl):
    monkeypatch.setattr(watch, "info", lambda url: make_details())
    monkeypatch.setenv("YTWATCH_RATE_LIMIT", "5M")
    save.download(VID)
    assert mock_ydl.calls[-1]["ratelimit"] == 5 * 1024 * 1024

    monkeypatch.setenv("YTWATCH_RATE_LIMIT", "bad")
    with pytest.raises(WatchError, match="YTWATCH_RATE_LIMIT"):
        save.download(VID)


# ---------- Server tool & CLI --file ----------

def test_server_tool_registered():
    tools = {t.name: t for t in server.mcp._tool_manager.list_tools()}
    assert "download_video" in tools
    tool = tools["download_video"]
    assert tool.annotations.readOnlyHint is False
    assert "computer where this tool runs" in tool.description


def test_cli_file_parsing_and_summary(tmp_path, monkeypatch, capsys):
    md = tmp_path / "list.md"
    md.write_text(
        "# Videos\n"
        "- [First](https://www.youtube.com/watch?v=aircAruvnKk)\n"
        "- Repeat: https://youtu.be/aircAruvnKk\n"
        "- [Second](https://www.youtube.com/watch?v=dQw4w9WgXcQ)\n"
        "- Ignore: https://example.com/not-youtube\n"
        "- Broken: https://www.youtube.com/watch?v=badbadbad11\n",
        encoding="utf-8",
    )

    def fake_download(url, quality="1080p", start="", end=""):
        vid = save.youtube.video_id(url)
        if vid == "badbadbad11":
            raise WatchError("Video unavailable")
        return {
            "id": vid,
            "title": "T",
            "path": f"/tmp/{vid}.mp4",
            "size": 1024,
            "duration": 60,
            "quality": quality,
            "width": 1920,
            "height": 1080,
            "vcodec": "h264",
            "acodec": "aac",
            "notes": [],
            "already_existed": vid == "dQw4w9WgXcQ",
        }

    monkeypatch.setattr(save, "download", fake_download)
    monkeypatch.setattr(sys, "argv", ["ytwatch", "download", "--file", str(md)])
    cli.main()
    out = capsys.readouterr()
    assert "1 downloaded, 1 already existed, 1 failed, 1 duplicate(s) skipped." in out.out
    assert "Video unavailable" in out.err
