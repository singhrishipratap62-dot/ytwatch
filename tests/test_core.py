import numpy as np
import pytest

from ytwatch import frames, ocr
from ytwatch.youtube import WatchError, choose_track, description_links, parse_json3, video_id


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=aircAruvnKk&t=30s", "youtu.be/aircAruvnKk?si=x", "aircAruvnKk",
    "https://youtube.com/shorts/aircAruvnKk", "https://m.youtube.com/watch?list=PL1&v=aircAruvnKk",
    "https://www.youtube.com/live/aircAruvnKk"])
def test_accepts_video_links(url):
    assert video_id(url) == "aircAruvnKk"


@pytest.mark.parametrize("url", [
    "https://evil.com/watch?v=aircAruvnKk", "https://youtube.com.evil.com/watch?v=aircAruvnKk",
    "https://www.youtube.com/@3blue1brown", "https://www.youtube.com/playlist?list=PL123", "file:///etc/passwd",
    "ftp://youtube.com/watch?v=aircAruvnKk", "https://youtu.be/../../etc", "", "http://["])
def test_refuses_everything_else(url):
    with pytest.raises(WatchError):
        video_id(url)


def test_description_links():
    text = "Code: https://github.com/a/b.\n(see https://en.wikipedia.org/wiki/X_(y))\nhttps://github.com/a/b\nwww.site.com/p, ok"
    links = description_links(text)
    assert [x["url"] for x in links] == ["https://github.com/a/b", "https://en.wikipedia.org/wiki/X_(y)", "www.site.com/p"]
    assert links[0]["context"] == "Code"


def track(kind, lang, translated=False):
    return {"kind": kind, "lang": lang, "translated": translated, "url": ""}


def test_track_choice():
    tracks = [track("uploaded", "en"), track("automatic", "hi-orig"), track("automatic", "fr", True)]
    assert choose_track(tracks, "hi")["lang"] == "hi-orig"
    assert choose_track(tracks, None)["lang"] == "hi-orig"
    assert choose_track(tracks, "hi", "en")["kind"] == "uploaded"
    assert choose_track(tracks, "hi", "fr")["translated"]
    assert choose_track(tracks, "hi", "de") is None
    assert choose_track([track("automatic", "fr", True)], None) is None
    assert choose_track([track("automatic", "en-orig"), track("uploaded", "en")], "en")["kind"] == "uploaded"


def test_captions_do_not_overlap():
    lines = parse_json3({"events": [
        {"tStartMs": 0, "dDurationMs": 5000, "segs": [{"utf8": "hello"}, {"utf8": " there"}]},
        {"tStartMs": 2000, "dDurationMs": 3000, "aAppend": 1, "segs": [{"utf8": "\n"}]},
        {"tStartMs": 2500, "dDurationMs": 3000, "segs": [{"utf8": "friend"}]}, {"tStartMs": 9}]})
    assert lines == [{"start": 0, "end": 2.5, "text": "hello there"}, {"start": 2.5, "end": 5.5, "text": "friend"}]


def slides(*lengths):
    """A video of still slides, each a different grey."""
    return np.concatenate([np.full((n, 90, 160), 40 * (i + 1), np.uint8) for i, n in enumerate(lengths)])


def test_one_frame_per_slide_taken_late():
    picks = frames.choose(slides(20, 20, 20), 50)
    assert len(picks) == 3
    assert [p // 20 for p in picks] == [0, 1, 2]
    assert all(p % 20 >= 16 for p in picks)


def test_still_picture_is_sent_once():
    assert len(frames.choose(slides(600), 50)) == 1


def test_small_change_on_a_still_screen_is_kept():
    thumbs = slides(200)
    thumbs[70:, 40:43, 20:70] = 255  # one line of text appears: 1% of the picture
    assert len(frames.choose(thumbs, 50)) == 2


def test_thinning_covers_the_whole_video():
    thumbs = np.random.default_rng(1).integers(0, 255, (1200, 90, 160), dtype=np.uint8)
    picks = frames.choose(thumbs, 30)
    assert len(picks) == 30 and picks == sorted(picks)
    assert max(np.diff([0, *picks, 1200])) < 3 * 1200 / 30


def test_one_frame_video():
    assert frames.choose(slides(1), 9) == [0]


def test_clock():
    assert [frames.clock(s) for s in (5.9, 65, 3661)] == ["00:05", "01:05", "1:01:01"]


def test_screen_links():
    assert ocr.screen_links(["go to github.com/a/b now", "x = foo.bar()", "https://x.ai"]) == ["github.com/a/b", "https://x.ai"]
