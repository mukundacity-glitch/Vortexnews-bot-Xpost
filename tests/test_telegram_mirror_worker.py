import asyncio
import copy
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from src.buffer_x import BufferError, CHANNEL
from src.telegram_mirror import Candidate
from src.telegram_mirror_worker import finish, publish

ITEM = Candidate("2026-12-08:official:fdr", 1, datetime.now(timezone.utc),
                 "1/32 | FPL #FPL", (b"graphic 1", b"graphic 2"))
PENDING = {"id": "buffer-id", "channelId": CHANNEL, "channelService": "twitter",
           "status": "pending"}
SENT = PENDING | {"status": "sent", "externalLink": "https://x.com/FPLVORTEXM/status/123"}


def test_pending_then_confirmed_preserves_art_caption_and_does_not_resend():
    state, saves = {}, []
    def save(s):
        saves.append(copy.deepcopy(s))
    client = AsyncMock()
    client.upload_media.side_effect = ["image1", "image2"]
    client.submit.return_value = PENDING
    client.fetch.return_value = SENT
    assert not asyncio.run(publish(client, ITEM, state, save))
    row = state[ITEM.dedup_key]
    assert [s[ITEM.dedup_key]["status"] for s in saves] == ["reserved", "awaiting"]
    client.submit.assert_awaited_once_with(ITEM.caption, ["image1", "image2"])
    assert asyncio.run(finish(client, row, state, save))
    assert row["x_url"].endswith("/123")
    assert not asyncio.run(publish(client, ITEM, state, save))
    client.submit.assert_awaited_once()


def test_write_ahead_checkpoint_must_succeed_before_posting():
    client = AsyncMock()
    client.upload_media.side_effect = ["a", "b"]
    def fail(_):
        raise ValueError("Could not push")
    with pytest.raises(ValueError, match="Could not push"):
        asyncio.run(publish(client, ITEM, {}, fail))
    client.submit.assert_not_awaited()


def test_uncertain_response_never_retries():
    client = AsyncMock()
    client.upload_media.side_effect = ["a", "b"]
    client.submit.side_effect = BufferError("unknown")
    state = {}
    with pytest.raises(BufferError):
        asyncio.run(publish(client, ITEM, state, lambda _: None))
    assert state[ITEM.dedup_key]["status"] == "reserved"
    assert not asyncio.run(publish(client, ITEM, state, lambda _: None))
    client.submit.assert_awaited_once()
