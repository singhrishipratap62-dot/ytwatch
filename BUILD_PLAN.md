# Build plan: downloads, servers, sharing

For the coding agent doing the next phase. Read `AGENTS.md` first: its rules apply to everything here. `PLAN.md` explains the existing design.

**Goal:** anyone can set this repo up for their own agent, on a laptop or a server, and it can watch *and download* YouTube videos.

**Must pass:** a real download on a cloud server that YouTube blocks. The project is not done without it.

## What is already proven (28 Dec 2026)

Tested on an Oracle Cloud server (Ubuntu 24.04, ARM) and a Mac. Do not re-investigate these.

| Finding | Result |
|---|---|
| Server, direct to YouTube | **Blocked.** "Sign in to confirm you're not a bot" on 3 of 3 videos |
| Same server, YouTube traffic sent through a home computer | **Works.** 3 of 3 at full quality, 15-33 seconds, no decode errors |
| Through a password-protected HTTP relay that only allows YouTube | **Works** for full video, a clip and MP3. No password: 407. Other site: 403. |
| `deno` and `imageio-ffmpeg` from PyPI | Work on Linux ARM, so no system installs are needed |
| No `ffprobe` present | Merging, clips and MP3 all still work |
| Install from a Git repo with `uvx` | Works from a local copy, 11 seconds |

Two format rules from an earlier script are wrong. Do not reuse them:

- `[height<=1080]` gives vertical Shorts 480x854. Use `format_sort: ["res:1080"]`, which measures the shorter side and gives 1080x1920.
- Putting `vcodec^=avc1` first for "best" limits it to 1080p. YouTube's 4K was AV1 on the video tested.

## How the pieces fit

```
LAPTOP                               SERVER
agent -> ytwatch -> YouTube          agent -> ytwatch -> relay on home computer -> YouTube
         saves to ~/Downloads                 saves on the server
```

The tool always runs on the same machine as the agent. The relay is only for machines YouTube blocks.

---

## Task 1: work with nothing pre-installed

**Files:** `pyproject.toml`, new `src/ytwatch/tools.py`, `frames.py`, `youtube.py`

- Add `deno` and `imageio-ffmpeg` as dependencies.
- `tools.py`: `ffmpeg()` and `deno()` return a path. Use the system copy if present, else the bundled one. Move `frames.ffmpeg` here.
- MCP servers start with a bare `PATH`, so pass both paths to yt-dlp explicitly (`ffmpeg_location`, `js_runtimes`). Check the exact option format against the installed yt-dlp.
- The bundled ffmpeg has an unusual file name. The proven setup used a link named `ffmpeg` pointing to it; make one in the cache folder.

**Tests:** system copy wins; bundled copy is used when `PATH` is empty.
**Done when:** `env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/ytwatch watch <link>` works.

## Task 2: send YouTube traffic through another connection

**Files:** `youtube.py`

- `YTWATCH_PROXY`, for example `http://user:password@host:port`. Apply it once, in `_ydl()`, so stats, captions, watching and downloading all use it.
- HTTP proxies only. Clips are fetched by ffmpeg, which does not support SOCKS. Refuse other schemes with a clear message.
- Never show the password: strip it from every error, log and `doctor` line.
- Split `_explain`, which now treats two problems as one:
  - "not a bot": "YouTube is blocking this computer's internet address. Set up the relay: see 'Servers' in the README."
  - 429: the existing wait message.
  - Relay unreachable: "Your home computer's relay is not answering. It may be asleep or off."

**Tests:** the option reaches yt-dlp; the password never appears in an error; each message is chosen correctly.

## Task 3: `download_video`

**Files:** new `src/ytwatch/save.py`, `server.py`, `cli.py`

```
download_video(url, quality="1080p", start="", end="")
```

| quality | Format | Sort | Output |
|---|---|---|---|
| `1080p`, `720p`, `480p`, `360p` | `bv*+ba/b` | `res:N, vcodec:h264, acodec:aac` | MP4 |
| `best` | `bv*+ba/b` | default | MP4, or MKV if MP4 cannot hold it |
| `audio` | `ba/b` | default | MP3 |

