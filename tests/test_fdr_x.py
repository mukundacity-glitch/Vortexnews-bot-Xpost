import asyncio
import hashlib
import json
import zipfile
from datetime import datetime
from io import BytesIO
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from src import fdr_x as f
from src.buffer_x import CHANNEL, BufferError

def dt(s):
    return datetime.fromisoformat(s)

@pytest.mark.parametrize("stamp,board", [
    ("2026-12-14T20:00:00+00:00", "03"),
    ("2026-12-15T20:00:00+00:00", "04"),
    ("2026-12-16T12:00:00+00:00", "05"),
    ("2026-07-13T19:00:00+00:00", "03"),
    ("2026-07-14T19:00:00+00:00", "04"),
    ("2026-07-15T11:00:00+00:00", "05"),
    ("2026-12-16T20:00:00+00:00", None),
    ("2026-12-16T11:59:00+00:00", None),
    ("2026-12-16T14:00:00+00:00", None),
])
def test_schedule(stamp, board):
    result = f.due_slot(dt(stamp))
    assert (result[1] if result else None) == board

def test_daily_market_caption_changes_and_preserves_facts():
    source = "GW16 Market Edge: MCI lead with 2.35 projected goals. ARS top clean-sheet odds (51%)."
    summary = {"market_board_covered": 9, "market_board_scheduled": 10}
    a = f.make_caption("05", source, [16], dt("2026-12-16T12:00:00+00:00"), summary)
    b = f.make_caption("05", source, [16], dt("2026-12-17T12:00:00+00:00"), summary)
    assert a != b
    assert "MCI: 2.35 projected goals" in a and "ARS: 51%" in a and "9/10" in a
    assert a.count("#") == 3 and len(a) <= 280

def make_archive(path, *, stale=False, corrupt=False, covered=9):
    now = "2026-12-15T12:00:00+00:00" if stale else "2026-12-16T06:00:00+00:00"
    im = BytesIO()
    Image.new("RGB", (2160, 3840)).save(im, format="PNG")
    stem = f.BOARDS["05"]
    files = {stem+".png": im.getvalue(),
             stem+"-caption.txt": b"GW16 Market Edge: MCI top the market: 2.30 projected goals and 55% clean-sheet odds.",
             "image_manifest.json": json.dumps([{"file": stem+".png", "view": "market-only", "width": 2160, "height": 3840,
                                                "weeks": [16], "team_ids": list(range(1,21))}]).encode()}
    manifest = {"as_of_utc": now, "season": "2026-27",
                "sha256": {k: hashlib.sha256(v).hexdigest() for k,v in files.items()}}
    if corrupt:
        manifest["sha256"][stem+".png"] = "0"*64
    with zipfile.ZipFile(path, "w") as z:
        for k,v in files.items():
            z.writestr(k,v)
        z.writestr("manifest.json", json.dumps(manifest))
        z.writestr("run_summary.json", json.dumps({"status":"generated","season":"2026-27","feeds_stale":[],
            "market_board_covered":covered,"market_board_scheduled":10}))
    return path

def test_verified_archive_and_reject_bad_sources(tmp_path):
    now = dt("2026-12-16T12:00:00+00:00")
    path = tmp_path / "source.zip"
    _, caption = f.prepare(make_archive(path), "05", now)
    assert "2.30 projected goals" in caption and "55%" in caption
    for kwargs in ({"stale":True}, {"corrupt":True}, {"covered":0}):
        with pytest.raises(ValueError):
            f.prepare(make_archive(path, **kwargs), "05", now)

def test_write_ahead_and_no_duplicate_submission():
    client = Mock()
    client.upload_media = AsyncMock(return_value="asset")
    client.submit = AsyncMock(return_value={"id":"buffer-1","channelId":CHANNEL,
        "channelService":"twitter","status":"sent","externalLink":"https://x.com/i/web/status/123"})
    state, history = {}, []
    def save(value):
        history.append(value["slot"]["status"])
    async def run():
        await f.publish(client,"slot","05",b"graphic","test",1,2,state,save)
        await f.publish(client,"slot","05",b"graphic","test",1,2,state,save)
    asyncio.run(run())
    assert history == ["reserved","awaiting","sent"]
    client.submit.assert_awaited_once()

def test_ambiguous_submission_is_never_replayed():
    client = Mock()
    client.upload_media = AsyncMock(return_value="asset")
    client.submit = AsyncMock(side_effect=BufferError("unknown receipt"))
    state = {}
    async def run():
        with pytest.raises(BufferError):
            await f.publish(client,"slot","05",b"graphic","test",1,2,state,lambda x:None)
        assert state["slot"]["status"] == "reserved"
        await f.publish(client,"slot","05",b"graphic","test",1,2,state,lambda x:None)
        with pytest.raises(ValueError, match="Uncertain"):
            await f.reconcile(client,state["slot"],state,save=lambda x:None)
    asyncio.run(run())
    client.submit.assert_awaited_once()
