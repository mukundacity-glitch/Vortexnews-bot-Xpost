from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import Mock,AsyncMock
import asyncio
import json
import pytest
from PIL import Image
from src import conditional_digests as d
from src import fotmob_confirmed as fm
from src.rendering.conditional_digests import render,price
from src.buffer_x import CHANNEL

NOW=datetime(2026,12,16,12,tzinfo=timezone.utc)
def boot(now=NOW):
    return {"teams":[{"id":1,"name":"Club One","code":11},{"id":2,"name":"Club Two","code":22}],
            "events":[{"id":1,"deadline_time":"2026-08-15T12:00:00Z"},{"id":17,"deadline_time":"2026-12-19T18:00:00Z"}],
            "elements":[]}
def deal(key,kind,at=NOW,origin="Club One",dest="Club Two"):
    return fm.ConfirmedMove("fotmob47-"+key,"Player "+key,origin,dest,kind,at)
def fixture():
    return {"event":17,"team_h":1,"team_a":2,"kickoff_time":"2026-12-19T19:30:00Z","finished":False}

def test_independent_deals_and_recovery(tmp_path):
    moves=[deal("A","Permanent transfer"),deal("B","Loan"),deal("C","Contract extension",origin="Club One",dest="Club One")]
    state={}
    rows=d.transfer_rows(None,state,{},NOW,lambda n:moves)
    assert {r["kind"] for r in rows}=={"Permanent transfer","Loan","Contract extension"}
    # Recover from a temporary failure without FPL cross-confirmation.
    def unavailable(n):raise ValueError("temporary")
    assert len(d.transfer_rows(None,state,{},NOW+timedelta(minutes=10),unavailable))==3
    assert not d.transfer_rows(None,state,{},NOW+timedelta(hours=25),unavailable)
    paths,cap=render("transfer",rows,NOW,tmp_path)
    assert len(paths)==1 and len(cap)<=280
    with Image.open(paths[0]) as im:im.verify()

def test_legacy_and_batch_receipts_prevent_repetition():
    state={}; moves=[deal("A","Loan")]
    rows=d.transfer_rows(None,state,{},NOW,lambda n:moves)
    row=rows[0]
    state["transfer:2026-12-16"]={"status":"sent","kind":"transfer","ids":[row["key"]],"routes":{row["route"]:{"source_at":row["published"]}}}
    assert not d.transfer_rows(None,state,{},NOW,lambda n:moves)
    assert not d.transfer_rows(None,{},{"posted_ids":[row["key"]]},NOW,lambda n:moves)

def test_morning_only_and_later_news_not_sent_immediately():
    state={}; moves=[deal("A","Loan",NOW-timedelta(hours=1)),deal("B","Free transfer",NOW+timedelta(minutes=2))]
    plans=d.make_plans(None,None,state,{},NOW+timedelta(minutes=5),lambda n:moves)
    assert len(plans["transfer"]["data"])==1 and d.valid(plans["transfer"],NOW+timedelta(minutes=5),state)
    assert d.reserved(NOW+timedelta(minutes=5),state)
    assert not d.reserved(NOW+timedelta(hours=2),state)
    assert d.valid(plans["transfer"],NOW+timedelta(hours=2),state)

def price_boot(now):
    b=boot(now)
    b["game_config"]={"settings":{"price_change_deadlines":[(now+timedelta(hours=1)).isoformat()]},
                       "status":{"price_change_last_updated":now.isoformat()}}
    for i,pct in enumerate((103.5,-98.3,79.5),1):
        b["elements"].append({"id":i,"code":100+i,"team":1,"web_name":f"Player {i}","now_cost":50,
                              "price_change_calibrating":False,"can_transact":True,"price_change_percent":pct-5,
                              "price_change_projections":[{"offset":0,"projected_percent":pct,"likelihood":3 if pct>0 else -3}]})
    return b

def test_price_api_clock_and_semantic_dedup(tmp_path):
    now=NOW+timedelta(hours=11)
    b=price_boot(now);board=d.projections(b,now)
    assert board["update"]==(now+timedelta(hours=1)).isoformat()
    assert len(board["rises"])==2 and len(board["drops"])==1
    assert d.new_price(board,{})
    state={"price:old":{"status":"sent","kind":"price","sent_at":now.isoformat(),"signature":board["signature"]}}
    b["elements"][0]["price_change_projections"][0]["projected_percent"]=104.0
    assert not d.new_price(d.projections(b,now),state)
    b["elements"][0]["price_change_projections"][0]["projected_percent"]=99.0
    assert d.new_price(d.projections(b,now),state)
    b["elements"][2]["price_change_calibrating"]=True
    assert len(d.projections(b,now)["rises"])==1
    with pytest.raises(ValueError):d.projections(b,now+timedelta(minutes=46))
    paths,caption=price(board,now,tmp_path,media=lambda row:(None,None))
    assert "Projected" in caption and "UK" in caption and len(caption)<=280
    with Image.open(paths[0]) as im:
        assert im.size==(1920,1260)
        im.verify()

