import hashlib
import json
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from src.telegram_mirror import preview

NOW = datetime(2026, 12, 8, 14, tzinfo=timezone.utc)
PNG = b"\x89PNG\r\n\x1a\n" + b"fixture"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def bundle(path, *, overrides=None, image=PNG):
    identity = "2026-12-08:mini-league-buy-hold"
    name = sha(identity.encode())
    caption = "14/32 | FPL Vortex #FPL #FPLVortex #FPLCommunity"
    edition = {"identity": identity, "schema": 1, "edition": 14, "series_total": 32,
               "caption": caption, "caption_sha256": sha(caption.encode()),
               "telegram_message_ids": [123], "telegram_delivered_at": NOW.isoformat(),
               "graphics": [{"file": "graphic-1.png", "sha256": sha(PNG)}]}
    edition.update(overrides or {})
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{name}/edition.json", json.dumps(edition))
        z.writestr(f"{name}/graphic-1.png", image)
    return path


def test_keeps_caption_image_and_identity_separate(tmp_path):
    ready, held = preview(bundle(tmp_path / "edition.zip"), NOW)
    assert not held
    assert ready[0].edition == 14
    assert ready[0].caption.endswith("#FPL #FPLVortex #FPLCommunity")
    assert ready[0].graphics == (PNG,)
    assert ready[0].dedup_key == sha(ready[0].identity.encode())


@pytest.mark.parametrize("overrides,image", [
    ({"telegram_delivered_at": (NOW - timedelta(hours=4)).isoformat()}, PNG),
    ({"telegram_delivered_at": (NOW + timedelta(hours=1)).isoformat()}, PNG),
    ({"edition": 15}, PNG),
    ({"series_total": 62}, PNG),
    ({"telegram_message_ids": [0]}, PNG),
    ({"caption": "14/32 | modified"}, PNG),
    ({}, PNG + b"changed"),
    ({"graphics": [{"file": "../graphic.png", "sha256": sha(PNG)}]}, PNG),
])
def test_holds_stale_tampered_legacy_or_unconfirmed_editions(tmp_path, overrides, image):
    ready, held = preview(bundle(tmp_path / "held.zip", overrides=overrides, image=image), NOW)
    assert not ready and len(held) == 1
