from datetime import datetime,timedelta,timezone
from pathlib import Path
import asyncio
import json
import zipfile
from io import BytesIO
from unittest.mock import Mock,AsyncMock
import pytest
from PIL import Image
from src import routine_policy as p,weekly_xg as x
from src.xg8_notebook import REPORTS,source_cells,SOURCE_SHA256,sha
from src.buffer_x import CHANNEL,BufferError,BufferRejected

def dt(v):
    return datetime.fromisoformat(v)

def test_exact_notebook_cells_and_eight_reports():
    assert len(REPORTS)==8
    for s in source_cells():
        compile(s,"notebook-cell","exec")

def test_window_and_matchday():
    assert not p.window(dt("2026-12-16T11:59:59+00:00"))
    assert p.window(dt("2026-12-16T12:00:00+00:00"))
    assert not p.window(dt("2026-12-17T01:00:00+00:00"))
    assert p.window(dt("2027-07-01T11:00:00+00:00"))
    now=dt("2026-12-16T12:00:00+00:00")
    assert p.matchday([{"kickoff_time":"2026-12-16T20:00:00Z"}],now)
    assert not p.matchday([{"kickoff_time":"2026-12-17T20:00:00Z"},{"kickoff_time":None}],now)
    with pytest.raises(ValueError): p.matchday([],now)

def test_weekly_slots_recover_without_expiry_and_dont_repeat():
    now=dt("2026-12-22T23:00:00+00:00")
    due=list(x.slots(now,{}))
    assert len(due)==8 and set(r for _,r,_ in due)==set(REPORTS)
    assert len({k for k,_,_ in due})==8
    assert all(p.window(t) for _,_,t in due)
    key,report,_=due[0]
    state={key:{"status":"sent","report":report,"sent_at":now.isoformat()}}
    assert report not in [r for _,r,_ in x.slots(now+timedelta(days=6),state)]
    assert key not in [k for k,_,_ in x.slots(now+timedelta(days=9),state)]
    assert len(list(x.slots(now+timedelta(days=9),{})))>8

def test_account_ledger_combines_all_publishers(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("data").mkdir()
    now=dt("2026-12-16T16:00:00+00:00")
    Path("data/posted_news.json").write_text(json.dumps({"posted_ids":[],"daily":{"count":1},"stories":{"a":{"x_post_id":"123","last_updated":(now-timedelta(hours=1)).isoformat()}}}))
    Path(x.LEDGER).write_text(json.dumps({"k":{"status":"sent","sent_at":(now-timedelta(minutes=10)).isoformat()}}))
    assert p.news_hold(now)=="routine_posting_gap"
    assert p.routine_gap(now)
    assert p.news_hold(now+timedelta(minutes=20)) is None
    Path(x.LEDGER).write_text(json.dumps({"k":{"status":"awaiting"}}))
    assert p.news_hold(now)=="routine_receipt_pending"

def artifact(key,report,now):
    im=BytesIO(); Image.new("RGB",(2160,3840)).save(im,format="PNG")
    data={"1.png":im.getvalue(),"1.txt":b"Report #FPL #xG #PremierLeague","1.metadata.json":json.dumps({"report":report,"retrieved_utc":now.isoformat()}).encode()}
    data["manifest.json"]=json.dumps({"slot":key,"report":report,"source_sha256":SOURCE_SHA256,"generated_at":now.isoformat(),"sha256":{k:sha(v) for k,v in data.items()}}).encode()
    buf=BytesIO()
    with zipfile.ZipFile(buf,"w") as z:
        for k,v in data.items(): z.writestr(k,v)
    return buf.getvalue()

def test_archive_integrity_and_freshness():
    now=dt("2026-12-16T16:00:00+00:00")
    raw=artifact("slot","xG",now)
    assert x.validate(raw,"slot","xG",now)[1].startswith("Report")
    with pytest.raises(ValueError): x.validate(raw,"other","xG",now)
    with pytest.raises(ValueError): x.validate(raw,"slot","xG",now+timedelta(days=2))

def test_receipt_before_submit_and_no_duplicate():
    client=Mock()
    client.upload_media=AsyncMock(return_value="asset")
    client.submit=AsyncMock(return_value={"id":"buf","channelId":CHANNEL,"channelService":"twitter","status":"sent","externalLink":"https://x.com/i/web/status/123"})
    state={}; stages=[]
    async def run():
        assert await x.send(client,"slot","xG",b"png","caption",state,lambda s:stages.append(s["slot"]["status"]),lambda p:True)
        assert not await x.send(client,"slot","xG",b"png","caption",state,lambda s:None,lambda p:True)
    asyncio.run(run())
    assert stages==["reserved","awaiting","sent"]
    client.submit.assert_awaited_once()

def test_window_closes_after_reservation():
    client=Mock(); client.upload_media=AsyncMock(return_value="asset"); client.submit=AsyncMock()
    state={}; guard=Mock(side_effect=[True,True,False])
    assert not asyncio.run(x.send(client,"slot","xG",b"png","caption",state,lambda s:None,guard))
    assert state["slot"]["status"]=="retry"
    client.submit.assert_not_called()

def test_definitive_rejection_requeues():
    client=Mock();client.upload_media=AsyncMock(return_value="asset");client.submit=AsyncMock(side_effect=BufferRejected("Rejected"))
    state={}
    with pytest.raises(BufferRejected): asyncio.run(x.send(client,"slot","xG",b"png","caption",state,lambda s:None,lambda p:True))
    assert state["slot"]["status"]=="retry"
