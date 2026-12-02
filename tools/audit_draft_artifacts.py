"""Audit integrated FPL draft artifacts without accessing X or private data."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from PIL import Image
from src.central_scheduler import ET
from src.draft_release import DAILY_LIMIT, MIN_GAP, content_family
from src.market_odds import _utc

SIZES = {
    "press": (1920, 1080), "projected_pre": (1080, 1920),
    "projected_after": (1080, 1920), "players": (1920, 1080),
    "availability_after": (1920, 1080), "availability_28h": (1920, 1080),
    "wildcard": (3840, 2160), "radar": (1920, 1080),
    "six_differentials": (1920, 1080), "price": (1920, 1080),
    "manager_review": (1920, 1080),
}


def audit(root):
    root = Path(root)
    report = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if report.get("x_posts") != 0 or report.get("mode") != "read_only_draft":
        raise ValueError("Preview must remain read-only")
    rows = report["results"]
    by_key = {row["key"]: row for row in rows}
    kinds = Counter(row["kind"] for row in rows)
    required = set(SIZES) - {"manager_review"}
    if any(row["kind"] == "press" and row["gameweek"] > 5 for row in rows):
        required.add("manager_review")
    if len(by_key) != len(rows) or not required <= kinds.keys() or any(
        count != 1 or kind not in SIZES for kind, count in kinds.items()
    ):
        raise ValueError("Missing, unknown or duplicate integrated draft")
    slots = []
    checked = set()
    directories = set()
    for row in rows:
        kind, key = row["kind"], row["key"]
        if not re.fullmatch(r"[A-Za-z0-9:_-]+", key):
            raise ValueError("Unsafe draft key")
        directory = root / key.replace(":", "-")
        if directory in directories:
            raise ValueError("Distinct draft keys use the same artifact directory")
        directories.add(directory)
        status = row["status"]
        if row.get("release_status") == "reserved":
            slots.append(_utc(row["scheduled_for"]))
        if status in {"unchanged", "baseline_recorded"} and kind == "price":
            if list(directory.glob("*.png")) or list(directory.glob("*.txt")):
                raise ValueError("No-change price observation contains a draft")
            continue
        if status == "coalesced":
            parent = by_key.get(row.get("same_as"))
            if (
                not parent
                or parent["status"] != "generated"
                or parent["gameweek"] != row["gameweek"]
                or parent["hashes"] != row["hashes"]
                or content_family(parent["kind"]) != content_family(kind)
                or SIZES[parent["kind"]] != SIZES[kind]
            ):
                raise ValueError("Coalesced receipt does not match its source")
            continue
        if status != "generated":
            raise ValueError(f"Incomplete draft: {kind}")
        hashes = row["hashes"]
        actual = {p.name for p in directory.glob("*.png")} | {
            p.name for p in directory.glob("*.txt") if not p.name.endswith(".audit.txt")
        }
        if set(hashes) != actual or not any(n.endswith(".png") for n in actual) or not any(n.endswith(".txt") for n in actual):
            raise ValueError(f"Missing or untracked draft files: {kind}")
        for name, digest in hashes.items():
            if Path(name).name != name:
                raise ValueError("Unsafe draft filename")
            path = directory / name
            if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Draft hash mismatch: {kind}/{name}")
            if name.endswith(".png"):
                with Image.open(path) as im:
                    if im.format != "PNG" or im.size != SIZES[kind]:
                        raise ValueError(f"Incorrect graphic dimensions: {kind}/{name}")
                    im.verify()
            else:
                caption = path.read_text(encoding="utf-8").strip()
                if not caption or sum(1 if ch.isascii() else 2 for ch in caption) > 280:
                    raise ValueError(f"Invalid caption length: {kind}/{name}")
            checked.add(path.resolve())
    extras = {p.resolve() for p in root.rglob("*.png")} | {
        p.resolve() for p in root.rglob("*.txt") if not p.name.endswith(".audit.txt")
    }
    if extras != checked:
        raise ValueError("Untracked graphic or caption in preview output")
    slots.sort()
    if any(n > DAILY_LIMIT for n in Counter(s.astimezone(ET).date() for s in slots).values()):
        raise ValueError("Eastern daily reservation cap exceeded")
    if any(b - a < MIN_GAP for a, b in zip(slots, slots[1:])):
        raise ValueError("Reservation spacing violated")
    return {"drafts": len(rows), "files_verified": len(checked), "x_posts": 0}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.root), sort_keys=True))
