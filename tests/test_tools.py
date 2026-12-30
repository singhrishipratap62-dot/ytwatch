import os
import sys
from pathlib import Path

import pytest

from ytwatch import frames, tools, youtube
from ytwatch.youtube import WatchError


def _make_exe(directory: Path, name: str) -> Path:
    path = directory / (f"{name}.exe" if os.name == "nt" else name)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


def test_system_copy_wins(tmp_path, monkeypatch):
    sys_bin = tmp_path / "sysbin"
    sys_bin.mkdir()
    sys_ffmpeg = _make_exe(sys_bin, "ffmpeg")
    sys_deno = _make_exe(sys_bin, "deno")

    monkeypatch.setenv("PATH", str(sys_bin))
    monkeypatch.setenv("YTWATCH_CACHE", str(tmp_path / "cache"))

    assert Path(tools.ffmpeg()) == sys_ffmpeg
    assert Path(tools.deno()) == sys_deno
    assert Path(frames.ffmpeg()) == sys_ffmpeg


def test_bundled_used_when_path_is_empty(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("YTWATCH_CACHE", str(cache))

    ff = Path(tools.ffmpeg())
    assert ff.name == ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    assert ff.parent == cache / "bin"
    assert ff.exists()
    if os.name == "nt":  # a copy: Windows refuses links to most users
        return
    assert ff.is_symlink()

    # Calling again is idempotent and also recovers if the symlink points elsewhere.
    assert Path(tools.ffmpeg()) == ff
    ff.unlink()
    ff.symlink_to(tmp_path / "stale")
    assert Path(tools.ffmpeg()) == ff
    assert ff.exists()

    dn = Path(tools.deno())
    assert dn.is_file()
    assert dn.name.startswith("deno")


def test_missing_tools_raise_watch_error(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("YTWATCH_CACHE", str(tmp_path / "cache"))

    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)
    with pytest.raises(WatchError, match="ffmpeg"):
        tools.ffmpeg()

    monkeypatch.setitem(sys.modules, "deno", None)
    monkeypatch.setattr(tools, "sys", type("FakeSys", (), {"executable": str(tmp_path / "nope" / "python")})())
    with pytest.raises(WatchError, match="deno"):
        tools.deno()


def test_ydl_passes_ffmpeg_location_and_js_runtimes(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("YTWATCH_CACHE", str(tmp_path / "cache"))

    ydl = youtube._ydl()
    assert ydl.params["ffmpeg_location"] == tools.ffmpeg()
    assert ydl.params["js_runtimes"] == {"deno": {"path": tools.deno()}}


def test_yt_dlp_can_cut_clips_with_only_the_bundled_ffmpeg(tmp_path, monkeypatch):
    from yt_dlp.downloader.external import FFmpegFD
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor

    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("YTWATCH_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(FFmpegPostProcessor, "_version_cache", {None: None})
    monkeypatch.setattr(FFmpegPostProcessor, "_features_cache", {})
    youtube._ydl()
    assert FFmpegFD.available()


def test_bundled_ffmpeg_is_copied_when_links_are_refused(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("A required privilege is not held by the client")

    monkeypatch.setattr(Path, "symlink_to", refuse)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("YTWATCH_CACHE", str(tmp_path / "cache"))
    ff = Path(tools.ffmpeg())
    assert ff.stem == "ffmpeg" and ff.is_file() and not ff.is_symlink()
    before = ff.stat().st_mtime_ns
    assert Path(tools.ffmpeg()) == ff and ff.stat().st_mtime_ns == before
