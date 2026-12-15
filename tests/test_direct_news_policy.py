from datetime import datetime, timedelta, timezone
from copy import deepcopy
import asyncio

import main
from src import official_news as n
from src import fotmob_confirmed as fm
import json
NOW = datetime(2026,12,7,20,tzinfo=timezone.utc)
def row(**values):
    return {"playerId":301,"name":"Test Forward","fromClubId":999,"fromClubFullName":"Outside FC",
            "toClubId":8,"toClubFullName":"Arsenal","transferType":{"localizationKey":"contract"},
            "transferDate":(NOW-timedelta(hours=1)).isoformat(),**values}
def page(rows):
    props={"details":{"id":47,"selectedSeason":"2026/2027"},"transfers":{"type":"league","data":rows},
           "table":[{"data":{"leagueId":47,"table":{"all":[{"id":i} for i in range(1,21)]}}}]}
    return '<script id="__NEXT_DATA__">'+json.dumps({"props":{"pageProps":props}})+"</script>"

def payload(now, status="i", news="Hamstring injury", chance=0, stamp=True):
    return {"teams":[{"id":1,"name":"Arsenal","short_name":"ARS","code":3}],
            "elements":[{"id":1,"code":123,"first_name":"Test","second_name":"Player",
                         "team":1,"status":status,"news":news,"chance_of_playing_this_round":chance,
                         "news_added":now.isoformat() if stamp else None}]}

def test_strict_24h_and_unknown_future():
    now = NOW
    for delta in (timedelta(hours=24,seconds=1), timedelta(seconds=-1)):
        assert n.observe(payload(now-delta),{},now) == []
    assert not n.observe(payload(now,stamp=False),{},now)
    assert len(n.observe(payload(now-timedelta(hours=24)),{},now)) == 1

def test_dynamic_recovery_and_no_timestamp_or_punctuation_replay():
    state = {}
    injury, = n.observe(payload(NOW),state,NOW)
    state["published_availability_states"]={injury["state"]:"123"}
    next_time = NOW+timedelta(minutes=20)
    same, = n.observe(payload(next_time,news="HAMSTRING injury."),state,next_time)
    assert same["state"] == injury["state"]
    assert n.availability_duplicate({"fpl_state_key":same["state"]},state)
    revised, = n.observe(payload(next_time,"d","Back with the first team",75),state,next_time)
    assert revised["state"] != injury["state"]
    clear, = n.observe(payload(next_time+timedelta(minutes=20),"a","",None,False),state,next_time+timedelta(minutes=20))
    assert clear["status"] == "a" and clear["event"] == "injury"
    state["published_availability_states"][clear["state"]]="124"
    repeat, = n.observe(payload(next_time+timedelta(minutes=40),"a","",None,False),state,next_time+timedelta(minutes=40))
    assert n.availability_duplicate({"fpl_state_key":repeat["state"]},state)
    assert not n.observe(payload(NOW,"a","",None,False),{},NOW)

def test_suspension_cleared_and_expired_gap():
    state = {}
    n.observe(payload(NOW,"s","Suspended",0),state,NOW)
    at = NOW+timedelta(hours=2)
    move, = n.observe(payload(at,"a","",None,False),state,at)
    assert move["event"] == "suspension"
    state = {}
    n.observe(payload(NOW),state,NOW)
    at = NOW+timedelta(hours=25)
    assert n.observe(payload(at,"a","",None,False),state,at) == []

def test_fotmob_confirmed_extension_without_fpl():
    extension = row(contractExtension=True,fromClubId=8,fromClubFullName="Arsenal",
                    toDate="2029-06-30T00:00:00Z")
    move, = fm.parse_confirmed(page([extension]),NOW)
    assert move.kind == "Contract extension" and "confirmed contract extension" in move.caption()
    assert not fm.parse_confirmed(page([{**extension,"isRumor":True}]),NOW)
    assert len(fm.parse_confirmed(page([extension,extension]),NOW)) == 1

