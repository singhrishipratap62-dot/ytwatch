import io
import sys
from types import SimpleNamespace

import pytest

from ytwatch import cli, doctor
from ytwatch.youtube import WatchError


class _FakeResponse:
    def __init__(self, data: bytes):
        self._data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, n: int = -1) -> bytes:
        return self._data if n < 0 else self._data[:n]


class _FakeYDL:
    def __init__(self, raw=None, media_bytes=b"x" * 1024, extract_err=None, open_err=None):
        self._raw = raw if raw is not None else {"url": "https://rr1.googlevideo.com/videoplayback?id=1"}
        self._media_bytes = media_bytes
        self._extract_err = extract_err
        self._open_err = open_err
        self.opened_reqs = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def extract_info(self, url, download=False):
        if self._extract_err:
            raise self._extract_err
        return self._raw

    def urlopen(self, req):
        self.opened_reqs.append(req)
        if self._open_err:
            raise self._open_err
        return _FakeResponse(self._media_bytes)


def _patch_all_ok(monkeypatch, tmp_path, ydl=None):
    dl = tmp_path / "downloads"
    dl.mkdir(exist_ok=True)
    monkeypatch.setenv("YTWATCH_DOWNLOADS", str(dl))
    monkeypatch.delenv("YTWATCH_PROXY", raising=False)

    monkeypatch.setattr(doctor.tools, "ffmpeg", lambda: "/usr/bin/ffmpeg")
    monkeypatch.setattr(doctor.tools, "deno", lambda: "/usr/bin/deno")
    monkeypatch.setattr(doctor.ocr, "engine", lambda: "Tesseract")
    monkeypatch.setattr(doctor.shutil, "which", lambda name, path=None: "/usr/bin/whisper" if name == "whisper" else None)
    monkeypatch.setattr(doctor.shutil, "disk_usage", lambda path: SimpleNamespace(total=100 * 1024**3, used=50 * 1024**3, free=50 * 1024**3))
    monkeypatch.setattr(doctor.youtube, "fetch_info", lambda vid: {"id": vid, "title": "Test Video"})
    fake_ydl = ydl or _FakeYDL()
    monkeypatch.setattr(doctor.youtube, "_ydl", lambda **kwargs: fake_ydl)
    return fake_ydl


def test_doctor_all_checks_pass(monkeypatch, tmp_path):
    fake_ydl = _patch_all_ok(monkeypatch, tmp_path)

    out, code = doctor.run_doctor()
    lines = out.splitlines()

    assert code == 0
    assert len(lines) == 11
    assert "[ok] Python:" in lines[0]
    assert "[ok] ffmpeg: /usr/bin/ffmpeg" in lines[1]
    assert "[ok] deno: /usr/bin/deno" in lines[2]
    assert "[ok] yt-dlp:" in lines[3]
    assert "[ok] Text reading (OCR): Tesseract" in lines[4]
    assert "[ok] Whisper: /usr/bin/whisper" in lines[5]
    assert "[ok] Downloads folder:" in lines[6]
    assert "[ok] Free space: 50.0 GB free" in lines[7]
    assert "[ok] Relay: not configured (direct)" in lines[8]
    assert '[ok] YouTube stats: fetched "Test Video"' in lines[9]
    assert "[ok] YouTube media: fetched 1 KB" in lines[10]
    assert fake_ydl.opened_reqs[0].headers["Range"] == f"bytes=0-{doctor.MEDIA_PROBE_BYTES - 1}"


def test_doctor_optional_checks_missing_still_pass(monkeypatch, tmp_path):
    _patch_all_ok(monkeypatch, tmp_path)
    monkeypatch.setattr(doctor.ocr, "engine", lambda: None)
    monkeypatch.setattr(doctor.shutil, "which", lambda name, path=None: None)

    out, code = doctor.run_doctor()
    assert code == 0
    assert "[warn] Text reading (OCR): none installed (optional)" in out
    assert "Fix:" in out
    assert "[warn] Whisper: not installed (optional)" in out


def test_doctor_whisper_homebrew_fallback(monkeypatch, tmp_path):
    _patch_all_ok(monkeypatch, tmp_path)

    def fake_which(name, path=None):
        if name == "whisper" and path == "/opt/homebrew/bin:/usr/local/bin":
            return "/opt/homebrew/bin/whisper"
        return None

    monkeypatch.setattr(doctor.shutil, "which", fake_which)
    out, code = doctor.run_doctor()
    assert code == 0
    assert "[ok] Whisper: /opt/homebrew/bin/whisper" in out


def test_doctor_fails_when_ffmpeg_missing(monkeypatch, tmp_path):
    _patch_all_ok(monkeypatch, tmp_path)

    def _no_ffmpeg():
        raise WatchError("ffmpeg is not installed")

    monkeypatch.setattr(doctor.tools, "ffmpeg", _no_ffmpeg)
    out, code = doctor.run_doctor()
    assert code == 1
    assert "[fail] ffmpeg: ffmpeg is not installed — Fix:" in out


