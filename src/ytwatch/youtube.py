"""Everything that talks to YouTube: link checking, stats, captions, downloads."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import yt_dlp

HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com",
         "www.youtube-nocookie.com"}
ID = re.compile(r"[A-Za-z0-9_-]{11}")


class WatchError(Exception):
    """A problem worth telling the agent about in plain words."""


from . import tools  # noqa: E402


def video_id(url: str) -> str:
    """Return the video ID, refusing anything that is not a single YouTube video."""
    url = url.strip()
    if ID.fullmatch(url):
        return url
    try:
        parsed = urlparse(url if "://" in url else "https://" + url)
        host, parts = (parsed.hostname or "").lower(), [p for p in parsed.path.split("/") if p]
    except ValueError:
        raise WatchError(f"Not a valid link: {url[:200]}") from None
    found = ""
    if host in ("youtu.be", "www.youtu.be") and parts:
        found = parts[0]
    elif host in HOSTS and parts:
        if parts[0] == "watch":
            found = parse_qs(parsed.query).get("v", [""])[0]
        elif parts[0] in ("shorts", "embed", "live", "v") and len(parts) > 1:
            found = parts[1]
    if parsed.scheme not in ("http", "https") or not ID.fullmatch(found):
        raise WatchError(f"Not a link to a single YouTube video: {url[:200]}")
    return found


_PROXY_UNREACHABLE = (
    "unable to connect to proxy",
    "cannot connect to proxy",
    "proxyerror",
    "tunnel connection failed",
    "connectionerror",
    "connectionrefusederror",
    "connection refused",
)


def proxy_url() -> str | None:
    """Return validated YTWATCH_PROXY if set, refusing non-http schemes and malformed URLs."""
    raw = os.environ.get("YTWATCH_PROXY", "").strip()
    if not raw:
        return None
    try:
        parsed = urlparse(raw)
        _ = parsed.port
    except ValueError:
        raise WatchError("Invalid YTWATCH_PROXY: expected http://user:password@host:port.") from None
    if parsed.scheme != "http":
        scheme = parsed.scheme or "missing scheme"
        raise WatchError(
            f"Unsupported YTWATCH_PROXY ({scheme}): only http:// proxies are supported (ffmpeg does not support SOCKS)."
        )
    if not parsed.hostname:
        raise WatchError("Invalid YTWATCH_PROXY: missing hostname (expected http://user:password@host:port).")
    return raw


def redact_secrets(text: str) -> str:
    """Strip proxy passwords from any error or log text."""
    raw_proxy = os.environ.get("YTWATCH_PROXY", "").strip()
    if raw_proxy:
        try:
            parsed = urlparse(raw_proxy)
            if parsed.password:
                if parsed.username:
                    text = text.replace(f"{parsed.username}:{parsed.password}@", f"{parsed.username}:***@")
                text = text.replace(raw_proxy, raw_proxy.replace(f":{parsed.password}@", ":***@"))
                if len(parsed.password) >= 4:
                    text = text.replace(parsed.password, "***")
                    decoded = unquote(parsed.password)
                    if decoded != parsed.password and len(decoded) >= 4:
                        text = text.replace(decoded, "***")
        except ValueError:
            pass
    return re.sub(r"(https?://[^:@/\s]*:)[^@/\s]+(@)", r"\1***\2", text)


def cookies_file() -> Path | None:
    """Return validated YTWATCH_COOKIES path if set, refusing missing files or shared permissions."""
    raw = os.environ.get("YTWATCH_COOKIES", "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    if not path.is_file():
        raise WatchError(f"YTWATCH_COOKIES file not found: {path}")
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise WatchError(
            f"YTWATCH_COOKIES file {path} is accessible by group or others. Run: chmod 600 {path}"
        )
    return path


class _Quiet:
    """yt-dlp must never print: stdout belongs to the MCP protocol."""

    def __init__(self):
        self.warnings: list[str] = []

    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): self.warnings.append(redact_secrets(str(msg)))
    def error(self, msg): self.warnings.append(redact_secrets(str(msg)))


def _ydl(**options) -> yt_dlp.YoutubeDL:
    ffmpeg = tools.ffmpeg()
    # yt-dlp ignores ffmpeg_location when it cuts clips, and looks only in PATH.
    folders = os.environ.get("PATH", "").split(os.pathsep)
    if os.path.dirname(ffmpeg) not in folders:
        os.environ["PATH"] = os.pathsep.join([*filter(None, folders), os.path.dirname(ffmpeg)])
    opts = {
        "quiet": True,
        "noprogress": True,
        "noplaylist": True,
        "logger": _Quiet(),
        "retries": 5,
        "concurrent_fragment_downloads": 4,
        "color": "never",
        "ffmpeg_location": ffmpeg,
        "js_runtimes": {"deno": {"path": tools.deno()}},
    }
    if proxy := proxy_url():
        opts["proxy"] = proxy
    if cookiefile := cookies_file():
        opts["cookiefile"] = str(cookiefile)
    opts.update(options)
    return yt_dlp.YoutubeDL(opts)


def _explain(error: Exception) -> WatchError:
    text = redact_secrets(re.sub(r"\x1b\[[0-9;]*m", "", str(error)).replace("ERROR: ", ""))
    lower = text.lower()
    if os.environ.get("YTWATCH_PROXY", "").strip() and (
        isinstance(error, ConnectionError) or any(marker in lower for marker in _PROXY_UNREACHABLE)
    ):
        return WatchError("Your home computer's relay is not answering. It may be asleep or off.")
    if "not a bot" in lower and os.environ.get("YTWATCH_PROXY", "").strip():
        return WatchError("YouTube refused this request even through the relay. Try again in a minute; "
                          "if it keeps happening, wait 30-60 minutes.")
    if "not a bot" in lower:
        return WatchError("YouTube is blocking this computer's internet address. Set up the relay: see 'Servers' in the README.")
    if "429" in text:
        return WatchError("YouTube is rate-limiting this computer. Wait 30-60 minutes and try again.")
    return WatchError(text[:500])


def extract(vid: str, download: bool = False, **options) -> tuple[dict, list[str]]:
    """Ask yt-dlp about a video, or download it. Returns its answer and its warnings.

    YouTube often refuses a server's request as "not a bot", even through the relay, and accepts it moments later."""
    waits = (0, 3, 8) if proxy_url() else (0,)
    for wait in waits:
        time.sleep(wait)
        log = _Quiet()
        try:
            with _ydl(logger=log, **options) as ydl:
                raw = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=download)
        except yt_dlp.utils.DownloadError as error:
            if wait == waits[-1] or "not a bot" not in str(error).lower():
                raise _explain(error) from error
        else:
            if wait == waits[-1] or raw.get("duration") or not any("not a bot" in w.lower() for w in log.warnings):
                return raw, log.warnings
    raise AssertionError("unreachable")