def test_price_only_nonmatchday(tmp_path):
    now=NOW+timedelta(hours=11);b=price_boot(now)
    f=fixture();state={}
    plans=d.make_plans(b,[f],state,{},now,lambda n:[])
    assert "price" in plans
    f["kickoff_time"]=(now-timedelta(hours=2)).isoformat()
    assert "price" not in d.make_plans(b,[f],{}, {},now,lambda n:[])

def test_deadline_cutoff_and_early_exception(tmp_path):
    dl=datetime(2026,12,19,18,tzinfo=timezone.utc)
    start,end=d.press_target(dl)
    assert end==dl-timedelta(minutes=150)
    assert start<end
    early=datetime(2026,12,19,12,tzinfo=timezone.utc)
    start,end=d.press_target(early)
    assert end<=early-timedelta(minutes=150)
    assert d.window(start) and d.window(end)
    now=dl-timedelta(minutes=165);b=boot()
    b["elements"]=[{"team":1,"status":"d","web_name":"Test Player","news":"Fitness test pending","chance_of_playing_next_round":75,"news_added":now.isoformat()}]
    board=d.press_board(b,[fixture()],now,dl)
    assert len(board["clubs"])==2 and sum(len(c["updates"]) for c in board["clubs"])==1
    pages,caption=render("press",board,now,tmp_path)
    assert len(pages)==2 and "deadline" in caption
    for path in pages:
        with Image.open(path) as im:im.verify()
    plans=d.make_plans(b,[fixture()],{}, {},now,lambda n:[])
    assert "press" in plans
    assert not d.valid(plans["press"],dl-timedelta(minutes=149),{})

def test_one_post_receipt_and_shared_ledger(tmp_path,monkeypatch):
    state={}; plans=d.make_plans(None,None,state,{},NOW,lambda n:[deal("A","Loan")])
    plan=plans["transfer"];path=tmp_path/"board.png";Image.new("RGB",(400,400)).save(path)
    c=Mock();c.verify_account=AsyncMock();c.upload_media=AsyncMock(return_value="asset")
    c.submit=AsyncMock(return_value={"id":"buffer","channelId":CHANNEL,"channelService":"twitter","status":"sent","externalLink":"https://x.com/i/web/status/123"})
    monkeypatch.setattr(d,"clock",lambda:NOW)
    save=lambda s:None
    check=lambda n,s,p:d.valid(p,n,s)
    renderer=lambda *a:([path],"New confirmed loan. #FPL")
    async def run():
        assert await d.publish(c,state,"transfer",plan,save,check,lambda:NOW,renderer)
        assert not await d.publish(c,state,"transfer",plan,save,check,lambda:NOW,renderer)
    asyncio.run(run())
    c.submit.assert_awaited_once()
    assert state[plan["key"]]["status"]=="sent"
    monkeypatch.chdir(tmp_path);Path("data").mkdir()
    Path(d.LEDGER).write_text(json.dumps(state))
    assert NOW in d.account_receipts()[1]

def test_retired_individual_and_manual_mirror_routes(monkeypatch):
    import main
    from src.telegram_mirror_worker import superseded_digest
    monkeypatch.setenv("CONDITIONAL_DIGESTS_ONLY","true")
    assert not main._live_event_allowed({"event":"transfer","_fotmob_confirmed":True})
    assert not asyncio.run(main.post_item(Mock(),{"event":"transfer","_fotmob_confirmed":True},{}))
    assert superseded_digest(Mock(caption="12/32 Price Change Watch"))
    assert superseded_digest(Mock(caption="13/32 Press Conference"))
    assert not superseded_digest(Mock(caption="3/32 Captaincy board"))



def test_terminal_digest_receipt_releases_hold_without_replay(tmp_path, monkeypatch):
    from src.buffer_x import BufferError
    monkeypatch.chdir(tmp_path)
    Path("data").mkdir()
    state = {}
    plans = d.make_plans(None, None, state, {}, NOW, lambda n: [deal("A", "Loan")])
    plan = plans["transfer"]
    key = plan["key"]
    state[key] = {"status": "awaiting", "buffer_id": "buffer", "kind": "transfer"}
    def save(s):
        Path(d.LEDGER).write_text(json.dumps(s))
    save(state)
    assert d.account_receipts()[0]
    result = {"id": "buffer", "channelId": CHANNEL, "channelService": "twitter", "status": "error"}
    for invalid in ({**result, "id": "wrong"}, {**result, "channelId": "wrong"}):
        with pytest.raises(BufferError):
            asyncio.run(d.reconcile(None, state, key, save, invalid))
        assert state[key]["status"] == "awaiting"
        assert d.account_receipts()[0]
    with pytest.raises(BufferError, match="digest rejection"):
        asyncio.run(d.reconcile(None, state, key, save, result))
    assert state[key]["status"] == "needs_review"
    assert not d.sent(state, key)
    assert not d.account_receipts()[0]
    assert not d.valid(plan, NOW, state)
    assert not d.reserved(NOW, state)
    assert not asyncio.run(d.publish(Mock(), state, "transfer", plan, save, lambda *_: True, lambda: NOW))
    assert "transfer" not in d.make_plans(None, None, state, {}, NOW, lambda n: [deal("A", "Loan")])
