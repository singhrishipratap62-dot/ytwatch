import os

import pytest

from ytwatch.youtube import WatchError, _explain, _ydl, cookies_file


def test_ydl_receives_cookiefile_when_0600(monkeypatch, tmp_path):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n")
    cookies.chmod(0o600)

    monkeypatch.setenv("YTWATCH_COOKIES", f"  {cookies}  ")
    ydl = _ydl()
    assert ydl.params["cookiefile"] == str(cookies)


def test_cookies_file_expands_user_home(monkeypatch, tmp_path):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n")
    cookies.chmod(0o600)

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("YTWATCH_COOKIES", "~/cookies.txt")
    ydl = _ydl()
    assert ydl.params["cookiefile"] == str(cookies)


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such file permissions")
@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604])
def test_refuses_cookies_file_readable_by_others(monkeypatch, tmp_path, mode):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n")
    cookies.chmod(mode)

    monkeypatch.setenv("YTWATCH_COOKIES", str(cookies))
    with pytest.raises(WatchError) as exc_info:
        _ydl()
    assert "chmod 600" in str(exc_info.value)


def test_refuses_missing_cookies_file(monkeypatch, tmp_path):
    missing = tmp_path / "missing-cookies.txt"
    monkeypatch.setenv("YTWATCH_COOKIES", str(missing))
    with pytest.raises(WatchError):
        _ydl()

    monkeypatch.setenv("YTWATCH_COOKIES", str(tmp_path))
    with pytest.raises(WatchError):
        _ydl()


def test_ydl_omits_cookiefile_when_unset_or_blank(monkeypatch):
    monkeypatch.delenv("YTWATCH_COOKIES", raising=False)
    assert cookies_file() is None
    assert "cookiefile" not in _ydl().params

    monkeypatch.setenv("YTWATCH_COOKIES", "   ")
    assert cookies_file() is None
    assert "cookiefile" not in _ydl().params


@pytest.mark.parametrize("message", [
    "ERROR: [youtube] Sign in to confirm you're not a bot.",
    "ERROR: HTTP Error 429: Too Many Requests",
    "ERROR: Video unavailable. This video is private",
    "ERROR: Sign in to confirm your age",
])
def test_explain_never_mentions_cookies(monkeypatch, message):
    monkeypatch.delenv("YTWATCH_PROXY", raising=False)
    explained = str(_explain(Exception(message))).lower()
    assert "cookie" not in explained
