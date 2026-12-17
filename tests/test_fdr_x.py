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

from src import fdr_editorial as editorial

def source_payload(now="2026-12-16T06:00:00+00:00"):
    teams = [{"id": i, "short_name": c} for i,c in enumerate(
        ["ARS","AVL","BOU","BRE","BHA","BUR","CHE","CRY","EVE","FUL","HUL","LEE","LIV","MCI","MUN","NEW","NFO","SUN","TOT","WHU"],1)]
    events = [{"id":16,"deadline_time":"2026-12-20T12:00:00+00:00"}]
    rows = [{"team_id":1,"gameweek":16,"fixture_id":i,"kickoff":f"2026-12-{day}T15:00:00+00:00",
             "overall_fdr":2.15,"projected_goals":1.85,"cs_probability":0.36}
            for i,day in enumerate([18,20,23],1)]
    payload = {"execution_mode":"live","preview_gw":16,"generated_at_utc":now,"teams":teams,
               "events":events,"gameweeks":list(range(1,39)),"rows":rows}
    market = {"gameweek":16,"covered":1,"matches":[{"estimate":{},"quote_as_of":now}],
              "rows":[{"team_id":1,"goals":2.35,"cs":0.51,"fixtures":1}]}
    return payload,market

@pytest.mark.parametrize("board,weeks",[("03",[16]),("04",list(range(16,22))),("05",[16])])
def test_exact_data_caption(board,weeks):
    payload,market = source_payload()
    for hour in (6,12,23):
        caption = editorial.render(board,payload,market,weeks,dt(f"2026-12-16T{hour:02}:00:00+00:00"))
        assert 0 < len(caption) <= 280 and caption.isascii()
        assert caption.count("#") == 3 and "#FPL #GW16 " in caption
        assert "ARS" in caption
        assert {"03":"48.0h","04":"2.15","05":"2.35"}[board] in caption

def test_recovery_survives_missed_ticks_and_news_gap():
    now = dt("2026-12-16T20:00:00+00:00")
    assert f.recovery_slots(now,{})[0] == [("2026-12-16:05","05")]
    assert f.recovery_slots(dt("2026-12-17T13:00:00+00:00"),{}) == (
        [("2026-12-17:05","05")],[("2026-12-16:05","05")])
    news = {"stories":{"x":{"x_post_id":"123","last_updated":"2026-12-16T19:45:00+00:00"}}}
    assert f.recent_publication(now,{},news)
    assert not f.recent_publication(dt("2026-12-16T20:31:00+00:00"),{},news)

def make_archive(path, *, stale=False, corrupt=False, covered=9, status="generated"):
    now = "2026-12-15T12:00:00+00:00" if stale else "2026-12-16T06:00:00+00:00"
    im = BytesIO()
    Image.new("RGB", (2160, 3840)).save(im, format="PNG")
    stem = f.BOARDS["05"]
    files = {stem+".png": im.getvalue(),
             stem+"-caption.txt": b"GW16 Market Edge: MCI top the market: 2.30 projected goals and 55% clean-sheet odds.",
             "image_manifest.json": json.dumps([{"file": stem+".png", "view": "market-only", "width": 2160, "height": 3840,
                                                "weeks": [16], "team_ids": list(range(1,21))}]).encode()}
    payload, market = source_payload(now)
    market["covered"] = covered
    market["matches"] = [{"estimate":{}, "quote_as_of":now} for _ in range(covered)]
    files["forecasts.json"] = json.dumps(payload).encode()
    files["market_intelligence.json"] = json.dumps(market).encode()
    manifest = {"as_of_utc": now, "season": "2026-27",
                "sha256": {k: hashlib.sha256(v).hexdigest() for k,v in files.items()}}
    if corrupt:
        manifest["sha256"][stem+".png"] = "0"*64
    with zipfile.ZipFile(path, "w") as z:
        for k,v in files.items():
            z.writestr(k,v)
        z.writestr("manifest.json", json.dumps(manifest))
        z.writestr("run_summary.json", json.dumps({"status":status,"season":"2026-27","feeds_stale":[],
            "market_board_covered":covered,"market_board_scheduled":10}))
    return path

def test_verified_archive_and_reject_bad_sources(tmp_path):
    now = dt("2026-12-16T12:00:00+00:00")
    path = tmp_path / "source.zip"
    _, caption = f.prepare(make_archive(path), "05", now)
    assert "2.35 projected goals" in caption and "51%" in caption and 0 < len(caption) <= 280
    for kwargs in ({"stale":True}, {"corrupt":True}, {"covered":0}):
        with pytest.raises(ValueError):
            f.prepare(make_archive(path, **kwargs), "05", now)


def test_fdr_accepts_delivered_artifact_but_never_incomplete_generation(tmp_path):
    now = dt("2026-12-16T12:00:00+00:00")
    path = tmp_path / "source.zip"
    _, generated = f.prepare(make_archive(path), "05", now)
    _, delivered = f.prepare(make_archive(path, status="delivered"), "05", now)
    assert delivered == generated
    with pytest.raises(ValueError, match="not a completed matching generation"):
        f.prepare(make_archive(path, status="failed"), "05", now)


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


def test_valid_due_board_reserves_news_gap_but_invalid_board_does_not(monkeypatch, tmp_path):
    from datetime import timezone
    from pathlib import Path

    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "posted_news.json").write_text(json.dumps({"stories": {}}))
    hold = tmp_path / "hold"
    monkeypatch.setenv("FDR_NEWS_HOLD_FILE", str(hold))
    monkeypatch.setattr(f, "load_state", lambda: {})
    monkeypatch.setattr(f, "routine_allowed", lambda *args: True)
    monkeypatch.setattr(f, "routine_gap", lambda *args, **kwargs: False)
    monkeypatch.setattr(f, "recovery_slots", lambda *args: ([("slot", "05")], []))
    monkeypatch.setattr(f, "download_latest", lambda *args: (1, 2))
    monkeypatch.setattr(f, "recent_publication", lambda *args: True)
    client = Mock(side_effect=AssertionError("gap must prevent Buffer submission"))
    monkeypatch.setattr(f, "BufferX", client)
    monkeypatch.setattr(f, "prepare", lambda *args: (b"graphic", "validated caption"))
    asyncio.run(f.main())
    assert hold.exists()
    client.assert_not_called()

    hold.unlink()
    def invalid(*args):
        raise ValueError("stale evidence")
    monkeypatch.setattr(f, "prepare", invalid)
    with pytest.raises(ValueError, match="No due FDR edition"):
        asyncio.run(f.main())
    assert not hold.exists()
    client.assert_not_called()
