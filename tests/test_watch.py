import threading
import time

import pytest

from ytwatch import watch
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
