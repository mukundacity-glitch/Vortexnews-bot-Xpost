#!/usr/bin/env python3
"""Download and validate official Premier League club crest SVGs.

Uses only Python's standard library. Run from the repository root:
    python tools/fetch_official_crests.py
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "assets" / "crests" / "manifest.json"
DEFAULT_OUTPUT = ROOT / "assets" / "crests" / "official"


def download(url: str, destination: Path) -> None:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "FPLVORTEX-Official-Crest-Asset-Setup/1.0"},
    )
    last_error = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                if response.status != 200:
                    raise RuntimeError(f"HTTP {response.status}: {url}")
                data = response.read()
            if b"<svg" not in data[:2000].lower():
                raise RuntimeError(f"Response is not an SVG crest: {url}")
            # Parse XML to reject truncated or malformed downloads.
            ET.fromstring(data)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
            return
        except (OSError, urllib.error.URLError, ET.ParseError, RuntimeError) as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(2 ** attempt)
    raise RuntimeError(f"Could not fetch {url}: {last_error}") from last_error


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--team", action="append", help="One or more manifest slugs; default downloads all 20.")
    args = parser.parse_args()

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    teams = manifest["teams"]
    if args.team:
        wanted = set(args.team)
        teams = [team for team in teams if team["slug"] in wanted]
        missing = wanted - {team["slug"] for team in teams}
        if missing:
            parser.error("Unknown team slug(s): " + ", ".join(sorted(missing)))

    failures = []
    for team in teams:
        target = args.output_dir / team["file"]
        try:
            download(team["url"], target)
            print(f"OK  {team['name']}: {target.relative_to(ROOT) if target.is_relative_to(ROOT) else target}")
        except Exception as exc:  # report all missing assets in one run
            failures.append((team["name"], str(exc)))
            print(f"FAIL {team['name']}: {exc}")

    print(f"\nDownloaded {len(teams) - len(failures)}/{len(teams)} official crests.")
    if failures:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
