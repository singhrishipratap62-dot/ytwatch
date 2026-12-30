"""Reading text off frames, on this computer."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def _apple(path: Path) -> list[str]:
    import objc
    import Vision
    from Foundation import NSURL

    with objc.autorelease_pool():
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setAutomaticallyDetectsLanguage_(True)
        request.setUsesLanguageCorrection_(False)  # correction "fixes" code and URLs
        handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(str(path)), None)
        ok, _ = handler.performRequests_error_([request], None)
        found = []
        for item in (request.results() or []) if ok else []:
            best = item.topCandidates_(1)
            if best and best[0].confidence() >= 0.5:
                box = item.boundingBox()
                found.append((round(1 - box.origin.y - box.size.height, 2), box.origin.x, str(best[0].string())))
        return [text for _, _, text in sorted(found)]


def _tesseract(path: Path) -> list[str]:
    done = subprocess.run(["tesseract", str(path), "-", "--psm", "11"], capture_output=True,
                          encoding="utf-8", errors="replace")
    return [line.strip() for line in done.stdout.splitlines() if len(line.strip()) > 2]


def engine() -> str | None:
    if sys.platform == "darwin":
        return "Apple Vision"
    return "Tesseract" if shutil.which("tesseract") else None


def read_text(paths: list[Path]) -> list[list[str]]:
    name = engine()
    if not name:
        return [[] for _ in paths]
    with ThreadPoolExecutor(3) as pool:
        return list(pool.map(_apple if name == "Apple Vision" else _tesseract, paths))


SITE = re.compile(r"(?:https?://)?(?:[\w-]+\.)+(?:com|org|net|io|ai|dev|app|co|in|gg|me|tv|edu|gov|ly|so|xyz)\b(?:/[^\s,;)\"']*)?",
                  re.I)


def screen_links(lines: list[str]) -> list[str]:
    return [m.group() for line in lines for m in SITE.finditer(line)]