def _why_unplayable(warnings: list[str]) -> str | None:
    """YouTube's own reason for giving no video. yt-dlp only warns about it when stats are still wanted."""
    reasons = [w.removeprefix("[youtube] ") for w in warnings
               if w.startswith("[youtube] ") and "falling back" not in w]
    reason = next((w for w in reasons if "not a bot" in w.lower()), reasons[0] if reasons else None)
    return str(_explain(Exception(reason))) if reason else None


def fetch_info(vid: str) -> dict:
    """Stats, description, chapters and caption tracks. Downloads no video."""
    raw, warnings = extract(vid, skip_download=True, ignore_no_formats_error=True)
    keep = ["title", "channel", "channel_url", "channel_follower_count", "channel_is_verified", "view_count",
            "like_count", "comment_count", "upload_date", "duration", "description", "tags", "categories",
            "language", "live_status", "availability", "age_limit", "width", "height"]
    info = {key: raw.get(key) for key in keep}
    info["id"] = vid
    info["url"] = f"https://www.youtube.com/watch?v={vid}"
    info["chapters"] = [{"start": c["start_time"], "title": c["title"]} for c in raw.get("chapters") or []]
    info["links"] = description_links(info["description"] or "")
    info["fetched_at"] = time.time()
    info["tracks"] = _tracks(raw)
    info["problem"] = None if info["duration"] else _why_unplayable(warnings)
    return info


def description_links(text: str) -> list[dict]:
    """Every link in the description, with the words around it."""
    links, seen = [], set()
    for line in text.splitlines():
        for match in re.finditer(r"(?:https?://|www\.)[^\s<>\"'|]+", line):
            url = match.group().rstrip(".,;:!?*")
            while url.endswith((")", "]")) and url.count("(") + url.count("[") < url.count(")") + url.count("]"):
                url = url[:-1].rstrip(".,;:!?*")
            if url not in seen:
                seen.add(url)
                label = line.replace(match.group(), " ").strip(" -:|\t>()[]→👉•")
                links.append({"url": url, "context": label[:160]})
    return links


# ---------- captions ----------

