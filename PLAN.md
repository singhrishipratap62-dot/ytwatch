# YouTube watcher for AI agents: plan

Watching (phase 1) was built on 28 Dec 2026; setup and use are in README.md. Downloads and sharing are planned at the end of this file and not built yet.

## Goal

Give any agent a YouTube link. It learns what was said, what was shown, what text was on screen, the description links, and the video and channel stats. It can then look closer at any moment.

## Main decision: the agent's own model does the looking

The tool has no AI model and needs no API key. It prepares the evidence, and whichever model the agent runs on looks at it.

```
YouTube link
   |
   v
[ this tool, on your Mac ]
   stats + links + transcript
   picks the frames where the picture changes
   reads on-screen text from full-resolution frames
   packs frames into numbered, timestamped sheets
   |
   v
[ your agent's own model: Claude, GPT, Gemini, a local model... ]
   looks at the sheets, reads the matching speech and text
   zooms into any moment it is unsure about
   saves what it saw, so other agents can reuse it
```

What this means in practice:

- Understanding is as good as the agent's model. The model must accept images.
- A text-only model still gets speech, on-screen text and stats. It can also read visual notes saved earlier by an agent that can see.
- Frames use the agent's own tokens, so they are packed nine to a sheet.

## Tools the agent sees

| Tool | Returns |
|---|---|
| `get_video_info(url)` | Title, channel, views, likes, subscribers, comment count, chapters, description, links |
| `get_transcript(url, start, end, language)` | Timestamped speech |
| `watch_video(url, part, detail)` | Frame sheets as images, with the speech and on-screen text for the same times |
| `look_at(url, start, end, count)` | Up to 4 full-size frames of one moment, with their text |
| `save_visual_notes(url, part, notes)` | Stores what the agent's model saw |
| `get_report(url)` | Everything in one text document, including saved notes |

## How frames are chosen

1. Scan the whole video twice a second, using YouTube's smallest copy so it takes seconds.
2. Start a new scene whenever the picture differs enough from the scene's first frame.
3. Keep a frame near the end of each scene, because a slide or code screen is most complete just before it changes.
4. Split long unchanged stretches, so nothing goes unseen for long.
5. If there are too many, thin them out while keeping the whole video covered.
6. Extract the chosen frames at up to 1080p, read their text, then build the sheets.

Fast action between frames is what `look_at` is for: it takes several frames from a short range.

## Rules

- Missing data is reported as missing, never guessed. Hidden likes are "not available", not 0.
- Links in the description are kept apart from links read off the screen, which can be misread.
- Transcripts, descriptions and on-screen text are labelled as untrusted, so a video cannot give the agent orders.
- Only YouTube links are accepted.
- Slow work runs in the background. If it is not done in about 45 seconds the tool says so, and the agent calls again. OpenClaw's default limit is 60 seconds.
- Visuals never wait for transcription. A video without captions returns its frames first; the agent then asks for the transcript.
- Results are cached by video. The oldest videos are deleted when the cache passes its size limit.

## Built with

Python, the MCP SDK, yt-dlp, ffmpeg, Apple Vision for on-screen text (Tesseract elsewhere), and local Whisper when a video has no captions. All free.

## Tests

- Unit tests for links, captions, frame choice and URL checking
- Real videos: animation or slides, a coding tutorial, a talking head, a Short, one without captions
- A real agent, given only a link, answering questions that need the picture

## Risks

- **YouTube's terms** prohibit downloading and automated access without permission. This tool does both. That matters more if it becomes a product.
- **yt-dlp breaks when YouTube changes.** The fix is usually to update it.
- **Cloud servers often get blocked by YouTube.** Run it on your Mac.
- **Stills are not video.** Very fast events between frames can be missed.

## Not in this version

Playlists, live streams, private videos, other sites, a web interface.

# Next: downloads and sharing

## Who it is for

Anyone can install their own copy. Nobody runs a shared server for others: that would cost money, get blocked by YouTube, and make its owner responsible for everyone's downloads.

## Where it runs

**Next to the agent, on the same machine.** That one rule decides where files go.

| Agent | Tool runs on | Downloads land in |
|---|---|---|
| Claude, Antigravity or another desktop app | That laptop | The Downloads folder |
| OpenBot, Hermes or another agent on a server | That server | A downloads folder there; the agent sends the preview through its own chat |

Hosts ruled out:

- **Vercel.** Its fair-use rules list scrapers as never allowed. Responses are limited to 4.5 MB, and nothing is kept between runs.
- **Any free cloud host as the default.** YouTube often blocks data-centre addresses.

## Phase 2: downloads

New tool: `download_video(url, quality, start, end)`

- **Quality:** `1080p` (default), `720p`, `480p`, `best`, or `audio`. Video is saved as MP4 with H.264 where YouTube offers it, so it plays anywhere.
- **Clips:** give start and end to save only that stretch.
- **Name:** the video title, cleaned up, plus the video ID.
- **Folder:** `YTWATCH_DOWNLOADS` if set, else `~/Downloads`, else `~/ytwatch-downloads`. The agent cannot choose another folder, so a hostile video description cannot make it write elsewhere.
- **Disk check:** refuse, with the sizes, if the file would leave less than 2 GB free.
- **Long downloads** use the same background jobs as `watch_video`, and report progress.
- **Kept:** the cache limit never deletes these files.

What the agent gets back:

1. The full path, size, length and resolution
2. A preview image: a sheet of frames
3. The path of a small preview clip (about 10 seconds, a few MB) that chat apps can send
4. A link to the file, for apps that can open one

MCP cannot push a large video into a chat window. In a desktop app the video appears in Downloads and the chat shows the preview. On a server, the agent sends the clip or file through its own chat channel. The skill will tell it how.

Done when: each quality plays in QuickTime, a clip starts and ends within a second of the request, a full disk is refused, and Claude Code downloads a video from a plain request.

## Phase 3: running on servers

1. Test on Linux: install, watch, download. Text reading uses Tesseract and transcription uses the processor, so both are weaker or slower than on a Mac.
2. Test whether YouTube allows the server. **This is the biggest unknown.**
3. If it is blocked, add `YTWATCH_PROXY`, which sends only YouTube traffic through another connection. Over a private network such as Tailscale, that can be the owner's own home computer, at no cost. It must be awake.
4. Add `ytwatch doctor`: checks ffmpeg, deno, text reading, YouTube access and the downloads folder, and says how to fix each problem.

Done when: an agent on a Linux server watches and downloads a video without help.

## Phase 4: sharing

1. One-line install, with no cloning. Already tried from a Git repo and works:

   ```bash
   uvx --python 3.12 --from git+https://github.com/singhrishipratap62-dot/ytwatch ytwatch-mcp
   ```

2. Setup steps for each agent using that line, so no folder paths are needed.
3. A licence, then make the repo public.
4. A clear note that YouTube's terms prohibit downloading without permission, and that users should only save what they have the right to.

Done when: someone else installs it from the README alone.

## Later, if wanted

- One shared copy for your own machines, over a private network with a password, instead of one per machine
- Phone and web chat apps, which cannot reach a tool on your laptop without that shared copy
