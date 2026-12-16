from datetime import datetime,timedelta,timezone
import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock,Mock
import pytest
from PIL import Image
from src import live_matches as m, live_match_feed as f, routine_policy as p
from src.buffer_x import CHANNEL,BufferRejected

NOW=datetime(2026,12,19,16,tzinfo=timezone.utc)
KICK=NOW-timedelta(hours=1)
BOOT={"teams":[{"id":i,"name":f"Club {i}","short_name":f"C{i}"} for i in range(1,21)],
      "elements":[{"id":1,"web_name":"Alpha","first_name":"One","second_name":"Alpha"},
                  {"id":2,"web_name":"Beta","first_name":"Two","second_name":"Beta"}],
      "events":[{"id":1,"deadline_time":"2026-08-15T12:00:00Z"},{"id":17,"deadline_time":"2026-12-19T12:00:00Z","data_checked":True,"average_entry_score":51}]}

def match(i=1,h=1,a=2,when=KICK,done=False,goals=1,gw=17):
    return {"id":i,"event":gw,"team_h":h,"team_a":a,"kickoff_time":when.isoformat(),
            "started":True,"finished":done,"finished_provisional":done,"minutes":90 if done else 60,
            "team_h_score":goals,"team_a_score":0,
            "stats":[{"identifier":"goals_scored","h":[{"element":1,"value":goals}],"a":[]},
                     {"identifier":"assists","h":[{"element":2,"value":goals}],"a":[]},
                     {"identifier":"saves","h":[{"element":2,"value":1}],"a":[]},
                     {"identifier":"yellow_cards","h":[],"a":[]}]}

def items(state,kind):
    return {k:r for k,r in state.items() if r.get("kind")==kind and r.get("status")!="observation"}

def test_dynamic_event_ids_dedup_and_update():
    state={}; fx=match()
    rich={1:{"timeline":[{"player":"Alpha","assist":"Beta","type":"goal","minute":"25","score":[1,0]}],"stats":{"Possession":[60,40]},"minute":60}}
    m.observe(BOOT,[fx],rich,state,NOW)
    first=items(state,"event")
    assert len(first)==2
    assert any("25'" in r["text"] for r in first.values())
    m.observe(BOOT,[fx],rich,state,NOW+timedelta(minutes=5))
    assert set(items(state,"event"))==set(first)
    m.observe(BOOT,[match(goals=2)],{},state,NOW+timedelta(minutes=10))
    assert len(items(state,"event"))==4
    assert all(r["expires"]==(KICK+timedelta(hours=24)).isoformat() for r in items(state,"event").values())

def test_var_retracts_unsent_and_corrects_delivered():
    state={};m.observe(BOOT,[match()],{},state,NOW)
    events=items(state,"event")
    goal=next(k for k in events if ":goals_scored:" in k)
    state[goal]["status"]="delivered"
    m.observe(BOOT,[match(goals=0)],{},state,NOW+timedelta(minutes=1))
    assert len(items(state,"correction"))==1
    assert any(r["status"]=="retracted" for r in items(state,"event").values())
    m.observe(BOOT,[match(goals=0)],{},state,NOW+timedelta(minutes=2))
    assert len(items(state,"correction"))==1

def test_gameweek_summary_uses_actual_fixture_count_and_is_last(tmp_path):
    state={}; fixtures=[match(i=i+1,h=2*i+1,a=2*i+2,done=True) for i in range(10)]
    fixtures.append(match(i=11,h=1,a=4,done=True))
    m.observe(BOOT,fixtures,{},state,NOW)
    summary,=items(state,"summary")
    assert len(state["_"+state[summary]["group"]]["rows"])==11
    assert len(items(state,"ft"))==11
    assert all(state[k]["kind"]!="summary" for k in m.pick(state,NOW))
    for row in state.values():
        if row.get("kind") in {"ft","event","fact"}: row["status"]="delivered"
    assert m.pick(state,NOW)==[summary]
    graphic=tmp_path/"summary.png"; cap=m.render(state,[summary],graphic)
    assert "#gw17" in cap and "11 fixtures" in cap
    with Image.open(graphic) as image:
        assert image.size[0]==1920
        image.verify()
    m.observe(BOOT,fixtures+[match(i=12,done=False)],{},state:={},NOW)
    assert not items(state,"summary")

