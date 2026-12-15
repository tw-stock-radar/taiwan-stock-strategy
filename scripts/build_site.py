#!/usr/bin/env python3
"""Assemble the public GitHub Pages site into _site/.

Only an explicit allowlist is copied into the Pages artifact. Repository
internals such as scripts/, tests/, README.md and .github/ are not website
files, although they remain visible in the public GitHub repository.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "_site"

FILES = (
    "index.html",
    "manifest.webmanifest",
    "sw.js",
    "assets/app.js",
    "assets/styles.css",
    "assets/icon.svg",
    "data/latest.json",
    "config/watchlist.json",
)


def main() -> None:
    missing = [relative for relative in FILES if not (ROOT / relative).is_file()]
    if missing:
        raise SystemExit(f"Missing required site files: {', '.join(missing)}")

    # Validate the two JSON inputs before publishing them.
    for relative in ("data/latest.json", "config/watchlist.json"):
        with (ROOT / relative).open(encoding="utf-8") as handle:
            json.load(handle)

    if OUTPUT.exists():
        shutil.rmtree(OUTPUT)

    for relative in FILES:
        destination = OUTPUT / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)

    print(f"Built {OUTPUT} with {len(FILES)} files:")
    for relative in FILES:
        print(f"  {relative}")


if __name__ == "__main__":
    main()
