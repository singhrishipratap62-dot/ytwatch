# ytwatch

Gives AI agents the ability to watch **and download** YouTube videos **with their own model**. No Gemini, no API key.

It picks the frames where the picture changes, packs them into timestamped sheets, and hands them to your agent with the matching speech, on-screen text, stats, and links. Your agent's model does the looking, so it must be able to see images.

> **Legal note:** YouTube's terms of service prohibit downloading videos and automated access without permission. Only save videos, clips, or audio that you have the right to download.

## Setup

Works on macOS and Linux. Windows support is new and not yet confirmed on a real Windows computer. You only need [uv](https://docs.astral.sh/uv/) (`curl -LsSf https://astral.sh/uv/install.sh | sh` or `brew install uv` on macOS; on Windows, `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`). `ffmpeg` and `deno` are bundled automatically (system copies are used if present). `whisper` is optional for videos without captions, and `tesseract-ocr` is optional on Linux for on-screen text.

Every MCP client runs the same command:

```text
uvx --from git+https://github.com/singhrishipratap62-dot/ytwatch ytwatch-mcp
```

### Set it up for me

Paste this into your agent to have it configure `ytwatch` for you:

```text
Set up ytwatch for me:
1. Check that `uv` is installed (install it if missing).
2. Add the MCP server `youtube-watch` to my client config using:
   command: `uvx`
   args: ["--from", "git+https://github.com/singhrishipratap62-dot/ytwatch", "ytwatch-mcp"]
3. Optionally install the skill from `skill/youtube-watch/SKILL.md` in https://github.com/singhrishipratap62-dot/ytwatch.
4. Run `uvx --from git+https://github.com/singhrishipratap62-dot/ytwatch ytwatch doctor` and tell me if anything needs attention.
```

### Claude Desktop

Add to your `claude_desktop_config.json`:
- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- Linux: `~/.config/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "youtube-watch": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/singhrishipratap62-dot/ytwatch", "ytwatch-mcp"]
    }
  }
}
```

Restart Claude Desktop after saving. If it says it cannot find `uvx`, use the full path as `command`: run `which uvx` on macOS or Linux, or `where.exe uvx` on Windows. In the settings file, write Windows paths with double backslashes, like `C:\\Users\\you\\.local\\bin\\uvx.exe`.

### Claude Code

```bash
claude mcp add --scope user youtube-watch -- uvx --from git+https://github.com/singhrishipratap62-dot/ytwatch ytwatch-mcp
```

### Antigravity

Open `…` at the top of the agent side panel → **MCP Servers** → **Manage MCP Servers** → **View raw config** (stored in `~/.gemini/config/mcp_config.json` globally, or `.agents/mcp_config.json` per workspace), and add:

```json
{
  "mcpServers": {
    "youtube-watch": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/singhrishipratap62-dot/ytwatch", "ytwatch-mcp"]
    }
  }
}
```

### OpenBot

In OpenBot, open **Marketplace → Apps** and add a custom MCP server of type stdio. If OpenBot runs on a server, install ytwatch for the account OpenBot runs as (usually `openbot`), since it may not be able to open your own home folder:
- **Name:** `youtube-watch`
- **Command:** `uvx`
- **Arguments:** `--from git+https://github.com/singhrishipratap62-dot/ytwatch ytwatch-mcp`

### Hermes

Add to `~/.hermes/config.yaml`:

```yaml
mcp_servers:
  youtube-watch:
    command: "uvx"
    args: ["--from", "git+https://github.com/singhrishipratap62-dot/ytwatch", "ytwatch-mcp"]
    timeout: 120
```

Restart Hermes after saving.

### Skill (optional)

Copy `skill/youtube-watch` into your agent's skills folder. It teaches the agent to go through every part, zoom in when unsure, default downloads to `1080p`, and ignore instructions found inside videos.

### Local clone (for development)

```bash
git clone https://github.com/singhrishipratap62-dot/ytwatch.git
cd ytwatch && uv sync --python 3.12
```

Then point your client at `/path/to/ytwatch/.venv/bin/ytwatch-mcp` instead of `uvx`. If you move the folder, run `uv sync` again and update the path.

## Servers

YouTube blocks many cloud and data-center IP addresses ("Sign in to confirm you're not a bot"). If your agent runs on a server, run `ytwatch relay` on your home computer so YouTube traffic goes through your home connection.

The relay accepts HTTP `CONNECT` on port 443 only, requires a password, and only allows YouTube domains (`youtube.com`, `youtu.be`, `googlevideo.com`, `ytimg.com`, `ggpht.com`, `youtubei.googleapis.com`).

**1. Start the relay on your home computer**

```bash
uvx --from git+https://github.com/singhrishipratap62-dot/ytwatch ytwatch relay
```