def test_expiration_and_new_season_no_replay():
    state={}; m.observe(BOOT,[match()],{},state,NOW)
    m.observe(BOOT,[match()],{},state,NOW+timedelta(days=2))
    assert not m.pick(state,NOW+timedelta(days=2))
    boot={**BOOT,"events":[{"id":1,"deadline_time":"2027-08-15T12:00:00Z"}]}
    assert m.season(boot)!=m.season(BOOT)

def test_dynamic_outliers_no_team_constants():
    hist=[match(i=10+i,h=3,a=4,when=KICK-timedelta(days=i+2),done=True,goals=i%3,gw=1) for i in range(15)]
    target=match(done=True,goals=8)
    state={};m.observe(BOOT,hist+[target],{},state,NOW)
    fact=items(state,"fact")
    assert len(fact)==1
    assert "Club 1" in next(iter(fact.values()))["text"]
    assert "prior" in next(iter(fact.values()))["text"]

def test_pitch_mapping_and_unavailable_stats():
    fixture=match(); teams={t["id"]:t for t in BOOT["teams"]}
    row={"id":"m_A1","league":{"name":"Premier League"},"time_utc":KICK.isoformat(),
         "home_team":{"id":"t_h","name":"Club 1"},"away_team":{"id":"t_a","name":"Club 2"}}
    assert f.bind_match(fixture,teams,[row])==row
    assert f.bind_match(fixture,teams,[row,{**row,"id":"m_A2"}]) is None
    snapshot={"match_id":"m_A1","status":"started","fetched_at":NOW.isoformat(),"stale":False,
              "score_home":1,"score_away":0,"home_team":row["home_team"],"away_team":row["away_team"],
              "stats":[{"title":"Ball possession","home":"65%","away":"35%"},{"title":"Total shots","home":"12","away":"3"}],
              "events":[{"type":"goal","player":{"name":"Alpha"},"assist":{"name":"Beta"},"minute":25,"added":1,"score_home":1,"score_away":0}]}
    out=f.pitch_snapshot(fixture,row,snapshot,NOW)
    assert out["stats"]=={"Possession":[65,35],"Shots":[12,3]}
    assert out["timeline"][0]["minute"]=="25+1"
    assert "Passes" not in out["stats"]
    with pytest.raises(ValueError): f.pitch_snapshot(fixture,row,{**snapshot,"stale":True},NOW)
    with pytest.raises(ValueError): f.pitch_snapshot(fixture,row,{**snapshot,"score_home":9},NOW)
    assert f.enrich([fixture],teams,NOW,key=None)=={}

def client():
    c=Mock()
    c.verify_account=AsyncMock()
    c.upload_media=AsyncMock(return_value="asset")
    c.submit=AsyncMock(return_value={"id":"buf","channelId":CHANNEL,"channelService":"twitter","status":"sent","externalLink":"https://x.com/i/web/status/123"})
    return c

def test_batch_receipt_before_submit_and_no_duplicate(monkeypatch):
    state={};m.observe(BOOT,[match()],{},state,NOW)
    c=client(); checkpoints=[]
    def save(s): checkpoints.append(next(r["status"] for r in s.values() if r.get("kind")=="receipt"))
    monkeypatch.setattr(m,"now_utc",lambda:NOW)
    assert asyncio.run(m.publish(state,c,save,lambda now:True,lambda:NOW))
    assert not asyncio.run(m.publish(state,c,save,lambda now:True,lambda:NOW))
    assert checkpoints==["reserved","awaiting","sent"]
    c.submit.assert_awaited_once()
    assert all(r["status"]=="delivered" for r in items(state,"event").values())

def test_rejection_requeues_and_window_rechecked():
    state={};m.observe(BOOT,[match()],{},state,NOW)
    c=client()
    guard=Mock(side_effect=[True,True,False])
    assert not asyncio.run(m.publish(state,c,lambda s:None,guard,lambda:NOW))
    c.submit.assert_not_called()
    assert m.backlog(state,NOW)
    c.submit.side_effect=BufferRejected("definitive rejection")
    with pytest.raises(BufferRejected):
        asyncio.run(m.publish(state,c,lambda s:None,lambda now:True,lambda:NOW))
    assert all(r["status"]=="retry" for r in items(state,"event").values())
    assert not m.pick(state,NOW+timedelta(minutes=1))

