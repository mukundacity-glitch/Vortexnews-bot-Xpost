"""Read-only, offline validation for the numbered Telegram-to-X handoff.

This module cannot send, schedule, modify Telegram, or mark a post as sent.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

MAX_GRAPHIC = 20_000_000
MAX_ARCHIVE = 170_000_000
MAX_MANIFEST = 24_000
NUMBER = re.compile(r"^\s*(?:\*\*)?([1-9]|[12][0-9]|3[0-2])/32(?!\d)")
DIGEST = re.compile(r"^[0-9a-f]{64}$")
PNG = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True)
class Candidate:
    identity: str
    edition: int
    delivered_at: datetime
    caption: str
    graphics: tuple[bytes, ...]

    @property
    def dedup_key(self) -> str:
        return hashlib.sha256(self.identity.encode()).hexdigest()


def _digest(body):
    return hashlib.sha256(body).hexdigest()


def _load_candidate(data, folder, read, now):
    if not isinstance(data, dict) or data.get("schema") != 1 or data.get("series_total") != 32:
        raise ValueError("Invalid Telegram mirror schema")
    identity, caption = data.get("identity"), data.get("caption")
    if not isinstance(identity, str) or not 1 <= len(identity) <= 240 or _digest(identity.encode()) != folder:
        raise ValueError("Invalid edition identity")
    if not isinstance(caption, str) or not caption.strip() or len(caption.encode("utf-16-le")) // 2 > 280 or _digest(caption.encode()) != data.get("caption_sha256"):
        raise ValueError("Invalid or changed X caption")
    number = NUMBER.match(caption)
    if not number or int(number.group(1)) != data.get("edition"):
        raise ValueError("Numbered edition does not match the caption")
    timestamp = data.get("telegram_delivered_at")
    if not isinstance(timestamp, str):
        raise ValueError("Telegram delivery timestamp missing")
    when = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if when.tzinfo is None or not timedelta(0) <= now - when <= timedelta(hours=3):
        raise ValueError("Telegram receipt is stale or in the future; no replay")
    ids, attachments = data.get("telegram_message_ids"), data.get("graphics")
    if not isinstance(ids, list) or not isinstance(attachments, list) or not 1 <= len(ids) == len(attachments) <= 4:
        raise ValueError("X needs one to four confirmed graphics; do not drop any pages")
    if any(type(i) is not int or i < 1 for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("Telegram message receipts invalid")
    images = []
    for position, part in enumerate(attachments, 1):
        name = f"graphic-{position}.png"
        if not isinstance(part, dict) or part.get("file") != name:
            raise ValueError("Unexpected graphics path")
        body = read(folder + "/" + name, MAX_GRAPHIC)
        if not body.startswith(PNG) or _digest(body) != part.get("sha256"):
            raise ValueError("Graphic does not match the Telegram export")
        images.append(body)
    return Candidate(identity, int(number.group(1)), when, caption, tuple(images))


def preview(archive: Path, now: datetime) -> tuple[list[Candidate], list[str]]:
    if archive.stat().st_size > MAX_ARCHIVE or now.tzinfo is None:
        raise ValueError("Unsafe archive size or clock")
    accepted, held = [], []
    with zipfile.ZipFile(archive) as z:
        members = z.infolist()
        if len(members) > 150 or sum(m.file_size for m in members) > MAX_ARCHIVE:
            raise ValueError("Unsafe expanded archive")
        names = {m.filename: m for m in members}
        if len(names) != len(members):
            raise ValueError("Duplicate file paths in archive")

        def read(path, limit):
            m = names.get(path)
            if not m or not 0 < m.file_size <= limit:
                raise ValueError("Missing or oversized artifact entry")
            return z.read(m)

        for entry in members:
            p = PurePosixPath(entry.filename)
            if len(p.parts) != 2 or p.name != "edition.json" or not DIGEST.fullmatch(p.parent.name):
                continue
            try:
                data = json.loads(read(entry.filename, MAX_MANIFEST))
                accepted.append(_load_candidate(data, p.parent.name, read, now))
            except (ValueError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
                # Use static messages only; JSON error text could include untrusted data.
                held.append(str(exc) if type(exc) is ValueError else type(exc).__name__)
    return sorted(accepted, key=lambda x: (x.delivered_at, x.edition)), held


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("archive", type=Path)
    opts = ap.parse_args()
    prepared, skipped = preview(opts.archive, datetime.now(timezone.utc))
    print(json.dumps({"verified_editions": [{"edition": x.edition, "graphics": len(x.graphics)}
                                             for x in prepared], "held": skipped, "published": 0}))