def _tracks(raw: dict) -> list[dict]:
    out = []
    for kind, group in (("uploaded", raw.get("subtitles")), ("automatic", raw.get("automatic_captions"))):
        for lang, formats in (group or {}).items():
            url = next((f["url"] for f in formats if f.get("ext") == "json3"), None)
            # Automatic tracks with "tlang" are machine translations of the original.
            if url and lang != "live_chat":
                out.append({"kind": kind, "lang": lang, "url": url, "translated": "tlang=" in url})
    return out


def choose_track(tracks: list[dict], spoken: str | None, wanted: str | None = None) -> dict | None:
    """Prefer the asked-for language, then what was really spoken, then English; people before machines."""
    def matches(track, lang):
        return track["lang"].removesuffix("-orig").split("-")[0].lower() == lang.split("-")[0].lower()

    if wanted:
        options = [t for t in tracks if matches(t, wanted)]
        return min(options, key=lambda t: (t["translated"], t["kind"] != "uploaded"), default=None)
    real = [t for t in tracks if not t["translated"]]
    original = next((t["lang"].removesuffix("-orig") for t in real if t["lang"].endswith("-orig")), None)
    spoken = spoken or original

    def rank(track):
        language = 0 if spoken and matches(track, spoken) else 1 if matches(track, "en") else 2
        return language, track["kind"] != "uploaded"
    return min(real, key=rank, default=None)


def parse_json3(data: dict) -> list[dict]:
    lines = []
    for event in data.get("events", []):
        text = " ".join("".join(s.get("utf8", "") for s in event.get("segs") or []).split())
        if text:
            start = event.get("tStartMs", 0) / 1000
            lines.append({"start": start, "end": start + event.get("dDurationMs", 0) / 1000, "text": text})
    for line, following in zip(lines, lines[1:]):  # automatic captions overlap the next line
        line["end"] = max(line["start"], min(line["end"], following["start"]))
    return lines


def fetch_captions(track: dict) -> list[dict]:
    last: Exception | None = None
    for wait in (0, 2, 6):
        time.sleep(wait)
        try:
            with _ydl() as ydl:
                return parse_json3(json.loads(ydl.urlopen(track["url"]).read()))
        except Exception as error:  # network, 429 or an empty body
            last = error
    raise _explain(last)


def whisper_transcript(audio: Path, language: str | None, model: str) -> list[dict]:
    exe = shutil.which("whisper") or shutil.which("whisper", path="/opt/homebrew/bin:/usr/local/bin")
    if not exe:
        raise WatchError("This video has no captions, and Whisper is not installed to transcribe it.")
    command = [exe, str(audio), "--model", model, "--output_format", "json", "--output_dir", str(audio.parent),
               "--fp16", "False", "--verbose", "False", "--condition_on_previous_text", "False",
               # Without these, music sends Whisper into minutes of retries.
               "--temperature_increment_on_fallback", "None", "--beam_size", "1", "--best_of", "1"]
    if language:
        command += ["--language", language.split("-")[0]]
    result = audio.with_suffix(".json")
    for device in ["mps", "cpu"] if sys.platform == "darwin" else ["cpu"]:  # the Mac's GPU is several times faster
        done = subprocess.run([*command, "--device", device], capture_output=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONUTF8": "1"})
        if done.returncode == 0 and result.exists():
            break
    if done.returncode or not result.exists():
        raise WatchError("Whisper failed: " + done.stderr.strip()[-300:])
    segments = json.loads(result.read_text(encoding="utf-8"))["segments"]
    result.unlink()
    # Whisper invents words over silence and music; drop what it doubts itself.
    return [{"start": s["start"], "end": s["end"], "text": s["text"].strip()} for s in segments
            if s["text"].strip() and not (s["no_speech_prob"] > 0.6 or s["avg_logprob"] < -1.0)]


# ---------- media ----------

def download(vid: str, folder: Path, what: str) -> Path:
    """Fetch 'video' (picture only, up to 1080p), 'scan' (its smallest copy) or 'audio'."""
    existing = find_media(folder, what)
    if existing:
        return existing
    options = {"outtmpl": str(folder / f"{what}.%(ext)s")}
    if what == "video":
        options |= {"format": "bv*/b", "format_sort": ["res:1080", "fps:30", "vcodec:h264"]}
    elif what == "scan":
        options |= {"format": "bv/b", "format_sort": ["+res", "vcodec:h264"]}
    else:
        options |= {"format": "ba[abr<=80]/ba/b"}
    extract(vid, download=True, **options)
    path = find_media(folder, what)
    if not path:
        raise WatchError(f"YouTube returned no {what} file.")
    return path


def find_media(folder: Path, what: str) -> Path | None:
    return next((p for p in folder.glob(f"{what}.*") if p.suffix in (".mp4", ".webm", ".mkv", ".m4a", ".mp3")), None)
