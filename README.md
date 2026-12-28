# ytwatch

Gives AI agents the ability to watch YouTube videos **with their own model**. No Gemini, no API key.

It picks the frames where the picture changes, packs them into timestamped sheets, and hands them to your agent with the matching speech, on-screen text, stats and links. Your agent's model does the looking, so it must be able to see images.

## Tools

| Tool | Use |
|---|---|
| `get_video_info` | Channel, subscribers, views, likes, comments, chapters, description, links |
| `get_transcript` | What is said, with times |
| `watch_video` | What is shown, as images, with speech and on-screen text. Long videos come in parts. |
| `look_at` | One moment at full size, or 2-4 frames across a range to show motion |
| `save_visual_notes` | The agent stores what it saw |
| `get_report` | Everything as text, for reuse or for models that cannot see |

## Install

Needs [uv](https://docs.astral.sh/uv/), `ffmpeg` and `deno`. `whisper` is optional, for videos without captions.

On a Mac: `brew install uv ffmpeg deno`

```bash
git clone https://github.com/singhrishipratap62-dot/ytwatch.git
```

```bash
cd ytwatch && uv sync --python 3.12
```

## Connect an agent

Every agent runs the same command. Replace `/path/to/ytwatch` with the full path of your clone:

`/path/to/ytwatch/.venv/bin/ytwatch-mcp`

**Claude Code**

```bash
claude mcp add --scope user youtube-watch -- "/path/to/ytwatch/.venv/bin/ytwatch-mcp"
```

**Antigravity**: add to `~/.gemini/config/mcp_config.json`

```json
{
  "mcpServers": {
    "youtube-watch": { "command": "/path/to/ytwatch/.venv/bin/ytwatch-mcp" }
  }
}
```

**Hermes**: add to `~/.hermes/config.yaml`

```yaml
mcp_servers:
  youtube-watch:
    command: "/path/to/ytwatch/.venv/bin/ytwatch-mcp"
    timeout: 120
```

**OpenBot**: add it as a custom MCP server in the app, using the same command.

**Agents with a shell but no MCP**: run `.venv/bin/ytwatch watch <link>` and open the image files it lists. Also `info`, `transcript`, `look` and `report`.

**Skill (optional):** copy `skill/youtube-watch` into the agent's skills folder. It teaches the agent to go through every part and zoom in when unsure.

If you move this folder, run `uv sync` again and update the paths.

## Settings

Environment variables, all optional:

| Name | Default | Meaning |
|---|---|---|
| `YTWATCH_CACHE` | `~/.cache/ytwatch` | Where results are kept |
| `YTWATCH_CACHE_GB` | `5` | Downloaded videos are deleted, oldest first, above this size |
| `YTWATCH_WAIT` | `45` | Seconds before a tool answers "still working" |
| `YTWATCH_WHISPER_MODEL` | `small` | Larger is more accurate and slower |

## When something breaks

YouTube changes often. Update the downloader first:

```bash
uv sync --upgrade-package yt-dlp --upgrade-package yt-dlp-ejs
```

"Rate-limiting" means too many requests: wait 30-60 minutes. Cloud servers are often blocked, so run it on your own computer.

## Limits

- Frames are samples. Very fast events can fall between them; `look_at` with a range helps.
- On-screen text can be misread, especially at small sizes.
- No playlists, live streams, private or age-restricted videos.
- YouTube's terms prohibit downloading and automated access without permission. This tool does both.

## Tests

```bash
.venv/bin/pytest -q
```

```bash
.venv/bin/python tests/check_mcp.py
```

The second one uses the internet and a real MCP connection.

## Working on the code

See [AGENTS.md](AGENTS.md) for how it fits together, and [PLAN.md](PLAN.md) for the design and what comes next.
