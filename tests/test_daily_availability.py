from datetime import datetime,timedelta,timezone
from unittest.mock import AsyncMock,Mock
from pathlib import Path
import asyncio
from PIL import Image
from src import daily_availability as d, official_news
from src.rendering.daily_availability import render
from src.buffer_x import CHANNEL
NOW=datetime(2026,12,16,0,30,tzinfo=timezone.utc)
def boot(status="i",news="Hamstring injury",chance=0,at=NOW):
    return {"teams":[{"id":1,"code":1,"name":"Example FC"}],"events":[{"id":16,"deadline_time":"2026-12-19T12:00:00Z"}],
            "elements":[{"id":1,"code":100,"team":1,"first_name":"Example","second_name":"Player","web_name":"Player","status":status,"news":news,
                         "chance_of_playing_this_round":chance,"news_added":at.isoformat(),"element_type":3,"now_cost":65,"selected_by_percent":"12.0"}]}
def test_due_changes_only_and_day_boundary():
    state={}; d.observe(boot(),[],state,{},NOW)
    assert d.due(NOW,state)
    assert not d.due(NOW-timedelta(minutes=1),state)
    assert not d.due(NOW+timedelta(minutes=30),state)
    assert d.reserve_slot(NOW-timedelta(minutes=45),state) is False # future observation
    state[d.day(NOW)]={"status":"sent","states":[state["_candidates"]["rows"][0]["state"]]}
    d.observe(boot(),[],state,{},NOW+timedelta(minutes=1))
    assert not d.fresh_rows(state,NOW+timedelta(minutes=1))
    assert not d.due(NOW,state)
    t=NOW+timedelta(hours=2)
    d.observe(boot("a","",None,t),[],state,{},t)
    assert d.fresh_rows(state,t)[0]["status"]=="a"

def test_stale_and_unchanged_not_reissued():
    s={}
    d.observe(boot(at=NOW-timedelta(hours=25)),[],s,{},NOW)
    assert not d.fresh_rows(s,NOW)
    s={};d.observe(boot(),[],s,{},NOW)
    key=s["_candidates"]["rows"][0]["state"]
    d.observe(boot(news="HAMSTRING injury.",at=NOW+timedelta(minutes=5)),[],s,{},NOW+timedelta(minutes=5))
    assert s["_candidates"]["rows"][0]["state"]==key

def test_combined_render_and_receipt(tmp_path,monkeypatch):
    state={}; rows=d.observe(boot(),[],state,{},NOW)
    pages,caption=render(rows,16,NOW,tmp_path,portrait_loader=lambda r:None)
    assert len(pages)==1 and len(caption)<=280
    with Image.open(pages[0]) as im: im.verify()
    client=Mock();client.verify_account=AsyncMock();client.upload_media=AsyncMock(return_value="img")
    client.submit=AsyncMock(return_value={"id":"buffer","channelId":CHANNEL,"channelService":"twitter","status":"sent","externalLink":"https://x.com/i/web/status/123"})
    monkeypatch.setattr(d,"clock",lambda:NOW)
    async def run():
        assert await d.publish(client,state,lambda s:None,lambda n,s:d.due(n,s),lambda:NOW,lambda *a:(pages,caption))
        assert not await d.publish(client,state,lambda s:None,lambda n,s:d.due(n,s),lambda:NOW,lambda *a:(pages,caption))
    asyncio.run(run())
    client.submit.assert_awaited_once()
    assert state[d.day(NOW)]["status"]=="sent"


def test_individual_news_disabled_only_in_production_mode(monkeypatch):
    import main
    monkeypatch.setenv("DAILY_AVAILABILITY_ONLY","true")
    assert not main._live_event_allowed({"event":"injury"})
    assert not main._live_event_allowed({"event":"suspension"})
    assert not asyncio.run(main.post_item(Mock(),{"event":"injury"},{}))

def test_shared_reservation_and_receipt_ledger(monkeypatch,tmp_path):
    import json
    from src import routine_policy as p
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DAILY_AVAILABILITY_ONLY","true")
    Path("data").mkdir()
    s={}; before=NOW-timedelta(minutes=45)
    d.observe(boot(at=before),[],s,{},before)
    Path(d.LEDGER).write_text(json.dumps(s))
    assert p.availability_hold(before)
    assert p.news_hold(before)=="daily_availability_reserved_slot"
    s[d.day(NOW)]={"status":"sent","sent_at":NOW.isoformat()}
    Path(d.LEDGER).write_text(json.dumps(s))
    assert not p.availability_hold(NOW)
    assert NOW in p.account_receipts()[1]



def test_terminal_availability_receipt_releases_hold_without_replay(tmp_path, monkeypatch):
    import json
    import pytest
    from src.buffer_x import BufferError
    from src.routine_policy import account_receipts
    monkeypatch.chdir(tmp_path)
    Path("data").mkdir()
    state = {}
    d.observe(boot(), [], state, {}, NOW)
    key = d.day(NOW)
    state[key] = {"status": "awaiting", "buffer_id": "buffer"}
    def save(s):
        Path(d.LEDGER).write_text(json.dumps(s))
    save(state)
    assert account_receipts()[0]
    result = {"id": "buffer", "channelId": CHANNEL, "channelService": "twitter", "status": "error"}
    for invalid in ({**result, "id": "wrong"}, {**result, "channelId": "wrong"}):
        with pytest.raises(BufferError):
            asyncio.run(d.reconcile(None, state, key, save, invalid))
        assert state[key]["status"] == "awaiting"
        assert account_receipts()[0]
    with pytest.raises(BufferError, match="availability rejection"):
        asyncio.run(d.reconcile(None, state, key, save, result))
    assert state[key]["status"] == "needs_review"
    assert not account_receipts()[0]
    assert not d.due(NOW, state)
    assert not d.reserve_slot(NOW, state)
    assert not asyncio.run(d.publish(Mock(), state, save, lambda *_: True, lambda: NOW))