def test_independent_fpl_registration_and_cross_source_receipt_dedup():
    teams=[{"id":i,"code":100+i,"name":("Arsenal" if i==1 else "Chelsea" if i==2 else f"Club {i}")} for i in range(1,21)]
    elements=[{"id":i,"code":1000+i,"first_name":"Test","second_name":f"Player {i}","team":1} for i in range(1,101)]
    state={}
    assert not n.roster_moves({"teams":teams,"elements":elements},state,NOW)
    changed=deepcopy(elements);changed[0]["team"]=2
    at=NOW+timedelta(minutes=20)
    move,=n.roster_moves({"teams":teams,"elements":changed},state,at)
    assert move.source_id=="official.fpl" and move.kind=="Club registration"
    assert "deal terms not disclosed" in move.caption()
    confirmed=fm.ConfirmedMove("fotmob-test",move.name,move.origin,move.destination,"Loan",at)
    state["published_club_moves"]={n.route_key(move):{"source_at":at.isoformat(),"x_post_id":"123"}}
    assert n.move_duplicate(confirmed,state,at)

def test_direct_runtime_never_calls_consensus(monkeypatch,tmp_path):
    from src.verification import VerificationRuntime
    at=datetime.now(timezone.utc)
    fpl=payload(at)
    rt=VerificationRuntime(fpl_data=fpl,database_path=tmp_path/"v2.sqlite3")
    def prohibited(*a,**k):
        raise AssertionError("legacy verification invoked")
    monkeypatch.setattr(rt,"verify_observations",prohibited)
    monkeypatch.setattr(main,"save_data",lambda _data:None)
    monkeypatch.setenv("FOTMOB_CONFIRMED_TRANSFERS","false")
    try:
        item,=asyncio.run(main.scrape({},fpl=fpl,verification_runtime=rt))
        decision=main.V2VerificationDecision.from_dict(item["_v2_decision"])
        assert decision.authority_kind=="direct_fpl_availability"
        assert {g.name for g in decision.gates}=={"direct_fpl_api","freshness"}
        assert rt.decision_integrity_ok(decision)
    finally:
        rt.close()


def test_later_genuine_recovery_is_distinct_but_repeated_poll_is_not():
    data = {}
    injured, = n.observe(payload(NOW),data,NOW)
    at = NOW+timedelta(hours=1)
    available, = n.observe(payload(at,"a","",None,False),data,at)
    data["published_availability_states"]={injured["state"]:"123",available["state"]:"124"}
    at += timedelta(hours=1)
    again, = n.observe(payload(at),data,at)
    assert again["state"] != injured["state"] and again["id"] != injured["id"]
    at += timedelta(hours=1)
    available_again, = n.observe(payload(at,"a","",None,False),data,at)
    assert available_again["state"] != available["state"]
    at += timedelta(minutes=20)
    same, = n.observe(payload(at,"a","",None,False),data,at)
    assert same["state"] == available_again["state"]

def test_stale_note_not_quoted_on_fresh_structured_transition():
    data = {}
    n.observe(payload(NOW),data,NOW)
    at=NOW+timedelta(hours=1)
    p=payload(NOW-timedelta(days=3),"d","Old injury note",75)
    updated,=n.observe(p,data,at)
    assert updated["source_at"]==at.isoformat()
    assert "Old injury note" not in updated["news"] and "75%" in updated["news"]


def test_buffer_submit_cannot_run_without_durable_checkpoint(monkeypatch):
    from unittest.mock import AsyncMock, Mock
    client=Mock()
    client.upload_media=AsyncMock(return_value="asset")
    client.submit=AsyncMock()
    data={}
    def unavailable(_data):
        raise main.XBackoffError("receipt_checkpoint_failed","git unavailable")
    monkeypatch.setattr(main,"checkpoint_news_receipt",unavailable)
    import pytest
    with pytest.raises(main.XBackoffError,match="receipt_checkpoint_failed"):
        asyncio.run(main._submit_buffer_x(client,"test","image.png",{"key":"test"},data))
    client.submit.assert_not_awaited()