def test_shared_account_guard_and_window(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path);Path("data").mkdir()
    state={};m.observe(BOOT,[match()],{},state,NOW)
    Path(m.LEDGER).write_text(json.dumps(state))
    assert p.live_backlog(NOW)
    assert not m.allowed(datetime(2026,12,20,2,tzinfo=timezone.utc))
    Path("data/fdr_x_receipts.json").write_text(json.dumps({"x":{"status":"sent","sent_at":(NOW-timedelta(minutes=10)).isoformat()}}))
    assert not m.allowed(NOW)
    Path("data/fdr_x_receipts.json").write_text("{}")
    assert m.allowed(NOW)
    Path(m.LEDGER).write_text(json.dumps({"_batch:x":{"status":"sent","sent_at":NOW.isoformat()}}))
    assert p.news_hold(NOW)=="account_minimum_gap"
    assert p.news_hold(NOW+timedelta(minutes=45)) is None


def test_overdue_match_queue_receives_fair_turn():
    state={};m.observe(BOOT,[match()],{},state,NOW)
    news={"stories":{"x":{"x_post_id":"123","last_updated":NOW.isoformat()}}}
    assert not m.priority_due(state,news,NOW+timedelta(minutes=10))
    assert m.priority_due(state,news,NOW+timedelta(minutes=21))
    state["_batch:old"]={"status":"sent","sent_at":(NOW+timedelta(minutes=20)).isoformat()}
    assert not m.priority_due(state,news,NOW+timedelta(minutes=21))

def test_restored_goal_after_delivered_var_correction():
    state={};m.observe(BOOT,[match()],{},state,NOW)
    goal=next(k for k in items(state,"event") if ":goals_scored:" in k)
    state[goal]["status"]="delivered"
    m.observe(BOOT,[match(goals=0)],{},state,NOW+timedelta(minutes=1))
    correction,=items(state,"correction")
    state[correction]["status"]="delivered"
    m.observe(BOOT,[match()],{},state,NOW+timedelta(minutes=2))
    assert len(items(state,"correction"))==2
    assert any(r.get("transition")=="restored" for r in items(state,"correction").values())

def test_generic_club_name_mapping():
    assert f.name_match({"name":"River City","short_name":"RVC"},"Riv City")
    assert f.name_match({"name":"The Rovers","short_name":"WES"},"West Rovers")
    assert not f.name_match({"name":"River City","short_name":"RVC"},"Forest City")


def test_multiple_fixtures_share_one_paced_batch(tmp_path,monkeypatch):
    state={}
    m.observe(BOOT,[match(i=1),match(i=2,h=3,a=4),match(i=3,h=5,a=6)],{},state,NOW)
    c=client()
    c.upload_media=AsyncMock(side_effect=["a","b","c"])
    assert len(m.pick_batch(state,NOW))==3
    monkeypatch.setattr(m,"now_utc",lambda:NOW)
    assert asyncio.run(m.publish(state,c,lambda s:None,lambda n:True,lambda:NOW))
    c.submit.assert_awaited_once()
    assert c.submit.await_args.args[1]==["a","b","c"]
    assert all(r["status"]=="delivered" for r in items(state,"event").values())


def test_united_only_and_full_gameweek_summary():
    club_names={1:"Man Utd",2:"Club 2",3:"Arsenal",4:"Club 4",5:"Club 5",6:"Club 6"}
    boot={**BOOT,"teams":[{**t,"name":club_names.get(t["id"],t["name"])} for t in BOOT["teams"]]}
    fixtures=[match(i=1,h=3,a=4,when=KICK-timedelta(minutes=10),done=True),
              match(i=2,h=1,a=2,done=True),match(i=3,h=5,a=6,done=True)]
    state={}
    m.observe(boot,fixtures,{},state,NOW,selected_only=True)
    assert len(items(state,"ft"))==1
    assert state[m.pick(state,NOW)[0]]["group"]==m.key_for(m.season(boot),fixtures[1])
    summary,=items(state,"summary")
    assert len(state["_"+state[summary]["group"]]["rows"])==3
    assert state["_"+m.key_for(m.season(boot),fixtures[2])]["stats"]
    assert m.club_priority(["Manchester United","Liverpool"])==0
    for club in ("Man City","Arsenal","Liverpool","Brighton & Hove Albion","Hull City","Chelsea"):
        assert m.club_priority([club,"Other"]) is None
    assert m.club_priority(["Newcastle United","West Ham United"]) is None