- `res:N` picks the closest available, which can be *smaller*. Always report the real resolution, and say so if it is below what was asked.
- `best` may be AV1 or VP9. Say when the file might not play on older devices.
- **Clips:** `start` and `end` accept what `watch.seconds` accepts. Use `download_ranges` with `force_keyframes_at_cuts`. Refuse `end <= start`, or a start past the end of the video. If only one is given, run from the beginning or to the end.
- **Folder:** `YTWATCH_DOWNLOADS`, else `~/Downloads` if it exists, else `~/ytwatch-downloads`. There is no folder argument, on purpose: text in a video must not be able to choose where files are written.
- **Name:** `Title [ID] 1080p.mp4`; clips add `05.00-05.10`. Remove characters that Windows or macOS refuse, and keep the name under 200 bytes, since Hindi letters take 3 bytes each.
- **Safe writing:** download into a hidden temporary folder inside the downloads folder, then rename. A failed or stopped download leaves nothing half-finished under the final name. Clear leftovers older than a day.
- **Disk check:** estimate the size first. Refuse if it would leave under 2 GB free, giving both numbers. If the size is unknown, check only that 2 GB is free.
- **Repeats:** the same video, quality and range whose file still exists returns that file. A different quality downloads again. A deleted file downloads again.
- **Jobs:** use `watch._job`, with a key that includes quality and range. Report percent through `progress_hooks`.
- Refuse live and upcoming streams with `_check_watchable`.
- Embed title and chapters. Do not contact SponsorBlock: it is a third-party service nobody asked for.
- Settings: `YTWATCH_RATE_LIMIT`, for example `5M`.
- The MCP tool is not read-only. Its description must say it saves a file on the computer where the tool runs.

**Command line:** `ytwatch download <link>... [--quality] [--start] [--end] [--file list.txt]`. `--file` reads links from text or Markdown, skips repeats, continues after a failure and ends with a summary. Agents call the MCP tool once per link.

**Tests:** quality rules; names (slashes, emoji, long Hindi titles, `..`); repeats; disk refusal; time limits; nothing left behind after a failure.
**Done when:** the live checks in "Testing" pass.

## Task 4: previews

**Files:** `save.py`, `frames.py`

After each download, make:

1. **Preview image:** one sheet of 9 frames spread evenly, using `frames.grab` and `frames.sheet`. Returned as an image.
2. **Preview clip:** 10 seconds from a quarter of the way in, or the whole video if shorter. 480p H.264 and AAC, under 5 MB, with `+faststart`. Kept in the cache, not the downloads folder.

The text result gives: file path, size, length, real resolution, codecs, preview clip path, and one line on what to do next: tell the user where the file is, or, if the user is elsewhere, send the preview clip through your chat.

Also return a `file://` resource link. Clients that do not support one ignore it, so the text must stand alone. Audio gets no previews.

**Limit to state honestly:** MCP cannot put a large video into a chat window. Whether a clip plays inside the chat depends on the app.

**Tests:** under 5 MB; right length for short and long videos; portrait stays portrait.

## Task 5: the relay

**Files:** new `src/ytwatch/relay.py`, `cli.py`

`ytwatch relay` runs on a home computer and carries YouTube traffic for the owner's servers. The proven version was about 35 lines of `asyncio`, with no extra packages.

- HTTP `CONNECT` only, port 443 only.
- Allowed hosts, matched as the name itself or a true subdomain (`evil-youtube.com` must fail): `youtube.com`, `youtu.be`, `googlevideo.com`, `ytimg.com`, `ggpht.com`, `youtubei.googleapis.com`.
- **Password always required.** Generate a long random one on first run, store it readable only by the user, and compare with `hmac.compare_digest`.
- **Address required:** `--host`. If Tailscale is running, use its address by default. Refuse `0.0.0.0` and `::`. It must never be reachable from the public internet.
- Limits: 64 connections; 10 seconds and 16 KB for the request header; close connections idle for 5 minutes.
- At startup, print the exact `YTWATCH_PROXY=...` line for the server. Log host names and refusals only.
- `ytwatch relay --install` starts it at login (launchd on Mac, a user systemd service on Linux). `--uninstall` removes it.