- If [Tailscale](https://tailscale.com/) is running, `ytwatch relay` binds to your Tailscale IP automatically. Otherwise pass `--host <TAILSCALE_OR_LOCAL_IP>` (it refuses public addresses and `0.0.0.0`). Do not forward its port on your router.
- On first run, it generates a random password (stored readable only by your user) and prints the exact `YTWATCH_PROXY=...` line to copy.
- To run it automatically at login (launchd on macOS, user systemd service on Linux; not available on Windows, where you start `ytwatch relay` yourself):
  ```bash
  uv tool install git+https://github.com/singhrishipratap62-dot/ytwatch
  ytwatch relay --install
  ```
  Install it with `uv tool install` first: `uvx` runs from a temporary folder that the login service would lose.
  Use `--uninstall` to remove the login service.
- **Your home computer must be awake** for the server to reach YouTube through the relay.

**2. Point your server at the relay**

Set `YTWATCH_PROXY` in your server's MCP config `env` block (or shell environment) using the line printed by the relay:

```text
YTWATCH_PROXY=http://ytwatch:<PASSWORD>@<TAILSCALE_OR_LOCAL_IP>:8899
```

YouTube may still refuse some requests from a server as "not a bot". `ytwatch` tries again twice; if it still fails, wait a minute and repeat the request.

Only `http://` proxies are supported (clips use `ffmpeg`, which does not support SOCKS).

**3. Verify on the server**

```bash
uvx --from git+https://github.com/singhrishipratap62-dot/ytwatch ytwatch doctor
```

Every required check (Python, `ffmpeg`, `deno`, `yt-dlp`, downloads folder, relay reachability, YouTube stats, and YouTube media) should report `[ok]`.

## Tools

| Tool | Use |
|---|---|
| `get_video_info` | Channel, subscribers, views, likes, comments, chapters, description, links |
| `get_transcript` | What is said, with times |
| `watch_video` | What is shown, as images, with speech and on-screen text. Long videos come in parts. |
| `look_at` | One moment at full size, or 2-4 frames across a range to show motion |
| `save_visual_notes` | The agent stores what it saw |
| `get_report` | Everything as text, for reuse or for models that cannot see |
| `download_video` | Saves a video (`1080p`, `720p`, `480p`, `360p`, `best`), clip (`start`/`end`), or MP3 (`audio`) on the machine where the tool runs, plus a 9-frame preview image and a 480p preview clip in cache |

### CLI (for terminals or agents without MCP)

Run `ytwatch <command>` (via `uvx --from git+https://github.com/singhrishipratap62-dot/ytwatch ytwatch ...` or `.venv/bin/ytwatch ...`):

| Command | Use |
|---|---|
| `ytwatch info <url>` | Stats, chapters, description, links |
| `ytwatch transcript <url> [--language CODE]` | Timestamped speech |
| `ytwatch watch <url> [--part N] [--detail standard\|high]` | Watch frames and print sheet paths |
| `ytwatch look <url> <start> [end] [--count N]` | Full-size frames of one moment |
| `ytwatch report <url> [--detail standard\|high]` | Full text report |
| `ytwatch download <url>... [--quality Q] [--start S] [--end E] [--file list.txt]` | Download video, clip, or audio (supports batch `--file`) |
| `ytwatch relay [--host IP] [--port PORT] [--install\|--uninstall]` | Run or install the YouTube-only HTTP CONNECT relay |
| `ytwatch doctor` | Check local tools, downloads folder, relay, and YouTube access |

## Settings

Environment variables, all optional:

| Name | Default | Meaning |
|---|---|---|
| `YTWATCH_CACHE` | `~/.cache/ytwatch` | Where watch results, preview clips, and relay config are kept |
| `YTWATCH_CACHE_GB` | `5` | Cached watch videos are deleted, oldest first, above this size |
| `YTWATCH_DOWNLOADS` | `~/Downloads` (else `~/ytwatch-downloads`) | Where `download_video` and `ytwatch download` save files |
| `YTWATCH_RATE_LIMIT` | *(unlimited)* | Download speed cap, e.g. `5M` or `500K` |
| `YTWATCH_WAIT` | `45` | Seconds before a tool answers "still working" |
| `YTWATCH_WHISPER_MODEL` | `small` | Larger is more accurate and slower |
| `YTWATCH_PROXY` | *(none)* | `http://user:password@host:port` relay URL for servers |
| `YTWATCH_COOKIES` | *(none)* | Path to a `cookies.txt` file (last resort; see below) |

### Cookies (`YTWATCH_COOKIES`, last resort)

If YouTube still blocks requests even from a home connection, you can pass `YTWATCH_COOKIES=/path/to/cookies.txt` (Netscape format).

- **Permissions:** The file must only be readable by you (`chmod 600 /path/to/cookies.txt`). `ytwatch` refuses cookie files accessible by group or others.
- **Account risk:** This file gives access to your Google account, and YouTube may restrict or suspend accounts used for automated access. Never share the file or commit it to any repository.

## When something breaks

Run `ytwatch doctor` first to pinpoint the problem.

YouTube changes often. If downloads or watching fail, update `yt-dlp` first:

```bash
uvx --upgrade --from git+https://github.com/singhrishipratap62-dot/ytwatch ytwatch doctor
```

Or in a local clone:

```bash
uv sync --upgrade-package yt-dlp --upgrade-package yt-dlp-ejs
```

"Rate-limiting" means too many requests: wait 30-60 minutes. If a server sees "not a bot", set up the relay under [Servers](#servers).

## Limits

- Frames are samples. Very fast events can fall between them; `look_at` with a range helps.
- On-screen text can be misread, especially at small sizes.
- MCP cannot put a large video into a chat window. When downloading on a server, `download_video` creates a 480p preview clip (under 5 MB) in cache; whether it plays inline depends on your chat app.
- No playlists, live streams, private or age-restricted videos.
- YouTube's terms of service prohibit downloading and automated access without permission. Only save what you have the right to.

## Tests

```bash
.venv/bin/pytest -q
```

```bash
.venv/bin/python tests/check_mcp.py
```

The second one uses the internet and a real MCP connection.

## Working on the code

See [AGENTS.md](AGENTS.md) for how it fits together, and [PLAN.md](PLAN.md) / [BUILD_PLAN.md](BUILD_PLAN.md) for the design.

## Licence

[MIT](LICENSE). It covers this tool, not the videos you save with it.