def test_scope_retires_legacy_unsent_but_keeps_receipts():
    state={}
    m.observe(BOOT,[match()],{},state,NOW)
    events=list(items(state,"event"))
    state[events[0]]["status"]="inflight"
    m.apply_live_scope(state)
    assert state[events[0]]["status"]=="inflight"
    assert state[events[1]]["status"]=="outside_editorial_scope"
    assert not m.backlog(state,NOW)


def test_united_two_live_batches_reserve_final_and_capture_later_goals(tmp_path):
    boot={**BOOT,"teams":[{**t,"name":"Man Utd"} if t["id"]==1 else t for t in BOOT["teams"]]}
    state={}
    m.observe(boot,[match(goals=1)],{},state,NOW,selected_only=True)
    first=m.pick_batch(state,NOW)[0]
    assert first and any(state[k]["kind"]=="event" for k in first)
    group=state[first[0]]["group"]
    for i,keys in enumerate([first]):
        state["_receipt:"+str(i)]={"kind":"receipt","status":"sent","items":keys,"sent_at":NOW.isoformat()}
        for k in keys:state[k]["status"]="delivered"
    t=NOW+timedelta(minutes=10)
    m.observe(boot,[match(goals=2)],{},state,t,selected_only=True)
    second=m.pick_batch(state,t)[0]
    state["_receipt:1"]={"kind":"receipt","status":"sent","items":second,"sent_at":t.isoformat()}
    for k in second:state[k]["status"]="delivered"
    t+=timedelta(minutes=10)
    m.observe(boot,[match(goals=3)],{},state,t,selected_only=True)
    assert m.pick_batch(state,t)==[]
    assert len(state["_"+group]["event_keys"])==6
    t+=timedelta(minutes=10)
    m.observe(boot,[match(goals=4,done=True)],{},state,t,selected_only=True)
    third=m.pick_batch(state,t)[0]
    assert any(state[k]["kind"]=="ft" for k in third)
    assert len(state["_"+group]["event_keys"])==8
    cap=m.render(state,third,tmp_path/"united-final.png")
    assert "FULL TIME" in cap
    state["_receipt:2"]={"kind":"receipt","status":"sent","items":third,"sent_at":t.isoformat()}
    for k in third:state[k]["status"]="delivered"
    assert m.fixture_post_count(state,group)==3
    assert m.pick_batch(state,t)[0] and state[m.pick_batch(state,t)[0][0]]["kind"]=="summary"



def test_terminal_match_receipt_releases_hold_without_replaying_items(tmp_path, monkeypatch):
    from src.buffer_x import BufferError
    monkeypatch.chdir(tmp_path)
    Path("data").mkdir()
    state = {}
    m.observe(BOOT, [match()], {}, state, NOW)
    keys = list(items(state, "event"))
    for k in keys:
        state[k]["status"] = "inflight"
    batch = "_batch:" + m.digest(keys)
    state[batch] = {"kind": "receipt", "status": "awaiting", "buffer_id": "buffer", "items": keys}
    def save(s):
        Path(m.LEDGER).write_text(json.dumps(s))
    save(state)
    assert p.account_receipts()[0]
    result = {"id": "buffer", "channelId": CHANNEL, "channelService": "twitter", "status": "error"}
    for invalid in ({**result, "id": "wrong"}, {**result, "channelId": "wrong"}):
        with pytest.raises(BufferError):
            asyncio.run(m.finish(None, state, batch, save, invalid))
        assert state[batch]["status"] == "awaiting"
        assert p.account_receipts()[0]
    with pytest.raises(BufferError, match="live match rejection"):
        asyncio.run(m.finish(None, state, batch, save, result))
    assert state[batch]["status"] == "needs_review"
    assert all(state[k]["status"] == "needs_review" for k in keys)
    assert not p.account_receipts()[0]
    assert not m.pick(state, NOW)
    m.observe(BOOT, [match(goals=2)], {}, state, NOW+timedelta(minutes=1))
    assert set(m.pick(state, NOW+timedelta(minutes=1))).isdisjoint(keys)
    assert m.pick(state, NOW+timedelta(minutes=1))