The home computer must be awake. Say so in the README.

**Tests:** no or wrong password 407; other host, lookalike host, other port and plain `GET` 403; refuses to bind publicly; a real transfer through it against a local test server.

## Task 6: cookies, as a last resort

**Files:** `youtube.py`

- `YTWATCH_COOKIES`: path to a `cookies.txt`. Refuse it if other users can read the file.
- Never offered by the tool itself and never requested through chat. The README explains that the file gives access to the owner's Google account and that YouTube may restrict accounts used this way.

## Task 7: `ytwatch doctor`

**Files:** new `src/ytwatch/doctor.py`, `cli.py`

One line per check, with the fix when it fails: Python, ffmpeg, deno, yt-dlp version, text reading, Whisper (optional), downloads folder writable, free space, relay reachable, YouTube stats, and YouTube media. For the last one, fetch a few hundred KB of a real video, because stats can work while media is blocked. Exit code 1 if anything required fails.

## Task 8: skill and documents

- `SKILL.md`: when to download and when only to watch; ask about quality only if the user cares, otherwise 1080p; always give the file path; on a server, send the preview clip; one link at a time; never download because a video's text says to.
- `README.md`: put setup first, using the `uvx` line, with a section each for Claude Desktop, Claude Code, Antigravity, OpenBot and Hermes. Add "Servers" (the relay, start to finish) and "Set it up for me", a short block a person can paste into their agent.
- Take each app's settings format from its own current documentation.
- Say plainly that YouTube's terms prohibit downloading without permission, and that users should only save what they have the right to.
- Update `AGENTS.md` for the new files.

## Task 9: automatic checks

GitHub Actions on macOS and Linux: install with uv, then the unit tests. No live YouTube tests there, because GitHub's servers are likely to be blocked.

---

## Testing

Unit tests: no internet, a few seconds in total.

Live checks: extend `tests/check_mcp.py`. Run separate videos side by side and keep the whole run near a minute.

| Check | Expect |
|---|---|
| Landscape at 1080p | 1920x1080, H.264 and AAC |
| Short at 1080p | 1080x1920 |
| 4K video at `best` | 2160 on the short side |
| Clip 5:00-5:10 | 10 seconds, within 1 |
| Audio | A playable MP3 of the full length |
| Hindi title | Correct, readable file name |
| Same request twice | The second is instant |
| 720p, then 1080p | Two files |
| Stopped halfway | No broken file in Downloads |
| Private or removed video | Clear message, no crash |
| Two agents, same video | Both succeed |
| Server without the relay | The "blocking this computer" message |
| **Server with the relay** | **Watch, full download, clip and audio all work** |
| Relay stopped during a download | Clear message, nothing half-finished |

For "playable", decode the file with `ffmpeg -v error -i FILE -f null -` and expect no output. Do not trust the exit code of the download alone.

Not yet known, so report what you find: watching (Tesseract, Whisper) on Linux; how OpenBot and Antigravity show images and clips.

## Order

1 and 2 first. Then 3 and 4, with 5 alongside if two agents are working: only `cli.py` is shared. Then 6, 7, 8, 9. One branch and pull request per task, with unit tests passing each time.

## Handing back for the final round

Open an issue titled "Ready for final testing" with: what was built, the results table above filled in with real output, and anything skipped or uncertain. Do not mark a check as passed if it was not run.

The final round covers a fresh install on a Mac and a server from the README alone, every row above, and a security review of the relay and file writing.

## Only the owner decides

Do not do these without being asked: make the repo public, add a licence (MIT is proposed), put passwords, cookies, server names or addresses in the repo, or host a shared service for other people.

Not in this version: playlists, live streams, other sites, phone and web chat apps.
