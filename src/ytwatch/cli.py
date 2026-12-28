"""The same tools from a terminal, for agents that have a shell but no MCP."""

from __future__ import annotations

import argparse
import sys
import time

from . import watch
from .youtube import WatchError


def main() -> None:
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
    a = parser.parse_args()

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
