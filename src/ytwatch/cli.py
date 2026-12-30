"""The same tools from a terminal, for agents that have a shell but no MCP."""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

from . import doctor, relay, save, watch, youtube
from .youtube import WatchError

_URL_RE = re.compile(r"https?://[^\s<>\"')\]`]+")


def extract_links(text: str) -> tuple[list[str], int]:
    """Extract unique YouTube video links from plain text or Markdown. Returns (links, skipped_repeats)."""
    found: list[str] = []
    seen_vids: set[str] = set()
    skipped = 0

    def consider(candidate: str) -> None:
        nonlocal skipped
        candidate = candidate.strip().rstrip(".,;:!?*")
        if not candidate:
            return
        try:
            vid = youtube.video_id(candidate)
        except WatchError:
            return
        if vid in seen_vids:
            skipped += 1
            return
        seen_vids.add(vid)
        found.append(candidate)

    for line in text.splitlines():
        urls = _URL_RE.findall(line)
        if urls:
            for u in urls:
                consider(u)
        else:
            stripped = line.strip().lstrip("-*• ").strip()
            if stripped:
                consider(stripped)
    return found, skipped


def _run_download(args: argparse.Namespace) -> None:
    raw_links: list[str] = list(args.urls)
    skipped_repeats = 0
    from_file = bool(args.file)
    if args.file:
        path = Path(args.file)
        if not path.is_file():
            sys.exit(f"Error: File not found: {args.file}")
        file_links, file_skipped = extract_links(path.read_text(encoding="utf-8"))
        raw_links.extend(file_links)
        skipped_repeats += file_skipped

    # Deduplicate combined list by video ID while preserving order
    links: list[str] = []
    seen_vids: set[str] = set()
    for link in raw_links:
        try:
            vid = youtube.video_id(link)
        except WatchError as error:
            if not from_file and len(raw_links) == 1:
                sys.exit(f"Error: {error}")
            print(f"Error ({link}): {error}", file=sys.stderr)
            continue
        if vid in seen_vids:
            skipped_repeats += 1
            continue
        seen_vids.add(vid)
        links.append(link)

    if not links:
        sys.exit("Error: No YouTube video links provided.")

    batch = from_file or len(links) > 1
    downloaded = 0
    existed = 0
    failed = 0

    for link in links:
        while True:
            try:
                result = save.download(link, args.quality, args.start, args.end)
                print(save.describe(result))
                if result.get("already_existed"):
                    existed += 1
                else:
                    downloaded += 1
                break
            except watch.StillWorking as note:
                print(note, file=sys.stderr)
                time.sleep(1)
            except WatchError as error:
                if not batch:
                    sys.exit(f"Error: {error}")
                print(f"Error ({link}): {error}", file=sys.stderr)
                failed += 1
                break

    if batch:
        print(
            f"\nSummary: {downloaded} downloaded, {existed} already existed, "
            f"{failed} failed, {skipped_repeats} duplicate(s) skipped."
        )


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # Windows would otherwise stop at the first Hindi letter or emoji
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="ytwatch", description="Watch YouTube videos as text and frame images.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("info", "transcript", "watch", "look", "report"):
        command = commands.add_parser(name)
        command.add_argument("url")
        if name == "transcript":
            command.add_argument("--language")
        if name == "watch":
            command.add_argument("--part", type=int, default=1)
        if name in ("watch", "report"):
            command.add_argument("--detail", default="standard", choices=["standard", "high"])
        if name == "look":
            command.add_argument("start")
            command.add_argument("end", nargs="?")
            command.add_argument("--count", type=int, default=4)

    dl = commands.add_parser("download")
    dl.add_argument("urls", nargs="*")
    dl.add_argument("--quality", default="1080p")
    dl.add_argument("--start", default="")
    dl.add_argument("--end", default="")
    dl.add_argument("--file")

    rl = commands.add_parser("relay")
    rl.add_argument("--host", default=None)
    rl.add_argument("--port", type=int, default=relay.DEFAULT_PORT)
    rl.add_argument("--install", action="store_true")
    rl.add_argument("--uninstall", action="store_true")

    commands.add_parser("doctor")

    a = parser.parse_args()

    if a.command == "download":
        _run_download(a)
        return
    if a.command == "relay":
        try:
            out = relay.run_relay(a.host, a.port, install=a.install, uninstall=a.uninstall)
            if out:
                print(out)
        except WatchError as error:
            sys.exit(f"Error: {error}")
        return
    if a.command == "doctor":
        out, code = doctor.run_doctor()
        print(out)
        if code:
            sys.exit(code)
        return

    def run() -> str:
        if a.command == "info":
            return watch.describe_info(watch.info(a.url))
        if a.command == "transcript":
            words = watch.transcript(a.url, a.language)
            return "\n".join([f"Source: {words['source']}. {words['note']}",
                              *(f"[{watch.clock(x['start'])}] {x['text']}" for x in words["lines"])])
        if a.command == "watch":
            return watch.watch(a.url, a.part, a.detail)[0]
        if a.command == "look":
            return watch.look(a.url, a.start, a.end, a.count)[0]
        return watch.report(a.url, a.detail)[0]

    while True:
        try:
            print(run())
            return
        except watch.StillWorking as note:
            print(note, file=sys.stderr)
            time.sleep(1)
        except WatchError as error:
            sys.exit(f"Error: {error}")


if __name__ == "__main__":  # the relay login service starts it this way
    main()
