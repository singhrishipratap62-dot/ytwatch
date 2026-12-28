# YouTube watcher for AI agents: plan

Watching, downloads, server relay support, and sharing were built on 28 Dec 2026; setup and use are in README.md, and the build notes are in BUILD_PLAN.md.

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
| `download_video(url, quality, start, end)` | Saves a video, clip, or MP3 audio locally, with a preview image and 480p clip |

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

# Downloads, servers and sharing

Implemented on 28 Dec 2026 (`download_video`, `ytwatch relay`, `ytwatch doctor`, bundled `ffmpeg`/`deno`, and `YTWATCH_COOKIES`). The task list and server proof notes are in [BUILD_PLAN.md](BUILD_PLAN.md).
