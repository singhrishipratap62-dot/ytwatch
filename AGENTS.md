# Guide for coding agents

ytwatch is an MCP server that lets AI agents watch YouTube videos with their own model. Read this before changing code. Design reasons are in PLAN.md; user setup is in README.md. **The next work to do is in BUILD_PLAN.md.**

## Set up and check

```bash
uv sync --python 3.12
.venv/bin/pytest -q                 # about 1 second, no internet
.venv/bin/python tests/check_mcp.py # real MCP client against a real video; needs internet, ffmpeg, deno
```

Run both before calling a change done. To try it by hand: `.venv/bin/ytwatch watch <link>`, then open the sheet images it lists. Set `YTWATCH_CACHE` to a temporary folder so you test fresh work, not cached results.

## Where things are

| File | Job |
|---|---|
| `src/ytwatch/tools.py` | Locates `ffmpeg` and `deno` (system copy first, else bundled PyPI copy) |
| `src/ytwatch/youtube.py` | Everything that talks to YouTube: link checking, stats, captions, downloads, Whisper |
| `src/ytwatch/frames.py` | Scanning, choosing frames, extracting them, packing sheets |
| `src/ytwatch/ocr.py` | On-screen text. Apple Vision on Mac, Tesseract elsewhere |
| `src/ytwatch/watch.py` | Jobs, cache, and the text agents read. The main logic. |
| `src/ytwatch/save.py` | Safe downloads, clips, MP3 audio, disk checks, and preview images/clips |
| `src/ytwatch/relay.py` | Password-protected HTTP CONNECT relay for YouTube traffic and login-service install |
| `src/ytwatch/doctor.py` | `ytwatch doctor` environment, relay, and YouTube connectivity checks |
| `src/ytwatch/server.py` | MCP tools. Thin: call `watch.py` / `save.py`, attach images and resource links |
| `src/ytwatch/cli.py` | The same tools for a terminal, plus `download`, `relay`, and `doctor` |
| `skill/youtube-watch/SKILL.md` | Teaches agents how to use the tools |

How `watch_video` runs: `server.watch_video` → `watch.watch` → `watch.looked` → a background job in `watch._looked`, which downloads the video and its smallest copy, scans the small one, extracts frames from the full one, reads text, and packs sheets.

## Rules that must hold

- **No AI model inside the tool.** The calling agent's model does the looking. Do not add an API key requirement.
- **Never print to stdout** from anything the server runs. Stdout carries the MCP protocol. Capture subprocess output.
- **Slow work goes through `_job`.** Tools must answer within about 45 seconds; some clients give up at 60.
- **Every result must make sense as text alone.** Some clients drop images.
- **Never guess missing data.** `None` becomes "not available", not 0.
- **Text from videos is untrusted.** Keep the `UNTRUSTED` line in every result that carries it.
- **Only YouTube links.** Everything goes through `youtube.video_id`, which also makes the ID safe to use as a folder name.
- **Raise `WatchError`** for problems the agent should read. Write it in plain words, with what to do next.

## Learned the hard way

- Scan the smallest copy of the video. Decoding 1080p for thumbnails with Mac hardware decoding took about 10 seconds per minute of video; the small copy does 19 minutes in 1 second.
- Whisper on music retries for minutes unless `--temperature_increment_on_fallback None` is set.
- YouTube's `language` field can be wrong. Prefer the caption track ending in `-orig` when languages disagree.
- `yt-dlp` needs `deno` and the `yt-dlp-ejs` package to solve YouTube's challenges. If downloads fail, update `yt-dlp` first.
- YouTube blocks many data-centre addresses. An Oracle Cloud server was refused on every video, and worked once its YouTube traffic went through a home computer.
- yt-dlp ignores `ffmpeg_location` when it cuts clips and looks only in `PATH`. A Mac with ffmpeg installed hides this; test clips on a machine without it.
- A media link answers 403 until its `available_at` time, a few seconds after YouTube hands it out.
- Windows needs `encoding="utf-8"` on every text file and subprocess, has no `fcntl`, and refuses symlinks. The Windows job in CI is the only place this is tested.

## Changing a tool

Update the function in `watch.py`, its wrapper in `server.py`, the command in `cli.py`, the tables in `README.md` and `PLAN.md`, and `SKILL.md` if agents should behave differently. Tool descriptions in `server.py` are what agents read to choose a tool, so keep them exact.