def test_doctor_fails_when_disk_below_2gb(monkeypatch, tmp_path):
    _patch_all_ok(monkeypatch, tmp_path)
    monkeypatch.setattr(
        doctor.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=10 * 1024**3, used=9 * 1024**3, free=1024**3),
    )

    out, code = doctor.run_doctor()
    assert code == 1
    assert "[fail] Free space: 1.0 GB free" in out
    assert "Fix:" in out


def test_doctor_fails_when_downloads_not_writable(monkeypatch, tmp_path):
    _patch_all_ok(monkeypatch, tmp_path)

    def _fail_dir():
        raise PermissionError("Permission denied")

    monkeypatch.setattr(doctor.save, "downloads_dir", _fail_dir)
    out, code = doctor.run_doctor()
    assert code == 1
    assert "[fail] Downloads folder: Permission denied — Fix:" in out


def test_doctor_fails_when_youtube_media_blocked(monkeypatch, tmp_path):
    fake_ydl = _FakeYDL(open_err=Exception("HTTP Error 403: Forbidden"))
    _patch_all_ok(monkeypatch, tmp_path, ydl=fake_ydl)

    out, code = doctor.run_doctor()
    assert code == 1
    assert "[ok] YouTube stats:" in out
    assert "[fail] YouTube media:" in out


def test_doctor_waits_until_youtube_allows_the_media_link(monkeypatch, tmp_path):
    fmt = {"url": "https://rr1.googlevideo.com/videoplayback", "protocol": "https", "available_at": 1004}
    _patch_all_ok(monkeypatch, tmp_path, ydl=_FakeYDL(raw={"requested_formats": [fmt]}))
    waits = []
    monkeypatch.setattr(doctor.time, "time", lambda: 1000)
    monkeypatch.setattr(doctor.time, "sleep", waits.append)
    line, ok = doctor._check_youtube_media("aircAruvnKk")
    assert ok, line
    assert waits == [4]


def test_doctor_fails_when_youtube_media_empty(monkeypatch, tmp_path):
    fake_ydl = _FakeYDL(media_bytes=b"")
    _patch_all_ok(monkeypatch, tmp_path, ydl=fake_ydl)

    out, code = doctor.run_doctor()
    assert code == 1
    assert "[fail] YouTube media: received 0 bytes" in out


def test_doctor_relay_reachable_and_unreachable_without_leaking_password(monkeypatch, tmp_path):
    _patch_all_ok(monkeypatch, tmp_path)
    secret = "Sup3rS3cretRelayPw"
    monkeypatch.setenv("YTWATCH_PROXY", f"http://alice:{secret}@100.64.0.9:8888")

    # 1) Relay reachable
    class _DummySock:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(doctor.socket, "create_connection", lambda addr, timeout=5: _DummySock())
    out_ok, code_ok = doctor.run_doctor()
    assert code_ok == 0
    assert "[ok] Relay: reachable at 100.64.0.9:8888" in out_ok
    assert secret not in out_ok

    # 2) Relay unreachable + password appears in downstream error
    def _refused(addr, timeout=5):
        raise ConnectionRefusedError(f"Connection refused to http://alice:{secret}@100.64.0.9:8888")

    monkeypatch.setattr(doctor.socket, "create_connection", _refused)
    monkeypatch.setattr(
        doctor.youtube,
        "fetch_info",
        lambda vid: (_ for _ in ()).throw(Exception(f"Unable to connect to proxy http://alice:{secret}@100.64.0.9:8888")),
    )
    out_fail, code_fail = doctor.run_doctor()
    assert code_fail == 1
    assert "[fail] Relay: unreachable at 100.64.0.9:8888" in out_fail
    assert "Fix:" in out_fail
    assert secret not in out_fail
    for line in out_fail.splitlines():
        assert secret not in line


def test_doctor_python_version_check(monkeypatch, tmp_path):
    _patch_all_ok(monkeypatch, tmp_path)
    monkeypatch.setattr(doctor.sys, "version_info", SimpleNamespace(major=3, minor=10, micro=12))
    out, code = doctor.run_doctor()
    assert code == 1
    assert "[fail] Python: 3.10.12" in out


def test_cli_doctor_exits_with_returned_code(monkeypatch, capsys):
    monkeypatch.setattr(cli.doctor, "run_doctor", lambda: ("all good", 0))
    monkeypatch.setattr(sys, "argv", ["ytwatch", "doctor"])
    cli.main()
    assert capsys.readouterr().out.strip() == "all good"

    monkeypatch.setattr(cli.doctor, "run_doctor", lambda: ("something failed", 1))
    monkeypatch.setattr(sys, "argv", ["ytwatch", "doctor"])
    with pytest.raises(SystemExit) as exc_info:
        cli.main()
    assert exc_info.value.code == 1
    assert capsys.readouterr().out.strip() == "something failed"
