import subprocess
import sys
import threading
import time

import pytest

from ytwatch import watch, youtube
from ytwatch.youtube import WatchError

VID = "aircAruvnKk"


@pytest.fixture(autouse=True)
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(watch, "CACHE", tmp_path)
    monkeypatch.setattr(watch, "PATIENCE", 0.2)
    return tmp_path


def details(**extra):
    return {"id": VID, "url": "u", "title": "T", "channel": "C", "channel_url": None, "channel_is_verified": None,
            "channel_follower_count": None, "view_count": 1234567, "like_count": None, "comment_count": 0,
            "upload_date": "20240102", "duration": 60, "description": "", "chapters": [], "links": [],
            "fetched_at": time.time(), "live_status": "not_live", "language": "en", "tracks": []} | extra


def seen(n=20):
    return {"per_part": 18, "sheets": [], "ocr": "x",
            "frames": [{"n": i + 1, "time": i * 3.0, "path": "p", "text": ["same", f"t{i}"]} for i in range(n)]}


def test_missing_stats_are_not_zero():
    text = watch.describe_info(details())
    assert "Likes: not available" in text and "Comments: 0" in text and "Views: 1,234,567" in text


def test_every_spoken_line_appears_once_across_parts():
    lines = [{"start": s, "end": s + 1, "text": f"<{s}>"} for s in range(60)]
    text = "".join(watch.timeline(details(), seen(), lines, p, 500) for p in (1, 2))
    assert all(text.count(f"<{s}>") == 1 for s in range(60))
    assert text.count("same") == 1  # unchanged screen text is not repeated


def test_slow_job_is_resumed_not_restarted():
    runs, release = [], threading.Event()

    def work(say):
        runs.append(1)
        say("busy")
        release.wait(5)
        return "result"
    with pytest.raises(watch.StillWorking, match="busy"):
        watch._job(VID, "x", work)
    release.set()
    assert watch._job(VID, "x", work) == "result" and len(runs) == 1


def test_failed_job_reports_then_can_retry():
    def fail(say):
        raise ValueError("boom")
    with pytest.raises(WatchError, match="boom"):
        watch._job(VID, "x", fail)
    assert watch._job(VID, "x", lambda say: 1) == 1


@pytest.mark.parametrize("value,expected", [("1:35", 95), ("1:02:03", 3723), (12.5, 12.5), ("0", 0)])
def test_times(value, expected):
    assert watch.seconds(value) == expected


@pytest.mark.parametrize("value", ["abc", "-5", "", "nan"])
def test_bad_times(value):
    with pytest.raises(WatchError):
        watch.seconds(value)


def test_live_streams_are_refused():
    with pytest.raises(WatchError, match="live"):
        watch._check_watchable(details(live_status="is_live"))


def test_cache_limit_removes_old_videos_only(cache, monkeypatch):
    import os
    monkeypatch.setattr(watch, "CACHE_GB", 0)
    for name in ("old", "keep"):
        (cache / name).mkdir()
        for file in ("video.mp4", "report-standard.md"):
            (cache / name / file).write_text("x")
            os.utime(cache / name / file, (0, 0))
    watch._make_room("keep")
    assert not (cache / "old/video.mp4").exists()
    assert (cache / "old/report-standard.md").exists() and (cache / "keep/video.mp4").exists()


def test_blocked_lookup_says_why_and_is_not_reused(monkeypatch):
    bot = youtube._why_unplayable([
        "[youtube] No title found in player responses; falling back to title from initial data.",
        "[youtube] Sign in to confirm you\u2019re not a bot. Use --cookies",
        "No video formats found!"])
    assert "Set up the relay" in bot
    assert youtube._why_unplayable(["[youtube] This video is unavailable"]) == "This video is unavailable"
    assert youtube._why_unplayable([]) is None

    answers = [details(duration=None, problem=bot), details(problem=None)]
    monkeypatch.setattr(youtube, "fetch_info", lambda vid: answers.pop(0))
    blocked = watch.info("aircAruvnKk")
    with pytest.raises(WatchError, match="relay"):
        watch._check_watchable(blocked)
    watch._check_watchable(watch.info("aircAruvnKk"))


def test_another_program_waits_for_the_lock(tmp_path):
    held = tmp_path / ".lock"
    code = ("import sys; from ytwatch import watch; f = open(sys.argv[1], 'w'); watch._lock(f); "
            "print('locked', flush=True); sys.stdin.readline()")
    other = subprocess.Popen([sys.executable, "-c", code, str(held)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert other.stdout.readline().strip() == "locked"
    got = threading.Event()

    def wait_for_it():
        with open(held, "w") as mine:
            watch._lock(mine)
            got.set()

    threading.Thread(target=wait_for_it, daemon=True).start()
    assert not got.wait(0.5)
    other.communicate("\n", timeout=20)
    assert got.wait(20)


def test_saved_text_survives_any_language(tmp_path):
    watch._save(tmp_path / "x.json", {"t": "हिंदी 🎬"})
    assert (tmp_path / "x.json").read_bytes().decode("utf-8")
    assert watch._load(tmp_path / "x.json") == {"t": "हिंदी 🎬"}
